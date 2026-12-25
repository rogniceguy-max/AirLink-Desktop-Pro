"""
Non-blocking File Transfer Queue Manager (Phase 2).

Handles uploads (`sync: SEND` + `MEDIA_SCANNER_SCAN_FILE`), downloads (`sync: RECV`),
and APK installs on a dedicated worker thread so the PyQt6 UI never freezes.
Also holds Windows `SetThreadExecutionState` sleep-prevention while transfers run.
"""

import ctypes
import os
import queue
import shlex
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from PyQt6.QtCore import QObject, pyqtSignal as Signal

from core.adb_protocol import default_adb
from core.adb_worker import AdbEngine


def _set_windows_sleep_inhibit(active: bool) -> None:
    if sys.platform != "win32":
        return
    try:
        ES_CONTINUOUS = 0x80000000
        ES_SYSTEM_REQUIRED = 0x00000001
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if active else ES_CONTINUOUS
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


@dataclass
class TransferTask:
    task_id: str
    kind: str  # "upload" | "download" | "install_apk"
    device_id: str
    local_path: str
    remote_path: str
    filename: str
    total_bytes: int = 0
    done_bytes: int = 0
    status: str = "queued"  # queued | running | done | failed | cancelled
    message: str = ""
    speed_bps: float = 0.0
    created_at: float = field(default_factory=time.time)
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)

    @property
    def progress_percent(self) -> int:
        if self.status == "done":
            return 100
        if self.total_bytes <= 0:
            return 0
        return min(100, int(self.done_bytes * 100 / self.total_bytes))


