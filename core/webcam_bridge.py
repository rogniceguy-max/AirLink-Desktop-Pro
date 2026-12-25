"""
AirLink Pro V3 — 手机变电脑摄像头（零手机端常驻 APK 技术原型与引擎）。
- 复用内置 bin/scrcpy.exe 与 bin/scrcpy-server，通过 ADB 枚举手机前后置镜头、分辨率与帧率。
- 模式 1（无边框取景窗，免驱动即用）：直接以 --video-source=camera 启动无边框置顶窗口，可选麦克风回传。
- 模式 2（系统虚拟摄像头推流）：独立拉起 scrcpy-server 输出 Annex-B 原始 H.264 码流经 ADB TCP 转发，
  使用 PyAV (av) 实时解码并送入 pyvirtualcam（OBS Virtual Camera / Unity Capture / v4l2loopback），
  直接供会议软件、直播工具与浏览器调用。
- 附带 Android 14+ 原生 USB UVC 摄像头能力检测。
"""

import os
import re
import secrets
import socket
import subprocess
import threading
import time
import zipfile
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import sys
from core.adb_protocol import default_adb
from core.app_paths import get_logger

_log = get_logger("webcam_bridge")

_BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ADB_BIN = os.path.join(_BASE_DIR, "bin", "adb.exe")
SCRCPY_BIN = os.path.join(_BASE_DIR, "bin", "scrcpy.exe")
SCRCPY_SERVER_BIN = os.path.join(_BASE_DIR, "bin", "scrcpy-server")
REMOTE_SERVER_PATH = "/data/local/tmp/airlink-scrcpy-server.jar"

_CAMERA_LINE_RE = re.compile(
    r"--camera-id=(\S+)\s*\(\s*([^,)]+)\s*(?:,\s*(\d+x\d+))?(?:,\s*fps=\[([^\]]*)\])?\s*\)",
    re.IGNORECASE,
)

_FACING_LABELS = {
    "back": "后置镜头",
    "front": "前置镜头",
    "external": "外接镜头",
}

_ORIENTATION_FLAGS = {
    "0": None,
    "90": "90",
    "180": "180",
    "270": "270",
    "flip0": "flip0",
    "flip90": "flip90",
    "flip180": "flip180",
    "flip270": "flip270",
}


@dataclass
class CameraInfo:
    camera_id: str
    facing: str
    max_size: str = ""
    fps_list: List[int] = field(default_factory=list)

    @property
    def display_name(self) -> str:
        cn_facing = _FACING_LABELS.get(self.facing.lower(), self.facing or "摄像头")
        size_part = f" · {self.max_size}" if self.max_size else ""
        if self.camera_id in ("back", "front"):
            return f"{cn_facing} (默认{size_part})"
        return f"{cn_facing} ID {self.camera_id}{size_part}"


def detect_scrcpy_server_version(server_path: str = SCRCPY_SERVER_BIN, default: str = "4.1") -> str:
    """从内置 scrcpy-server 的 classes.dex 动态读取精确版本号，确保握手零失配。"""
    if not server_path or not os.path.exists(server_path):
        return default
    try:
        with zipfile.ZipFile(server_path, "r") as zf:
            dex = zf.read("classes.dex")
        m = re.search(rb"The server version \(([0-9]+(?:\.[0-9]+)+)\) does not match", dex)
        if m:
            return m.group(1).decode("ascii", errors="ignore")
    except Exception as e:
        _log.debug("Failed to detect scrcpy-server version: %s", e)
    return default


def parse_scrcpy_cameras(output: str) -> List[CameraInfo]:
    """解析 `scrcpy --list-cameras` 输出为结构化摄像头列表。"""
    cameras: List[CameraInfo] = []
    seen = set()
    for line in (output or "").splitlines():
        m = _CAMERA_LINE_RE.search(line)
        if not m:
            continue
        cam_id = m.group(1).strip()
        if cam_id in seen:
            continue
        seen.add(cam_id)
        facing = (m.group(2) or "unknown").strip().lower()
        max_size = (m.group(3) or "").strip()
        fps_raw = (m.group(4) or "").strip()
        fps_list: List[int] = []
        if fps_raw:
            for token in fps_raw.split(","):
                token = token.strip()
                if token.isdigit():
                    fps_list.append(int(token))
        cameras.append(CameraInfo(camera_id=cam_id, facing=facing, max_size=max_size, fps_list=fps_list))
    return cameras


