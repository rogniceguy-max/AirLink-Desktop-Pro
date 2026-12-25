import shlex
import threading
from PyQt6.QtCore import QObject, pyqtSignal as Signal
from PyQt6.QtWidgets import QApplication

from core.adb_protocol import default_adb
from core.daemon_client import default_daemon


class ClipboardSyncWorker(QObject):
    """
    双向无感剪贴板协同服务（Phase 1 升级版）：
    - PC -> 手机：基于 Windows 原生 `WM_CLIPBOARDUPDATE` 事件驱动；若常驻 `airlink-helper.dex`
      守护进程在线则走 `localabstract:airlink_daemon` 毫秒级写入，否则经由直连 ADB TCP
      调用 `cmd clipboard set-text`（Android 12+）后台异步下发，不阻塞 UI。
    - 手机 -> PC：当 `airlink-helper.dex` 可用时，长连 `CMD_CLIP_SUBSCRIBE` 接收
      `ClipboardManager.addPrimaryClipChangedListener` 事件推送（零轮询），并通过
      `_suppress_next_change` 严格抑制双向回环。
    """

    clipboard_synced = Signal(str, str)  # direction ('pc_to_phone' or 'phone_to_pc'), text_preview
    _remote_clipboard_arrived = Signal(str)

    def __init__(self, device_id: str = "", parent=None):
        super().__init__(parent)
        self.device_id = device_id
        self.last_text = ""
        self.enabled = True
        self.running = True
        self._suppress_next_change = False
        self._stop_event = threading.Event()
        self._sub_thread = None

        self._remote_clipboard_arrived.connect(self._apply_remote_clipboard)

        clip = QApplication.clipboard()
        if clip:
            clip.dataChanged.connect(self.on_clipboard_data_changed)

    def set_enabled(self, enabled: bool):
        self.enabled = enabled

    def update_device(self, device_id: str):
        if self.device_id != device_id:
            self.device_id = device_id
            self._restart_phone_subscriber()

    def start(self):
        self.running = True
        self._stop_event.clear()
        self._restart_phone_subscriber()

    def isRunning(self) -> bool:
        return self.running

    def terminate(self):
        self.stop()

    def wait(self, msecs: int = 100):
        if self._sub_thread and self._sub_thread.is_alive():
            self._sub_thread.join(timeout=max(0.1, msecs / 1000.0))

    def stop(self):
        self.running = False
        self._stop_event.set()

    def _restart_phone_subscriber(self):
        if not self.running or not self.device_id or not default_daemon.is_available():
            return
        self._stop_event.set()
        if self._sub_thread and self._sub_thread.is_alive():
            self._sub_thread.join(timeout=0.5)
        self._stop_event = threading.Event()
        serial = self.device_id
        stop_ev = self._stop_event

        def _loop():
            while not stop_ev.is_set() and self.running and self.device_id == serial:
                ok = default_daemon.subscribe_clipboard(
                    serial,
                    stop_ev,
                    lambda txt: self._remote_clipboard_arrived.emit(txt),
                )
                if not ok:
                    stop_ev.wait(3.0)

        self._sub_thread = threading.Thread(target=_loop, daemon=True, name="airlink-clip-sub")
        self._sub_thread.start()

    def _apply_remote_clipboard(self, text: str):
        if not self.enabled or not self.running or not text or text == self.last_text:
            return
        if len(text) >= 100000:
            return
        try:
            clip = QApplication.clipboard()
            if not clip:
                return
            self.last_text = text
            self._suppress_next_change = True
            clip.setText(text)
            self.clipboard_synced.emit("phone_to_pc", text[:30])
        except Exception:
            self._suppress_next_change = False

    def _push_text_to_phone(self, device_id: str, text: str):
        # 优先走常驻守护进程，未部署时回退直连 ADB TCP `cmd clipboard set-text`
        if default_daemon.is_available() and default_daemon.set_clipboard(device_id, text):
            return
        try:
            default_adb.shell(
                device_id,
                f"cmd clipboard set-text {shlex.quote(text)}",
                timeout=3.0,
            )
        except Exception:
            pass

    def on_clipboard_data_changed(self):
        if self._suppress_next_change:
            self._suppress_next_change = False
            return
        if not self.enabled or not self.device_id or not self.running:
            return

        try:
            clip = QApplication.clipboard()
            if not clip:
                return

            text = clip.text()
            if text and text != self.last_text and len(text) < 100000:
                self.last_text = text
                dev_id = self.device_id
                threading.Thread(
                    target=self._push_text_to_phone,
                    args=(dev_id, text),
                    daemon=True,
                    name="airlink-clip-push",
                ).start()
                self.clipboard_synced.emit("pc_to_phone", text[:30])
        except Exception:
            pass
