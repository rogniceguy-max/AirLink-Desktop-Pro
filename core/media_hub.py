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

class MediaHub:
    """ 对标小米官方协同：照片流转、截屏直存与快捷控制 """

    @staticmethod
    def get_desktop_dir() -> str:
        # Check standard desktop or OneDrive redirected desktop
        onedrive_desktop = os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop")
        if os.path.exists(onedrive_desktop):
            return onedrive_desktop
        return os.path.join(os.path.expanduser("~"), "Desktop")

    @classmethod
    def take_screenshot_to_desktop(cls, device_id: str) -> Tuple[bool, str]:
        desktop_dir = cls.get_desktop_dir()
        filename = f"ScreenCapture_{time.strftime('%Y%m%d_%H%M%S')}.png"
        target_path = os.path.join(desktop_dir, filename)

        target_flag = ["-s", device_id] if device_id else []
        cmd = [ADB_BIN] + target_flag + ["exec-out", "screencap", "-p"]

        try:
            with open(target_path, "wb") as f:
                res = subprocess.run(cmd, stdout=f, stderr=subprocess.PIPE, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
            if res.returncode == 0 and os.path.exists(target_path) and os.path.getsize(target_path) > 100:
                return True, f"截图已保存至桌面: {filename}"
            else:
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
            res = subprocess.run(
                [ADB_BIN] + target_flag + ["pull", rp, target_path],
                capture_output=True, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW
            )
            if res.returncode == 0 and os.path.exists(target_path) and os.path.getsize(target_path) > 500:
                return target_path
        return None


    @classmethod
    def get_all_photo_names(cls, device_id: str) -> List[str]:
        """ 获取手机相册中所有照片与截屏的名称列表 按时间倒序排列 """
        target_flag = ["-s", device_id] if device_id else []
        cmd = [ADB_BIN] + target_flag + ["shell", "ls -t /sdcard/DCIM/Camera/ /sdcard/DCIM/Screenshots/ /sdcard/Pictures/Screenshots/ /sdcard/Pictures/"]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=8, creationflags=subprocess.CREATE_NO_WINDOW)
        if not res.stdout or not res.stdout.strip():
            return []


        names = []
        for l in res.stdout.splitlines():
            name = l.strip()
            if any(name.lower().endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                if name not in names:
                    names.append(name)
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
            check_paths = [
                f"/sdcard/DCIM/Camera/{name}",
                f"/sdcard/DCIM/Screenshots/{name}",
                f"/sdcard/Pictures/Screenshots/{name}",
                f"/sdcard/Pictures/{name}"
            ]
            thumb_local = os.path.join(THUMB_DIR, f"thumb_{name}")

            if not os.path.exists(thumb_local) or os.path.getsize(thumb_local) == 0:
                for rp in check_paths:
                    pull_res = subprocess.run(
                        [ADB_BIN] + target_flag + ["pull", rp, thumb_local],
                        capture_output=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW
                    )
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
                "thumb_local": thumb_local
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
            res = subprocess.run(
                [ADB_BIN] + target_flag + ["pull", rp, target_path],
                capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW
            )
            if res.returncode == 0 and os.path.exists(target_path):
                return True, f"照片已导出至桌面: {filename}"

        return False, "从手机提取照片失败"


    @classmethod
    def rotate_screen(cls, device_id: str) -> Tuple[bool, str]:
        target_flag = ["-s", device_id] if device_id else []
        subprocess.run(["adb"] + target_flag + ["shell", "input keyevent 222"], timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, "已发送旋转屏幕指令"

    @classmethod
    def adjust_volume(cls, device_id: str, up: bool = True) -> Tuple[bool, str]:
        target_flag = ["-s", device_id] if device_id else []
        key = "24" if up else "25"
        subprocess.run(["adb"] + target_flag + ["shell", f"input keyevent {key}"], timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, f"已调整音量 ({'增加' if up else '减少'})"

    @classmethod
    def toggle_power(cls, device_id: str) -> Tuple[bool, str]:
        target_flag = ["-s", device_id] if device_id else []
        subprocess.run(["adb"] + target_flag + ["shell", "input keyevent 26"], timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, "已切换手机屏幕电源状态"

    @classmethod
    def send_back(cls, device_id: str) -> Tuple[bool, str]:
        target_flag = ["-s", device_id] if device_id else []
        subprocess.run(["adb"] + target_flag + ["shell", "input keyevent 4"], timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, "已触发返回上一级"

    @classmethod
    def send_home(cls, device_id: str) -> Tuple[bool, str]:
        target_flag = ["-s", device_id] if device_id else []
        subprocess.run(["adb"] + target_flag + ["shell", "input keyevent 3"], timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, "已返回手机桌面"

    @classmethod
    def send_recents(cls, device_id: str) -> Tuple[bool, str]:
        target_flag = ["-s", device_id] if device_id else []
        subprocess.run(["adb"] + target_flag + ["shell", "input keyevent 187"], timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, "已调出多任务后台"

    @classmethod
    def expand_notifications(cls, device_id: str) -> Tuple[bool, str]:
        target_flag = ["-s", device_id] if device_id else []
        subprocess.run(["adb"] + target_flag + ["shell", "cmd statusbar expand-notifications || input keyevent 83"], timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, "已展开通知中心"

    @classmethod
    def swipe_up(cls, device_id: str) -> Tuple[bool, str]:
        """ 短视频/资讯智能上滑翻页 """
        target_flag = ["-s", device_id] if device_id else []
        subprocess.run(["adb"] + target_flag + ["shell", "input swipe 540 1500 540 450 220"], timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, "已执行上滑切换"

    @classmethod
    def swipe_down(cls, device_id: str) -> Tuple[bool, str]:
        """ 短视频/资讯智能下滑翻页 """
        target_flag = ["-s", device_id] if device_id else []
        subprocess.run(["adb"] + target_flag + ["shell", "input swipe 540 450 540 1500 220"], timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, "已执行下滑切换"

