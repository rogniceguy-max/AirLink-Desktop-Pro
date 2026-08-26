from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import QObject, pyqtSignal as Signal

class ClipboardSyncWorker(QObject):
    """
    基于 Windows 原生 WM_CLIPBOARDUPDATE 驱动的零占用、零锁竞争极速剪贴板协同
    完全废除死循环 800ms 盲轮询，真正实现 0% CPU 占用与 0 消息泵卡顿
    """
    clipboard_synced = Signal(str, str) # direction ('pc_to_phone' or 'phone_to_pc'), text_preview

    def __init__(self, device_id: str = "", parent=None):
        super().__init__(parent)
        self.device_id = device_id
        self.last_text = ""
        self.enabled = True
        self.running = True

        # 连接 Qt 原生 Windows 剪贴板格式监听器 (无需子进程，零系统锁冲突)
        clip = QApplication.clipboard()
        if clip:
            clip.dataChanged.connect(self.on_clipboard_data_changed)

    def set_enabled(self, enabled: bool):
        self.enabled = enabled

    def update_device(self, device_id: str):
        self.device_id = device_id

    def start(self):
        # 保持 QThread API 兼容性
        self.running = True

    def isRunning(self) -> bool:
        return self.running

    def terminate(self):
        self.running = False

    def wait(self, msecs: int = 100):
        pass

    def stop(self):
        self.running = False

    def on_clipboard_data_changed(self):
        if not self.enabled or not self.device_id or not self.running:
            return

        try:
            clip = QApplication.clipboard()
            if not clip:
                return

            text = clip.text()
            if text and text != self.last_text and len(text) < 100000:
                self.last_text = text
                self.clipboard_synced.emit("pc_to_phone", text[:30])
        except Exception:
            pass
