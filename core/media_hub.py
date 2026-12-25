import hashlib
import os
import time
from typing import Dict, List, Optional, Tuple

from core.adb_protocol import default_adb
from core.daemon_client import default_daemon

import threading
from core.app_paths import get_thumb_dir, get_preview_dir, safe_unique_path, get_logger

_log = get_logger("media_hub")
_prune_lock = threading.Lock()

THUMB_DIR = get_thumb_dir()
PREVIEW_DIR = get_preview_dir()

_THUMB_CACHE_MAX_BYTES = 100 * 1024 * 1024    # 100 MB
_PREVIEW_CACHE_MAX_BYTES = 250 * 1024 * 1024  # 250 MB

_PHOTO_DIRS = (
    "/sdcard/DCIM/Camera",
    "/sdcard/DCIM/Screenshots",
    "/sdcard/Pictures/Screenshots",
    "/sdcard/Pictures",
)
_PHOTO_EXTS = (".jpg", ".jpeg", ".png", ".webp")


def _prune_cache_dir(cache_dir: str, max_bytes: int) -> None:
    """LRU-style disk cache cap so thumbnails/previews never grow unbounded."""
    try:
        entries = []
        total = 0
        for name in os.listdir(cache_dir):
            full = os.path.join(cache_dir, name)
            if not os.path.isfile(full):
                continue
            try:
                st = os.stat(full)
                total += st.st_size
                entries.append((st.st_mtime, st.st_size, full))
            except OSError:
                continue
        if total <= max_bytes:
            return
        entries.sort(key=lambda x: x[0])  # oldest first
        for _, sz, path in entries:
            if total <= int(max_bytes * 0.8):
                break
            try:
                os.remove(path)
                total -= sz
            except OSError:
                pass
    except Exception:
        pass


