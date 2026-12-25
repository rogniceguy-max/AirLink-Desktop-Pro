"""
Direct ADB TCP Wire Protocol Client (127.0.0.1:5037) — Performance-Hardened.

Fixes applied from performance audit:
  - TCP_NODELAY on every socket to avoid 40-200ms Nagle/Delayed-ACK stalls
  - 4-hex-digit (65,535 B) packet length bounds check
  - `select.select` frame-boundary wait in `track_devices` (zero mid-frame desync)
  - Cancellable `sync_send`/`sync_recv` + single-socket `sync_stat_and_recv`
  - Preallocated `memoryview` frame buffer + 1 MiB file write buffering
  - Raw binary `exec_out()` (`exec:<cmd>`) for screenshots without `adb.exe`
  - Proper `_start_lock` serialization in `_ensure_server()`
"""

import os
import select
import socket
import struct
import subprocess
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

try:
    import airlink_core as _rust_core
except ImportError:
    _rust_core = None

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
ADB_BIN = os.path.join(PROJECT_ROOT, "bin", "adb.exe")
if not os.path.exists(ADB_BIN):
    ADB_BIN = "adb"

_CREATION_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SYNC_DATA_MAX = 64 * 1024
_FILE_IO_BUFFER = 1024 * 1024
_MAX_FAIL_MSG_BYTES = 64 * 1024


class AdbProtocolError(RuntimeError):
    """Raised when the ADB daemon returns FAIL or a protocol framing error occurs."""


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    if n == 0:
        return b""
    buf = bytearray(n)
    mv = memoryview(buf)
    got = 0
    while got < n:
        r = sock.recv_into(mv[got:], n - got)
        if r == 0:
            raise ConnectionError("ADB socket closed unexpectedly")
        got += r
    return bytes(buf)


def _send_packet(sock: socket.socket, payload: str) -> None:
    raw = payload.encode("utf-8")
    if len(raw) > 0xFFFF:
        raise ValueError(f"ADB packet payload exceeds 65535 bytes ({len(raw)})")
    header = f"{len(raw):04x}".encode("ascii")
    sock.sendall(header + raw)


