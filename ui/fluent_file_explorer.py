import os
import shlex
from typing import List, Dict, Optional, Callable, Any
from PyQt6.QtWidgets import (
    QTableWidget, QTableWidgetItem, QHeaderView, QFileDialog, QMenu,
    QVBoxLayout, QHBoxLayout, QAbstractItemView
)
from PyQt6.QtCore import Qt, QPoint, QThread, pyqtSignal as Signal
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QColor

from qfluentwidgets import (
    CardWidget, PushButton, PrimaryPushButton, LineEdit,
    CaptionLabel, FluentIcon as FIF,
    InfoBar, InfoBarPosition, Theme
)

from core.file_manager import FileManager

SUBTITLE_COLOR = "rgba(255, 255, 255, 0.6)"


def format_size(bytes_size: int) -> str:
    if bytes_size <= 0:
        return "--"
    for unit in ["B", "KB", "MB", "GB"]:
        if bytes_size < 1024:
            return f"{bytes_size:.1f} {unit}"
        bytes_size /= 1024
    return f"{bytes_size:.1f} TB"


class _FileListWorker(QThread):
    """后台目录读取线程，彻底杜绝 FileManager.list_dir 阻塞 GUI 主线程"""
    result_ready = Signal(int, bool, list, str)

    def __init__(self, epoch: int, device_id: str, remote_path: str, parent=None):
        super().__init__(parent)
        self.epoch = epoch
        self.device_id = device_id
        self.remote_path = remote_path

    def run(self):
        try:
            ok, entries, err = FileManager.list_dir(self.device_id, self.remote_path)
            self.result_ready.emit(self.epoch, ok, entries, err)
        except Exception as e:
            self.result_ready.emit(self.epoch, False, [], str(e))


