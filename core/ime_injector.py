import os
import subprocess
import time
from typing import Tuple
import pyperclip

PROJECT_DIR = os.path.dirname(os.path.dirname(__file__))
ADB_BIN = os.path.join(PROJECT_DIR, "bin", "adb.exe")
if not os.path.exists(ADB_BIN):
    ADB_BIN = "adb"

class ImeInjector:
    """
    系统级中文/长文本直投注入引擎
    结合剪贴板极速同步与 Android 底层 KEYCODE_PASTE (279) 击键
    完美支持任意中文、标点符号、超长网址与多行内容，毫秒级直达当前输入框
    """

    @staticmethod
    def send_text_to_device(device_id: str, text: str) -> Tuple[bool, str]:
        if not text:
            return False, "发送文本不能为空"

        target_args = ["-s", device_id] if device_id else []

        try:
            # 1. 复制至系统剪贴板 (Scrcpy 后台会自动同步至 Android 剪贴板)
            pyperclip.copy(text)
            time.sleep(0.05) # 极微等待确保系统剪贴板就绪

            # 2. 注入 Android 原生粘贴按键事件 (KEYCODE_PASTE = 279)
            paste_cmd = [ADB_BIN] + target_args + ["shell", "input keyevent 279"]
            res = subprocess.run(
                paste_cmd,
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW
            )

            if res.returncode == 0:
                return True, "文本已成功投递至手机当前焦点输入框"
            return False, f"投递失败: {res.stderr or '无法注入粘贴事件'}"
        except Exception as e:
            return False, f"投递异常: {str(e)}"
