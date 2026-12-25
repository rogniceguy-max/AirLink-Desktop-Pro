"""
System Tray Resident Popover, Unified 28px Bottom Status Bar, and Transfer Queue Drawer — Hardened.
"""

import os
from typing import Dict, Optional

from PyQt6.QtCore import QPoint, Qt, pyqtSignal as Signal
from PyQt6.QtGui import QAction, QCursor, QDragEnterEvent, QDropEvent, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QScrollArea,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    FluentIcon as FIF,
    PrimaryPushButton,
    PushButton,
    SubtitleLabel,
    TransparentToolButton,
)

from core.transfer_queue import TransferQueueManager, TransferTask

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
APP_ICON_PATH = os.path.join(PROJECT_ROOT, "app_icon.ico")


def _fmt_bytes(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024.0:
            return f"{num:.1f} {unit}" if unit != "B" else f"{int(num)} B"
        num /= 1024.0
    return f"{num:.1f} TB"


class BottomStatusBar(QFrame):
    """28px unified Fluent 2 bottom status bar for connection, latency, battery, and transfer queue."""

    transfer_pill_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(28)
        self.setStyleSheet(
            "BottomStatusBar {"
            "  background-color: #0B0B0D;"
            "  border-top: 1px solid rgba(255, 255, 255, 0.05);"
            "}"
        )
        self.setVisible(False)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(14)

        self.dot = QLabel(self)
        self.dot.setFixedSize(8, 8)
        self.dot.setStyleSheet("background-color: #9ca3af; border-radius: 4px;")
        layout.addWidget(self.dot)

        self.lbl_conn = CaptionLabel("未连接设备", self)
        self.lbl_conn.setStyleSheet("font-size: 11px; color: rgba(255, 255, 255, 0.80);")
        layout.addWidget(self.lbl_conn)

        self.lbl_metrics = CaptionLabel("", self)
        self.lbl_metrics.setStyleSheet("font-size: 11px; color: rgba(255, 255, 255, 0.56);")
        layout.addWidget(self.lbl_metrics)

        layout.addStretch()

        self.lbl_sessions = CaptionLabel("协同窗口: 0", self)
        self.lbl_sessions.setStyleSheet("font-size: 11px; color: rgba(255, 255, 255, 0.56);")
        layout.addWidget(self.lbl_sessions)

        self.btn_transfer = PushButton("传输队列 (0)", self)
        self.btn_transfer.setFixedHeight(22)
        self.btn_transfer.setStyleSheet(
            "PushButton { font-size: 11px; padding: 0 10px; border-radius: 10px; }"
        )
        self.btn_transfer.clicked.connect(self.transfer_pill_clicked.emit)
        layout.addWidget(self.btn_transfer)

    def update_device(self, device: Optional[Dict]):
        if not device or device.get("state") != "device":
            self.dot.setStyleSheet("background-color: #9ca3af; border-radius: 4px;")
            self.lbl_conn.setText("等待设备连接")
            self.lbl_metrics.setText("")
            return

        self.dot.setStyleSheet("background-color: #22c55e; border-radius: 4px;")
        mode_str = "Wi-Fi" if device.get("is_wireless") else "USB"
        ip_str = f" ({device['ip']})" if device.get("ip") else ""
        self.lbl_conn.setText(f"{device.get('brand', 'Android')} {device.get('model', '')} • {mode_str}{ip_str}")

        parts = []
        lat = device.get("latency_ms")
        if lat:
            parts.append(f"延迟 {lat} ms")
        bat = device.get("battery")
        if isinstance(bat, dict):
            chg = " 充电中" if bat.get("charging") else ""
            parts.append(f"电量 {bat.get('level', '--')}%{chg}")
        self.lbl_metrics.setText("  |  ".join(parts))

    def update_sessions(self, count: int):
        self.lbl_sessions.setText(f"协同窗口: {count}")

    def update_queue_summary(self, active: int, total: int):
        if active > 0:
            self.btn_transfer.setText(f"传输中 ({active}/{total})")
            self.setVisible(True)
        else:
            self.btn_transfer.setText(f"传输队列 ({total})")
            self.setVisible(False)


class _TransferRowWidget(CardWidget):
    def __init__(self, task: TransferTask, on_cancel, parent=None):
        super().__init__(parent)
        self.task_id = task.task_id
        self.setFixedHeight(68)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)

        top = QHBoxLayout()
        kind_map = {"upload": "上传", "download": "下载", "install_apk": "安装 APK"}
        self.lbl_title = BodyLabel(f"[{kind_map.get(task.kind, '传输')}] {task.filename}", self)
        self.lbl_title.setStyleSheet("font-size: 12px; font-weight: 600;")
        top.addWidget(self.lbl_title, 1)

        self.lbl_state = CaptionLabel(task.message or "排队中", self)
        self.lbl_state.setStyleSheet("font-size: 11px; color: rgba(255,255,255,0.65);")
        top.addWidget(self.lbl_state)

        self.btn_cancel = TransparentToolButton(FIF.CLOSE, self)
        self.btn_cancel.setFixedSize(22, 22)
        self.btn_cancel.setToolTip("取消传输")
        self.btn_cancel.clicked.connect(lambda: on_cancel(self.task_id))
        top.addWidget(self.btn_cancel)
        layout.addLayout(top)

        self.progress = QProgressBar(self)
        self.progress.setFixedHeight(6)
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 100)
        self.progress.setStyleSheet(
            "QProgressBar { background: rgba(255,255,255,0.10); border-radius: 3px; border: none; }"
            "QProgressBar::chunk { background: #60a5fa; border-radius: 3px; }"
        )
        layout.addWidget(self.progress)
        self._cancel_visible = True
        self.refresh(task)

    def refresh(self, task: TransferTask):
        pct = task.progress_percent
        if self.progress.value() != pct:
            self.progress.setValue(pct)
        show_cancel = task.status in ("running", "queued")
        if show_cancel != self._cancel_visible:
            self._cancel_visible = show_cancel
            self.btn_cancel.setVisible(show_cancel)
        if task.status == "running":
            spd = f" • {_fmt_bytes(task.speed_bps)}/s" if task.speed_bps > 0 else ""
            self.lbl_state.setText(f"{pct}%{spd}")
        elif task.status == "queued":
            self.lbl_state.setText("等待中")
        else:
            self.lbl_state.setText(task.message or task.status)


