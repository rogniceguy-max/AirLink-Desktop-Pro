import subprocess
import time
from typing import Dict, List, Optional
from PyQt6.QtCore import QObject, pyqtSignal as Signal

class SessionManager(QObject):
    session_started = Signal(str, str) # session_id, title
    session_closed = Signal(str, int)  # session_id, exit_code
    log_message = Signal(str)

    def __init__(self):
        super().__init__()
        self.sessions: Dict[str, Dict] = {}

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
        keyboard_mode: str = "uhid"
    ) -> Optional[str]:
        args = ["scrcpy"]

        if device_id:
            args.extend(["-s", device_id])

        # 键盘输入模式：UHID 内核物理硬件模式 (推荐) vs SDK 注入兼容模式
        if keyboard_mode == "uhid":
            args.append("--keyboard=uhid")
        else:
            args.extend(["--keyboard=sdk", "--prefer-text"])

        # Physical Screen Off & Stay Awake
        if turn_screen_off and mode == "mirror":
            args.append("--turn-screen-off")
        if stay_awake:
            args.append("--stay-awake")

        # Audio
        if not audio:
            args.append("--no-audio")

        # Bitrate & Max FPS
        if bitrate:
            args.extend(["--video-bit-rate", bitrate])
        if max_fps:
            args.extend(["--max-fps", str(max_fps)])

        # Window properties
        if always_on_top:
            args.append("--always-on-top")
        if fullscreen:
            args.append("--fullscreen")

        # Direct3D 11 GPU hardware rendering for ultra-low latency & zero lag
        args.append("--render-driver=direct3d11")

        # Titles and Display modes
        if mode == "desktop":
            desktop_res = new_display if ("x" in new_display and "/" in new_display) else "1920x1080/240"
            args.append(f"--new-display={desktop_res}")
            if target_app:
                args.append(f"--start-app=+{target_app}")
            title = f"AirLink 电脑桌面/平板协同 [{device_id}]"
        elif mode == "virtual_display":
            args.append(f"--new-display={new_display}")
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
            # Use DEVNULL to prevent OS pipe buffer deadlock from unread Scrcpy logs
            proc = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW
            )

            self.sessions[session_id] = {
                "id": session_id,
                "device_id": device_id,
                "mode": mode,
                "title": title,
                "target_app": target_app,
                "app_name": app_name,
                "proc": proc,
                "start_time": time.time()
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
        for sid, s in list(self.sessions.items()):
            if s["proc"].poll() is not None:
                del self.sessions[sid]
                self.session_closed.emit(sid, s["proc"].returncode or 0)
        return list(self.sessions.values())