def default_camera_presets() -> List[CameraInfo]:
    return [
        CameraInfo(camera_id="back", facing="back", max_size="1920x1080", fps_list=[30, 60]),
        CameraInfo(camera_id="front", facing="front", max_size="1280x720", fps_list=[30]),
    ]


def list_device_cameras(device_id: str, timeout: float = 8.0) -> Tuple[List[CameraInfo], str]:
    """通过 scrcpy --list-cameras 枚举设备可用摄像头；失败时安全回退到前后置默认项。"""
    if not device_id:
        return default_camera_presets(), "未连接设备"
    if not os.path.exists(SCRCPY_BIN):
        return default_camera_presets(), "未找到内置 scrcpy 组件，已使用默认镜头预设"

    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            [SCRCPY_BIN, "-s", device_id, "--list-cameras"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
        cams = parse_scrcpy_cameras(combined)
        if cams:
            return cams, f"已检测到 {len(cams)} 颗可用镜头"
        return default_camera_presets(), "未解析到详细镜头列表（需 Android 12+），已使用默认前后置预设"
    except subprocess.TimeoutExpired:
        return default_camera_presets(), "枚举镜头超时，已回退默认前后置预设"
    except Exception as e:
        return default_camera_presets(), f"枚举镜头失败: {e}"


def check_android_uvc_support(device_id: str) -> Dict[str, object]:
    """检测设备是否具备 Android 14+ 原生 USB UVC 摄像头内核条件。"""
    if not device_id:
        return {"supported": False, "android_version": "", "summary": "未连接设备"}
    try:
        ver_raw = default_adb.shell(device_id, "getprop ro.build.version.release", timeout=3.0).strip()
        major = 0
        m = re.match(r"(\d+)", ver_raw)
        if m:
            major = int(m.group(1))
        uvc_cfg = default_adb.shell(
            device_id,
            "zcat /proc/config.gz 2>/dev/null | grep CONFIG_USB_CONFIGFS_F_UVC",
            timeout=3.5,
        ).strip()
        has_uvc = "CONFIG_USB_CONFIGFS_F_UVC=y" in uvc_cfg or "CONFIG_USB_CONFIGFS_F_UVC=m" in uvc_cfg
        if major >= 14 and has_uvc:
            return {
                "supported": True,
                "android_version": ver_raw,
                "summary": f"Android {ver_raw} 内核已开启 UVC，有线连接时亦可在手机 USB 模式选择「网络摄像头」",
            }
        if major >= 14:
            return {
                "supported": False,
                "android_version": ver_raw,
                "summary": f"Android {ver_raw}（未检测到内核 UVC 开关，推荐使用 AirLink 无线/有线摄像头流）",
            }
        return {
            "supported": False,
            "android_version": ver_raw,
            "summary": f"Android {ver_raw or '未知'}（原生 USB UVC 需 Android 14+，当前直接使用 AirLink 摄像头流）",
        }
    except Exception as e:
        return {"supported": False, "android_version": "", "summary": f"UVC 能力检测跳过: {e}"}


def probe_virtual_cam_environment() -> Dict[str, object]:
    """检测系统级虚拟摄像头推流所需的 Python 依赖（PyAV 与 pyvirtualcam）。"""
    missing: List[str] = []
    for mod_name in ("av", "pyvirtualcam", "numpy"):
        try:
            __import__(mod_name)
        except ImportError:
            missing.append(mod_name)

    if missing:
        return {
            "ready": False,
            "missing": missing,
            "summary": f"缺少虚拟摄像头可选依赖: {', '.join(missing)}（可先使用无边框取景窗，或运行 pip install {' '.join(missing)}）",
        }
    return {
        "ready": True,
        "missing": [],
        "summary": "系统虚拟摄像头推流依赖已就绪（需本机已安装 OBS Virtual Camera 或 Unity Capture 驱动）",
    }


def build_camera_preview_args(
    device_id: str,
    camera_id: str = "back",
    camera_size: str = "1920x1080",
    camera_fps: int = 30,
    orientation: str = "0",
    bitrate: str = "12M",
    mic_audio: bool = False,
    borderless: bool = True,
    always_on_top: bool = True,
    scrcpy_bin: str = SCRCPY_BIN,
) -> Tuple[List[str], str]:
    """构造模式 1（无边框独立摄像头取景窗）的 scrcpy 命令行参数。"""
    args = [scrcpy_bin]
    if device_id:
        args.extend(["-s", device_id])

    args.append("--video-source=camera")
    if camera_id in ("back", "front", "external"):
        args.append(f"--camera-facing={camera_id}")
    elif camera_id:
        args.append(f"--camera-id={camera_id}")

    if camera_size and camera_size != "auto":
        args.append(f"--camera-size={camera_size}")
    if camera_fps and int(camera_fps) > 0:
        args.append(f"--camera-fps={int(camera_fps)}")

    orient_val = _ORIENTATION_FLAGS.get(orientation)
    if orient_val:
        args.append(f"--capture-orientation={orient_val}")

    if bitrate:
        args.extend(["--video-bit-rate", bitrate])

    if mic_audio:
        args.append("--audio-source=mic")
    else:
        args.append("--no-audio")

    if always_on_top:
        args.append("--always-on-top")
    if borderless:
        args.append("--window-borderless")

    args.append("--render-driver=direct3d11")
    title = f"AirLink 摄像头 [{camera_id}]"
    args.append(f"--window-title={title}")
    return args, title


def build_standalone_server_cmd(
    server_version: str,
    scid_hex: str,
    camera_id: str = "back",
    camera_size: str = "1920x1080",
    camera_fps: int = 30,
    bitrate_bps: int = 8_000_000,
    orientation: str = "0",
) -> str:
    """构造模式 2 独立 scrcpy-server 原始 Annex-B H.264 摄像头推流命令。"""
    kv_args = [
        f"scid={scid_hex}",
        "log_level=info",
        "video_source=camera",
        "video_codec=h264",
        f"video_bit_rate={int(bitrate_bps)}",
        "audio=false",
        "control=false",
        "tunnel_forward=true",
        "raw_stream=true",
    ]
    if camera_id in ("back", "front", "external"):
        kv_args.append(f"camera_facing={camera_id}")
    elif camera_id:
        kv_args.append(f"camera_id={camera_id}")
    if camera_size and camera_size != "auto":
        kv_args.append(f"camera_size={camera_size}")
    if camera_fps and int(camera_fps) > 0:
        kv_args.append(f"camera_fps={int(camera_fps)}")
    orient_val = _ORIENTATION_FLAGS.get(orientation)
    if orient_val:
        kv_args.append(f"capture_orientation={orient_val}")

    return (
        f"CLASSPATH={REMOTE_SERVER_PATH} "
        f"app_process / com.genymobile.scrcpy.Server {server_version} "
        + " ".join(kv_args)
    )


def _find_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class WebcamBridgeController:
    """
    手机摄像头双模式控制器（不直接绑定 Qt 控件，便于单元测试与 UI 回调解耦）：
    - start_preview(): 零依赖无边框取景窗
    - start_virtual_camera(): 独立 scrcpy-server -> PyAV H.264 解码 -> pyvirtualcam 虚拟摄像头
    """

    def __init__(
        self,
        on_state_changed: Optional[Callable[[bool, str], None]] = None,
        on_stats: Optional[Callable[[str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ):
        self._on_state_changed = on_state_changed
        self._on_stats = on_stats
        self._on_error = on_error
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._running = False
        self._mode = ""
        self._preview_proc: Optional[subprocess.Popen] = None
        self._server_proc: Optional[subprocess.Popen] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._forwarded_port: Optional[int] = None
        self._forwarded_device: str = ""

    @property
    def is_running(self) -> bool:
        return self._running

    def _emit_state(self, running: bool, label: str) -> None:
        self._running = running
        if self._on_state_changed:
            try:
                self._on_state_changed(running, label)
            except Exception:
                pass

    def _emit_stats(self, text: str) -> None:
        if self._on_stats:
            try:
                self._on_stats(text)
            except Exception:
                pass

    def _emit_error(self, msg: str) -> None:
        if self._on_error:
            try:
                self._on_error(msg)
            except Exception:
                pass

    def start_preview(
        self,
        device_id: str,
        camera_id: str = "back",
        camera_size: str = "1920x1080",
        camera_fps: int = 30,
        orientation: str = "0",
        mic_audio: bool = False,
        borderless: bool = True,
        always_on_top: bool = True,
    ) -> Tuple[bool, str]:
        self.stop()
        if not device_id:
            return False, "请先连接一台 Android 设备"
        if not os.path.exists(SCRCPY_BIN):
            return False, "未找到内置 scrcpy.exe 组件"

        args, title = build_camera_preview_args(
            device_id=device_id,
            camera_id=camera_id,
            camera_size=camera_size,
            camera_fps=camera_fps,
            orientation=orientation,
            mic_audio=mic_audio,
            borderless=borderless,
            always_on_top=always_on_top,
        )
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            proc = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
            )
        except Exception as e:
            return False, f"启动摄像头取景窗失败: {e}"

        self._stop_event.clear()
        self._preview_proc = proc
        self._mode = "preview"
        self._emit_state(True, f"取景窗运行中 · {camera_size} @ {camera_fps} FPS")
        self._emit_stats(f"已启动 {title}")

        def _watch():
            proc.wait()
            if not self._stop_event.is_set():
                err_txt = ""
                try:
                    if proc.stderr:
                        err_txt = proc.stderr.read().decode("utf-8", errors="ignore").strip()
                except Exception:
                    pass
                self._preview_proc = None
                self._emit_state(False, "未启动")
                if proc.returncode not in (0, None) and err_txt:
                    self._emit_error(err_txt.splitlines()[-1][:140])

        t = threading.Thread(target=_watch, name="webcam-preview-watch", daemon=True)
        self._worker_thread = t
        t.start()
        return True, f"已启动无边框摄像头取景窗 ({camera_size} @ {camera_fps} FPS)"

    def start_virtual_camera(
        self,
        device_id: str,
        camera_id: str = "back",
        camera_size: str = "1920x1080",
        camera_fps: int = 30,
        orientation: str = "0",
    ) -> Tuple[bool, str]:
        self.stop()
        if not device_id:
            return False, "请先连接一台 Android 设备"

        env = probe_virtual_cam_environment()
        if not env["ready"]:
            return False, str(env["summary"])

        if not os.path.exists(SCRCPY_SERVER_BIN) or not os.path.exists(ADB_BIN):
            return False, "缺少内置 adb.exe 或 scrcpy-server 组件"

        self._stop_event.clear()
        self._mode = "virtual_cam"
        self._emit_state(True, "正在建立虚拟摄像头通道...")

        t = threading.Thread(
            target=self._run_virtual_cam_loop,
            args=(device_id, camera_id, camera_size, camera_fps, orientation),
            name="webcam-vcam-loop",
            daemon=True,
        )
        self._worker_thread = t
        t.start()
        return True, "正在启动系统虚拟摄像头推流..."

    def _run_virtual_cam_loop(
        self,
        device_id: str,
        camera_id: str,
        camera_size: str,
        camera_fps: int,
        orientation: str,
    ) -> None:
        import av
        import pyvirtualcam

        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        scid_hex = secrets.token_hex(4)
        local_port = _find_free_local_port()
        sock: Optional[socket.socket] = None
        vcam = None

        try:
            # 1. 推送内置 scrcpy-server 到手机临时目录
            push = subprocess.run(
                [ADB_BIN, "-s", device_id, "push", SCRCPY_SERVER_BIN, REMOTE_SERVER_PATH],
                capture_output=True,
                text=True,
                timeout=10.0,
                creationflags=creationflags,
            )
            if push.returncode != 0:
                raise RuntimeError(f"推送 scrcpy-server 失败: {push.stderr.strip()}")

            # 2. 建立本地 TCP -> 手机 localabstract:scrcpy_<scid> 转发
            fwd = subprocess.run(
                [ADB_BIN, "-s", device_id, "forward", f"tcp:{local_port}", f"localabstract:scrcpy_{scid_hex}"],
                capture_output=True,
                text=True,
                timeout=5.0,
                creationflags=creationflags,
            )
            if fwd.returncode != 0:
                raise RuntimeError(f"建立 ADB 端口转发失败: {fwd.stderr.strip()}")
            self._forwarded_port = local_port
            self._forwarded_device = device_id

            # 3. 启动独立 scrcpy-server 输出原始 H.264 Annex-B 摄像头流
            server_ver = detect_scrcpy_server_version(SCRCPY_SERVER_BIN)
            remote_cmd = build_standalone_server_cmd(
                server_version=server_ver,
                scid_hex=scid_hex,
                camera_id=camera_id,
                camera_size=camera_size,
                camera_fps=camera_fps,
                orientation=orientation,
            )
            self._server_proc = subprocess.Popen(
                [ADB_BIN, "-s", device_id, "shell", remote_cmd],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
            )

            # 4. 等待手机端抽象套接字就绪并连接
            deadline = time.monotonic() + 6.0
            while not self._stop_event.is_set() and time.monotonic() < deadline:
                if self._server_proc.poll() is not None:
                    err = ""
                    if self._server_proc.stderr:
                        err = self._server_proc.stderr.read().decode("utf-8", errors="ignore").strip()
                    raise RuntimeError(f"手机摄像头服务端提前退出: {err[-160:]}")
                try:
                    s = socket.create_connection(("127.0.0.1", local_port), timeout=1.0)
                    s.settimeout(2.0)
                    sock = s
                    break
                except OSError:
                    time.sleep(0.12)

            if sock is None:
                raise RuntimeError("连接手机摄像头视频流超时，请确认设备已解锁且为 Android 12+")

            # 5. 使用 PyAV 实时解码 Annex-B H.264 帧并推送至虚拟摄像头
            codec = av.CodecContext.create("h264", "r")
            frames_in_window = 0
            last_stat_ts = time.monotonic()

            while not self._stop_event.is_set():
                try:
                    chunk = sock.recv(65536)
                except socket.timeout:
                    continue
                if not chunk:
                    break

                for packet in codec.parse(chunk):
                    for frame in codec.decode(packet):
                        rgb = frame.to_ndarray(format="rgb24")
                        h, w = rgb.shape[0], rgb.shape[1]
                        if vcam is None:
                            vcam = pyvirtualcam.Camera(
                                width=w,
                                height=h,
                                fps=max(15, int(camera_fps)),
                                fmt=pyvirtualcam.PixelFormat.RGB,
                            )
                            self._emit_state(True, f"虚拟摄像头已上线 · {vcam.device}")
                            self._emit_stats(f"{w}x{h} @ {camera_fps} FPS -> {vcam.device}")
                        if rgb.shape[1] != vcam.width or rgb.shape[0] != vcam.height:
                            rgb = frame.reformat(width=vcam.width, height=vcam.height, format="rgb24").to_ndarray()
                        vcam.send(rgb)
                        frames_in_window += 1

                        now = time.monotonic()
                        if now - last_stat_ts >= 1.5:
                            real_fps = frames_in_window / max(0.01, now - last_stat_ts)
                            self._emit_stats(f"{vcam.width}x{vcam.height} · 实时 {real_fps:.1f} FPS · {vcam.device}")
                            frames_in_window = 0
                            last_stat_ts = now
        except Exception as e:
            if not self._stop_event.is_set():
                _log.warning("Virtual webcam pipeline stopped with error: %s", e)
                self._emit_error(str(e))
        finally:
            if vcam is not None:
                try:
                    vcam.close()
                except Exception:
                    pass
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
            self._cleanup_processes_and_forward()
            self._emit_state(False, "未启动")

    def _cleanup_processes_and_forward(self) -> None:
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        for attr in ("_preview_proc", "_server_proc"):
            proc = getattr(self, attr, None)
            setattr(self, attr, None)
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass

        if self._forwarded_port and self._forwarded_device and os.path.exists(ADB_BIN):
            port = self._forwarded_port
            dev = self._forwarded_device
            self._forwarded_port = None
            self._forwarded_device = ""
            try:
                subprocess.run(
                    [ADB_BIN, "-s", dev, "forward", "--remove", f"tcp:{port}"],
                    capture_output=True,
                    timeout=3.0,
                    creationflags=creationflags,
                )
            except Exception:
                pass

    def stop(self) -> None:
        self._stop_event.set()
        self._cleanup_processes_and_forward()
        t = self._worker_thread
        self._worker_thread = None
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.5)
        self._emit_state(False, "未启动")