class MediaHub:
    """
    照片流转、截屏直存与快捷控制（性能加固版）：
    - 截屏改走直连 ADB TCP `exec:screencap -p`，零 `adb.exe` 子进程。
    - 缩略图/预览缓存按 `(device_id, remote_path)` 哈希防跨目录与双设备撞名，并带容量上限自动淘汰。
    - 守护进程在线时按批次调用 `load_photo_thumbnails_batch`，1 次 RPC 拉整批缩略图。
    """

    _photo_path_index: Dict[str, Dict[str, str]] = {}
    _photo_media_id_index: Dict[str, Dict[str, int]] = {}
    _last_prune_ts: float = 0.0

    @staticmethod
    def get_desktop_dir() -> str:
        onedrive_desktop = os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop")
        if os.path.exists(onedrive_desktop):
            return onedrive_desktop
        return os.path.join(os.path.expanduser("~"), "Desktop")

    @classmethod
    def _maybe_prune_caches(cls) -> None:
        if not _prune_lock.acquire(blocking=False):
            return
        try:
            now = time.monotonic()
            if now - cls._last_prune_ts < 60.0:
                return
            cls._last_prune_ts = now
            _prune_cache_dir(THUMB_DIR, _THUMB_CACHE_MAX_BYTES)
            _prune_cache_dir(PREVIEW_DIR, _PREVIEW_CACHE_MAX_BYTES)
        finally:
            _prune_lock.release()

    @classmethod
    def _cache_key(cls, device_id: str, remote_path: str, filename: str) -> str:
        raw = f"{device_id}|{remote_path or filename}".encode("utf-8", errors="ignore")
        return hashlib.sha1(raw).hexdigest()[:12]

    @classmethod
    def get_thumb_cache_path(cls, device_id: str, filename: str) -> str:
        exact = cls._photo_path_index.get(device_id, {}).get(filename, filename)
        key = cls._cache_key(device_id, exact, filename)
        return os.path.join(THUMB_DIR, f"{key}.webp")

    @classmethod
    def get_preview_cache_path(cls, device_id: str, remote_paths: List[str], filename: str) -> str:
        primary = remote_paths[0] if remote_paths else filename
        key = cls._cache_key(device_id, primary, filename)
        _, ext = os.path.splitext(filename)
        safe_ext = ext if ext.lower() in _PHOTO_EXTS else ".jpg"
        return os.path.join(PREVIEW_DIR, f"{key}{safe_ext}")

    @classmethod
    def resolve_remote_paths(cls, device_id: str, filename: str) -> List[str]:
        exact = cls._photo_path_index.get(device_id, {}).get(filename)
        if exact:
            return [exact]

        if "screenshot" in filename.lower():
            return [
                f"/sdcard/DCIM/Screenshots/{filename}",
                f"/sdcard/Pictures/Screenshots/{filename}",
                f"/sdcard/DCIM/Camera/{filename}",
                f"/sdcard/Pictures/{filename}",
            ]
        return [
            f"/sdcard/DCIM/Camera/{filename}",
            f"/sdcard/Pictures/{filename}",
            f"/sdcard/DCIM/Screenshots/{filename}",
            f"/sdcard/Pictures/Screenshots/{filename}",
        ]

    @classmethod
    def _run_adb_shell(
        cls,
        device_id: str,
        shell_cmd: str,
        success_msg: str,
        timeout: int = 3,
    ) -> Tuple[bool, str]:
        try:
            default_adb.shell(device_id, shell_cmd, timeout=float(timeout))
            return True, success_msg
        except Exception as e:
            return False, f"ADB 指令异常: {str(e)}"

    @classmethod
    def take_screenshot_to_desktop(cls, device_id: str) -> Tuple[bool, str]:
        desktop_dir = cls.get_desktop_dir()
        filename = f"ScreenCapture_{time.strftime('%Y%m%d_%H%M%S')}.png"
        target_path = safe_unique_path(desktop_dir, filename, overwrite=False)
        saved_name = os.path.basename(target_path)
        tmp_path = f"{target_path}.{threading.get_ident()}.tmp"

        try:
            raw_png = default_adb.exec_out(device_id, "screencap -p", timeout=8.0)
            if len(raw_png) > 100 and raw_png.startswith(b"\x89PNG"):
                with open(tmp_path, "wb") as f:
                    f.write(raw_png)
                os.replace(tmp_path, target_path)
                return True, f"截图已保存至桌面: {saved_name}"
            return False, "截图保存失败"
        except Exception as e:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            return False, f"截屏异常: {str(e)}"

    @classmethod
    def get_cached_preview_path(cls, device_id: str, remote_paths: List[str], filename: str) -> Optional[str]:
        """Non-blocking cache lookup used by drag-out (`mouseMoveEvent`)."""
        target_path = cls.get_preview_cache_path(device_id, remote_paths, filename)
        if os.path.exists(target_path) and os.path.getsize(target_path) > 500:
            return target_path
        return None

    @classmethod
    def pull_photo_for_preview(cls, device_id: str, remote_paths: List[str], filename: str) -> Optional[str]:
        target_path = cls.get_preview_cache_path(device_id, remote_paths, filename)
        if os.path.exists(target_path) and os.path.getsize(target_path) > 500:
            return target_path

        for rp in remote_paths:
            try:
                written = default_adb.sync_recv(device_id, rp, target_path, timeout=15.0)
                if written > 500 and os.path.exists(target_path):
                    cls._maybe_prune_caches()
                    return target_path
            except Exception:
                continue
        return None

    @classmethod
    def get_all_photo_names(cls, device_id: str) -> List[str]:
        if default_daemon.is_available():
            daemon_photos = default_daemon.list_photos(device_id, limit=200)
            if daemon_photos:
                path_map: Dict[str, str] = {}
                id_map: Dict[str, int] = {}
                names: List[str] = []
                for item in daemon_photos:
                    name = item.get("name", "")
                    path = item.get("path", "")
                    mid = item.get("id")
                    if name and name not in path_map:
                        if path:
                            path_map[name] = path
                        if isinstance(mid, int):
                            id_map[name] = mid
                        names.append(name)
                cls._photo_path_index[device_id] = path_map
                cls._photo_media_id_index[device_id] = id_map
                return names

        dirs_arg = " ".join(_PHOTO_DIRS)
        stat_shell = f"find {dirs_arg} -maxdepth 1 -type f -exec stat -c '%Y|%n' {{}} + 2>/dev/null"
        indexed: List[Tuple[int, str, str]] = []
        try:
            stdout = default_adb.shell(device_id, stat_shell, timeout=10.0)
            for line in stdout.splitlines():
                line = line.strip()
                if "|" not in line:
                    continue
                ts_str, full_path = line.split("|", 1)
                name = os.path.basename(full_path.strip())
                if name and name.lower().endswith(_PHOTO_EXTS):
                    try:
                        mtime = int(ts_str.strip())
                    except ValueError:
                        mtime = 0
                    indexed.append((mtime, full_path.strip(), name))
        except Exception:
            indexed = []

        if indexed:
            indexed.sort(key=lambda item: item[0], reverse=True)
            path_map = {}
            names = []
            for _, full_path, name in indexed:
                if name not in path_map:
                    path_map[name] = full_path
                    names.append(name)
            cls._photo_path_index[device_id] = path_map
            return names

        try:
            stdout = default_adb.shell(device_id, f"ls -t {dirs_arg} 2>/dev/null", timeout=8.0)
        except Exception:
            return []

        if not stdout or not stdout.strip():
            return []

        current_dir = ""
        path_map = {}
        names = []
        for raw_line in stdout.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.endswith(":") and line.startswith("/"):
                current_dir = line[:-1].rstrip("/")
                continue
            if line.lower().endswith(_PHOTO_EXTS) and line not in path_map:
                if current_dir:
                    path_map[line] = f"{current_dir}/{line}"
                names.append(line)

        if path_map:
            cls._photo_path_index[device_id] = path_map
        return names

    @classmethod
    def get_photo_items_page(cls, device_id: str, photo_names: List[str], start_idx: int, page_size: int = 24) -> List[Dict]:
        target_names = photo_names[start_idx : start_idx + page_size]
        if not target_names:
            return []

        media_ids = cls._photo_media_id_index.get(device_id, {})
        use_daemon = default_daemon.is_available() and bool(media_ids)

        # 1. Batch-fetch missing thumbnails in 1 single RPC when daemon is active
        missing_for_daemon: List[Tuple[str, int, str]] = []
        if use_daemon:
            for name in target_names:
                thumb_local = cls.get_thumb_cache_path(device_id, name)
                if (not os.path.exists(thumb_local) or os.path.getsize(thumb_local) == 0) and name in media_ids:
                    missing_for_daemon.append((name, media_ids[name], thumb_local))

            if missing_for_daemon:
                batch_map = default_daemon.load_photo_thumbnails_batch(
                    device_id, [m[1] for m in missing_for_daemon], size_px=200
                )
                for _name, mid, thumb_local in missing_for_daemon:
                    webp = batch_map.get(mid)
                    if webp:
                        tmp_out = thumb_local + ".tmp"
                        try:
                            with open(tmp_out, "wb") as f:
                                f.write(webp)
                            os.replace(tmp_out, thumb_local)
                        except OSError:
                            pass

        # 2. Fallback atomic thumbnail generation for any remaining uncached items
        photo_list = []
        for name in target_names:
            check_paths = cls.resolve_remote_paths(device_id, name)
            thumb_local = cls.get_thumb_cache_path(device_id, name)

            if not os.path.exists(thumb_local) or os.path.getsize(thumb_local) == 0:
                part_file = thumb_local + ".orig.part"
                tmp_out = thumb_local + ".tmp"
                for rp in check_paths:
                    try:
                        written = default_adb.sync_recv(device_id, rp, part_file, timeout=8.0)
                    except Exception:
                        continue
                    if written > 0 and os.path.exists(part_file):
                        try:
                            from PIL import Image
                            with Image.open(part_file) as img:
                                img.thumbnail((200, 200))
                                img.save(tmp_out, format="WEBP", quality=78)
                            os.replace(tmp_out, thumb_local)
                        except Exception:
                            pass
                        finally:
                            for p in (part_file, tmp_out):
                                if os.path.exists(p):
                                    try:
                                        os.remove(p)
                                    except OSError:
                                        pass
                        break

            photo_list.append({
                "name": name,
                "remote_paths": check_paths,
                "thumb_local": thumb_local,
            })

        cls._maybe_prune_caches()
        return photo_list

    @classmethod
    def get_recent_photos(cls, device_id: str, limit: int = 36) -> List[Dict]:
        all_names = cls.get_all_photo_names(device_id)
        return cls.get_photo_items_page(device_id, all_names, 0, limit)

    @classmethod
    def pull_photo_to_desktop(cls, device_id: str, remote_paths: List[str], filename: str) -> Tuple[bool, str]:
        desktop_dir = cls.get_desktop_dir()
        target_path = safe_unique_path(desktop_dir, filename, overwrite=False)
        saved_name = os.path.basename(target_path)

        for rp in remote_paths:
            try:
                written = default_adb.sync_recv(device_id, rp, target_path, timeout=20.0)
                if written > 0 and os.path.exists(target_path):
                    return True, f"照片已导出至桌面: {saved_name}"
            except Exception:
                continue

        return False, "从手机提取照片失败"

    @classmethod
    def rotate_screen(cls, device_id: str) -> Tuple[bool, str]:
        return cls._run_adb_shell(device_id, "input keyevent 222", "已发送旋转屏幕指令")

    @classmethod
    def adjust_volume(cls, device_id: str, up: bool = True) -> Tuple[bool, str]:
        key = "24" if up else "25"
        return cls._run_adb_shell(device_id, f"input keyevent {key}", f"已调整音量 ({'增加' if up else '减少'})")

    @classmethod
    def toggle_power(cls, device_id: str) -> Tuple[bool, str]:
        return cls._run_adb_shell(device_id, "input keyevent 26", "已切换手机屏幕电源状态")

    @classmethod
    def send_back(cls, device_id: str) -> Tuple[bool, str]:
        return cls._run_adb_shell(device_id, "input keyevent 4", "已触发返回上一级")

    @classmethod
    def send_home(cls, device_id: str) -> Tuple[bool, str]:
        return cls._run_adb_shell(device_id, "input keyevent 3", "已返回手机桌面")

    @classmethod
    def send_recents(cls, device_id: str) -> Tuple[bool, str]:
        return cls._run_adb_shell(device_id, "input keyevent 187", "已调出多任务后台")

    @classmethod
    def expand_notifications(cls, device_id: str) -> Tuple[bool, str]:
        return cls._run_adb_shell(
            device_id,
            "cmd statusbar expand-notifications || input keyevent 83",
            "已展开通知中心",
        )

    @classmethod
    def swipe_up(cls, device_id: str) -> Tuple[bool, str]:
        return cls._run_adb_shell(device_id, "input swipe 540 1500 540 450 220", "已执行上滑切换")

    @classmethod
    def swipe_down(cls, device_id: str) -> Tuple[bool, str]:
        return cls._run_adb_shell(device_id, "input swipe 540 450 540 1500 220", "已执行下滑切换")