class TransferQueueDrawer(QDialog):
    """Floating non-blocking transfer queue panel with automatic evicted-row cleanup."""

    def __init__(self, queue_mgr: TransferQueueManager, parent=None):
        super().__init__(parent)
        self.queue_mgr = queue_mgr
        self._rows: Dict[str, _TransferRowWidget] = {}

        self.setWindowTitle("传输队列")
        self.resize(440, 360)
        self.setStyleSheet("QDialog { background-color: #141417; color: #f3f4f6; }")

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        header = QHBoxLayout()
        title = SubtitleLabel("传输队列", self)
        header.addWidget(title)
        header.addStretch()
        self.btn_clear = PushButton("清空已完成", self)
        self.btn_clear.setFixedHeight(28)
        self.btn_clear.clicked.connect(self._clear_completed)
        header.addWidget(self.btn_clear)
        root.addLayout(header)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.list_container = QWidget(scroll)
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(8)
        self.list_layout.addStretch()
        scroll.setWidget(self.list_container)
        root.addWidget(scroll, 1)

        self.lbl_empty = CaptionLabel("当前暂无传输任务，可直接将文件拖入主窗口发送至手机", self)
        self.lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty.setStyleSheet("color: rgba(255,255,255,0.52); padding: 12px 0;")
        root.addWidget(self.lbl_empty)

        self.queue_mgr.task_added.connect(self._on_task_added)
        self.queue_mgr.task_updated.connect(self._on_task_updated)
        self.queue_mgr.task_evicted.connect(self._on_task_evicted)

        for t in self.queue_mgr.tasks():
            self._on_task_added(t)

    def _on_task_added(self, task: TransferTask):
        if task.task_id in self._rows:
            self._rows[task.task_id].refresh(task)
            return
        row = _TransferRowWidget(task, self.queue_mgr.cancel_task, self.list_container)
        self._rows[task.task_id] = row
        self.list_layout.insertWidget(0, row)
        self.lbl_empty.setVisible(False)

    def _on_task_updated(self, task: TransferTask):
        row = self._rows.get(task.task_id)
        if row:
            row.refresh(task)

    def _on_task_evicted(self, task_id: str):
        w = self._rows.pop(task_id, None)
        if w is not None:
            self.list_layout.removeWidget(w)
            w.deleteLater()
        self.lbl_empty.setVisible(len(self._rows) == 0)

    def _clear_completed(self):
        self.queue_mgr.clear_completed()
        active_ids = {t.task_id for t in self.queue_mgr.tasks()}
        for tid in list(self._rows.keys()):
            if tid not in active_ids:
                w = self._rows.pop(tid)
                self.list_layout.removeWidget(w)
                w.deleteLater()
        self.lbl_empty.setVisible(len(self._rows) == 0)


