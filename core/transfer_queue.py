"""
Non-blocking File Transfer Queue Manager — Performance-Hardened.

Fixes applied from audit:
  - Immediate cancellation via active socket shutdown/close (eliminates 180s hang)
  - Single-socket `sync_stat_and_recv` for downloads (halves TCP handshakes)
  - `SetThreadExecutionState(False)` called on the worker thread itself
  - Thread-safe `TransferTask` state updates and safe eviction (`task_evicted` signal)
  - Active task cancellation on `stop()`
"""

import ctypes
import os
import queue
import shlex
import socket
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from PyQt6.QtCore import QObject, pyqtSignal as Signal

from core.adb_protocol import default_adb
from core.app_paths import safe_unique_path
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
    active_sock: Optional[socket.socket] = field(default=None, repr=False)

    @property
    def progress_percent(self) -> int:
        if self.status == "done":
            return 100
        if self.total_bytes <= 0:
            return 0
        return min(100, int(self.done_bytes * 100 / self.total_bytes))


class TransferQueueManager(QObject):
    """Background FIFO transfer queue with instant cancellation and live progress."""

    task_added = Signal(object)
    task_updated = Signal(object)
    task_finished = Signal(object)
    task_evicted = Signal(str)
    queue_summary_changed = Signal(int, int)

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
        raw_name = os.path.basename(remote_path.rstrip("/")) or "download"
        local_path = safe_unique_path(local_dest_dir, raw_name, overwrite=False)
        filename = os.path.basename(local_path)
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
        evicted_ids: List[str] = []
        with self._lock:
            self._tasks[task.task_id] = task
            self._order.append(task.task_id)
            while len(self._order) > 60:
                idx = next(
                    (
                        i for i, tid in enumerate(self._order)
                        if self._tasks.get(tid) and self._tasks[tid].status in ("done", "failed", "cancelled")
                    ),
                    None,
                )
                if idx is None:
                    break
                old_id = self._order.pop(idx)
                self._tasks.pop(old_id, None)
                evicted_ids.append(old_id)

        for eid in evicted_ids:
            self.task_evicted.emit(eid)
        self._queue.put(task)
        self.task_added.emit(task)
        self._emit_summary()
        return task

    @staticmethod
    def _abort_socket(sock: Optional[socket.socket]) -> None:
        if sock is None:
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass

    def cancel_task(self, task_id: str) -> None:
        sock_to_abort: Optional[socket.socket] = None
        emit_now = False
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            task.cancel_event.set()
            sock_to_abort = task.active_sock
            if task.status == "queued":
                task.status = "cancelled"
                task.message = "已取消"
                emit_now = True

        if sock_to_abort is not None:
            self._abort_socket(sock_to_abort)
        if emit_now:
            self.task_updated.emit(task)
            self._emit_summary()

    def clear_completed(self) -> None:
        with self._lock:
            keep = [
                tid for tid in self._order
                if self._tasks.get(tid) and self._tasks[tid].status in ("queued", "running")
            ]
            self._tasks = {tid: self._tasks[tid] for tid in keep}
            self._order = keep
        self._emit_summary()

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            active_tasks = [t for t in self._tasks.values() if t.status in ("queued", "running")]
            socks_to_abort = []
            for t in active_tasks:
                t.cancel_event.set()
                if t.active_sock is not None:
                    socks_to_abort.append(t.active_sock)
        for sock in socks_to_abort:
            self._abort_socket(sock)
        self._queue.put(None)
        if self._worker.is_alive():
            self._worker.join(timeout=2.0)

    def _emit_summary(self) -> None:
        with self._lock:
            total = len(self._tasks)
            active = sum(1 for t in self._tasks.values() if t.status in ("queued", "running"))
        self.queue_summary_changed.emit(active, total)

    def _run_loop(self) -> None:
        sleep_inhibited = False
        try:
            while not self._stop_event.is_set():
                try:
                    task = self._queue.get(timeout=0.5)
                except queue.Empty:
                    if sleep_inhibited and self.active_count() == 0:
                        _set_windows_sleep_inhibit(False)
                        sleep_inhibited = False
                    continue
                if task is None:
                    break
                if task.cancel_event.is_set() or task.status == "cancelled":
                    continue

                if not sleep_inhibited:
                    _set_windows_sleep_inhibit(True)
                    sleep_inhibited = True
                try:
                    self._execute_task(task)
                finally:
                    self._emit_summary()
        finally:
            if sleep_inhibited:
                _set_windows_sleep_inhibit(False)

    def _set_task_sock(self, task: TransferTask, sock: Optional[socket.socket]) -> None:
        with self._lock:
            task.active_sock = sock

    def _execute_task(self, task: TransferTask) -> None:
        with self._lock:
            task.status = "running"
            task.message = "传输中..."
        self.task_updated.emit(task)
        t0 = time.monotonic()
        last_emit = t0

        try:
            if task.kind == "install_apk":
                ok, msg = AdbEngine.install_apk(task.device_id, task.local_path)
                with self._lock:
                    task.status = "done" if ok else "failed"
                    task.done_bytes = task.total_bytes if ok else 0
                    task.message = "安装完成" if ok else (msg or "安装失败")
            elif task.kind == "upload":
                def _on_send(done: int, total: int):
                    nonlocal last_emit
                    now = time.monotonic()
                    dt = max(0.05, now - t0)
                    with self._lock:
                        task.done_bytes = done
                        task.total_bytes = total
                        task.speed_bps = done / dt
                    if now - last_emit >= 0.12:
                        last_emit = now
                        self.task_updated.emit(task)

                default_adb.sync_send(
                    task.device_id,
                    task.local_path,
                    task.remote_path,
                    timeout=10.0,
                    progress_cb=_on_send,
                    cancel_event=task.cancel_event,
                    on_socket=lambda s: self._set_task_sock(task, s),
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
                with self._lock:
                    task.status = "done"
                    task.done_bytes = task.total_bytes
                    task.message = f"已推送至 {os.path.dirname(task.remote_path)}"
            elif task.kind == "download":
                def _on_recv(done: int, total: int):
                    nonlocal last_emit
                    now = time.monotonic()
                    dt = max(0.05, now - t0)
                    with self._lock:
                        task.done_bytes = done
                        if total > 0:
                            task.total_bytes = total
                        task.speed_bps = done / dt
                    if now - last_emit >= 0.12:
                        last_emit = now
                        self.task_updated.emit(task)

                written, total_sz = default_adb.sync_stat_and_recv(
                    task.device_id,
                    task.remote_path,
                    task.local_path,
                    timeout=10.0,
                    progress_cb=_on_recv,
                    cancel_event=task.cancel_event,
                    on_socket=lambda s: self._set_task_sock(task, s),
                )
                with self._lock:
                    task.total_bytes = max(task.total_bytes, total_sz)
                    task.done_bytes = written
                    task.status = "done"
                    task.message = f"已下载至 {os.path.dirname(task.local_path)}"
        except (InterruptedError, OSError) as e:
            if task.cancel_event.is_set():
                with self._lock:
                    task.status = "cancelled"
                    task.message = "已取消"
                part_file = task.local_path + ".part"
                if os.path.exists(part_file):
                    try:
                        os.remove(part_file)
                    except OSError:
                        pass
            else:
                with self._lock:
                    task.status = "failed"
                    task.message = str(e)[:80]
        except Exception as e:
            with self._lock:
                task.status = "failed"
                task.message = str(e)[:80]

        self.task_updated.emit(task)
        self.task_finished.emit(task)
