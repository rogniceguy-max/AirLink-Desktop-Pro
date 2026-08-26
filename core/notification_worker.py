import re
import subprocess
import time
from typing import Set, Dict, Optional
from PyQt6.QtCore import QThread, pyqtSignal as Signal

class NotificationWorker(QThread):
    """
    后台监听手机端实时通知流转服务 (无需在手机端安装额外 APK)
    通过 ADB dumpsys notification 监听微信、QQ、短信等应用通知并通知 Windows 客户端
    """
    notification_received = Signal(dict) # { pkg, title, text, key, time }

    def __init__(self, device_id: str = "", parent=None):
        super().__init__(parent)
        self.device_id = device_id
        self.running = True
        self.seen_keys: Set[str] = set()
        self.initialized = False

    def update_device(self, device_id: str):
        if self.device_id != device_id:
            self.device_id = device_id
            self.seen_keys.clear()
            self.initialized = False

    def run(self):
        while self.running:
            if not self.device_id:
                self.msleep(1500)
                continue

            try:
                cmd = ["adb", "-s", self.device_id, "shell", "dumpsys notification --noredact"]
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=4,
                    creationflags=subprocess.CREATE_NO_WINDOW
                )

                if res.returncode == 0 and res.stdout:
                    self._parse_notifications(res.stdout)

            except Exception:
                pass

            self.msleep(2800)

    def _parse_notifications(self, stdout: str):
        records = stdout.split("NotificationRecord(")
        current_keys = set()

        for r in records[1:]:
            pkg_m = re.search(r"pkg=([a-zA-Z0-9_\.]+)", r)
            title_m = re.search(r"android\.title=String \((.*?)\)", r)
            text_m = re.search(r"android\.text=String \((.*?)\)", r)
            key_m = re.search(r"key=(.*?)(?:\s|:)", r)

            if pkg_m and title_m and key_m:
                pkg = pkg_m.group(1)
                title = title_m.group(1).strip()
                text = text_m.group(1).strip() if text_m else ""
                key = key_m.group(1)

                current_keys.add(key)

                # Filter system notifications (USB, charging, download managers, etc.)
                if pkg in ("android", "com.android.systemui", "com.android.providers.downloads"):
                    continue
                if "USB" in title or "正在充电" in title or "正在运行" in title:
                    continue

                # First run: populate seen_keys to avoid old notification blast
                if not self.initialized:
                    continue

                if key not in self.seen_keys:
                    self.seen_keys.add(key)
                    self.notification_received.emit({
                        "pkg": pkg,
                        "title": title,
                        "text": text,
                        "key": key,
                        "time": time.time()
                    })

        if not self.initialized:
            self.seen_keys = current_keys
            self.initialized = True
        else:
            # Clean up stale keys
            self.seen_keys = self.seen_keys.intersection(current_keys)

    def stop(self):
        self.running = False
        self.wait()
