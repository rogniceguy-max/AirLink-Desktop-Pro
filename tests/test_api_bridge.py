"""
AirLink Pro V3 — Tauri 2 本地 Python JSON-HTTP 桥接服务单元测试。
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.api_bridge import handle_api_request


class TestApiBridge(unittest.TestCase):
    def test_health_and_settings_roundtrip(self):
        code, data = handle_api_request("GET", "/api/health", {})
        self.assertEqual(code, 200)
        self.assertTrue(data["ok"])

        code, saved = handle_api_request("POST", "/api/settings", {"max_fps": 120, "borderless_mirror": True})
        self.assertEqual(code, 200)
        self.assertEqual(saved["settings"]["max_fps"], 120)

        code, loaded = handle_api_request("GET", "/api/settings", {})
        self.assertEqual(code, 200)
        self.assertEqual(loaded["settings"]["max_fps"], 120)

    def test_otp_parse_and_url_validation(self):
        code, res = handle_api_request("POST", "/api/otp/parse", {"title": "登录", "text": "您的验证码是 904812"})
        self.assertEqual(code, 200)
        self.assertEqual(res["otp_code"], "904812")
        self.assertFalse(res["otp_redacted"])

        code, res = handle_api_request("POST", "/api/url/push", {"device_id": "DEV1", "url": "javascript:alert(1)"})
        self.assertEqual(code, 400)
        self.assertFalse(res["ok"])

    def test_webcam_env_and_404(self):
        code, res = handle_api_request("GET", "/api/webcam/env", {})
        self.assertEqual(code, 200)
        self.assertIn("env", res)

        code, res = handle_api_request("GET", "/api/nonexistent", {})
        self.assertEqual(code, 404)
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()
