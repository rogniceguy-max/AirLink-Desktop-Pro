"""
Desktop client for the persistent on-device `airlink-helper.dex` daemon.

Communicates over `localabstract:airlink_daemon` through `AdbClient.open_localabstract`
using simple big-endian length-prefixed frames:
  Request:  [1B cmd_id][4B payload_len][payload_bytes]
  Response: [1B status][4B payload_len][payload_bytes]

When `bin/airlink-helper.dex` is present, this client:
  1. Deploys the versioned DEX once to `/data/local/tmp/airlink-helper-<sha256>.dex`
  2. Immediately applies `chmod 444` (required on Android 14+ / API 34+)
  3. Starts the daemon in the background if not already listening
  4. Provides fast RPCs for incremental icons (WEBP_LOSSY), MediaStore 200x200
     thumbnails, and event-driven bidirectional clipboard sync.
"""

import hashlib
import json
import os
import struct
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from core.adb_protocol import AdbClient, default_adb, _recv_exact

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
HELPER_DEX_PATH = os.path.join(PROJECT_ROOT, "bin", "airlink-helper.dex")
SOCKET_NAME = "airlink_daemon"

# Wire command IDs (kept in sync with android-helper/src/com/airlink/helper/AirLinkHelper.java)
CMD_PING = 0x01
CMD_LIST_APPS = 0x02
CMD_EXTRACT_ICONS = 0x03
CMD_LIST_PHOTOS = 0x04
CMD_LOAD_THUMB = 0x05
CMD_CLIP_GET = 0x06
CMD_CLIP_SET = 0x07
CMD_CLIP_SUBSCRIBE = 0x08

STATUS_OK = 0x00
STATUS_ERR = 0x01


class AirLinkDaemonClient:
    """Manages lifecycle and RPCs for the on-device `app_process` AirLinkHelper daemon."""

    _deploy_lock = threading.Lock()
    _dex_hash_cache: Optional[str] = None

    def __init__(self, adb: AdbClient = default_adb):
        self.adb = adb

    @classmethod
    def is_available(cls) -> bool:
        return os.path.isfile(HELPER_DEX_PATH) and os.path.getsize(HELPER_DEX_PATH) > 512

    @classmethod
    def _dex_sha256_short(cls) -> str:
        if cls._dex_hash_cache is None:
            h = hashlib.sha256()
            with open(HELPER_DEX_PATH, "rb") as f:
                h.update(f.read())
            cls._dex_hash_cache = h.hexdigest()[:12]
        return cls._dex_hash_cache

    def ensure_running(self, serial: str) -> bool:
        """Ensure the versioned helper DEX is deployed (chmod 444) and listening."""
        if not serial or not self.is_available():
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
                # Push with read-only mode 0444 and reinforce via chmod 444 for Android 14+
                self.adb.sync_send(serial, HELPER_DEX_PATH, remote_dex, mode=0o444, timeout=15.0)
                self.adb.shell(serial, f"chmod 444 {remote_dex}", timeout=4.0)

            # Launch detached background app_process daemon
            launch_cmd = (
                f"nohup sh -c 'CLASSPATH={remote_dex} "
                f"app_process / com.airlink.helper.AirLinkHelper daemon' "
                f">/dev/null 2>&1 &"
            )
            self.adb.shell(serial, launch_cmd, timeout=5.0)

            for _ in range(10):
                time.sleep(0.15)
                if self.ping(serial):
                    return True
            return False

    def _rpc(self, serial: str, cmd_id: int, payload: bytes = b"", timeout: float = 10.0) -> Tuple[bool, bytes]:
        sock = self.adb.open_localabstract(serial, SOCKET_NAME, timeout=timeout)
        try:
            sock.settimeout(timeout)
            sock.sendall(struct.pack(">BI", cmd_id, len(payload)) + payload)
            status, resp_len = struct.unpack(">BI", _recv_exact(sock, 5))
            body = _recv_exact(sock, resp_len) if resp_len > 0 else b""
            return status == STATUS_OK, body
        finally:
            sock.close()

    def ping(self, serial: str) -> bool:
        try:
            ok, body = self._rpc(serial, CMD_PING, timeout=1.5)
            return ok and body == b"PONG"
        except Exception:
            return False

    def list_apps(self, serial: str) -> Optional[List[Dict]]:
        """Return `[{pkg, name, version_code, is_system, user_id}]` from the daemon."""
        if not self.ensure_running(serial):
            return None
        try:
            ok, body = self._rpc(serial, CMD_LIST_APPS, timeout=12.0)
            if ok and body:
                return json.loads(body.decode("utf-8"))
        except Exception:
            pass
        return None

    def extract_icons_webp(self, serial: str, packages: List[str], size_px: int = 96) -> Dict[str, bytes]:
        """
        Incrementally extract only the requested `packages` as WebP bytes
        (passed via binary request body, avoiding Android argv length crashes).
        """
        if not packages or not self.ensure_running(serial):
            return {}
        req = json.dumps({"packages": packages, "size": size_px}).encode("utf-8")
        try:
            ok, body = self._rpc(serial, CMD_EXTRACT_ICONS, payload=req, timeout=25.0)
            if not ok or not body:
                return {}
            # Format: [4B count] repeated ([2B pkg_len][pkg_utf8][4B webp_len][webp_bytes])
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

    def list_photos(self, serial: str, limit: int = 30) -> Optional[List[Dict]]:
        """Return recent MediaStore photos `[{id, name, path, mtime, size}]`."""
        if not self.ensure_running(serial):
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
        """Fetch an on-device 200x200 WebP thumbnail via `ContentResolver.loadThumbnail`."""
        if not self.ensure_running(serial):
            return None
        req = struct.pack(">QI", media_id, size_px)
        try:
            ok, body = self._rpc(serial, CMD_LOAD_THUMB, payload=req, timeout=8.0)
            if ok and body:
                return body
        except Exception:
            pass
        return None

    def set_clipboard(self, serial: str, text: str) -> bool:
        if not self.ensure_running(serial):
            return False
        try:
            ok, _ = self._rpc(serial, CMD_CLIP_SET, payload=text.encode("utf-8"), timeout=3.0)
            return ok
        except Exception:
            return False

    def get_clipboard(self, serial: str) -> Optional[str]:
        if not self.ensure_running(serial):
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
        """
        Hold a streaming socket to `CMD_CLIP_SUBSCRIBE` for zero-polling
        phone -> PC clipboard updates. Returns True if subscription ran cleanly.
        """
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
                if status != STATUS_OK:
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
