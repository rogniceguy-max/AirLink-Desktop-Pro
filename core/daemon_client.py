"""
Desktop client for the persistent on-device `airlink-helper.dex` daemon — Hardened.

Security & Reliability Guarantees:
  - Per-serial RPC `threading.Lock` serializing the full sendall + recv transaction
  - Protocol version & DEX hash handshake (`v2:<dex_tag>`) with `CMD_SHUTDOWN` auto-upgrade
  - Android 14+ read-only DEX mode verification (`(mode & 0o222) != 0` triggers `chmod 444`)
  - Strict binary response bounds validation + 32 MiB cap + `shlex.quote` everywhere
"""

import hashlib
import json
import os
import shlex
import socket
import struct
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from core.adb_protocol import AdbClient, default_adb, _recv_exact
from core.app_paths import get_logger

_log = get_logger("daemon_client")

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
HELPER_DEX_PATH = os.path.join(PROJECT_ROOT, "bin", "airlink-helper.dex")
SOCKET_NAME = "airlink_daemon"
PROTOCOL_VERSION = "v2"
_MAX_RESP_BYTES = 32 * 1024 * 1024

CMD_PING = 0x01
CMD_LIST_APPS = 0x02
CMD_EXTRACT_ICONS = 0x03
CMD_LIST_PHOTOS = 0x04
CMD_LOAD_THUMB = 0x05
CMD_CLIP_GET = 0x06
CMD_CLIP_SET = 0x07
CMD_CLIP_SUBSCRIBE = 0x08
CMD_LOAD_THUMBS_BATCH = 0x09
CMD_SHUTDOWN = 0x0F

STATUS_OK = 0x00
STATUS_ERR = 0x01


