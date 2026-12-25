"""
AirLink Pro V3 单元测试套件：
- 覆盖阶段一（无边框极简 UI 架构与规范检查）与阶段二（音频转发、全局命令面板、URL 双向瞬移、验证码提取与 60 秒清除）。
- 兼容无 PyQt6 环境的 Linux CI/沙盒运行。
"""

import importlib
import os
import re
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.otp_extractor import OtpClipboardGuard, extract_otp, is_redacted_otp_notification
from core.url_handoff import extract_safe_url, is_pure_url, push_url_to_phone


def _import_window_manager():
    """在缺少 PyQt6 的无头环境中注入轻量 stub，以便直接测试 SessionManager.build_scrcpy_args。"""
    try:
        from core.window_manager import SessionManager
        return SessionManager
    except ImportError:
        qt_pkg = types.ModuleType("PyQt6")
        qt_core = types.ModuleType("PyQt6.QtCore")

        class _DummyQObject:
            def __init__(self, *args, **kwargs):
                pass

        def _dummy_signal(*args, **kwargs):
            return None

        qt_core.QObject = _DummyQObject
        qt_core.QTimer = _DummyQObject
        qt_core.pyqtSignal = _dummy_signal
        qt_pkg.QtCore = qt_core

        with mock.patch.dict(sys.modules, {"PyQt6": qt_pkg, "PyQt6.QtCore": qt_core}):
            mod = importlib.import_module("core.window_manager")
            return mod.SessionManager


class TestOtpExtractorAndGuard(unittest.TestCase):
    def test_extract_chinese_and_english_otps(self):
        self.assertEqual(extract_otp("短信", "【银行】您的登录验证码是 849201，5分钟内有效。"), "849201")
        self.assertEqual(extract_otp("微信", "校验码：123456，请勿泄露"), "123456")
        self.assertEqual(extract_otp("验证", "654321 是您的动态验证码"), "654321")
        self.assertEqual(extract_otp("GitHub", "Your verification code is 482910"), "482910")
        self.assertEqual(extract_otp("Auth", "One-time passcode: 123-456"), "123456")
        self.assertEqual(extract_otp("Login", "Security code: 9081"), "9081")

    def test_reject_false_positives(self):
        self.assertIsNone(extract_otp("账单提醒", "您于 2026-12-25 消费 ¥1288.00 元"))
        self.assertIsNone(extract_otp("快递通知", "您的订单 88421099 已签收"))
        self.assertIsNone(extract_otp("日历", "2026 年季度复盘会议将在 14:30 开始"))
        self.assertIsNone(extract_otp("", ""))

    def test_redacted_android15_notification(self):
        self.assertTrue(is_redacted_otp_notification("信息", "Sensitive notification content hidden"))
        self.assertTrue(is_redacted_otp_notification("短信", "敏感通知内容已隐藏"))
        self.assertIsNone(extract_otp("信息", "Sensitive notification content hidden"))

    def test_clipboard_guard_wipes_when_unchanged(self):
        box = {"text": ""}
        wiped = []
        dispatched = []

        guard = OtpClipboardGuard(
            ttl_seconds=0.12,
            read_fn=lambda: box["text"],
            write_fn=lambda s: box.__setitem__("text", s),
            clear_fn=lambda: box.__setitem__("text", ""),
            on_wiped=lambda: wiped.append(True),
            dispatch_fn=lambda fn: (dispatched.append(True), fn()),
        )
        self.assertTrue(guard.copy_otp("739104"))
        self.assertEqual(box["text"], "739104")
        time.sleep(0.28)
        self.assertEqual(box["text"], "")
        self.assertEqual(len(wiped), 1)
        self.assertEqual(len(dispatched), 1)

    def test_clipboard_guard_preserves_new_user_copy(self):
        box = {"text": ""}
        wiped = []

        guard = OtpClipboardGuard(
            ttl_seconds=0.15,
            read_fn=lambda: box["text"],
            write_fn=lambda s: box.__setitem__("text", s),
            clear_fn=lambda: box.__setitem__("text", ""),
            on_wiped=lambda: wiped.append(True),
        )
        self.assertTrue(guard.copy_otp("112233"))
        # 模拟用户在倒计时期间复制了其他内容
        box["text"] = "https://github.com/rogniceguy-max/AirLink-Desktop-Pro"
        time.sleep(0.28)
        self.assertEqual(box["text"], "https://github.com/rogniceguy-max/AirLink-Desktop-Pro")
        self.assertEqual(len(wiped), 0)


