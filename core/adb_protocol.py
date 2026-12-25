"""
Direct ADB TCP Wire Protocol Client (127.0.0.1:5037).

Eliminates periodic `adb.exe` subprocess churn by speaking the official ADB
smart-socket protocol directly over TCP:
  - host:devices-l
  - host:track-devices (persistent push stream, ~0% idle CPU)
  - host:mdns:services / host:connect:<addr> / host:disconnect:<addr>
  - host:transport:<serial> + shell:<cmd>
  - host:transport:<serial> + sync: (STAT / LIST / RECV / SEND, 64 KiB chunks)
  - host:transport:<serial> + localabstract:<name>

If the compiled Rust extension `airlink_core` (built from `rust/airlink-core`)
is available, hot-path operations can transparently delegate to it; otherwise
this pure-Python stdlib implementation runs out-of-the-box with zero extra deps.
"""

import os
import socket
import struct
import subprocess
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

try:
    import airlink_core as _rust_core  # Optional PyO3 native accelerator
except ImportError:
    _rust_core = None

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
ADB_BIN = os.path.join(PROJECT_ROOT, "bin", "adb.exe")
if not os.path.exists(ADB_BIN):
    ADB_BIN = "adb"

_CREATION_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SYNC_DATA_MAX = 64 * 1024  # 64 KiB ADB sync chunk size


class AdbProtocolError(RuntimeError):
    """Raised when the ADB daemon returns FAIL or a protocol framing error occurs."""


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("ADB socket closed unexpectedly")
        buf.extend(chunk)
    return bytes(buf)


def _send_packet(sock: socket.socket, payload: str) -> None:
    raw = payload.encode("utf-8")
    header = f"{len(raw):04x}".encode("ascii")
    sock.sendall(header + raw)


def _read_status(sock: socket.socket) -> None:
    status = _recv_exact(sock, 4)
    if status == b"OKAY":
        return
    if status == b"FAIL":
        length = int(_recv_exact(sock, 4).decode("ascii"), 16)
        msg = _recv_exact(sock, length).decode("utf-8", errors="replace") if length > 0 else "unknown error"
        raise AdbProtocolError(msg)
    raise AdbProtocolError(f"Unexpected ADB status header: {status!r}")


def _read_length_prefixed(sock: socket.socket) -> str:
    length_hex = _recv_exact(sock, 4).decode("ascii")
    length = int(length_hex, 16)
    if length == 0:
        return ""
    return _recv_exact(sock, length).decode("utf-8", errors="replace")


