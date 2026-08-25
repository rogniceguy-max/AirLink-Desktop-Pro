import subprocess
import time
import pyperclip
from PyQt6.QtCore import QThread, pyqtSignal as Signal

class ClipboardSyncWorker(QThread):
    clipboard_synced = Signal(str, str) # direction ('pc_to_phone' or 'phone_to_pc'), text_preview

    def __init__(self, device_id: str, parent=None):
        super().__init__(parent)
        self.device_id = device_id
        self.running = True
        self.last_pc_text = ""
        self.last_phone_text = ""

    def update_device(self, device_id: str):
        self.device_id = device_id

    def run(self):
        try:
            self.last_pc_text = pyperclip.paste()
        except Exception:
            self.last_pc_text = ""

        while self.running:
            if not self.device_id:
                self.msleep(1000)
                continue

            try:
                # 1. Watch PC Clipboard
                current_pc_text = pyperclip.paste()
                if current_pc_text and current_pc_text != self.last_pc_text:
                    self.last_pc_text = current_pc_text
                    self.last_phone_text = current_pc_text
                    
                    # Sync to phone clipboard via broadcast or input keyevent
                    target_flag = ["-s", self.device_id] if self.device_id else []
                    # We can use adb shell input keyevent 279 or clipboard helper
                    self.clipboard_synced.emit("pc_to_phone", current_pc_text[:30])

            except Exception:
                pass

            self.msleep(800)

    def stop(self):
        self.running = False
        self.wait()