class _FileOpWorker(QThread):
    """通用后台文件操作线程（下载打开、APK 安装、远程删除等）"""
    done = Signal(object)

    def __init__(self, fn: Callable[[], Any], parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        try:
            res = self._fn()
        except Exception as e:
            res = ("error", str(e))
        self.done.emit(res)


class FileExplorerWidget(CardWidget):
    """手机内部存储全量文件浏览器：异步目录加载、零逐行按钮开销、拖拽上传与快捷操作"""

    def __init__(self, main_win, parent=None):
        super().__init__(parent)
        self.main_win = main_win
        self.device_id = ""
        self.current_path = "/sdcard/Download"
        self.entries: List[Dict] = []
        self._list_epoch = 0
        self._closing = False
        self._active_workers: set = set()

        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        # Toolbar
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        self.btn_up = PushButton("上一级", self, FIF.UP)
        self.btn_up.clicked.connect(self.go_up)
        toolbar.addWidget(self.btn_up)

        self.path_input = LineEdit(self)
        self.path_input.setText(self.current_path)
        self.path_input.returnPressed.connect(self.navigate_to_input_path)
        toolbar.addWidget(self.path_input, stretch=1)

        self.btn_refresh = PushButton("刷新", self, FIF.SYNC)
        self.btn_refresh.clicked.connect(self.refresh)
        toolbar.addWidget(self.btn_refresh)

        self.btn_upload = PrimaryPushButton("上传电脑文件至此目录", self, FIF.ADD)
        self.btn_upload.clicked.connect(self.choose_and_upload)
        toolbar.addWidget(self.btn_upload)

        layout.addLayout(toolbar)

        # Quick common directories shortcut row
        shortcuts_row = QHBoxLayout()
        shortcuts_row.setSpacing(8)
        sc_lbl = CaptionLabel("常用目录速达:", self)
        sc_lbl.setStyleSheet(f"color: {SUBTITLE_COLOR}; font-size: 11px;")
        shortcuts_row.addWidget(sc_lbl)

        quick_dirs = [
            ("下载目录", "/sdcard/Download"),
            ("相机相册", "/sdcard/DCIM/Camera"),
            ("屏幕截图", "/sdcard/DCIM/Screenshots"),
            ("文档目录", "/sdcard/Documents"),
            ("内部存储根目录", "/sdcard"),
        ]
        for name, path in quick_dirs:
            btn = PushButton(name, self)
            btn.setFixedHeight(26)
            btn.setStyleSheet("font-size: 11px; padding: 2px 8px;")
            btn.clicked.connect(lambda _, p=path: self.navigate_to(p))
            shortcuts_row.addWidget(btn)

        shortcuts_row.addStretch()
        layout.addLayout(shortcuts_row)

        # Table Widget (纯轻量 Item 渲染，杜绝逐行 setCellWidget 造成数千 QObject 分配)
        self.table = QTableWidget(self)
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["名称", "大小", "修改时间", "快捷操作"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setStyleSheet("""
            QTableWidget {
                background: transparent;
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 8px;
                color: #FFFFFF;
                font-size: 12px;
            }
            QTableWidget::item {
                padding: 6px;
                border-bottom: 1px solid rgba(255, 255, 255, 0.04);
            }
            QTableWidget::item:selected {
                background-color: rgba(255, 255, 255, 0.12);
            }
            QHeaderView::section {
                background-color: rgba(255, 255, 255, 0.05);
                color: rgba(255, 255, 255, 0.7);
                padding: 6px;
                font-weight: 600;
                border: none;
            }
        """)
        self.table.cellDoubleClicked.connect(self.on_cell_double_clicked)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.open_context_menu)
        layout.addWidget(self.table, stretch=1)

        # Drag hint label at bottom
        self.lbl_hint = CaptionLabel(
            "提示: 双击打开文件或进入目录，右键下载/安装/删除；直接拖入电脑文件即可后台上传至当前目录",
            self,
        )
        self.lbl_hint.setStyleSheet(f"color: {SUBTITLE_COLOR}; font-size: 11px;")
        layout.addWidget(self.lbl_hint)

        # 缓存常用图标避免千行重复构造
        self._icon_folder = FIF.FOLDER.icon(Theme.DARK)
        self._icon_apk = FIF.APPLICATION.icon(Theme.DARK)
        self._icon_photo = FIF.PHOTO.icon(Theme.DARK)
        self._icon_doc = FIF.DOCUMENT.icon(Theme.DARK)
        self._hint_color = QColor(180, 180, 180)

    def _track_worker(self, worker: QThread):
        self._active_workers.add(worker)

        def _cleanup():
            self._active_workers.discard(worker)
            worker.deleteLater()

        worker.finished.connect(_cleanup)

    def stop_workers(self):
        self._closing = True
        self._list_epoch += 1
        for w in list(self._active_workers):
            try:
                if hasattr(w, "result_ready"):
                    w.result_ready.disconnect()
                if hasattr(w, "done"):
                    w.done.disconnect()
            except Exception:
                pass
            if w.isRunning():
                w.wait(1000)

    def set_device_id(self, device_id: str):
        changed = (device_id != self.device_id)
        self.device_id = device_id
        if not device_id:
            self._list_epoch += 1
            self.entries = []
            self.table.setRowCount(0)
            return
        if changed or not self.entries:
            self.refresh()

    def navigate_to(self, path: str):
        self.current_path = path.rstrip("/")
        if not self.current_path:
            self.current_path = "/sdcard"
        self.path_input.setText(self.current_path)
        self.refresh()

    def navigate_to_input_path(self):
        p = self.path_input.text().strip()
        if p:
            self.navigate_to(p)

    def go_up(self):
        if self.current_path in ["/sdcard", "/", "/storage/emulated/0"]:
            return
        parent = os.path.dirname(self.current_path)
        self.navigate_to(parent if parent else "/sdcard")

    def refresh(self):
        if not self.device_id:
            return
        self._list_epoch += 1
        epoch = self._list_epoch
        worker = _FileListWorker(epoch, self.device_id, self.current_path)
        worker.result_ready.connect(self._on_list_ready)
        self._track_worker(worker)
        worker.start()

    def _on_list_ready(self, epoch: int, ok: bool, entries: List[Dict], err: str):
        if self._closing or epoch != self._list_epoch:
            return
        if not ok:
            InfoBar.error("读取失败", err, parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        self.entries = entries
        self.table.setUpdatesEnabled(False)
        try:
            self.table.setRowCount(len(entries))
            for row, entry in enumerate(entries):
                name = entry["name"]
                lower_name = name.lower()

                # Column 0: Icon + Name
                name_item = QTableWidgetItem(name)
                if entry["is_dir"]:
                    name_item.setIcon(self._icon_folder)
                elif lower_name.endswith(".apk"):
                    name_item.setIcon(self._icon_apk)
                elif lower_name.endswith((".jpg", ".jpeg", ".png", ".webp", ".heic")):
                    name_item.setIcon(self._icon_photo)
                else:
                    name_item.setIcon(self._icon_doc)
                self.table.setItem(row, 0, name_item)

                # Column 1: Size
                size_str = "--" if entry["is_dir"] else format_size(entry["size"])
                size_item = QTableWidgetItem(size_str)
                size_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, 1, size_item)

                # Column 2: Date
                date_item = QTableWidgetItem(entry["date"])
                date_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, 2, date_item)

                # Column 3: Lightweight hint (no per-row QWidget/PushButton overhead)
                hint_text = "双击进入 / 右键操作" if entry["is_dir"] else "双击打开 / 右键下载"
                hint_item = QTableWidgetItem(hint_text)
                hint_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                hint_item.setForeground(self._hint_color)
                self.table.setItem(row, 3, hint_item)
        finally:
            self.table.setUpdatesEnabled(True)

    def on_cell_double_clicked(self, row: int, column: int):
        if row < 0 or row >= len(self.entries):
            return
        entry = self.entries[row]
        if entry["is_dir"]:
            self.navigate_to(entry["full_path"])
        else:
            self.download_and_open_file(entry["full_path"])

    def open_context_menu(self, pos: QPoint):
        item = self.table.itemAt(pos)
        if not item:
            return
        row = item.row()
        if row < 0 or row >= len(self.entries):
            return
        entry = self.entries[row]

        menu = QMenu(self)
        if entry["is_dir"]:
            act_open = menu.addAction("进入文件夹")
            act_open.triggered.connect(lambda: self.navigate_to(entry["full_path"]))
        else:
            act_dl = menu.addAction("下载至电脑桌面")
            act_dl.triggered.connect(lambda: self.download_file_to_desktop(entry["full_path"]))

            if entry["name"].lower().endswith(".apk"):
                act_inst = menu.addAction("免确认安装此 APK")
                act_inst.triggered.connect(lambda: self.install_remote_apk(entry["full_path"]))

        act_del = menu.addAction("删除")
        act_del.triggered.connect(lambda: self.delete_entry(entry["full_path"]))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _run_op(self, fn: Callable[[], Any], on_done: Callable[[Any], None]):
        worker = _FileOpWorker(fn)

        def _guarded_done(res):
            if not self._closing:
                on_done(res)

        worker.done.connect(_guarded_done)
        self._track_worker(worker)
        worker.start()

    def choose_and_upload(self):
        if not self.device_id:
            InfoBar.warning("提示", "请先连接一台设备", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return
        files, _ = QFileDialog.getOpenFileNames(self, "选择要上传至手机当前目录的文件", "", "所有文件 (*.*)")
        if not files:
            return

        if hasattr(self.main_win, "transfer_mgr") and self.main_win.transfer_mgr:
            for f in files:
                self.main_win.transfer_mgr.enqueue_upload(self.device_id, f, self.current_path)
            InfoBar.info("已加入传输队列", f"正在后台上传 {len(files)} 个文件至当前目录", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2800)
            return

        dev_id, target_dir = self.device_id, self.current_path

        def _do_upload():
            count = 0
            for f in files:
                ok, _ = FileManager.push_file(dev_id, f, target_dir)
                if ok:
                    count += 1
            return count

        def _done(count):
            if isinstance(count, int):
                InfoBar.success("上传完成", f"已成功将 {count} 个文件复制进当前目录", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3000)
                self.refresh()

        self._run_op(_do_upload, _done)

    def download_file_to_desktop(self, remote_path: str):
        from core.media_hub import MediaHub
        desktop_dir = MediaHub.get_desktop_dir()
        if hasattr(self.main_win, "transfer_mgr") and self.main_win.transfer_mgr:
            self.main_win.transfer_mgr.enqueue_download(self.device_id, remote_path, desktop_dir)
            InfoBar.info("已加入传输队列", f"正在后台下载 {os.path.basename(remote_path)} 至桌面", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2800)
            return

        dev_id = self.device_id

        def _do_dl():
            return FileManager.pull_file(dev_id, remote_path, desktop_dir)

        def _done(res):
            if isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], bool):
                ok, msg = res
                if ok:
                    InfoBar.success("已下载", msg, parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3000)
                else:
                    InfoBar.error("下载失败", msg, parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3000)

        self._run_op(_do_dl, _done)

    def download_and_open_file(self, remote_path: str):
        if not self.device_id:
            return
        dev_id = self.device_id
        from core.app_paths import get_preview_dir, safe_join_under
        cache_dir = get_preview_dir()
        fname = os.path.basename(remote_path)
        local_target = safe_join_under(cache_dir, fname)
        InfoBar.info("正在准备打开", f"正在后台提取 {fname}...", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=1800)

        def _do_pull():
            ok, msg = FileManager.pull_file(dev_id, remote_path, cache_dir, overwrite=True)
            return (ok, msg, local_target)

        def _done(res):
            if isinstance(res, tuple) and len(res) == 3 and res[0]:
                try:
                    os.startfile(res[2])
                except Exception as e:
                    InfoBar.warning("打开失败", str(e), parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            else:
                err_msg = res[1] if isinstance(res, tuple) and len(res) >= 2 else "未知错误"
                InfoBar.error("提取失败", str(err_msg), parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2500)

        self._run_op(_do_pull, _done)

    def install_remote_apk(self, remote_path: str):
        if not self.device_id:
            return
        dev_id = self.device_id
        fname = os.path.basename(remote_path)
        InfoBar.info("正在后台安装", f"正在安装 {fname}...", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2500)

        def _do_install():
            from core.adb_protocol import default_adb
            return default_adb.shell(dev_id, f"pm install -r -d {shlex.quote(remote_path)}", timeout=60.0)

        def _done(out):
            out_str = out[1] if isinstance(out, tuple) else str(out)
            if "Success" in out_str:
                InfoBar.success("安装成功", f"APK {fname} 已在手机后台成功安装", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3500)
            else:
                InfoBar.error("安装失败", out_str, parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3500)

        self._run_op(_do_install, _done)

    def delete_entry(self, remote_path: str):
        if not self.device_id:
            return
        dev_id = self.device_id

        def _do_del():
            return FileManager.delete_remote(dev_id, remote_path)

        def _done(res):
            if isinstance(res, tuple) and len(res) == 2 and res[0] is True:
                InfoBar.info("已删除", "文件或文件夹已删除", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2000)
                self.refresh()
            else:
                err_msg = res[1] if isinstance(res, tuple) and len(res) >= 2 else "未知错误"
                InfoBar.error("删除失败", str(err_msg), parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2500)

        self._run_op(_do_del, _done)

    # -------------------------------------------------------------
    # Drag & Drop onto this Table -> Upload to current_path
    # -------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        if not self.device_id:
            InfoBar.warning("提示", "请先连接一台设备", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        urls = event.mimeData().urls()
        if hasattr(self.main_win, "transfer_mgr") and self.main_win.transfer_mgr:
            queued = 0
            for u in urls:
                local_path = u.toLocalFile()
                if os.path.isfile(local_path):
                    self.main_win.transfer_mgr.enqueue_upload(self.device_id, local_path, self.current_path)
                    queued += 1
            if queued > 0:
                InfoBar.info("已加入传输队列", f"正在后台向当前目录上传 {queued} 个文件", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2800)
            return

        dev_id, target_dir = self.device_id, self.current_path
        paths = [u.toLocalFile() for u in urls if os.path.exists(u.toLocalFile())]
        if not paths:
            return

        def _do_drop():
            count = 0
            for p in paths:
                ok, _ = FileManager.push_file(dev_id, p, target_dir)
                if ok:
                    count += 1
            return count

        def _done(count):
            if isinstance(count, int):
                InfoBar.success("上传完成", f"已成功将 {count} 个文件复制进手机目录 {target_dir}", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3000)
                self.refresh()

        self._run_op(_do_drop, _done)