class TestUrlHandoff(unittest.TestCase):
    def test_extract_safe_url_valid_and_trimmed(self):
        self.assertEqual(
            extract_safe_url("https://github.com/rogniceguy-max/AirLink-Desktop-Pro。"),
            "https://github.com/rogniceguy-max/AirLink-Desktop-Pro",
        )
        self.assertEqual(
            extract_safe_url("打开这个链接看看 http://example.com/a?b=1&c=2!"),
            "http://example.com/a?b=1&c=2",
        )
        self.assertTrue(is_pure_url("https://docs.python.org/3/"))
        self.assertFalse(is_pure_url("看这里 https://docs.python.org/3/"))

    def test_reject_unsafe_urls(self):
        self.assertIsNone(extract_safe_url("file:///etc/passwd"))
        self.assertIsNone(extract_safe_url("javascript:alert(1)"))
        self.assertIsNone(extract_safe_url("https://evil.com/\x00cmd"))
        self.assertIsNone(extract_safe_url("not a url at all"))

    def test_push_url_to_phone_uses_safe_adb_intent(self):
        with mock.patch("core.url_handoff.default_adb.shell", return_value="Starting: Intent { act=android.intent.action.VIEW }") as m_shell:
            ok, _msg = push_url_to_phone("emulator-5554", "https://example.com/page?x=1&y=2")
            self.assertTrue(ok)
            m_shell.assert_called_once()
            args, _kwargs = m_shell.call_args
            self.assertEqual(args[0], "emulator-5554")
            self.assertIn("am start --user 0 -a android.intent.action.VIEW -d", args[1])
            self.assertIn("'https://example.com/page?x=1&y=2'", args[1])

        with mock.patch("core.url_handoff.default_adb.shell") as m_shell:
            ok, _msg = push_url_to_phone("emulator-5554", "javascript:alert(1)")
            self.assertFalse(ok)
            m_shell.assert_not_called()


class TestScrcpyV3Args(unittest.TestCase):
    def test_borderless_audio_and_vd_flags(self):
        SessionManager = _import_window_manager()

        cmd_mirror, _ = SessionManager.build_scrcpy_args(
            device_id="DEV1",
            mode="mirror",
            audio=True,
            audio_source="output",
            borderless=True,
        )
        self.assertIn("--window-borderless", cmd_mirror)
        self.assertIn("--audio-source=output", cmd_mirror)
        self.assertNotIn("--no-audio", cmd_mirror)
        self.assertNotIn("--no-vd-destroy-content", cmd_mirror)

        cmd_vd, _ = SessionManager.build_scrcpy_args(
            device_id="DEV1",
            mode="virtual_display",
            audio=False,
            borderless=False,
            new_display="720x1600",
            target_app="com.tencent.mm",
            app_name="微信",
            no_vd_destroy_content=True,
        )
        self.assertNotIn("--window-borderless", cmd_vd)
        self.assertIn("--no-audio", cmd_vd)
        self.assertNotIn("--audio-source=output", cmd_vd)
        self.assertIn("--no-vd-destroy-content", cmd_vd)
        self.assertIn("--new-display=720x1600", cmd_vd)
        self.assertIn("--start-app=+com.tencent.mm", cmd_vd)


class TestV3ArchitectureAndCleanliness(unittest.TestCase):
    _V3_FILES = [
        "core/otp_extractor.py",
        "core/url_handoff.py",
        "core/window_manager.py",
        "core/notification_worker.py",
        "core/clipboard_sync.py",
        "ui/theme_tokens.py",
        "ui/command_palette.py",
        "ui/virtual_gallery.py",
        "ui/fluent_file_explorer.py",
        "ui/tray_and_chrome.py",
        "ui/fluent_main_window.py",
    ]
    _EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")

    def test_zero_emoji_in_v3_files(self):
        for rel in self._V3_FILES:
            text = (ROOT / rel).read_text(encoding="utf-8")
            m = self._EMOJI_RE.search(text)
            self.assertIsNone(m, f"Unexpected emoji found in {rel}: {m.group(0) if m else ''}")

    def test_borderless_overhaul_and_v3_wiring_in_source(self):
        explorer_src = (ROOT / "ui/fluent_file_explorer.py").read_text(encoding="utf-8")
        self.assertIn("class FileExplorerWidget(QWidget):", explorer_src)
        self.assertIn("ChipBar", explorer_src)

        main_src = (ROOT / "ui/fluent_main_window.py").read_text(encoding="utf-8")
        for token in (
            "AmbientBackdropWidget",
            "HairlineDivider",
            "CommandPaletteDialog",
            "OtpClipboardGuard",
            "RegisterHotKey",
            "UnregisterHotKey",
            "remote_url_detected",
            "borderless_mirror",
            "otp_auto_copy",
            "url_handoff",
            "toggle_focus_mode",
        ):
            self.assertIn(token, main_src, f"Missing V3 integration token in fluent_main_window.py: {token}")


if __name__ == "__main__":
    unittest.main()