class AdbClient:
    """Thread-safe stateless facade over ADB TCP smart sockets (127.0.0.1:5037)."""

    _start_lock = threading.Lock()
    _last_start_attempt = 0.0

    def __init__(self, host: str = "127.0.0.1", port: int = 5037):
        self.host = host
        self.port = port

    @property
    def backend_name(self) -> str:
        return "rust-pyo3" if _rust_core is not None else "python-tcp"

    def _ensure_server(self) -> None:
        now = time.monotonic()
        with self._start_lock:
            if now - self._last_start_attempt < 3.0:
                return
            self._last_start_attempt = now
        try:
            subprocess.run(
                [ADB_BIN, "start-server"],
                capture_output=True,
                timeout=8,
                creationflags=_CREATION_FLAGS,
            )
        except Exception:
            pass

    def _connect(self, timeout: float = 5.0) -> socket.socket:
        for attempt in range(2):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            try:
                sock.connect((self.host, self.port))
                return sock
            except (ConnectionRefusedError, OSError):
                sock.close()
                if attempt == 0:
                    self._ensure_server()
                    time.sleep(0.25)
                else:
                    raise
        raise ConnectionRefusedError(f"Cannot connect to ADB server at {self.host}:{self.port}")

    def host_command(self, cmd: str, timeout: float = 5.0) -> str:
        """Send a `host:*` command and return its length-prefixed UTF-8 payload."""
        sock = self._connect(timeout=timeout)
        try:
            _send_packet(sock, cmd)
            _read_status(sock)
            return _read_length_prefixed(sock)
        finally:
            sock.close()

    def devices_raw(self, long_format: bool = True, timeout: float = 4.0) -> str:
        if _rust_core is not None and hasattr(_rust_core, "devices_raw"):
            try:
                return _rust_core.devices_raw(self.host, self.port, long_format)
            except Exception:
                pass
        return self.host_command("host:devices-l" if long_format else "host:devices", timeout=timeout)

    def track_devices(
        self,
        stop_event: threading.Event,
        on_update: Callable[[str], None],
        reconnect_delay: float = 1.5,
    ) -> None:
        """
        Persistent `host:track-devices` push loop.
        Blocks until `stop_event` is set, invoking `on_update(raw_text)` on every state change.
        """
        while not stop_event.is_set():
            sock: Optional[socket.socket] = None
            try:
                sock = self._connect(timeout=4.0)
                _send_packet(sock, "host:track-devices")
                _read_status(sock)
                sock.settimeout(1.0)
                while not stop_event.is_set():
                    try:
                        payload = _read_length_prefixed(sock)
                    except socket.timeout:
                        continue
                    on_update(payload)
            except Exception:
                if not stop_event.is_set():
                    stop_event.wait(reconnect_delay)
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass

    def mdns_services_raw(self, timeout: float = 3.0) -> str:
        return self.host_command("host:mdns:services", timeout=timeout)

    def connect(self, addr: str, timeout: float = 6.0) -> str:
        return self.host_command(f"host:connect:{addr}", timeout=timeout)

    def disconnect(self, addr: str, timeout: float = 4.0) -> str:
        return self.host_command(f"host:disconnect:{addr}", timeout=timeout)

    def _open_transport(self, serial: str, timeout: float = 5.0) -> socket.socket:
        sock = self._connect(timeout=timeout)
        try:
            transport = f"host:transport:{serial}" if serial else "host:transport-any"
            _send_packet(sock, transport)
            _read_status(sock)
            return sock
        except Exception:
            sock.close()
            raise

    def open_service(self, serial: str, service: str, timeout: float = 5.0) -> socket.socket:
        """Open an arbitrary device-side service (e.g. `localabstract:airlink_daemon`, `tcpip:5555`)."""
        sock = self._open_transport(serial, timeout=timeout)
        try:
            _send_packet(sock, service)
            _read_status(sock)
            return sock
        except Exception:
            sock.close()
            raise

    def open_localabstract(self, serial: str, socket_name: str, timeout: float = 5.0) -> socket.socket:
        return self.open_service(serial, f"localabstract:{socket_name}", timeout=timeout)

    def shell_bytes(
        self,
        serial: str,
        cmd: str,
        timeout: float = 10.0,
        stdin_data: Optional[bytes] = None,
    ) -> bytes:
        sock = self._open_transport(serial, timeout=timeout)
        try:
            _send_packet(sock, f"shell:{cmd}")
            _read_status(sock)
            if stdin_data:
                sock.sendall(stdin_data)
                try:
                    sock.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
            chunks: List[bytes] = []
            while True:
                data = sock.recv(32768)
                if not data:
                    break
                chunks.append(data)
            return b"".join(chunks)
        finally:
            sock.close()

    def shell(
        self,
        serial: str,
        cmd: str,
        timeout: float = 10.0,
        stdin_text: Optional[str] = None,
    ) -> str:
        if _rust_core is not None and stdin_text is None and hasattr(_rust_core, "shell"):
            try:
                return _rust_core.shell(self.host, self.port, serial, cmd, int(timeout * 1000))
            except Exception:
                pass
        raw = self.shell_bytes(
            serial,
            cmd,
            timeout=timeout,
            stdin_data=stdin_text.encode("utf-8") if stdin_text is not None else None,
        )
        # Legacy `shell:` replaces LF with CRLF on older devices; normalize cleanly.
        return raw.decode("utf-8", errors="replace").replace("\r\n", "\n")

    def tcpip(self, serial: str, port: int = 5555, timeout: float = 6.0) -> str:
        sock = self.open_service(serial, f"tcpip:{port}", timeout=timeout)
        try:
            chunks: List[bytes] = []
            while True:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
            return b"".join(chunks).decode("utf-8", errors="replace").strip()
        finally:
            sock.close()

    # ------------------------------------------------------------------
    # Binary ADB `sync:` protocol (STAT / LIST / RECV / SEND)
    # ------------------------------------------------------------------
    def sync_stat(self, serial: str, remote_path: str, timeout: float = 5.0) -> Optional[Dict[str, int]]:
        """Return `{mode, size, mtime}` for `remote_path`, or None if it does not exist."""
        sock = self.open_service(serial, "sync:", timeout=timeout)
        try:
            path_bytes = remote_path.encode("utf-8")
            sock.sendall(b"STAT" + struct.pack("<I", len(path_bytes)) + path_bytes)
            resp = _recv_exact(sock, 16)
            tag, mode, size, mtime = struct.unpack("<4sIII", resp)
            if tag != b"STAT" or (mode == 0 and size == 0 and mtime == 0):
                return None
            return {"mode": mode, "size": size, "mtime": mtime}
        finally:
            try:
                sock.sendall(b"QUIT" + struct.pack("<I", 0))
            except Exception:
                pass
            sock.close()

    def sync_list(self, serial: str, remote_dir: str, timeout: float = 8.0) -> List[Dict]:
        """List directory entries over binary `sync: LIST` (no shell escaping issues)."""
        sock = self.open_service(serial, "sync:", timeout=timeout)
        entries: List[Dict] = []
        try:
            path_bytes = remote_dir.encode("utf-8")
            sock.sendall(b"LIST" + struct.pack("<I", len(path_bytes)) + path_bytes)
            while True:
                header = _recv_exact(sock, 20)
                tag, mode, size, mtime, name_len = struct.unpack("<4sIIII", header)
                if tag == b"DONE":
                    break
                if tag != b"DENT":
                    raise AdbProtocolError(f"Unexpected sync LIST tag: {tag!r}")
                name = _recv_exact(sock, name_len).decode("utf-8", errors="replace")
                if name in (".", ".."):
                    continue
                is_dir = bool(mode & 0o040000) or bool(mode & 0o120000)
                entries.append({
                    "name": name,
                    "mode": mode,
                    "is_dir": is_dir,
                    "size": size,
                    "mtime": mtime,
                })
            return entries
        finally:
            try:
                sock.sendall(b"QUIT" + struct.pack("<I", 0))
            except Exception:
                pass
            sock.close()

    def sync_recv(
        self,
        serial: str,
        remote_path: str,
        local_path: str,
        timeout: float = 30.0,
        progress_cb: Optional[Callable[[int], None]] = None,
    ) -> int:
        """Stream a remote file to `local_path` over `sync: RECV` (64 KiB chunks). Returns bytes written."""
        os.makedirs(os.path.dirname(os.path.abspath(local_path)), exist_ok=True)
        tmp_path = local_path + ".part"
        sock = self.open_service(serial, "sync:", timeout=timeout)
        total = 0
        try:
            path_bytes = remote_path.encode("utf-8")
            sock.sendall(b"RECV" + struct.pack("<I", len(path_bytes)) + path_bytes)
            with open(tmp_path, "wb") as f:
                while True:
                    tag, size = struct.unpack("<4sI", _recv_exact(sock, 8))
                    if tag == b"DATA":
                        data = _recv_exact(sock, size)
                        f.write(data)
                        total += size
                        if progress_cb:
                            progress_cb(total)
                    elif tag == b"DONE":
                        break
                    elif tag == b"FAIL":
                        msg = _recv_exact(sock, size).decode("utf-8", errors="replace")
                        raise AdbProtocolError(f"sync RECV failed: {msg}")
                    else:
                        raise AdbProtocolError(f"Unexpected sync RECV tag: {tag!r}")
            os.replace(tmp_path, local_path)
            return total
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise
        finally:
            try:
                sock.sendall(b"QUIT" + struct.pack("<I", 0))
            except Exception:
                pass
            sock.close()

    def sync_send(
        self,
        serial: str,
        local_path: str,
        remote_path: str,
        mode: int = 0o644,
        timeout: float = 60.0,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> int:
        """Stream a local file to `remote_path` over `sync: SEND` (64 KiB chunks). Returns bytes sent."""
        if not os.path.isfile(local_path):
            raise FileNotFoundError(local_path)
        file_size = os.path.getsize(local_path)
        mtime = int(os.path.getmtime(local_path))

        sock = self.open_service(serial, "sync:", timeout=timeout)
        sent = 0
        try:
            spec = f"{remote_path},{mode}".encode("utf-8")
            sock.sendall(b"SEND" + struct.pack("<I", len(spec)) + spec)
            with open(local_path, "rb") as f:
                while True:
                    chunk = f.read(_SYNC_DATA_MAX)
                    if not chunk:
                        break
                    sock.sendall(b"DATA" + struct.pack("<I", len(chunk)) + chunk)
                    sent += len(chunk)
                    if progress_cb:
                        progress_cb(sent, file_size)
            sock.sendall(b"DONE" + struct.pack("<I", mtime))
            tag, msg_len = struct.unpack("<4sI", _recv_exact(sock, 8))
            if tag == b"OKAY":
                return sent
            if tag == b"FAIL":
                msg = _recv_exact(sock, msg_len).decode("utf-8", errors="replace")
                raise AdbProtocolError(f"sync SEND failed: {msg}")
            raise AdbProtocolError(f"Unexpected sync SEND response: {tag!r}")
        finally:
            try:
                sock.sendall(b"QUIT" + struct.pack("<I", 0))
            except Exception:
                pass
            sock.close()


# Shared default client instance
default_adb = AdbClient()
