import os
from typing import List, Dict, Optional
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTableWidget,
    QTableWidgetItem, QHeaderView, QFileDialog, QMenu, QApplication
)
from PyQt6.QtCore import Qt, QSize, QPoint, QMimeData, QUrl
from PyQt6.QtGui import QCursor, QDragEnterEvent, QDropEvent, QAction

from qfluentwidgets import (
    CardWidget, PushButton, PrimaryPushButton, LineEdit,
    CaptionLabel, SubtitleLabel, FluentIcon as FIF,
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

class FileExplorerWidget(CardWidget):
    """ 手机内部存储全量文件浏览器：多级路径跳转、拖拽复制上传、即开即用与电脑下载 """
    def __init__(self, main_win, parent=None):
        super().__init__(parent)
        self.main_win = main_win
        self.device_id = ""
        self.current_path = "/sdcard/Download"
        self.entries: List[Dict] = []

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
            ("内部存储根目录", "/sdcard")
        ]
        for name, path in quick_dirs:
            btn = PushButton(name, self)
            btn.setFixedHeight(26)
            btn.setStyleSheet("font-size: 11px; padding: 2px 8px;")
            btn.clicked.connect(lambda _, p=path: self.navigate_to(p))
            shortcuts_row.addWidget(btn)

        shortcuts_row.addStretch()
        layout.addLayout(shortcuts_row)

        # Table Widget
        self.table = QTableWidget(self)
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["名称", "大小", "修改时间", "操作"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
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
        self.lbl_hint = CaptionLabel("提示: 可直接从电脑桌面或文件管理器拖动文件到上方表格，自动复制进当前手机目录", self)
        self.lbl_hint.setStyleSheet(f"color: {SUBTITLE_COLOR}; font-size: 11px;")
        layout.addWidget(self.lbl_hint)

    def set_device_id(self, device_id: str):
        self.device_id = device_id
        if device_id:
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
        ok, entries, err = FileManager.list_dir(self.device_id, self.current_path)
        if not ok:
            InfoBar.error("读取失败", err, parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        self.entries = entries
        self.table.setRowCount(len(entries))

        for row, entry in enumerate(entries):
            # Column 0: Icon + Name
            name_item = QTableWidgetItem(entry["name"])
            if entry["is_dir"]:
                name_item.setIcon(FIF.FOLDER.icon(Theme.DARK))
            elif entry["name"].lower().endswith(".apk"):
                name_item.setIcon(FIF.APPLICATION.icon(Theme.DARK))
            elif any(entry["name"].lower().endswith(x) for x in [".jpg", ".png", ".webp"]):
                name_item.setIcon(FIF.PHOTO.icon(Theme.DARK))
            else:
                name_item.setIcon(FIF.DOCUMENT.icon(Theme.DARK))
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

            # Column 3: Action Buttons
            btn_box = QWidget()
            btn_box_layout = QHBoxLayout(btn_box)
            btn_box_layout.setContentsMargins(4, 2, 4, 2)
            btn_box_layout.setSpacing(4)

            if not entry["is_dir"]:
                btn_dl = PushButton("下载", btn_box, FIF.DOWNLOAD)
                btn_dl.setFixedHeight(24)
                btn_dl.setStyleSheet("font-size: 11px; padding: 0 6px;")
                btn_dl.clicked.connect(lambda _, p=entry["full_path"]: self.download_file_to_desktop(p))
                btn_box_layout.addWidget(btn_dl)
            else:
                btn_open = PushButton("打开", btn_box, FIF.RIGHT_ARROW)
                btn_open.setFixedHeight(24)
                btn_open.setStyleSheet("font-size: 11px; padding: 0 6px;")
                btn_open.clicked.connect(lambda _, p=entry["full_path"]: self.navigate_to(p))
                btn_box_layout.addWidget(btn_open)

            self.table.setCellWidget(row, 3, btn_box)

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

        count = 0
        for f in files:
            ok, _ = FileManager.push_file(self.device_id, f, self.current_path)
            if ok:
                count += 1
        InfoBar.success("上传完成", f"已成功将 {count} 个文件复制进当前目录", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3000)
        self.refresh()

    def download_file_to_desktop(self, remote_path: str):
        from core.media_hub import MediaHub
        desktop_dir = MediaHub.get_desktop_dir()
        if hasattr(self.main_win, "transfer_mgr") and self.main_win.transfer_mgr:
            self.main_win.transfer_mgr.enqueue_download(self.device_id, remote_path, desktop_dir)
            InfoBar.info("已加入传输队列", f"正在后台下载 {os.path.basename(remote_path)} 至桌面", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2800)
            return
        ok, msg = FileManager.pull_file(self.device_id, remote_path, desktop_dir)
        if ok:
            InfoBar.success("已下载", msg, parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3000)
        else:
            InfoBar.error("下载失败", msg, parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3000)

    def download_and_open_file(self, remote_path: str):
        cache_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "cache", "preview")
        os.makedirs(cache_dir, exist_ok=True)
        ok, msg = FileManager.pull_file(self.device_id, remote_path, cache_dir)
        if ok:
            local_file = os.path.join(cache_dir, os.path.basename(remote_path))
            try:
                os.startfile(local_file)
            except Exception as e:
                InfoBar.warning("打开失败", str(e), parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2500)

    def install_remote_apk(self, remote_path: str):
        import shlex
        from core.adb_protocol import default_adb
        out = ""
        try:
            out = default_adb.shell(self.device_id, f"pm install -r -d {shlex.quote(remote_path)}", timeout=60.0)
        except Exception as e:
            out = str(e)
        if "Success" in out:
            InfoBar.success("安装成功", f"APK 已在手机后台成功安装", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3500)
        else:
            InfoBar.error("安装失败", out, parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3500)

    def delete_entry(self, remote_path: str):
        ok, msg = FileManager.delete_remote(self.device_id, remote_path)
        if ok:
            InfoBar.info("已删除", f"文件或文件夹已删除", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2000)
            self.refresh()
        else:
            InfoBar.error("删除失败", msg, parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2500)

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

        count = 0
        for u in urls:
            local_path = u.toLocalFile()
            if os.path.exists(local_path):
                ok, _ = FileManager.push_file(self.device_id, local_path, self.current_path)
                if ok:
                    count += 1

        InfoBar.success("上传完成", f"已成功将 {count} 个文件复制进手机目录 {self.current_path}", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3000)
        self.refresh()
