"""
AirLink Pro V3 — 手机变电脑摄像头技术原型单元测试。
覆盖 scrcpy-server 版本自动探测、镜头枚举解析、取景窗参数构造、独立 H.264 推流命令构造、
Android 14+ 原生 USB UVC 能力检测，以及零 Emoji 与主窗口集成检查。
"""

import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.webcam_bridge import (
    SCRCPY_SERVER_BIN,
    build_camera_preview_args,
    build_standalone_server_cmd,
    check_android_uvc_support,
    detect_scrcpy_server_version,
    parse_scrcpy_cameras,
    probe_virtual_cam_environment,
)


class TestWebcamBridge(unittest.TestCase):
    def test_detect_bundled_scrcpy_server_version(self):
        ver = detect_scrcpy_server_version(SCRCPY_SERVER_BIN)
        self.assertEqual(ver, "4.1")

    def test_parse_scrcpy_cameras(self):
        sample = """
        [server] INFO: List of cameras:
            --camera-id=0    (back, 4000x3000, fps=[15, 24, 30, 60])
            --camera-id=1    (front, 2560x1920, fps=[15, 30])
            --camera-id=2    (back, 3264x2448, fps=[30])
        """
        cams = parse_scrcpy_cameras(sample)
        self.assertEqual(len(cams), 3)
        self.assertEqual(cams[0].camera_id, "0")
        self.assertEqual(cams[0].facing, "back")
        self.assertEqual(cams[0].max_size, "4000x3000")
        self.assertEqual(cams[0].fps_list, [15, 24, 30, 60])
        self.assertIn("后置镜头 ID 0", cams[0].display_name)
        self.assertEqual(cams[1].facing, "front")
        self.assertIn("前置镜头 ID 1", cams[1].display_name)

    def test_build_camera_preview_args(self):
        args, title = build_camera_preview_args(
            device_id="DEV123",
            camera_id="0",
            camera_size="1920x1080",
            camera_fps=60,
            orientation="flip0",
            mic_audio=True,
            borderless=True,
            always_on_top=True,
            scrcpy_bin="scrcpy.exe",
        )
        self.assertIn("--video-source=camera", args)
        self.assertIn("--camera-id=0", args)
        self.assertIn("--camera-size=1920x1080", args)
        self.assertIn("--camera-fps=60", args)
        self.assertIn("--capture-orientation=flip0", args)
        self.assertIn("--audio-source=mic", args)
        self.assertIn("--window-borderless", args)
        self.assertIn("--always-on-top", args)
        self.assertIn("AirLink 摄像头", title)

        args_facing, _ = build_camera_preview_args(
            device_id="DEV123",
            camera_id="back",
            camera_size="auto",
            camera_fps=30,
            orientation="0",
            mic_audio=False,
            borderless=False,
            always_on_top=False,
            scrcpy_bin="scrcpy.exe",
        )
        self.assertIn("--camera-facing=back", args_facing)
        self.assertIn("--no-audio", args_facing)
        self.assertNotIn("--window-borderless", args_facing)
        self.assertNotIn("--always-on-top", args_facing)

    def test_build_standalone_server_cmd(self):
        cmd = build_standalone_server_cmd(
            server_version="4.1",
            scid_hex="1a2b3c4d",
            camera_id="0",
            camera_size="1920x1080",
            camera_fps=30,
            orientation="90",
        )
        self.assertIn("com.genymobile.scrcpy.Server 4.1", cmd)
        self.assertIn("scid=1a2b3c4d", cmd)
        self.assertIn("video_source=camera", cmd)
        self.assertIn("camera_id=0", cmd)
        self.assertIn("camera_size=1920x1080", cmd)
        self.assertIn("capture_orientation=90", cmd)
        self.assertIn("tunnel_forward=true", cmd)
        self.assertIn("raw_stream=true", cmd)

    def test_check_android_uvc_support(self):
        with mock.patch("core.webcam_bridge.default_adb.shell", side_effect=["14", "CONFIG_USB_CONFIGFS_F_UVC=y"]):
            res = check_android_uvc_support("DEV123")
            self.assertTrue(res["supported"])
            self.assertEqual(res["android_version"], "14")

        with mock.patch("core.webcam_bridge.default_adb.shell", side_effect=["13", "CONFIG_USB_CONFIGFS_F_UVC=y"]):
            res = check_android_uvc_support("DEV123")
            self.assertFalse(res["supported"])

    def test_probe_virtual_cam_environment_shape(self):
        env = probe_virtual_cam_environment()
        self.assertIn("ready", env)
        self.assertIn("missing", env)
        self.assertIn("summary", env)

    def test_zero_emoji_and_main_window_integration(self):
        emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
        for rel in ("core/webcam_bridge.py", "ui/webcam_interface.py"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIsNone(emoji_re.search(text), f"Emoji found in {rel}")

        main_src = (ROOT / "ui/fluent_main_window.py").read_text(encoding="utf-8")
        self.assertIn("WebcamInterface", main_src)
        self.assertIn("self.webcam_interface.update_device", main_src)
        self.assertIn("self.webcam_interface.stop_webcam()", main_src)
        palette_src = (ROOT / "ui/command_palette.py").read_text(encoding="utf-8")
        self.assertIn("open_webcam", palette_src)


if __name__ == "__main__":
    unittest.main()