def _read_status(sock: socket.socket) -> None:
    status = _recv_exact(sock, 4)
    if status == b"OKAY":
        return
    if status == b"FAIL":
        length = int(_recv_exact(sock, 4).decode("ascii"), 16)
        msg = _recv_exact(sock, min(length, _MAX_FAIL_MSG_BYTES)).decode("utf-8", errors="replace") if length > 0 else "unknown error"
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
        with self._start_lock:
            now = time.monotonic()
            if now - type(self)._last_start_attempt < 3.0:
                return
            type(self)._last_start_attempt = now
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
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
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
        sock = self._connect(timeout=timeout)
        try:
            _send_packet(sock, cmd)
            _read_status(sock)
            return _read_length_prefixed(sock)
        finally:
            sock.close()

    def devices_raw(self, long_format: bool = True, timeout: float = 4.0) -> str:
        if _rust_core is not None and hasattr(_rust_core, "devices_raw"):
            return _rust_core.devices_raw(self.host, self.port, long_format, int(timeout * 1000))
        return self.host_command("host:devices-l" if long_format else "host:devices", timeout=timeout)

    def track_devices(
        self,
        stop_event: threading.Event,
        on_update: Callable[[str], None],
        reconnect_delay: float = 1.5,
    ) -> None:
        """
        Persistent `host:track-devices` push loop using `select.select` at frame
        boundaries so timeouts never occur mid-frame or cause protocol desync.
        """
        while not stop_event.is_set():
            sock: Optional[socket.socket] = None
            try:
                sock = self._connect(timeout=4.0)
                _send_packet(sock, "host:track-devices")
                _read_status(sock)
                sock.settimeout(5.0)
                while not stop_event.is_set():
                    ready, _, _ = select.select([sock], [], [], 1.0)
                    if not ready:
                        continue
                    payload = _read_length_prefixed(sock)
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

    def connect(self, addr: str, timeout: float = 4.0) -> str:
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

    def _read_stream_bounded(self, sock: socket.socket, timeout: float, max_bytes: int) -> bytes:
        deadline = time.monotonic() + max(0.5, timeout)
        chunks: List[bytes] = []
        total = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("ADB stream read exceeded total deadline")
            sock.settimeout(remaining)
            data = sock.recv(65536)
            if not data:
                break
            total += len(data)
            if total > max_bytes:
                raise AdbProtocolError(f"ADB stream exceeded max_bytes ({max_bytes})")
            chunks.append(data)
        return b"".join(chunks)

    def exec_out(
        self,
        serial: str,
        cmd: str,
        timeout: float = 10.0,
        max_bytes: int = 32 * 1024 * 1024,
    ) -> bytes:
        """Raw binary stdout via `exec:<cmd>` (equivalent to `adb exec-out`, no CRLF mangling)."""
        sock = self.open_service(serial, f"exec:{cmd}", timeout=timeout)
        try:
            return self._read_stream_bounded(sock, timeout=timeout, max_bytes=max_bytes)
        finally:
            sock.close()

    def shell_bytes(
        self,
        serial: str,
        cmd: str,
        timeout: float = 10.0,
        stdin_data: Optional[bytes] = None,
        max_bytes: int = 16 * 1024 * 1024,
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
            return self._read_stream_bounded(sock, timeout=timeout, max_bytes=max_bytes)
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
            return _rust_core.shell(self.host, self.port, serial, cmd, int(timeout * 1000))
        raw = self.shell_bytes(
            serial,
            cmd,
            timeout=timeout,
            stdin_data=stdin_text.encode("utf-8") if stdin_text is not None else None,
        )
        text = raw.decode("utf-8", errors="replace")
        return text.replace("\r\n", "\n") if "\r\n" in text else text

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
        sock = self.open_service(serial, "sync:", timeout=timeout)
        try:
            return self._sync_stat_on_sock(sock, remote_path)
        finally:
            self._close_sync_sock(sock)

    @staticmethod
    def _sync_stat_on_sock(sock: socket.socket, remote_path: str) -> Optional[Dict[str, int]]:
        path_bytes = remote_path.encode("utf-8")
        sock.sendall(b"STAT" + struct.pack("<I", len(path_bytes)) + path_bytes)
        resp = _recv_exact(sock, 16)
        tag, mode, size, mtime = struct.unpack("<4sIII", resp)
        if tag != b"STAT" or (mode == 0 and size == 0 and mtime == 0):
            return None
        return {"mode": mode, "size": size, "mtime": mtime}

    @staticmethod
    def _close_sync_sock(sock: socket.socket) -> None:
        try:
            sock.sendall(b"QUIT" + struct.pack("<I", 0))
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass

    def sync_list(self, serial: str, remote_dir: str, timeout: float = 8.0) -> List[Dict]:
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
            self._close_sync_sock(sock)

    def sync_stat_and_recv(
        self,
        serial: str,
        remote_path: str,
        local_path: str,
        timeout: float = 10.0,
        progress_cb: Optional[Callable[[int, int], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        on_socket: Optional[Callable[[Optional[socket.socket]], None]] = None,
    ) -> Tuple[int, int]:
        """Single-socket `STAT` + `RECV` with cancellation support. Returns `(written, total_size)`."""
        os.makedirs(os.path.dirname(os.path.abspath(local_path)), exist_ok=True)
        tmp_path = local_path + ".part"
        sock = self.open_service(serial, "sync:", timeout=timeout)
        if on_socket:
            on_socket(sock)
        total_written = 0
        expected_size = 0
        try:
            stat = self._sync_stat_on_sock(sock, remote_path)
            if stat and stat.get("size"):
                expected_size = stat["size"]
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("cancelled")

            path_bytes = remote_path.encode("utf-8")
            sock.sendall(b"RECV" + struct.pack("<I", len(path_bytes)) + path_bytes)
            with open(tmp_path, "wb", buffering=_FILE_IO_BUFFER) as f:
                while True:
                    if cancel_event and cancel_event.is_set():
                        raise InterruptedError("cancelled")
                    tag, size = struct.unpack("<4sI", _recv_exact(sock, 8))
                    if tag == b"DATA":
                        if size > _SYNC_DATA_MAX:
                            raise AdbProtocolError(f"sync DATA chunk exceeds 64 KiB ({size})")
                        data = _recv_exact(sock, size)
                        f.write(data)
                        total_written += size
                        if progress_cb:
                            progress_cb(total_written, expected_size)
                    elif tag == b"DONE":
                        break
                    elif tag == b"FAIL":
                        msg = _recv_exact(sock, min(size, _MAX_FAIL_MSG_BYTES)).decode("utf-8", errors="replace")
                        raise AdbProtocolError(f"sync RECV failed: {msg}")
                    else:
                        raise AdbProtocolError(f"Unexpected sync RECV tag: {tag!r}")
            if expected_size > 0 and total_written < expected_size and expected_size < 0xFFFFFFFF:
                raise AdbProtocolError(
                    f"Truncated sync RECV: expected {expected_size} bytes, got {total_written}"
                )
            os.replace(tmp_path, local_path)
            return total_written, max(expected_size, total_written)
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise
        finally:
            if on_socket:
                on_socket(None)
            self._close_sync_sock(sock)

    def sync_recv(
        self,
        serial: str,
        remote_path: str,
        local_path: str,
        timeout: float = 15.0,
        progress_cb: Optional[Callable[[int], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        on_socket: Optional[Callable[[Optional[socket.socket]], None]] = None,
    ) -> int:
        written, _ = self.sync_stat_and_recv(
            serial,
            remote_path,
            local_path,
            timeout=timeout,
            progress_cb=(lambda done, _tot: progress_cb(done)) if progress_cb else None,
            cancel_event=cancel_event,
            on_socket=on_socket,
        )
        return written

    def sync_send(
        self,
        serial: str,
        local_path: str,
        remote_path: str,
        mode: int = 0o644,
        timeout: float = 15.0,
        progress_cb: Optional[Callable[[int, int], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        on_socket: Optional[Callable[[Optional[socket.socket]], None]] = None,
    ) -> int:
        if not os.path.isfile(local_path):
            raise FileNotFoundError(local_path)
        file_size = os.path.getsize(local_path)
        mtime = int(os.path.getmtime(local_path))

        sock = self.open_service(serial, "sync:", timeout=timeout)
        if on_socket:
            on_socket(sock)
        sent = 0
        try:
            spec = f"{remote_path},{mode}".encode("utf-8")
            sock.sendall(b"SEND" + struct.pack("<I", len(spec)) + spec)

            # Preallocated frame buffer to eliminate per-chunk copies
            frame = bytearray(8 + _SYNC_DATA_MAX)
            frame[0:4] = b"DATA"
            mv = memoryview(frame)
            with open(local_path, "rb", buffering=_FILE_IO_BUFFER) as f:
                while True:
                    if cancel_event and cancel_event.is_set():
                        raise InterruptedError("cancelled")
                    n = f.readinto(mv[8:])
                    if not n:
                        break
                    struct.pack_into("<I", frame, 4, n)
                    sock.sendall(mv[:8 + n])
                    sent += n
                    if progress_cb:
                        progress_cb(sent, file_size)
            sock.sendall(b"DONE" + struct.pack("<I", mtime))
            tag, msg_len = struct.unpack("<4sI", _recv_exact(sock, 8))
            if tag == b"OKAY":
                return sent
            if tag == b"FAIL":
                msg = _recv_exact(sock, min(msg_len, _MAX_FAIL_MSG_BYTES)).decode("utf-8", errors="replace")
                raise AdbProtocolError(f"sync SEND failed: {msg}")
            raise AdbProtocolError(f"Unexpected sync SEND response: {tag!r}")
        finally:
            if on_socket:
                on_socket(None)
            self._close_sync_sock(sock)


default_adb = AdbClient()