class QuickTrayPopover(QFrame):
    """Frameless Fluent 2 quick-action popover anchored near the Windows system tray."""

    def __init__(self, main_win, parent=None):
        super().__init__(parent)
        self.main_win = main_win
        self.setWindowFlags(
            Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setFixedWidth(296)
        self.setAcceptDrops(True)
        self.setStyleSheet(
            "QuickTrayPopover {"
            "  background-color: #141417;"
            "  border: 1px solid rgba(255, 255, 255, 0.12);"
            "  border-radius: 12px;"
            "}"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        head = QHBoxLayout()
        title = SubtitleLabel("AirLink 快捷协同", self)
        head.addWidget(title)
        head.addStretch()
        self.lbl_badge = CaptionLabel("未连接", self)
        self.lbl_badge.setStyleSheet("color: rgba(255,255,255,0.65); font-size: 11px;")
        head.addWidget(self.lbl_badge)
        root.addLayout(head)

        btn_mirror = PrimaryPushButton("一键开启主屏协同", self, FIF.PLAY)
        btn_mirror.clicked.connect(self._launch_mirror)
        root.addWidget(btn_mirror)

        row_actions = QHBoxLayout()
        row_actions.setSpacing(8)
        btn_shot = PushButton("截屏到桌面", self, FIF.CAMERA)
        btn_shot.clicked.connect(self._take_shot)
        row_actions.addWidget(btn_shot)

        btn_open = PushButton("打开主窗口", self, FIF.HOME)
        btn_open.clicked.connect(self._show_main)
        row_actions.addWidget(btn_open)
        root.addLayout(row_actions)

        drop_hint = CaptionLabel("可将电脑文件直接拖入此处发送至手机", self)
        drop_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        drop_hint.setStyleSheet(
            "padding: 10px; border: 1px dashed rgba(255,255,255,0.18); "
            "border-radius: 8px; color: rgba(255,255,255,0.55); font-size: 11px;"
        )
        root.addWidget(drop_hint)

    def refresh_device(self, device: Optional[Dict]):
        if device and device.get("state") == "device":
            bat = device.get("battery")
            bat_s = f" • {bat['level']}%" if isinstance(bat, dict) and "level" in bat else ""
            self.lbl_badge.setText(f"{device.get('model', '已连接')}{bat_s}")
        else:
            self.lbl_badge.setText("未连接")

    def _launch_mirror(self):
        self.hide()
        self.main_win.launch_main_mirror()

    def _take_shot(self):
        self.hide()
        self.main_win.take_screenshot()

    def _show_main(self):
        self.hide()
        self.main_win.restore_from_tray()

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        self.main_win.dropEvent(event)
        self.hide()


class AirLinkTrayManager:
    """Manages Windows system tray icon, quick popover, and context menu."""

    def __init__(self, main_win):
        self.main_win = main_win
        self.popover = QuickTrayPopover(main_win)
        self.tray: Optional[QSystemTrayIcon] = None

        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        icon = QIcon(APP_ICON_PATH) if os.path.exists(APP_ICON_PATH) else main_win.windowIcon()
        self.tray = QSystemTrayIcon(icon, main_win)
        self.tray.setToolTip("AirLink Desktop Pro")

        menu = QMenu(main_win)
        act_show = QAction("打开主窗口", menu)
        act_show.triggered.connect(main_win.restore_from_tray)
        menu.addAction(act_show)

        act_mirror = QAction("一键主屏协同", menu)
        act_mirror.triggered.connect(main_win.launch_main_mirror)
        menu.addAction(act_mirror)

        act_shot = QAction("截屏保存至桌面", menu)
        act_shot.triggered.connect(main_win.take_screenshot)
        menu.addAction(act_shot)

        menu.addSeparator()
        act_quit = QAction("退出 AirLink Pro", menu)
        act_quit.triggered.connect(main_win.quit_application)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_activated)
        self.tray.show()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.popover.hide()
            self.main_win.restore_from_tray()
        elif reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.popover.isVisible():
                self.popover.hide()
                return
            self.popover.refresh_device(self.main_win.selected_device)
            self.popover.adjustSize()
            pos = QCursor.pos()
            screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen else None
            x = pos.x() - self.popover.width() // 2
            y = pos.y() - self.popover.height() - 12
            if avail:
                x = max(avail.left() + 8, min(x, avail.right() - self.popover.width() - 8))
                y = max(avail.top() + 8, min(y, avail.bottom() - self.popover.height() - 8))
            self.popover.move(QPoint(x, y))
            self.popover.show()
            self.popover.activateWindow()

    def update_device(self, device: Optional[Dict]):
        if self.popover is not None:
            self.popover.refresh_device(device)
        if self.tray:
            if device and device.get("state") == "device":
                self.tray.setToolTip(f"AirLink Pro - {device.get('brand', '')} {device.get('model', '')}")
            else:
                self.tray.setToolTip("AirLink Pro (未连接)")

    def hide(self, destroy: bool = False):
        if self.popover is not None:
            self.popover.hide()
            if destroy:
                self.popover.close()
                self.popover.deleteLater()
                self.popover = None
        if self.tray:
            self.tray.hide()