class AirLinkDaemonClient:
    """Manages lifecycle and thread-safe persistent pooled RPCs for on-device AirLinkHelper daemon."""

    _deploy_lock = threading.Lock()
    _dex_hash_cache: Optional[Tuple[float, int, str]] = None

    def __init__(self, adb: AdbClient = default_adb):
        self.adb = adb
        self._conn_lock = threading.Lock()
        self._conns: Dict[str, socket.socket] = {}
        self._serial_locks: Dict[str, threading.Lock] = {}
        self._fail_cooldown: Dict[str, float] = {}

    @classmethod
    def is_available(cls) -> bool:
        return os.path.isfile(HELPER_DEX_PATH) and os.path.getsize(HELPER_DEX_PATH) > 512

    @classmethod
    def _dex_sha256_short(cls) -> str:
        st = os.stat(HELPER_DEX_PATH)
        cached = cls._dex_hash_cache
        if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
            return cached[2]
        h = hashlib.sha256()
        with open(HELPER_DEX_PATH, "rb") as f:
            h.update(f.read())
        digest = h.hexdigest()[:12]
        cls._dex_hash_cache = (st.st_mtime, st.st_size, digest)
        return digest

    def _get_serial_lock(self, serial: str) -> threading.Lock:
        with self._conn_lock:
            lk = self._serial_locks.get(serial)
            if lk is None:
                lk = threading.Lock()
                self._serial_locks[serial] = lk
            return lk

    def _close_conn(self, serial: str, expected_sock: Optional[socket.socket] = None) -> None:
        sock = None
        with self._conn_lock:
            cur = self._conns.get(serial)
            if cur is not None and (expected_sock is None or cur is expected_sock):
                sock = self._conns.pop(serial, None)
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

    def close_all_connections(self) -> None:
        """关闭全部本地缓存的长连接（适用于电脑休眠唤醒或应用退出）。"""
        with self._conn_lock:
            socks = list(self._conns.values())
            self._conns.clear()
        for s in socks:
            try:
                s.close()
            except Exception:
                pass

    def _get_or_open_conn(self, serial: str, timeout: float) -> socket.socket:
        with self._conn_lock:
            sock = self._conns.get(serial)
        if sock is not None:
            sock.settimeout(timeout)
            return sock
        sock = self.adb.open_localabstract(serial, SOCKET_NAME, timeout=timeout)
        sock.settimeout(timeout)
        with self._conn_lock:
            old = self._conns.get(serial)
            self._conns[serial] = sock
        if old is not None and old is not sock:
            try:
                old.close()
            except Exception:
                pass
        return sock

    def _raw_rpc(self, serial: str, cmd_id: int, payload: bytes, timeout: float) -> Tuple[bool, bytes]:
        """Per-serial locked full request/response transaction preventing stream interleaving."""
        rpc_lock = self._get_serial_lock(serial)
        with rpc_lock:
            sock = self._get_or_open_conn(serial, timeout=timeout)
            try:
                sock.sendall(struct.pack(">BI", cmd_id, len(payload)) + payload)
                status, resp_len = struct.unpack(">BI", _recv_exact(sock, 5))
                if resp_len > _MAX_RESP_BYTES:
                    raise ValueError(f"Daemon response exceeds max size ({resp_len})")
                body = _recv_exact(sock, resp_len) if resp_len > 0 else b""
                return status == STATUS_OK, body
            except Exception:
                self._close_conn(serial, expected_sock=sock)
                raise

    def _expected_ping_tag(self) -> bytes:
        return f"{PROTOCOL_VERSION}:{self._dex_sha256_short()}".encode("utf-8")

    def _ping_info(self, serial: str) -> Optional[bytes]:
        try:
            ok, body = self._raw_rpc(serial, CMD_PING, b"", timeout=1.5)
            return body if ok else None
        except Exception:
            return None

    def _request_shutdown(self, serial: str) -> None:
        try:
            self._raw_rpc(serial, CMD_SHUTDOWN, b"", timeout=1.5)
        except Exception:
            pass
        self._close_conn(serial)

    def ensure_running(self, serial: str) -> bool:
        if not serial or not self.is_available():
            return False

        now = time.monotonic()
        if now < self._fail_cooldown.get(serial, 0.0):
            return False

        expected = self._expected_ping_tag()
        cur_tag = self._ping_info(serial)
        if cur_tag == expected:
            return True

        with self._deploy_lock:
            cur_tag = self._ping_info(serial)
            if cur_tag == expected:
                return True
            if cur_tag is not None and cur_tag != expected:
                _log.info("Upgrading on-device daemon on %s (%r -> %r)", serial, cur_tag, expected)
                self._request_shutdown(serial)
                time.sleep(0.15)

            dex_tag = self._dex_sha256_short()
            remote_dex = f"/data/local/tmp/airlink-helper-{dex_tag}.dex"
            local_size = os.path.getsize(HELPER_DEX_PATH)
            stat = self.adb.sync_stat(serial, remote_dex)
            # Android 14+ PathClassLoader 强制要求 DEX 只读，同时校验 size 与写权限位
            needs_push = (not stat) or (stat["size"] != local_size)
            needs_chmod = needs_push or ((stat.get("mode", 0) & 0o222) != 0)
            if needs_push:
                self.adb.sync_send(serial, HELPER_DEX_PATH, remote_dex, mode=0o444, timeout=15.0)
            if needs_chmod:
                self.adb.shell(serial, f"chmod 444 {shlex.quote(remote_dex)}", timeout=4.0)

            # 清理历史旧版本 DEX，防止 /data/local/tmp/ 堆积
            try:
                cleanup_cmd = (
                    f"for f in /data/local/tmp/airlink-helper-*.dex; do "
                    f"[ \"$f\" = {shlex.quote(remote_dex)} ] || rm -f \"$f\"; done"
                )
                self.adb.shell(serial, cleanup_cmd, timeout=3.0)
            except Exception:
                pass

            launch_cmd = (
                f"nohup sh -c 'CLASSPATH={shlex.quote(remote_dex)} "
                f"app_process / com.airlink.helper.AirLinkHelper daemon --tag={shlex.quote(dex_tag)}' "
                f">/dev/null 2>&1 &"
            )
            self.adb.shell(serial, launch_cmd, timeout=5.0)

            for _ in range(10):
                time.sleep(0.15)
                if self._ping_info(serial) == expected:
                    self._fail_cooldown.pop(serial, None)
                    return True

            self._fail_cooldown[serial] = time.monotonic() + 15.0
            _log.warning("Failed to start AirLinkHelper daemon on %s; cooling down 15s", serial)
            return False

    def _rpc(self, serial: str, cmd_id: int, payload: bytes = b"", timeout: float = 10.0) -> Tuple[bool, bytes]:
        """Optimistic persistent RPC: zero `ping()` on hot path, auto-deploy + 1 retry on transport failure."""
        try:
            return self._raw_rpc(serial, cmd_id, payload, timeout=timeout)
        except Exception:
            if not self.ensure_running(serial):
                return False, b""
            return self._raw_rpc(serial, cmd_id, payload, timeout=timeout)

    def ping(self, serial: str) -> bool:
        tag = self._ping_info(serial)
        return tag is not None and (tag == b"PONG" or tag.startswith(f"{PROTOCOL_VERSION}:".encode("utf-8")))

    def list_apps(self, serial: str) -> Optional[List[Dict]]:
        if not self.is_available():
            return None
        try:
            ok, body = self._rpc(serial, CMD_LIST_APPS, timeout=12.0)
            if ok and body:
                return json.loads(body.decode("utf-8"))
        except Exception as e:
            _log.debug("daemon list_apps failed: %s", e)
        return None

    def extract_icons_webp(self, serial: str, packages: List[str], size_px: int = 96) -> Dict[str, bytes]:
        if not packages or not self.is_available():
            return {}
        req = json.dumps({"packages": packages, "size": size_px}).encode("utf-8")
        try:
            ok, body = self._rpc(serial, CMD_EXTRACT_ICONS, payload=req, timeout=25.0)
            if not ok or not body or len(body) < 4:
                return {}
            result: Dict[str, bytes] = {}
            body_len = len(body)
            offset = 0
            (count,) = struct.unpack_from(">I", body, offset)
            offset += 4
            for _ in range(count):
                if offset + 2 > body_len:
                    raise ValueError("Truncated icon pkg_len")
                (pkg_len,) = struct.unpack_from(">H", body, offset)
                offset += 2
                if offset + pkg_len + 4 > body_len:
                    raise ValueError("Truncated icon pkg/img_len")
                pkg = body[offset:offset + pkg_len].decode("utf-8")
                offset += pkg_len
                (img_len,) = struct.unpack_from(">I", body, offset)
                offset += 4
                if offset + img_len > body_len:
                    raise ValueError("Truncated icon bytes")
                img = body[offset:offset + img_len]
                offset += img_len
                if img:
                    result[pkg] = img
            return result
        except Exception as e:
            _log.debug("daemon extract_icons_webp failed: %s", e)
            return {}

    def list_photos(self, serial: str, limit: int = 120) -> Optional[List[Dict]]:
        if not self.is_available():
            return None
        req = json.dumps({"limit": limit}).encode("utf-8")
        try:
            ok, body = self._rpc(serial, CMD_LIST_PHOTOS, payload=req, timeout=8.0)
            if ok and body:
                return json.loads(body.decode("utf-8"))
        except Exception as e:
            _log.debug("daemon list_photos failed: %s", e)
        return None

    def load_photo_thumbnail(self, serial: str, media_id: int, size_px: int = 200) -> Optional[bytes]:
        if not self.is_available():
            return None
        req = struct.pack(">QI", media_id, size_px)
        try:
            ok, body = self._rpc(serial, CMD_LOAD_THUMB, payload=req, timeout=8.0)
            if ok and body:
                return body
        except Exception as e:
            _log.debug("daemon load_photo_thumbnail failed: %s", e)
        return None

    def load_photo_thumbnails_batch(
        self, serial: str, media_ids: List[int], size_px: int = 200
    ) -> Dict[int, bytes]:
        """Fetch up to 64 thumbnails in 1 single RPC round-trip with strict bounds checks."""
        if not media_ids or not self.is_available():
            return {}
        ids = media_ids[:64]
        req = bytearray(struct.pack(">II", size_px, len(ids)))
        for mid in ids:
            req.extend(struct.pack(">Q", mid))
        try:
            ok, body = self._rpc(serial, CMD_LOAD_THUMBS_BATCH, payload=bytes(req), timeout=15.0)
            if not ok or not body or len(body) < 4:
                return {}
            result: Dict[int, bytes] = {}
            body_len = len(body)
            offset = 0
            (count,) = struct.unpack_from(">I", body, offset)
            offset += 4
            for _ in range(count):
                if offset + 12 > body_len:
                    raise ValueError("Truncated batch thumb header")
                mid, img_len = struct.unpack_from(">QI", body, offset)
                offset += 12
                if offset + img_len > body_len:
                    raise ValueError("Truncated batch thumb payload")
                img = body[offset:offset + img_len]
                offset += img_len
                if img:
                    result[mid] = img
            return result
        except Exception as e:
            _log.debug("daemon load_photo_thumbnails_batch failed: %s", e)
            return {}

    def set_clipboard(self, serial: str, text: str) -> bool:
        if not self.is_available():
            return False
        try:
            ok, _ = self._rpc(serial, CMD_CLIP_SET, payload=text.encode("utf-8"), timeout=3.0)
            return ok
        except Exception:
            return False

    def get_clipboard(self, serial: str) -> Optional[str]:
        if not self.is_available():
            return None
        try:
            ok, body = self._rpc(serial, CMD_CLIP_GET, timeout=3.0)
            if ok:
                return body.decode("utf-8", errors="replace")
        except Exception:
            return None
        return None

    def subscribe_clipboard(
        self,
        serial: str,
        stop_event: threading.Event,
        on_clip: Callable[[str], None],
    ) -> bool:
        if not self.ensure_running(serial):
            return False
        sock = self.adb.open_localabstract(serial, SOCKET_NAME, timeout=5.0)
        try:
            sock.sendall(struct.pack(">BI", CMD_CLIP_SUBSCRIBE, 0))
            sock.settimeout(1.0)
            while not stop_event.is_set():
                try:
                    status, resp_len = struct.unpack(">BI", _recv_exact(sock, 5))
                except TimeoutError:
                    continue
                except OSError:
                    break
                if status != STATUS_OK or resp_len > _MAX_RESP_BYTES:
                    break
                body = _recv_exact(sock, resp_len) if resp_len > 0 else b""
                text = body.decode("utf-8", errors="replace")
                if text:
                    on_clip(text)
            return True
        except Exception:
            return False
        finally:
            try:
                sock.close()
            except Exception:
                pass


default_daemon = AirLinkDaemonClient()
