import hashlib
import json
import os
import re
import time
from typing import Dict, Set
from PyQt6.QtCore import QThread, pyqtSignal as Signal

from core.adb_protocol import default_adb

PROJECT_DIR = os.path.dirname(os.path.dirname(__file__))
SETTINGS_FILE = os.path.join(PROJECT_DIR, "cache", "settings.json")

# Android Notification Flags
FLAG_ONGOING_EVENT = 0x02
FLAG_NO_CLEAR = 0x20
FLAG_FOREGROUND_SERVICE = 0x40

# 手机端预过滤：仅回传包含通知关键字段的行，减少 ~85-90% Wi-Fi 传输量
_DUMPSYS_FILTER_CMD = (
    "dumpsys notification --noredact | "
    "grep -E 'NotificationRecord\\(|pkg=|android\\.title=|android\\.text=|key=|flags=|importance='"
)


class NotificationWorker(QThread):
    """
    后台监听手机端实时通知流转服务（Phase 1 升级版）：
    - 直连 ADB TCP 执行，零 `adb.exe` 子进程开销。
    - 手机端 `grep -E` 预过滤，仅传输关键通知行。
    - 自适应退避：有新通知时保持 4s 响应，连续静默时平滑退避至 12s，降低手机唤醒与电量消耗。
    """

    notification_received = Signal(dict)  # { pkg, title, text, key, time }

    def __init__(self, device_id: str = "", parent=None):
        super().__init__(None)
        self.device_id = device_id
        self.running = True
        self.paused = False
        self.seen_keys: Set[str] = set()
        self.notified_history: Dict[str, float] = {}
        self.initialized = False
        self._last_payload_hash = ""
        self._idle_streak = 0

        self.enabled = False
        self.sync_with_settings()

    def sync_with_settings(self):
        try:
            if os.path.exists(SETTINGS_FILE):
                with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                    self.enabled = bool(cfg.get("notifications", False))
            else:
                self.enabled = False
        except Exception:
            self.enabled = False

    def set_enabled(self, enabled: bool):
        self.enabled = enabled
        if not enabled:
            self.seen_keys.clear()
            self.notified_history.clear()
            self._last_payload_hash = ""
            self._idle_streak = 0

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False
        self._idle_streak = 0

    def update_device(self, device_id: str):
        if self.device_id != device_id:
            self.device_id = device_id
            self.seen_keys.clear()
            self.notified_history.clear()
            self.initialized = False
            self._last_payload_hash = ""
            self._idle_streak = 0

    def run(self):
        while self.running:
            if not self.device_id or not self.enabled or self.paused:
                self.msleep(2000)
                continue

            changed = False
            try:
                stdout = default_adb.shell(self.device_id, _DUMPSYS_FILTER_CMD, timeout=5.0)
                if stdout and self.enabled:
                    digest = hashlib.md5(stdout.encode("utf-8", errors="ignore")).hexdigest()
                    if digest != self._last_payload_hash:
                        self._last_payload_hash = digest
                        changed = True
                        self._parse_notifications(stdout)
            except Exception:
                pass

            if changed:
                self._idle_streak = 0
                sleep_ms = 4000
            else:
                self._idle_streak = min(self._idle_streak + 1, 4)
                sleep_ms = min(4000 + self._idle_streak * 2000, 12000)

            self.msleep(sleep_ms)

    def _parse_notifications(self, stdout: str):
        if not self.enabled:
            return

        records = stdout.split("NotificationRecord(")
        current_keys = set()
        now = time.time()

        if len(self.notified_history) > 100:
            self.notified_history = {k: v for k, v in self.notified_history.items() if now - v < 600}

        for r in records[1:]:
            pkg_m = re.search(r"pkg=([a-zA-Z0-9_\.]+)", r)
            title_m = re.search(r"android\.title=String \((.*?)\)", r)
            text_m = re.search(r"android\.text=String \((.*?)\)", r)
            key_m = re.search(r"key=(.*?)(?:\s|:)", r)
            flags_m = re.search(r"flags=(0x[0-9a-fA-F]+|\d+)", r)
            importance_m = re.search(r"importance=(\d+)", r)

            if not (pkg_m and title_m and key_m):
                continue

            pkg = pkg_m.group(1)
            title = title_m.group(1).strip()
            text = text_m.group(1).strip() if text_m else ""
            key = key_m.group(1).strip()

            if flags_m:
                try:
                    flags_val = int(flags_m.group(1), 0)
                    if flags_val & (FLAG_ONGOING_EVENT | FLAG_NO_CLEAR | FLAG_FOREGROUND_SERVICE):
                        continue
                except Exception:
                    pass

            if importance_m:
                try:
                    if int(importance_m.group(1)) <= 2:
                        continue
                except Exception:
                    pass

            ignored_pkgs = (
                "android", "com.android.systemui", "com.miui.securitycenter",
                "com.xiaomi.xmsf", "com.google.android.gms", "com.android.providers.downloads",
                "com.miui.powerkeeper", "com.miui.daemon", "com.miui.home", "com.android.vending",
                "com.android.settings", "com.miui.notification", "com.android.phone",
            )
            if pkg in ignored_pkgs:
                continue

            if not title or title == "null":
                continue

            current_keys.add(key)

            if self.initialized and key not in self.seen_keys:
                content_hash = f"{pkg}:{title}:{text}"
                last_time = self.notified_history.get(content_hash, 0)
                if now - last_time > 60:
                    self.notified_history[content_hash] = now
                    if self.enabled:
                        self.notification_received.emit({
                            "pkg": pkg,
                            "title": title,
                            "text": text,
                            "key": key,
                            "time": time.strftime("%H:%M"),
                        })

        self.seen_keys = current_keys
        if not self.initialized:
            self.initialized = True

    def stop(self):
        self.running = False
        self.wait(2000)
