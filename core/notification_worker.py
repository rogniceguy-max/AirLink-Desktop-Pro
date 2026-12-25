import hashlib
import json
import os
import re
import threading
import time
from typing import Dict, Set
from PyQt6.QtCore import QThread, pyqtSignal as Signal

from core.adb_protocol import default_adb
from core.otp_extractor import extract_otp, is_redacted_otp_notification

from core.app_paths import get_settings_path

SETTINGS_FILE = get_settings_path()

FLAG_ONGOING_EVENT = 0x02
FLAG_NO_CLEAR = 0x20
FLAG_FOREGROUND_SERVICE = 0x40

_DUMPSYS_FILTER_CMD = (
    "dumpsys notification --noredact | "
    "grep -E 'NotificationRecord\\(|pkg=|android\\.title=|android\\.text=|key=|flags=|importance='"
)

# Precompiled regexes & O(1) ignored package lookup
_RE_PKG = re.compile(r"pkg=([a-zA-Z0-9_\.]+)")
_RE_TITLE = re.compile(r"android\.title=String \((.*?)\)")
_RE_TEXT = re.compile(r"android\.text=String \((.*?)\)")
_RE_KEY = re.compile(r"key=(.*?)(?:\s|:)")
_RE_FLAGS = re.compile(r"flags=(0x[0-9a-fA-F]+|\d+)")
_RE_IMPORTANCE = re.compile(r"importance=(\d+)")

_IGNORED_PKGS = frozenset({
    "android", "com.android.systemui", "com.miui.securitycenter",
    "com.xiaomi.xmsf", "com.google.android.gms", "com.android.providers.downloads",
    "com.miui.powerkeeper", "com.miui.daemon", "com.miui.home", "com.android.vending",
    "com.android.settings", "com.miui.notification", "com.android.phone",
})


class NotificationWorker(QThread):
    """
    后台监听手机端实时通知流转服务（性能加固版）：
    - 使用可中断 `threading.Event.wait()` 取代 `msleep`，停止/恢复零延迟且不触发线程销毁崩溃。
    - 直接对 `shell_bytes()` 原始字节做 MD5 去重，无变化时跳过 UTF-8 解码与正则解析。
    - 全状态字段受 `threading.Lock` 保护。
    """

    notification_received = Signal(dict)

    def __init__(self, device_id: str = "", parent=None):
        super().__init__(None)
        self._lock = threading.Lock()
        self._wake_event = threading.Event()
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
                    val = bool(cfg.get("notifications", False))
            else:
                val = False
        except Exception:
            val = False
        with self._lock:
            self.enabled = val

    def set_enabled(self, enabled: bool):
        with self._lock:
            self.enabled = enabled
            if not enabled:
                self.seen_keys.clear()
                self.notified_history.clear()
                self._last_payload_hash = ""
                self._idle_streak = 0
        self._wake_event.set()

    def pause(self):
        with self._lock:
            self.paused = True

    def resume(self):
        with self._lock:
            self.paused = False
            self._idle_streak = 0
        self._wake_event.set()

    def update_device(self, device_id: str):
        with self._lock:
            if self.device_id != device_id:
                self.device_id = device_id
                self.seen_keys.clear()
                self.notified_history.clear()
                self.initialized = False
                self._last_payload_hash = ""
                self._idle_streak = 0
        self._wake_event.set()

    def run(self):
        while self.running:
            self._wake_event.clear()
            with self._lock:
                dev_id = self.device_id
                enabled = self.enabled
                paused = self.paused

            if not dev_id or not enabled or paused:
                self._wake_event.wait(timeout=2.0)
                continue

            changed = False
            try:
                raw_bytes = default_adb.shell_bytes(dev_id, _DUMPSYS_FILTER_CMD, timeout=5.0)
                if raw_bytes:
                    digest = hashlib.md5(raw_bytes).hexdigest()
                    with self._lock:
                        still_same_dev = (self.device_id == dev_id and self.enabled)
                        is_new = still_same_dev and (digest != self._last_payload_hash)
                        if is_new:
                            self._last_payload_hash = digest
                    if is_new:
                        changed = True
                        stdout = raw_bytes.decode("utf-8", errors="replace")
                        self._parse_notifications(stdout, dev_id)
            except Exception:
                pass

            with self._lock:
                if changed:
                    self._idle_streak = 0
                    sleep_s = 4.0
                else:
                    self._idle_streak = min(self._idle_streak + 1, 4)
                    sleep_s = min(4.0 + self._idle_streak * 2.0, 12.0)

            self._wake_event.wait(timeout=sleep_s)

    def _parse_notifications(self, stdout: str, expected_dev_id: str):
        records = stdout.split("NotificationRecord(")
        current_keys = set()
        now = time.time()
        to_emit = []

        with self._lock:
            if not self.enabled or self.device_id != expected_dev_id:
                return
            if len(self.notified_history) > 100:
                self.notified_history = {k: v for k, v in self.notified_history.items() if now - v < 600}

            for r in records[1:]:
                pkg_m = _RE_PKG.search(r)
                if not pkg_m:
                    continue
                pkg = pkg_m.group(1)
                if pkg in _IGNORED_PKGS:
                    continue

                title_m = _RE_TITLE.search(r)
                key_m = _RE_KEY.search(r)
                if not (title_m and key_m):
                    continue

                flags_m = _RE_FLAGS.search(r)
                if flags_m:
                    try:
                        flags_val = int(flags_m.group(1), 0)
                        if flags_val & (FLAG_ONGOING_EVENT | FLAG_NO_CLEAR | FLAG_FOREGROUND_SERVICE):
                            continue
                    except Exception:
                        pass

                importance_m = _RE_IMPORTANCE.search(r)
                if importance_m:
                    try:
                        if int(importance_m.group(1)) <= 2:
                            continue
                    except Exception:
                        pass

                title = title_m.group(1).strip()
                if not title or title == "null":
                    continue
                text_m = _RE_TEXT.search(r)
                text = text_m.group(1).strip() if text_m else ""
                key = key_m.group(1).strip()

                current_keys.add(key)

                if self.initialized and key not in self.seen_keys:
                    content_hash = f"{key}|{title}|{text}"
                    last_time = self.notified_history.get(content_hash, 0)
                    if now - last_time > 60:
                        self.notified_history[content_hash] = now
                        otp_code = extract_otp(title, text, pkg)
                        otp_redacted = is_redacted_otp_notification(title, text) if not otp_code else False
                        to_emit.append({
                            "pkg": pkg,
                            "title": title,
                            "text": text,
                            "key": key,
                            "time": time.strftime("%H:%M"),
                            "otp_code": otp_code or "",
                            "otp_redacted": otp_redacted,
                        })

            self.seen_keys = current_keys
            if not self.initialized:
                self.initialized = True

        for item in to_emit:
            self.notification_received.emit(item)

    def stop(self):
        self.running = False
        self._wake_event.set()
        self.wait(3000)
