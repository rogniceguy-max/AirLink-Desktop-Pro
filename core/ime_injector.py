import time
from typing import Tuple

from core.adb_protocol import default_adb
from core.daemon_client import default_daemon
from core.app_paths import get_logger

_log = get_logger("ime_injector")


class ImeInjector:
    """
    系统级中文/长文本直投注入引擎：
    优先通过常驻助手同步写入 Android 剪贴板（零竞态），再经直连 ADB 发送 KEYCODE_PASTE (279)；
    若常驻助手不可用，回退至本地剪贴板 + 短等待。
    """

    @staticmethod
    def send_text_to_device(device_id: str, text: str) -> Tuple[bool, str]:
        if not text:
            return False, "发送文本不能为空"
        if not device_id:
            return False, "未指定目标设备"

        try:
            # 1. 优先同步写入手机端剪贴板（避免无线 RTT 高于 50ms 时粘贴旧内容）
            pushed_via_daemon = False
            try:
                pushed_via_daemon = default_daemon.set_clipboard(device_id, text)
            except Exception as e:
                _log.debug("daemon set_clipboard fallback: %s", e)

            if not pushed_via_daemon:
                try:
                    import pyperclip
                    pyperclip.copy(text)
                    time.sleep(0.08)
                except Exception as e:
                    _log.warning("pyperclip fallback failed: %s", e)

            # 2. 通过直连 ADB 协议发送 KEYCODE_PASTE (279)，不再派生外部 adb.exe 进程
            out = default_adb.shell(device_id, "input keyevent 279", timeout=5.0)
            low = (out or "").lower()
            if "securityexception" in low or "inject_events" in low or "permission" in low:
                return False, "手机拦截了模拟输入，请在开发者选项中开启“USB 调试（安全设置）”"
            return True, "文本已成功投递至手机当前焦点输入框"
        except Exception as e:
            _log.warning("send_text_to_device failed: %s", e)
            return False, f"投递异常: {str(e)}"
