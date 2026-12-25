import hashlib
import shlex
import threading
import time
from typing import Optional, Tuple
from PyQt6.QtCore import QObject, pyqtSignal as Signal
from PyQt6.QtWidgets import QApplication

from core.adb_protocol import default_adb
from core.daemon_client import default_daemon
from core.url_handoff import extract_safe_url, is_pure_url

# Safe ceiling below ADB 4-hex-digit 65535-byte smart-socket packet limit
_MAX_SHELL_CLIP_BYTES = 56000


def _hash_text(text: str) -> str:
    return hashlib.blake2b(text.encode("utf-8", errors="ignore"), digest_size=16).hexdigest()


class ClipboardSyncWorker(QObject):
    """
    双向无感剪贴板协同服务（性能加固版）：
    - 单一合并推送工作线程（coalescing slot），彻底消除快速复制时的线程风暴与乱序覆盖。
    - 使用 blake2b 摘要 + 0.6s 抑制窗口防回环，不在内存常驻 100 KB 明文。
    - 对 `cmd clipboard set-text` 回退路径执行 UTF-8 字节长度保护，防止超过 ADB 65535 字节帧头上限。
    - 设备切换时不阻塞 UI 线程 `join()`，守护进程重连带 2s->30s 指数退避。
    """

    clipboard_synced = Signal(str, str)
    remote_url_detected = Signal(str)
    _remote_clipboard_arrived = Signal(str)

    def __init__(self, device_id: str = "", parent=None):
        super().__init__(parent)
        self.device_id = device_id
        self._last_hash = ""
        self._suppress_until = 0.0
        self.enabled = True
        self.running = True

        self._sub_stop_event = threading.Event()
        self._sub_thread: Optional[threading.Thread] = None

        # Single persistent coalescing push worker
        self._push_lock = threading.Lock()
        self._push_event = threading.Event()
        self._pending_push: Optional[Tuple[str, str]] = None
        self._push_stop = threading.Event()
        self._push_thread = threading.Thread(
            target=self._push_worker_loop, daemon=True, name="airlink-clip-push"
        )
        self._push_thread.start()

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
        self._restart_phone_subscriber()

    def isRunning(self) -> bool:
        return self.running

    def terminate(self):
        self.stop()

    def wait(self, msecs: int = 100):
        timeout = max(0.1, msecs / 1000.0)
        if self._sub_thread and self._sub_thread.is_alive():
            self._sub_thread.join(timeout=timeout)

    def stop(self):
        self.running = False
        self._sub_stop_event.set()
        self._push_stop.set()
        self._push_event.set()
        if self._push_thread.is_alive():
            self._push_thread.join(timeout=1.0)

    def _restart_phone_subscriber(self):
        # Signal old subscriber to stop without blocking the UI thread on join()
        self._sub_stop_event.set()
        if not self.running or not self.device_id or not default_daemon.is_available():
            return

        new_stop = threading.Event()
        self._sub_stop_event = new_stop
        serial = self.device_id

        def _loop():
            backoff = 2.0
            while not new_stop.is_set() and self.running and self.device_id == serial:
                ok = default_daemon.subscribe_clipboard(
                    serial,
                    new_stop,
                    lambda txt: self._remote_clipboard_arrived.emit(txt),
                )
                if ok:
                    backoff = 2.0
                else:
                    new_stop.wait(backoff)
                    backoff = min(backoff * 2.0, 30.0)

        self._sub_thread = threading.Thread(target=_loop, daemon=True, name="airlink-clip-sub")
        self._sub_thread.start()

    def _push_worker_loop(self):
        while not self._push_stop.is_set():
            self._push_event.wait(timeout=1.0)
            self._push_event.clear()
            if self._push_stop.is_set():
                break
            with self._push_lock:
                item = self._pending_push
                self._pending_push = None
            if not item:
                continue
            dev_id, text = item
            self._push_text_to_phone(dev_id, text)

    def _apply_remote_clipboard(self, text: str):
        if not self.enabled or not self.running or not text or len(text) >= 100000:
            return
        digest = _hash_text(text)
        if digest == self._last_hash:
            return
        try:
            clip = QApplication.clipboard()
            if not clip:
                return
            self._last_hash = digest
            self._suppress_until = time.monotonic() + 0.6
            clip.setText(text)
            self.clipboard_synced.emit("phone_to_pc", text[:30])
            if is_pure_url(text):
                safe_url = extract_safe_url(text)
                if safe_url:
                    self.remote_url_detected.emit(safe_url)
        except Exception:
            self._suppress_until = 0.0

    def _push_text_to_phone(self, device_id: str, text: str):
        if default_daemon.is_available() and default_daemon.set_clipboard(device_id, text):
            return
        # Guard against ADB 65535-byte 4-hex-digit packet limit on shell fallback
        encoded_cmd = f"cmd clipboard set-text {shlex.quote(text)}"
        if len(encoded_cmd.encode("utf-8")) > _MAX_SHELL_CLIP_BYTES:
            return
        try:
            default_adb.shell(device_id, encoded_cmd, timeout=3.0)
        except Exception:
            pass

    _SENSITIVE_MARKERS = (
        "ExcludeClipboardContentFromMonitorProcessing",
        "Clipboard Viewer Ignore",
    )
    _SENSITIVE_ZERO_FLAGS = (
        "CanIncludeInClipboardHistory",
        "CanUploadToCloudClipboard",
    )

    @classmethod
    def _is_sensitive_clipboard(cls, mime) -> bool:
        """识别 1Password / Bitwarden / KeePassXC 等密码管理器隐私豁免标记，禁止明文密码同步至手机。"""
        try:
            raw_formats = list(mime.formats())
            for fmt in raw_formats:
                low = fmt.lower()
                if any(m.lower() in low for m in cls._SENSITIVE_MARKERS):
                    return True
                if any(m.lower() in low for m in cls._SENSITIVE_ZERO_FLAGS):
                    raw = bytes(mime.data(fmt))
                    if raw and all(b == 0 for b in raw[:4]):
                        return True
        except Exception:
            pass
        return False

    def on_clipboard_data_changed(self):
        if not self.enabled or not self.device_id or not self.running:
            return

        try:
            clip = QApplication.clipboard()
            if not clip:
                return
            mime = clip.mimeData()
            if not mime or self._is_sensitive_clipboard(mime):
                return
            text = clip.text()
            if not text or len(text) >= 100000:
                return
            digest = _hash_text(text)
            if digest == self._last_hash:
                return
            if time.monotonic() < self._suppress_until:
                return

            self._last_hash = digest
            with self._push_lock:
                self._pending_push = (self.device_id, text)
            self._push_event.set()
            self.clipboard_synced.emit("pc_to_phone", text[:30])
        except Exception:
            pass
