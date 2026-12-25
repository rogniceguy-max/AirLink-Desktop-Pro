import ctypes
import os
import subprocess
import threading
from core.app_paths import get_logger

_log = get_logger("window_manager")
import sys
import time
import uuid
from typing import Dict, List, Optional
from PyQt6.QtCore import QObject, QTimer, pyqtSignal as Signal

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
SCRCPY_BIN = os.path.join(PROJECT_ROOT, "bin", "scrcpy.exe")
if not os.path.exists(SCRCPY_BIN):
    SCRCPY_BIN = "scrcpy"

_CREATION_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _focus_window_by_pid(pid: int) -> bool:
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
    Scrcpy 独立悬浮窗口生命周期管理（性能加固版）：
    - 2s 轻量定时器自动回收已关闭的 scrcpy 进程，确保底部状态栏窗口计数实时准确。
    - `stop_session` 增加 `wait(1.5)` + `kill()` 兜底，消除孤儿/僵尸进程。
    - 使用 UUID 会话 ID，避免毫秒级并发冲突。
    """

    session_started = Signal(str, str)
    session_closed = Signal(str, int)
    log_message = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sessions: Dict[str, Dict] = {}
        self._prune_timer = QTimer(self)
        self._prune_timer.setInterval(2000)
        self._prune_timer.timeout.connect(self._prune_exited)

    def _prune_exited(self) -> None:
        for sid, s in list(self.sessions.items()):
            if s["proc"].poll() is not None:
                del self.sessions[sid]
                self.session_closed.emit(sid, s["proc"].returncode or 0)
        if not self.sessions and self._prune_timer.isActive():
            self._prune_timer.stop()

    def active_virtual_display_count(self) -> int:
        self._prune_exited()
        return sum(1 for s in self.sessions.values() if s["mode"] in ("virtual_display", "desktop"))

    def find_existing_session(self, device_id: str, mode: str, target_app: str = "") -> Optional[Dict]:
        self._prune_exited()
        for s in self.sessions.values():
            if s["device_id"] == device_id and s["mode"] == mode and s.get("target_app", "") == target_app:
                return s
        return None

    @staticmethod
    def build_scrcpy_args(
        device_id: str,
        mode: str = "mirror",
        turn_screen_off: bool = True,
        stay_awake: bool = True,
        audio: bool = True,
        audio_source: str = "output",
        bitrate: str = "16M",
        max_fps: int = 60,
        new_display: str = "720x1600/320",
        target_app: str = "",
        app_name: str = "",
        always_on_top: bool = True,
        fullscreen: bool = False,
        borderless: bool = False,
        no_vd_destroy_content: bool = True,
        keyboard_mode: str = "uhid",
    ):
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

        if audio:
            if audio_source in ("output", "playback", "mic"):
                args.append(f"--audio-source={audio_source}")
        else:
            args.append("--no-audio")

        if bitrate:
            args.extend(["--video-bit-rate", bitrate])
        if max_fps:
            args.extend(["--max-fps", str(max_fps)])

        if always_on_top:
            args.append("--always-on-top")
        if fullscreen:
            args.append("--fullscreen")
        if borderless and not fullscreen:
            args.append("--window-borderless")

        args.append("--render-driver=direct3d11")

        if mode == "desktop":
            desktop_res = new_display if ("x" in new_display and "/" in new_display) else "1920x1080/240"
            args.append(f"--new-display={desktop_res}")
            args.append("--no-vd-system-decorations")
            args.append("--display-ime-policy=local")
            if no_vd_destroy_content:
                args.append("--no-vd-destroy-content")
            if target_app:
                args.append(f"--start-app=+{target_app}")
            title = f"AirLink 电脑桌面/平板协同 [{device_id}]"
        elif mode == "virtual_display":
            args.append(f"--new-display={new_display}")
            args.append("--no-vd-system-decorations")
            args.append("--display-ime-policy=local")
            if no_vd_destroy_content:
                args.append("--no-vd-destroy-content")
            if target_app:
                args.append(f"--start-app=+{target_app}")
            title = f"AirLink - {app_name or target_app or '副屏'}"
        else:
            if target_app:
                args.append(f"--start-app={target_app}")
            title = f"AirLink 主屏协同 [{device_id}]"

        args.append(f"--window-title={title}")
        return args, title

    def start_session(
        self,
        device_id: str,
        mode: str = "mirror",
        turn_screen_off: bool = True,
        stay_awake: bool = True,
        audio: bool = True,
        audio_source: str = "output",
        bitrate: str = "16M",
        max_fps: int = 60,
        new_display: str = "720x1600/320",
        target_app: str = "",
        app_name: str = "",
        always_on_top: bool = True,
        fullscreen: bool = False,
        borderless: bool = False,
        no_vd_destroy_content: bool = True,
        keyboard_mode: str = "uhid",
    ) -> Optional[str]:
        existing = self.find_existing_session(device_id, mode, target_app)
        if existing:
            _focus_window_by_pid(existing["proc"].pid)
            self.log_message.emit(f"[激活] 已前置已有窗口: {existing['title']}")
            return existing["id"]

        args, title = self.build_scrcpy_args(
            device_id=device_id,
            mode=mode,
            turn_screen_off=turn_screen_off,
            stay_awake=stay_awake,
            audio=audio,
            audio_source=audio_source,
            bitrate=bitrate,
            max_fps=max_fps,
            new_display=new_display,
            target_app=target_app,
            app_name=app_name,
            always_on_top=always_on_top,
            fullscreen=fullscreen,
            borderless=borderless,
            no_vd_destroy_content=no_vd_destroy_content,
            keyboard_mode=keyboard_mode,
        )
        session_id = f"session_{uuid.uuid4().hex[:8]}"

        try:
            self.log_message.emit(f"[启动] 执行指令: {' '.join(args)}")
            proc = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=_CREATION_FLAGS,
            )

            def _drain_stderr(p: subprocess.Popen, sid: str) -> None:
                pipe = p.stderr
                if pipe is None:
                    return
                try:
                    for raw_line in pipe:
                        line = raw_line.decode("utf-8", errors="ignore").strip()
                        if not line:
                            continue
                        if "ERROR:" in line or "WARN:" in line or "FATAL" in line:
                            _log.warning("scrcpy[%s]: %s", sid, line)
                            if "ERROR:" in line or "FATAL" in line:
                                self.log_message.emit(f"[scrcpy] {line}")
                        else:
                            _log.debug("scrcpy[%s]: %s", sid, line)
                except Exception:
                    pass
                finally:
                    try:
                        pipe.close()
                    except Exception:
                        pass

            threading.Thread(
                target=_drain_stderr,
                args=(proc, session_id),
                name=f"scrcpy-stderr-{session_id}",
                daemon=True,
            ).start()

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
            if not self._prune_timer.isActive():
                self._prune_timer.start()

            self.session_started.emit(session_id, title)
            return session_id
        except Exception as e:
            self.log_message.emit(f"[错误] 启动协同窗口失败: {str(e)}")
            return None

    def stop_session(self, session_id: str):
        sess = self.sessions.pop(session_id, None)
        if not sess:
            return
        proc = sess["proc"]
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.0)
        except Exception:
            pass
        if not self.sessions and self._prune_timer.isActive():
            self._prune_timer.stop()
        self.session_closed.emit(session_id, 0)
        self.log_message.emit(f"[关闭] 窗口已退出: {sess['title']}")

    def stop_all(self):
        for sid in list(self.sessions.keys()):
            self.stop_session(sid)

    def get_active_sessions(self) -> List[Dict]:
        self._prune_exited()
        return list(self.sessions.values())
