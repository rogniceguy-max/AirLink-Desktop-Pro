"""
Desktop client for the persistent on-device `airlink-helper.dex` daemon — Performance-Hardened.

Fixes applied from audit:
  - Persistent reusable `LocalSocket` per serial (eliminates 2x ADB handshakes per RPC)
  - Optimistic RPC without per-call `ping()` (only calls `ensure_running()` on failure)
  - Batch thumbnail RPC (`CMD_LOAD_THUMBS_BATCH`) loading an entire gallery page in 1 round-trip
  - 32 MiB response size bounds guard, `(mtime, size)` hash cache, and 15s start failure cooldown
"""

import hashlib
import json
import os
import socket
import struct
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from core.adb_protocol import AdbClient, default_adb, _recv_exact

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
HELPER_DEX_PATH = os.path.join(PROJECT_ROOT, "bin", "airlink-helper.dex")
SOCKET_NAME = "airlink_daemon"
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

STATUS_OK = 0x00
STATUS_ERR = 0x01


class AirLinkDaemonClient:
    """Manages lifecycle and persistent pooled RPCs for on-device AirLinkHelper daemon."""

    _deploy_lock = threading.Lock()
    _dex_hash_cache: Optional[Tuple[float, int, str]] = None

    def __init__(self, adb: AdbClient = default_adb):
        self.adb = adb
        self._conn_lock = threading.Lock()
        self._conns: Dict[str, socket.socket] = {}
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

    def _close_conn(self, serial: str) -> None:
        with self._conn_lock:
            sock = self._conns.pop(serial, None)
        if sock is not None:
            try:
                sock.close()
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
        sock = self._get_or_open_conn(serial, timeout=timeout)
        try:
            sock.sendall(struct.pack(">BI", cmd_id, len(payload)) + payload)
            status, resp_len = struct.unpack(">BI", _recv_exact(sock, 5))
            if resp_len > _MAX_RESP_BYTES:
                raise ValueError(f"Daemon response exceeds max size ({resp_len})")
            body = _recv_exact(sock, resp_len) if resp_len > 0 else b""
            return status == STATUS_OK, body
        except Exception:
            self._close_conn(serial)
            raise

    def ensure_running(self, serial: str) -> bool:
        if not serial or not self.is_available():
            return False

        now = time.monotonic()
        if now < self._fail_cooldown.get(serial, 0.0):
            return False

        if self.ping(serial):
            return True

        with self._deploy_lock:
            if self.ping(serial):
                return True

            remote_dex = f"/data/local/tmp/airlink-helper-{self._dex_sha256_short()}.dex"
            local_size = os.path.getsize(HELPER_DEX_PATH)
            stat = self.adb.sync_stat(serial, remote_dex)
            if not stat or stat["size"] != local_size:
                self.adb.sync_send(serial, HELPER_DEX_PATH, remote_dex, mode=0o444, timeout=15.0)
                self.adb.shell(serial, f"chmod 444 {remote_dex}", timeout=4.0)

            launch_cmd = (
                f"nohup sh -c 'CLASSPATH={remote_dex} "
                f"app_process / com.airlink.helper.AirLinkHelper daemon' "
                f">/dev/null 2>&1 &"
            )
            self.adb.shell(serial, launch_cmd, timeout=5.0)

            for _ in range(10):
                time.sleep(0.15)
                if self.ping(serial):
                    self._fail_cooldown.pop(serial, None)
                    return True

            self._fail_cooldown[serial] = time.monotonic() + 15.0
            return False

    def _rpc(self, serial: str, cmd_id: int, payload: bytes = b"", timeout: float = 10.0) -> Tuple[bool, bytes]:
        """Optimistic persistent RPC: zero `ping()` on hot path, auto-deploy + 1 retry on failure."""
        try:
            return self._raw_rpc(serial, cmd_id, payload, timeout=timeout)
        except Exception:
            if not self.ensure_running(serial):
                return False, b""
            return self._raw_rpc(serial, cmd_id, payload, timeout=timeout)

    def ping(self, serial: str) -> bool:
        try:
            ok, body = self._raw_rpc(serial, CMD_PING, b"", timeout=1.5)
            return ok and body == b"PONG"
        except Exception:
            return False

    def list_apps(self, serial: str) -> Optional[List[Dict]]:
        if not self.is_available():
            return None
        try:
            ok, body = self._rpc(serial, CMD_LIST_APPS, timeout=12.0)
            if ok and body:
                return json.loads(body.decode("utf-8"))
        except Exception:
            pass
        return None

    def extract_icons_webp(self, serial: str, packages: List[str], size_px: int = 96) -> Dict[str, bytes]:
        if not packages or not self.is_available():
            return {}
        req = json.dumps({"packages": packages, "size": size_px}).encode("utf-8")
        try:
            ok, body = self._rpc(serial, CMD_EXTRACT_ICONS, payload=req, timeout=25.0)
            if not ok or not body:
                return {}
            result: Dict[str, bytes] = {}
            offset = 0
            (count,) = struct.unpack_from(">I", body, offset)
            offset += 4
            for _ in range(count):
                (pkg_len,) = struct.unpack_from(">H", body, offset)
                offset += 2
                pkg = body[offset:offset + pkg_len].decode("utf-8")
                offset += pkg_len
                (img_len,) = struct.unpack_from(">I", body, offset)
                offset += 4
                img = body[offset:offset + img_len]
                offset += img_len
                if img:
                    result[pkg] = img
            return result
        except Exception:
            return {}

    def list_photos(self, serial: str, limit: int = 120) -> Optional[List[Dict]]:
        if not self.is_available():
            return None
        req = json.dumps({"limit": limit}).encode("utf-8")
        try:
            ok, body = self._rpc(serial, CMD_LIST_PHOTOS, payload=req, timeout=8.0)
            if ok and body:
                return json.loads(body.decode("utf-8"))
        except Exception:
            pass
        return None

    def load_photo_thumbnail(self, serial: str, media_id: int, size_px: int = 200) -> Optional[bytes]:
        if not self.is_available():
            return None
        req = struct.pack(">QI", media_id, size_px)
        try:
            ok, body = self._rpc(serial, CMD_LOAD_THUMB, payload=req, timeout=8.0)
            if ok and body:
                return body
        except Exception:
            pass
        return None

    def load_photo_thumbnails_batch(
        self, serial: str, media_ids: List[int], size_px: int = 200
    ) -> Dict[int, bytes]:
        """Fetch up to 64 thumbnails in 1 single RPC round-trip."""
        if not media_ids or not self.is_available():
            return {}
        ids = media_ids[:64]
        req = bytearray(struct.pack(">II", size_px, len(ids)))
        for mid in ids:
            req.extend(struct.pack(">Q", mid))
        try:
            ok, body = self._rpc(serial, CMD_LOAD_THUMBS_BATCH, payload=bytes(req), timeout=15.0)
            if not ok or not body:
                return {}
            result: Dict[int, bytes] = {}
            offset = 0
            (count,) = struct.unpack_from(">I", body, offset)
            offset += 4
            for _ in range(count):
                mid, img_len = struct.unpack_from(">QI", body, offset)
                offset += 12
                img = body[offset:offset + img_len]
                offset += img_len
                if img:
                    result[mid] = img
            return result
        except Exception:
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
