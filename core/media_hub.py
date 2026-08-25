import os
import time
import subprocess
from typing import List, Dict, Tuple, Optional

THUMB_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "cache", "thumbnails")
os.makedirs(THUMB_DIR, exist_ok=True)

class MediaHub:
    """ 对标小米官方协同：照片流转、截屏直存与快捷控制 """

    @classmethod
    def take_screenshot_to_desktop(cls, device_id: str) -> Tuple[bool, str]:
        desktop_dir = os.path.join(os.path.expanduser("~"), "Desktop")
        filename = f"ScreenCapture_{time.strftime('%Y%m%d_%H%M%S')}.png"
        target_path = os.path.join(desktop_dir, filename)

        target_flag = ["-s", device_id] if device_id else []
        cmd = ["adb"] + target_flag + ["exec-out", "screencap", "-p"]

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
    def get_recent_photos(cls, device_id: str, limit: int = 6) -> List[Dict]:
        target_flag = ["-s", device_id] if device_id else []
        
        # Query recent images from DCIM/Camera and DCIM/Screenshots
        cmd = ["adb"] + target_flag + ["shell", "ls -t /sdcard/DCIM/Camera/ /sdcard/DCIM/Screenshots/ /sdcard/Pictures/Screenshots/ 2>/dev/null | head -n 12"]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
        
        if res.returncode != 0 or not res.stdout.strip():
            return []

        photo_list = []
        lines = [l.strip() for l in res.stdout.splitlines() if l.strip()]
        
        for name in lines:
            if not any(name.lower().endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                continue
            
            # Find full remote path
            check_paths = [
                f"/sdcard/DCIM/Camera/{name}",
                f"/sdcard/DCIM/Screenshots/{name}",
                f"/sdcard/Pictures/Screenshots/{name}"
            ]
            
            thumb_local = os.path.join(THUMB_DIR, f"thumb_{name}")
            
            photo_list.append({
                "name": name,
                "remote_paths": check_paths,
                "thumb_local": thumb_local
            })

            if len(photo_list) >= limit:
                break

        return photo_list

    @classmethod
    def pull_photo_to_desktop(cls, device_id: str, remote_paths: List[str], filename: str) -> Tuple[bool, str]:
        desktop_dir = os.path.join(os.path.expanduser("~"), "Desktop")
        target_path = os.path.join(desktop_dir, filename)

        target_flag = ["-s", device_id] if device_id else []
        for rp in remote_paths:
            res = subprocess.run(
                ["adb"] + target_flag + ["pull", rp, target_path],
                capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW
            )
            if res.returncode == 0 and os.path.exists(target_path):
                return True, f"照片已导出至桌面: {filename}"

        return False, "从手机提取照片失败"

    @classmethod
    def rotate_screen(cls, device_id: str) -> Tuple[bool, str]:
        target_flag = ["-s", device_id] if device_id else []
        # Keyevent 222 or custom rotation
        subprocess.run(["adb"] + target_flag + ["shell", "input keyevent 222"], timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, "已发送旋转屏幕指令"

    @classmethod
    def adjust_volume(cls, device_id: str, up: bool = True) -> Tuple[bool, str]:
        target_flag = ["-s", device_id] if device_id else []
        key = "24" if up else "25" # 24 is VOLUME_UP, 25 is VOLUME_DOWN
        subprocess.run(["adb"] + target_flag + ["shell", f"input keyevent {key}"], timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, f"已调整音量 ({'增加' if up else '减少'})"

    @classmethod
    def toggle_power(cls, device_id: str) -> Tuple[bool, str]:
        target_flag = ["-s", device_id] if device_id else []
        subprocess.run(["adb"] + target_flag + ["shell", "input keyevent 26"], timeout=3, creationflags=subprocess.CREATE_NO_WINDOW)
        return True, "已切换手机屏幕电源状态"
