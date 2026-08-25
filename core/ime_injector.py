import subprocess
import urllib.parse
from typing import Tuple

class ImeInjector:
    @staticmethod
    def send_text_to_device(device_id: str, text: str) -> Tuple[bool, str]:
        """
        Inject text (including Chinese / Unicode) into the currently focused Android input field.
        """
        if not text:
            return False, "发送文本不能为空"

        target_args = ["-s", device_id] if device_id else []

        try:
            # Method 1: Try direct escaping for input text
            # For pure ASCII, input text is fastest
            if all(ord(c) < 128 for c in text):
                escaped = text.replace(" ", "%s").replace("&", "\\&").replace("<", "\\<").replace(">", "\\>").replace("\"", "\\\"").replace("'", "\\'")
                cmd = ["adb"] + target_args + ["shell", f"input text '{escaped}'"]
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
                if res.returncode == 0:
                    return True, "文本发送成功"

            # Method 2: For Chinese / Unicode characters, use clip & paste injection
            # Step A: Copy text to Windows clipboard or use adb clipboard broadcast
            import pyperclip
            pyperclip.copy(text)
            
            # Step B: Inject Ctrl+V (keyevent 279 is PASTE in Android)
            paste_cmd = ["adb"] + target_args + ["shell", "input keyevent 279"]
            res = subprocess.run(paste_cmd, capture_output=True, text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
            
            return True, "中文文本已通过剪贴板直接投递至手机输入框"
        except Exception as e:
            return False, f"发送失败: {str(e)}"
