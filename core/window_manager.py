import ctypes
import os
import subprocess
import sys
import time
from typing import Dict, List, Optional, Tuple
from PyQt6.QtCore import QObject, pyqtSignal as Signal

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
SCRCPY_BIN = os.path.join(PROJECT_ROOT, "bin", "scrcpy.exe")
if not os.path.exists(SCRCPY_BIN):
    SCRCPY_BIN = "scrcpy"

_CREATION_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _focus_window_by_pid(pid: int) -> bool:
    """Bring an existing Windows SDL3/scrcpy top-level window for `pid` to the foreground."""
    if sys.platform != "win32" or not pid:
        return False
    try:
        user32 = ctypes.windll.user32
        found_hwnd = ctypes.c_void_p(0)

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _enum_cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            win_pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
            if win_pid.value == pid:
                found_hwnd.value = hwnd
                return False
            return True

        user32.EnumWindows(_enum_cb, 0)
        if found_hwnd.value:
            SW_RESTORE = 9
            user32.ShowWindow(found_hwnd.value, SW_RESTORE)
            user32.SetForegroundWindow(found_hwnd.value)
            return True
    except Exception:
        pass
    return False


class SessionManager(QObject):
    """
    Scrcpy 独立悬浮窗口生命周期管理（Phase 2 升级版）：
    - 保持独立原生 SDL3 悬浮窗口（避开跨进程 SetParent 线程锁死与混合 DPI 缩放陷阱）。
    - 自动防多开：重复点击已打开的应用或主屏时，直接前置激活已有窗口而非重复启动。
    - 虚拟显示标准化参数：`--no-vd-system-decorations` 与 `--display-ime-policy=local`。
    """

    session_started = Signal(str, str)  # session_id, title
    session_closed = Signal(str, int)   # session_id, exit_code
    log_message = Signal(str)

    def __init__(self):
        super().__init__()
        self.sessions: Dict[str, Dict] = {}

    def _prune_exited(self) -> None:
        for sid, s in list(self.sessions.items()):
            if s["proc"].poll() is not None:
                del self.sessions[sid]
                self.session_closed.emit(sid, s["proc"].returncode or 0)

    def active_virtual_display_count(self) -> int:
        self._prune_exited()
        return sum(1 for s in self.sessions.values() if s["mode"] in ("virtual_display", "desktop"))

    def find_existing_session(self, device_id: str, mode: str, target_app: str = "") -> Optional[Dict]:
        self._prune_exited()
        for s in self.sessions.values():
            if s["device_id"] == device_id and s["mode"] == mode and s.get("target_app", "") == target_app:
                return s
        return None

    def start_session(
        self,
        device_id: str,
        mode: str = "mirror",
        turn_screen_off: bool = True,
        stay_awake: bool = True,
        audio: bool = True,
        bitrate: str = "16M",
        max_fps: int = 60,
        new_display: str = "720x1600/320",
        target_app: str = "",
        app_name: str = "",
        always_on_top: bool = True,
        fullscreen: bool = False,
        keyboard_mode: str = "uhid",
    ) -> Optional[str]:
        # 防多开：若同设备同应用/同主屏已在运行，直接激活前置已有窗口
        existing = self.find_existing_session(device_id, mode, target_app)
        if existing:
            _focus_window_by_pid(existing["proc"].pid)
            self.log_message.emit(f"[激活] 已前置已有窗口: {existing['title']}")
            return existing["id"]

        args = [SCRCPY_BIN]

        if device_id:
            args.extend(["-s", device_id])

        if keyboard_mode == "uhid":
            args.append("--keyboard=uhid")
        else:
            args.extend(["--keyboard=sdk", "--prefer-text"])

        if turn_screen_off and mode == "mirror":
            args.append("--turn-screen-off")
        if stay_awake:
            args.append("--stay-awake")

        if not audio:
            args.append("--no-audio")

        if bitrate:
            args.extend(["--video-bit-rate", bitrate])
        if max_fps:
            args.extend(["--max-fps", str(max_fps)])

        if always_on_top:
            args.append("--always-on-top")
        if fullscreen:
            args.append("--fullscreen")

        args.append("--render-driver=direct3d11")

        if mode == "desktop":
            desktop_res = new_display if ("x" in new_display and "/" in new_display) else "1920x1080/240"
            args.append(f"--new-display={desktop_res}")
            args.append("--no-vd-system-decorations")
            args.append("--display-ime-policy=local")
            if target_app:
                args.append(f"--start-app=+{target_app}")
            title = f"AirLink 电脑桌面/平板协同 [{device_id}]"
        elif mode == "virtual_display":
            args.append(f"--new-display={new_display}")
            args.append("--no-vd-system-decorations")
            args.append("--display-ime-policy=local")
            if target_app:
                args.append(f"--start-app=+{target_app}")
            title = f"AirLink - {app_name or target_app or '副屏'}"
        else:
            if target_app:
                args.append(f"--start-app={target_app}")
            title = f"AirLink 主屏协同 [{device_id}]"

        args.append(f"--window-title={title}")

        session_id = f"session_{int(time.time() * 1000)}"

        try:
            self.log_message.emit(f"[启动] 执行指令: {' '.join(args)}")
            proc = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_CREATION_FLAGS,
            )

            self.sessions[session_id] = {
                "id": session_id,
                "device_id": device_id,
                "mode": mode,
                "title": title,
                "target_app": target_app,
                "app_name": app_name,
                "proc": proc,
                "start_time": time.time(),
            }

            self.session_started.emit(session_id, title)
            return session_id
        except Exception as e:
            self.log_message.emit(f"[错误] 启动协同窗口失败: {str(e)}")
            return None

    def stop_session(self, session_id: str):
        if session_id in self.sessions:
            sess = self.sessions[session_id]
            try:
                sess["proc"].terminate()
            except Exception:
                pass
            del self.sessions[session_id]
            self.session_closed.emit(session_id, 0)
            self.log_message.emit(f"[关闭] 窗口已退出: {sess['title']}")

    def stop_all(self):
        for sid in list(self.sessions.keys()):
            self.stop_session(sid)

    def get_active_sessions(self) -> List[Dict]:
        self._prune_exited()
        return list(self.sessions.values())
