"""
AirLink Pro V3 — 本地轻量 JSON-HTTP 桥接服务（零外部依赖，仅用 Python 标准库）。
用于在 Tauri 2 跨平台前端渐进迁移阶段，直接复用现有 core/*.py（设备/镜头枚举、URL 双向瞬移、
OTP 提取、无边框取景窗/虚拟摄像头、偏好设置持久化），默认监听 127.0.0.1:27189。
"""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Tuple

from core.app_paths import atomic_write_json, get_logger, get_settings_path
from core.otp_extractor import extract_otp, is_redacted_otp_notification
from core.url_handoff import extract_safe_url, open_url_on_pc, push_url_to_phone
from core.webcam_bridge import (
    WebcamBridgeController,
    check_android_uvc_support,
    list_device_cameras,
    probe_virtual_cam_environment,
)

_log = get_logger("api_bridge")
_DEFAULT_PORT = int(os.environ.get("AIRLINK_BRIDGE_PORT", "27189"))
_webcam_controller = WebcamBridgeController()

_DEFAULT_SETTINGS: Dict[str, Any] = {
    "new_display": "720x1600",
    "max_fps": 60,
    "bitrate": "16M",
    "keyboard_mode": "uhid",
    "stay_awake": True,
    "audio": True,
    "always_on_top": True,
    "notifications": True,
    "borderless_mirror": True,
    "otp_auto_copy": True,
    "url_handoff": True,
}


def load_bridge_settings() -> Dict[str, Any]:
    path = get_settings_path()
    merged = dict(_DEFAULT_SETTINGS)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                merged.update(data)
        except Exception as e:
            _log.warning("Failed to load settings in api_bridge: %s", e)
    return merged


def save_bridge_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    current = load_bridge_settings()
    for k in _DEFAULT_SETTINGS:
        if k in payload:
            current[k] = payload[k]
    current["schema_version"] = 1
    atomic_write_json(get_settings_path(), current)
    return current


def handle_api_request(method: str, path: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    """纯函数式路由分发器，便于单元测试直接调用而无需绑定端口。"""
    if method == "GET" and path == "/api/health":
        return 200, {"ok": True, "service": "airlink-api-bridge", "version": "3.0.0"}

    if method == "GET" and path == "/api/settings":
        return 200, {"ok": True, "settings": load_bridge_settings()}

    if method == "POST" and path == "/api/settings":
        saved = save_bridge_settings(body)
        return 200, {"ok": True, "settings": saved}

    if method == "GET" and path == "/api/webcam/env":
        return 200, {"ok": True, "env": probe_virtual_cam_environment()}

    if method == "POST" and path == "/api/webcam/cameras":
        dev_id = str(body.get("device_id", ""))
        cams, msg = list_device_cameras(dev_id)
        uvc = check_android_uvc_support(dev_id) if dev_id else {"supported": False, "summary": "未连接设备"}
        return 200, {
            "ok": True,
            "message": msg,
            "uvc": uvc,
            "cameras": [
                {
                    "camera_id": c.camera_id,
                    "facing": c.facing,
                    "max_size": c.max_size,
                    "fps_list": c.fps_list,
                    "display_name": c.display_name,
                }
                for c in cams
            ],
        }

    if method == "POST" and path == "/api/webcam/start":
        mode = str(body.get("mode", "preview"))
        dev_id = str(body.get("device_id", ""))
        cam_id = str(body.get("camera_id", "back"))
        size = str(body.get("camera_size", "1920x1080"))
        fps = int(body.get("camera_fps", 30))
        ori = str(body.get("orientation", "0"))
        if mode == "virtual_cam":
            ok, msg = _webcam_controller.start_virtual_camera(dev_id, cam_id, size, fps, ori)
        else:
            ok, msg = _webcam_controller.start_preview(
                device_id=dev_id,
                camera_id=cam_id,
                camera_size=size,
                camera_fps=fps,
                orientation=ori,
                mic_audio=bool(body.get("mic_audio", False)),
                borderless=bool(body.get("borderless", True)),
                always_on_top=bool(body.get("always_on_top", True)),
            )
        return (200 if ok else 400), {"ok": ok, "message": msg}

    if method == "POST" and path == "/api/webcam/stop":
        _webcam_controller.stop()
        return 200, {"ok": True, "message": "已停止手机摄像头"}

    if method == "POST" and path == "/api/url/push":
        dev_id = str(body.get("device_id", ""))
        url = str(body.get("url", ""))
        ok, msg = push_url_to_phone(dev_id, url)
        return (200 if ok else 400), {"ok": ok, "message": msg, "safe_url": extract_safe_url(url)}

    if method == "POST" and path == "/api/url/open-pc":
        url = str(body.get("url", ""))
        ok = open_url_on_pc(url)
        return (200 if ok else 400), {"ok": ok}

    if method == "POST" and path == "/api/otp/parse":
        title = str(body.get("title", ""))
        text = str(body.get("text", ""))
        return 200, {
            "ok": True,
            "otp_code": extract_otp(title, text),
            "otp_redacted": is_redacted_otp_notification(title, text),
        }

    return 404, {"ok": False, "error": f"Unknown endpoint: {method} {path}"}


class _BridgeHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        _log.debug(format, *args)

    def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "http://localhost:1420")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        self._send_json(200, {"ok": True})

    def do_GET(self) -> None:
        code, data = handle_api_request("GET", self.path.split("?")[0], {})
        self._send_json(code, data)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or 0)
        body: Dict[str, Any] = {}
        if 0 < length <= 1_048_576:
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                self._send_json(400, {"ok": False, "error": "Invalid JSON body"})
                return
        code, data = handle_api_request("POST", self.path.split("?")[0], body)
        self._send_json(code, data)


def run_bridge_server(host: str = "127.0.0.1", port: int = _DEFAULT_PORT) -> None:
    server = ThreadingHTTPServer((host, port), _BridgeHandler)
    _log.info("AirLink API Bridge listening on http://%s:%d", host, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _webcam_controller.stop()
        server.server_close()


if __name__ == "__main__":
    run_bridge_server()
