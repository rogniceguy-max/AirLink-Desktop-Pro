import re
import subprocess
import time
import json
import os
from typing import Set, Dict, Optional
from PyQt6.QtCore import QThread, pyqtSignal as Signal

PROJECT_DIR = os.path.dirname(os.path.dirname(__file__))
ADB_BIN = os.path.join(PROJECT_DIR, "bin", "adb.exe")
if not os.path.exists(ADB_BIN):
    ADB_BIN = "adb"

SETTINGS_FILE = os.path.join(PROJECT_DIR, "cache", "settings.json")

# Android Notification Flags
FLAG_ONGOING_EVENT = 0x02
FLAG_NO_CLEAR = 0x20
FLAG_FOREGROUND_SERVICE = 0x40

class NotificationWorker(QThread):
    """
    后台监听手机端实时通知流转服务 (零插桩，原生 dumpsys 解析)
    支持精准过滤常驻/后台服务通知、防重复抖动去重与设置即时联动
    """
    notification_received = Signal(dict) # { pkg, title, text, key, time }

    def __init__(self, device_id: str = "", parent=None):
        super().__init__(None)
        self.device_id = device_id
        self.running = True
        self.paused = False
        self.seen_keys: Set[str] = set()
        self.notified_history: Dict[str, float] = {} # deduplication hash -> timestamp
        self.initialized = False

        # 初始化即刻严格读取偏好设置，若用户关闭通知则从第0毫秒起完全静默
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

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def update_device(self, device_id: str):
        if self.device_id != device_id:
            self.device_id = device_id
            self.seen_keys.clear()
            self.notified_history.clear()
            self.initialized = False

    def run(self):
        while self.running:
            # 严格双重门禁：未连接设备、设置未开启或拖拽暂停时，彻底休眠
            if not self.device_id or not self.enabled or self.paused:
                self.msleep(1500)
                continue

            try:
                cmd = [ADB_BIN, "-s", self.device_id, "shell", "dumpsys notification --noredact"]
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=5,
                    creationflags=subprocess.CREATE_NO_WINDOW
                )

                if res.returncode == 0 and res.stdout and self.enabled and not self.paused:
                    self._parse_notifications(res.stdout)

            except Exception:
                pass

            self.msleep(2500)

    def _parse_notifications(self, stdout: str):
        if not self.enabled or self.paused:
            return

        records = stdout.split("NotificationRecord(")
        current_keys = set()
        now = time.time()

        # 清理 10 分钟以前的历史缓存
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
            key = key_m.group(1)

            current_keys.add(key)

            # 1. 过滤系统基础服务、小米系统服务、支付钱包等后台服务通知
            if pkg in (
                "android", "com.android.systemui", "com.android.providers.downloads",
                "com.miui.securitycenter", "com.miui.systemAdSolution",
                "com.xiaomi.xmsf", "com.xiaomi.simactivate.service",
                "com.miui.tsmclient"
            ):
                continue

            # 2. 严格过滤常驻通知 / 前台服务通知 / 不可清除通知 (FLAG_ONGOING | FLAG_NO_CLEAR | FLAG_FOREGROUND_SERVICE)
            if flags_m:
                raw_flags = flags_m.group(1)
                flags_val = int(raw_flags, 16) if raw_flags.startswith("0x") else int(raw_flags)
                if flags_val & (FLAG_ONGOING_EVENT | FLAG_NO_CLEAR | FLAG_FOREGROUND_SERVICE):
                    continue

            # 3. 严格过滤低优先级/静默常驻通知 (Android importance <= 2 为后台静默/常驻)
            if importance_m and int(importance_m.group(1)) <= 2:
                continue

            # 4. 全面检索标题与正文关键字，剔除后台常驻提示 (例如 "QQ正在后台运行")
            full_content = f"{title} {text}"
            if any(k in full_content for k in [
                "正在后台运行", "后台运行", "正在运行", "正在播放", "常驻",
                "正在下载", "USB", "正在充电", "保持后台运行", "运行中"
            ]):
                continue

            # 5. 首次运行：仅登记现有通知，防止启动瞬间历史积压通知轰炸
            if not self.initialized:
                continue

            # 6. 防重复与防抖动逻辑：基于 内容哈希 + 2 分钟时间冷却窗口
            notif_hash = f"{pkg}_{title}_{text}"
            last_time = self.notified_history.get(notif_hash, 0)
            if now - last_time < 120:
                continue

            if key not in self.seen_keys:
                self.seen_keys.add(key)
                self.notified_history[notif_hash] = now
                if self.enabled and not self.paused:
                    self.notification_received.emit({
                        "pkg": pkg,
                        "title": title,
                        "text": text,
                        "key": key,
                        "time": now
                    })

        if not self.initialized:
            self.seen_keys = current_keys
            self.initialized = True
        else:
            self.seen_keys.update(current_keys)

    def stop(self):
        self.running = False
        self.wait()