class TransferQueueManager(QObject):
    """Background serial/FIFO transfer queue with live progress and cancellation."""

    task_added = Signal(object)       # TransferTask
    task_updated = Signal(object)     # TransferTask
    task_finished = Signal(object)    # TransferTask
    queue_summary_changed = Signal(int, int)  # active_count, total_count

    def __init__(self, parent=None):
        super().__init__(parent)
        self._queue: "queue.Queue[Optional[TransferTask]]" = queue.Queue()
        self._tasks: Dict[str, TransferTask] = {}
        self._order: List[str] = []
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker = threading.Thread(target=self._run_loop, daemon=True, name="airlink-transfer-queue")
        self._worker.start()

    def tasks(self) -> List[TransferTask]:
        with self._lock:
            return [self._tasks[tid] for tid in self._order if tid in self._tasks]

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for t in self._tasks.values() if t.status in ("queued", "running"))

    def enqueue_upload(self, device_id: str, local_path: str, remote_dir: str = "/sdcard/Download/") -> TransferTask:
        if not remote_dir.endswith("/"):
            remote_dir += "/"
        filename = os.path.basename(local_path)
        kind = "install_apk" if local_path.lower().endswith(".apk") else "upload"
        total = os.path.getsize(local_path) if os.path.isfile(local_path) else 0
        task = TransferTask(
            task_id=uuid.uuid4().hex[:10],
            kind=kind,
            device_id=device_id,
            local_path=local_path,
            remote_path=remote_dir + filename,
            filename=filename,
            total_bytes=total,
        )
        return self._add_task(task)

    def enqueue_download(self, device_id: str, remote_path: str, local_dest_dir: str) -> TransferTask:
        os.makedirs(local_dest_dir, exist_ok=True)
        filename = os.path.basename(remote_path.rstrip("/"))
        local_path = os.path.join(local_dest_dir, filename)
        task = TransferTask(
            task_id=uuid.uuid4().hex[:10],
            kind="download",
            device_id=device_id,
            local_path=local_path,
            remote_path=remote_path,
            filename=filename,
        )
        return self._add_task(task)

    def _add_task(self, task: TransferTask) -> TransferTask:
        with self._lock:
            self._tasks[task.task_id] = task
            self._order.append(task.task_id)
            if len(self._order) > 60:
                old_id = self._order.pop(0)
                if old_id in self._tasks and self._tasks[old_id].status in ("done", "failed", "cancelled"):
                    self._tasks.pop(old_id, None)
        self._queue.put(task)
        self.task_added.emit(task)
        self._emit_summary()
        return task

    def cancel_task(self, task_id: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
        if not task:
            return
        task.cancel_event.set()
        if task.status == "queued":
            task.status = "cancelled"
            task.message = "已取消"
            self.task_updated.emit(task)
            self._emit_summary()

    def clear_completed(self) -> None:
        with self._lock:
            keep = [tid for tid in self._order if self._tasks.get(tid) and self._tasks[tid].status in ("queued", "running")]
            self._tasks = {tid: self._tasks[tid] for tid in keep}
            self._order = keep
        self._emit_summary()

    def stop(self) -> None:
        self._stop_event.set()
        self._queue.put(None)
        if self._worker.is_alive():
            self._worker.join(timeout=1.5)
        _set_windows_sleep_inhibit(False)

    def _emit_summary(self) -> None:
        with self._lock:
            total = len(self._tasks)
            active = sum(1 for t in self._tasks.values() if t.status in ("queued", "running"))
        self.queue_summary_changed.emit(active, total)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                task = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if task is None:
                break
            if task.cancel_event.is_set() or task.status == "cancelled":
                continue

            _set_windows_sleep_inhibit(True)
            try:
                self._execute_task(task)
            finally:
                if self.active_count() == 0:
                    _set_windows_sleep_inhibit(False)
                self._emit_summary()

    def _execute_task(self, task: TransferTask) -> None:
        task.status = "running"
        task.message = "传输中..."
        self.task_updated.emit(task)
        t0 = time.monotonic()
        last_emit = t0

        try:
            if task.kind == "install_apk":
                ok, msg = AdbEngine.install_apk(task.device_id, task.local_path)
                task.status = "done" if ok else "failed"
                task.done_bytes = task.total_bytes if ok else 0
                task.message = "安装完成" if ok else (msg or "安装失败")
            elif task.kind == "upload":
                def _on_send(done: int, total: int):
                    nonlocal last_emit
                    if task.cancel_event.is_set():
                        raise InterruptedError("cancelled")
                    task.done_bytes = done
                    task.total_bytes = total
                    now = time.monotonic()
                    dt = max(0.05, now - t0)
                    task.speed_bps = done / dt
                    if now - last_emit >= 0.12:
                        last_emit = now
                        self.task_updated.emit(task)

                default_adb.sync_send(
                    task.device_id,
                    task.local_path,
                    task.remote_path,
                    timeout=180.0,
                    progress_cb=_on_send,
                )
                try:
                    uri = shlex.quote(f"file://{task.remote_path}")
                    default_adb.shell(
                        task.device_id,
                        f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d {uri}",
                        timeout=3.0,
                    )
                except Exception:
                    pass
                task.status = "done"
                task.done_bytes = task.total_bytes
                task.message = f"已推送至 {os.path.dirname(task.remote_path)}"
            elif task.kind == "download":
                stat = default_adb.sync_stat(task.device_id, task.remote_path, timeout=4.0)
                if stat and stat.get("size"):
                    task.total_bytes = stat["size"]

                def _on_recv(done: int):
                    nonlocal last_emit
                    if task.cancel_event.is_set():
                        raise InterruptedError("cancelled")
                    task.done_bytes = done
                    now = time.monotonic()
                    dt = max(0.05, now - t0)
                    task.speed_bps = done / dt
                    if now - last_emit >= 0.12:
                        last_emit = now
                        self.task_updated.emit(task)

                written = default_adb.sync_recv(
                    task.device_id,
                    task.remote_path,
                    task.local_path,
                    timeout=180.0,
                    progress_cb=_on_recv,
                )
                task.total_bytes = max(task.total_bytes, written)
                task.done_bytes = written
                task.status = "done"
                task.message = f"已下载至 {os.path.dirname(task.local_path)}"
        except InterruptedError:
            task.status = "cancelled"
            task.message = "已取消"
            part_file = task.local_path + ".part"
            if os.path.exists(part_file):
                try:
                    os.remove(part_file)
                except OSError:
                    pass
        except Exception as e:
            task.status = "failed"
            task.message = str(e)[:80]

        self.task_updated.emit(task)
        self.task_finished.emit(task)
