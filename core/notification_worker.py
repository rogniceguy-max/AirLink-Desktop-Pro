import re
import subprocess
import time
import os
from typing import Set, Dict, Optional
from PyQt6.QtCore import QThread, pyqtSignal as Signal

PROJECT_DIR = os.path.dirname(os.path.dirname(__file__))
ADB_BIN = os.path.join(PROJECT_DIR, "bin", "adb.exe")
if not os.path.exists(ADB_BIN):
    ADB_BIN = "adb"

# Android Notification Flags
FLAG_ONGOING_EVENT = 0x02
FLAG_NO_CLEAR = 0x20
FLAG_FOREGROUND_SERVICE = 0x40

class NotificationWorker(QThread):
    """
    后台监听手机端实时通知流转服务 (零插桩，原生 dumpsys 解析)
    支持精确过滤常驻通知、防重复抖动去重与动态开闭
    """
    notification_received = Signal(dict) # { pkg, title, text, key, time }

    def __init__(self, device_id: str = "", parent=None):
        super().__init__(None)
        self.device_id = device_id
        self.running = True
        self.enabled = True
        self.paused = False
        self.seen_keys: Set[str] = set()
        self.notified_history: Dict[str, float] = {} # deduplication hash -> timestamp
        self.initialized = False

    def set_enabled(self, enabled: bool):
        self.enabled = enabled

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
            if not self.device_id or not self.enabled or self.paused:
                self.msleep(200)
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

                if res.returncode == 0 and res.stdout and self.enabled:
                    self._parse_notifications(res.stdout)

            except Exception:
                pass

            self.msleep(2500)

    def _parse_notifications(self, stdout: str):
        records = stdout.split("NotificationRecord(")
        current_keys = set()
        now = time.time()

        # Clean old notified history (older than 10 minutes)
        if len(self.notified_history) > 100:
            self.notified_history = {k: v for k, v in self.notified_history.items() if now - v < 600}

        for r in records[1:]:
            pkg_m = re.search(r"pkg=([a-zA-Z0-9_\.]+)", r)
            title_m = re.search(r"android\.title=String \((.*?)\)", r)
            text_m = re.search(r"android\.text=String \((.*?)\)", r)
            key_m = re.search(r"key=(.*?)(?:\s|:)", r)
            flags_m = re.search(r"flags=(0x[0-9a-fA-F]+|\d+)", r)

            if not (pkg_m and title_m and key_m):
                continue

            pkg = pkg_m.group(1)
            title = title_m.group(1).strip()
            text = text_m.group(1).strip() if text_m else ""
            key = key_m.group(1)

            current_keys.add(key)

            # 1. 过滤系统基础服务与下载器通知
            if pkg in (
                "android", "com.android.systemui", "com.android.providers.downloads",
                "com.miui.securitycenter", "com.miui.systemAdSolution",
                "com.xiaomi.xmsf", "com.xiaomi.simactivate.service"
            ):
                continue

            # 2. 严格过滤常驻通知 / 前台服务通知 / 不可清除通知 (FLAG_ONGOING | FLAG_NO_CLEAR | FLAG_FOREGROUND_SERVICE)
            if flags_m:
                raw_flags = flags_m.group(1)
                flags_val = int(raw_flags, 16) if raw_flags.startswith("0x") else int(raw_flags)
                if flags_val & (FLAG_ONGOING_EVENT | FLAG_NO_CLEAR | FLAG_FOREGROUND_SERVICE):
                    continue

            # 3. 过滤常见常驻关键字
            if any(k in title for k in ["USB", "正在充电", "正在运行", "正在播放", "常驻", "正在后台运行"]):
                continue

            # 4. 首次运行：仅登记现有通知，防止启动瞬间历史积压通知轰炸
            if not self.initialized:
                continue

            # 5. 防重复与防抖动逻辑：基于 内容哈希 + 2 分钟时间冷却窗口
            # 解决同一条消息多次通知、或者常驻卡片轻微刷新导致反复弹窗的问题
            notif_hash = f"{pkg}_{title}_{text}"
            last_time = self.notified_history.get(notif_hash, 0)
            if now - last_time < 120:
                # 2 分钟内相同内容不重复提醒
                continue

            if key not in self.seen_keys:
                self.seen_keys.add(key)
                self.notified_history[notif_hash] = now
                if self.enabled:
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
            # 增量保留，不因为单次解析波动随意清空
            self.seen_keys.update(current_keys)

    def stop(self):
        self.running = False
        self.wait()
