import os
import time
import subprocess
from typing import List, Dict, Tuple, Optional

ADB_BIN = os.path.join(os.path.dirname(os.path.dirname(__file__)), "bin", "adb.exe")
if not os.path.exists(ADB_BIN):
    ADB_BIN = "adb"

THUMB_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "cache", "thumbnails")
os.makedirs(THUMB_DIR, exist_ok=True)

PREVIEW_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "cache", "preview")
os.makedirs(PREVIEW_DIR, exist_ok=True)

_CREATION_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PHOTO_DIRS = (
    "/sdcard/DCIM/Camera",
    "/sdcard/DCIM/Screenshots",
    "/sdcard/Pictures/Screenshots",
    "/sdcard/Pictures",
)
_PHOTO_EXTS = (".jpg", ".jpeg", ".png", ".webp")


class MediaHub:
    """ 对标小米官方协同：照片流转、截屏直存与快捷控制 """

    # device_id -> { filename: exact_remote_path }
    _photo_path_index: Dict[str, Dict[str, str]] = {}

    @staticmethod
    def get_desktop_dir() -> str:
        # Check standard desktop or OneDrive redirected desktop
        onedrive_desktop = os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop")
        if os.path.exists(onedrive_desktop):
            return onedrive_desktop
        return os.path.join(os.path.expanduser("~"), "Desktop")

    @classmethod
    def resolve_remote_paths(cls, device_id: str, filename: str) -> List[str]:
        """ 优先返回索引到的精确远端路径（单次 pull），未命中时再回退候选目录 """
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
        target_flag = ["-s", device_id] if device_id else []
        try:
            res = subprocess.run(
                [ADB_BIN] + target_flag + ["shell", shell_cmd],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=_CREATION_FLAGS,
            )
            if res.returncode == 0:
                return True, success_msg
            return False, (res.stderr or res.stdout or "指令执行失败").strip()
        except subprocess.TimeoutExpired:
            return False, "ADB 指令执行超时"
        except Exception as e:
            return False, f"ADB 指令异常: {str(e)}"

    @classmethod
    def take_screenshot_to_desktop(cls, device_id: str) -> Tuple[bool, str]:
        desktop_dir = cls.get_desktop_dir()
        filename = f"ScreenCapture_{time.strftime('%Y%m%d_%H%M%S')}.png"
        target_path = os.path.join(desktop_dir, filename)

        target_flag = ["-s", device_id] if device_id else []
        cmd = [ADB_BIN] + target_flag + ["exec-out", "screencap", "-p"]

        try:
            with open(target_path, "wb") as f:
                res = subprocess.run(
                    cmd,
                    stdout=f,
                    stderr=subprocess.PIPE,
                    timeout=8,
                    creationflags=_CREATION_FLAGS,
                )
            if res.returncode == 0 and os.path.exists(target_path) and os.path.getsize(target_path) > 100:
                return True, f"截图已保存至桌面: {filename}"
            return False, "截图保存失败"
        except Exception as e:
            return False, f"截屏异常: {str(e)}"

    @classmethod
    def pull_photo_for_preview(cls, device_id: str, remote_paths: List[str], filename: str) -> Optional[str]:
        """ 将照片原图下载至本地缓存并返回路径，供即刻弹窗大图预览 """
        target_path = os.path.join(PREVIEW_DIR, filename)
        if os.path.exists(target_path) and os.path.getsize(target_path) > 500:
            return target_path

        target_flag = ["-s", device_id] if device_id else []
        for rp in remote_paths:
            try:
                res = subprocess.run(
                    [ADB_BIN] + target_flag + ["pull", rp, target_path],
                    capture_output=True,
                    timeout=8,
                    creationflags=_CREATION_FLAGS,
                )
                if res.returncode == 0 and os.path.exists(target_path) and os.path.getsize(target_path) > 500:
                    return target_path
            except Exception:
                continue
        return None

    @classmethod
    def get_all_photo_names(cls, device_id: str) -> List[str]:
        """ 获取手机相册中所有照片与截屏名称，按真实修改时间跨目录倒序排列并缓存精确路径 """
        target_flag = ["-s", device_id] if device_id else []
        dirs_arg = " ".join(_PHOTO_DIRS)

        # 优先用 find + stat 获取精确时间戳与完整路径，实现真正的跨目录按时间倒序
        stat_shell = f"find {dirs_arg} -maxdepth 1 -type f -exec stat -c '%Y|%n' {{}} + 2>/dev/null"
        indexed: List[Tuple[int, str, str]] = []
        try:
            res = subprocess.run(
                [ADB_BIN] + target_flag + ["shell", stat_shell],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                creationflags=_CREATION_FLAGS,
            )
            if res.stdout:
                for line in res.stdout.splitlines():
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
            path_map: Dict[str, str] = {}
            names: List[str] = []
            for _, full_path, name in indexed:
                if name not in path_map:
                    path_map[name] = full_path
                    names.append(name)
            cls._photo_path_index[device_id] = path_map
            return names

        # 兼容回退：部分老旧 ROM 不支持 stat -c，回退到 ls -t 并解析目录头记录精确路径
        try:
            res = subprocess.run(
                [ADB_BIN] + target_flag + ["shell", f"ls -t {dirs_arg} 2>/dev/null"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                creationflags=_CREATION_FLAGS,
            )
        except Exception:
            return []

        if not res.stdout or not res.stdout.strip():
            return []

        current_dir = ""
        path_map = {}
        names = []
        for raw_line in res.stdout.splitlines():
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
        """ 按分页批量获取指定范围内的照片缩略图与完整路径 """
        target_names = photo_names[start_idx : start_idx + page_size]
        if not target_names:
            return []

        target_flag = ["-s", device_id] if device_id else []
        photo_list = []

        for name in target_names:
            check_paths = cls.resolve_remote_paths(device_id, name)
            thumb_local = os.path.join(THUMB_DIR, f"thumb_{name}")

            if not os.path.exists(thumb_local) or os.path.getsize(thumb_local) == 0:
                for rp in check_paths:
                    try:
                        pull_res = subprocess.run(
                            [ADB_BIN] + target_flag + ["pull", rp, thumb_local],
                            capture_output=True,
                            timeout=4,
                            creationflags=_CREATION_FLAGS,
                        )
                    except Exception:
                        continue
                    if pull_res.returncode == 0 and os.path.exists(thumb_local):
                        try:
                            from PIL import Image
                            with Image.open(thumb_local) as img:
                                img.thumbnail((200, 200))
                                img.save(thumb_local)
                        except Exception:
                            pass
                        break

            photo_list.append({
                "name": name,
                "remote_paths": check_paths,
                "thumb_local": thumb_local,
            })

        return photo_list

    @classmethod
    def get_recent_photos(cls, device_id: str, limit: int = 36) -> List[Dict]:
        all_names = cls.get_all_photo_names(device_id)
        return cls.get_photo_items_page(device_id, all_names, 0, limit)

    @classmethod
    def pull_photo_to_desktop(cls, device_id: str, remote_paths: List[str], filename: str) -> Tuple[bool, str]:
        desktop_dir = cls.get_desktop_dir()
        target_path = os.path.join(desktop_dir, filename)

        target_flag = ["-s", device_id] if device_id else []
        for rp in remote_paths:
            try:
                res = subprocess.run(
                    [ADB_BIN] + target_flag + ["pull", rp, target_path],
                    capture_output=True,
                    timeout=10,
                    creationflags=_CREATION_FLAGS,
                )
                if res.returncode == 0 and os.path.exists(target_path):
                    return True, f"照片已导出至桌面: {filename}"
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
        """ 短视频/资讯智能上滑翻页 """
        return cls._run_adb_shell(device_id, "input swipe 540 1500 540 450 220", "已执行上滑切换")

    @classmethod
    def swipe_down(cls, device_id: str) -> Tuple[bool, str]:
        """ 短视频/资讯智能下滑翻页 """
        return cls._run_adb_shell(device_id, "input swipe 540 450 540 1500 220", "已执行下滑切换")
