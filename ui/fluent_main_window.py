import os
import json
import time
import threading
from typing import List, Dict, Optional, Callable, Any
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QGridLayout, QFrame, QSizePolicy, QApplication, QFileDialog
)
from PyQt6.QtCore import Qt, QSize, QPoint, QMimeData, QUrl, QTimer, QThread, pyqtSignal as Signal
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QIcon, QPixmap, QCursor, QDrag, QKeySequence, QShortcut

from qfluentwidgets import (
    FluentWindow, NavigationItemPosition, ScrollArea,
    CardWidget, ElevatedCardWidget, SimpleCardWidget,
    PrimaryPushButton, PushButton, SwitchButton, SearchLineEdit, LineEdit, ComboBox,
    TitleLabel, SubtitleLabel, BodyLabel, CaptionLabel,
    InfoBar, InfoBarPosition, FluentIcon as FIF, setTheme, Theme
)

from core.adb_worker import AdbEngine, DeviceScanWorker
from core.window_manager import SessionManager
from core.icon_extractor import IconExtractor
from core.media_hub import MediaHub
from core.clipboard_sync import ClipboardSyncWorker
from core.notification_worker import NotificationWorker
from core.file_manager import FileManager
from core.transfer_queue import TransferQueueManager
from ui.virtual_gallery import VirtualPhotoGalleryInterface
from ui.tray_and_chrome import BottomStatusBar, TransferQueueDrawer, AirLinkTrayManager
from core.ime_injector import ImeInjector
from ui.fluent_pair_dialog import FluentPairDialog
from ui.fluent_photo_preview import PhotoPreviewDialog
from ui.fluent_file_explorer import FileExplorerWidget
from ui.fluent_tablet_dialog import TabletAppPickerDialog

from core.otp_extractor import OtpClipboardGuard
from core.url_handoff import extract_safe_url, is_pure_url, open_url_on_pc, push_url_to_phone
from ui.command_palette import CommandPaletteDialog
from ui.webcam_interface import WebcamInterface
from ui.theme_tokens import AmbientBackdropWidget, HairlineDivider, TOKENS, build_borderless_qss
from core.app_paths import (
    APP_AUMID, APP_DISPLAY_NAME, get_settings_path, get_icon_dir, atomic_write_json, get_logger
)
from core.daemon_client import default_daemon

SUBTITLE_COLOR = TOKENS["text_secondary"]
_HOTKEY_ID_PALETTE = 0xA11C

_log = get_logger("main_window")
SETTINGS_FILE = get_settings_path()

def create_page_header(title_text: str, subtitle_text: str, parent: QWidget) -> QVBoxLayout:
    """ 创建全界面统一规范的无边框页面头部 """
    header_box = QVBoxLayout()
    header_box.setSpacing(2)

    title = TitleLabel(title_text, parent)
    title.setStyleSheet(f"font-size: 22px; font-weight: 600; color: {TOKENS['text_primary']};")
    header_box.addWidget(title)

    subtitle = CaptionLabel(subtitle_text, parent)
    subtitle.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
    header_box.addWidget(subtitle)

    return header_box


# -------------------------------------------------------------------------
# 1. Custom Status Capsule (6px 语义状态点 + 无边框轻量药丸)
# -------------------------------------------------------------------------
class StatusCapsule(QWidget):
    """ 极简无边框设备在线/离线状态点 """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(26)
        self.setObjectName("statusPill")
        self.setStyleSheet(
            f"QWidget#statusPill {{ background-color: {TOKENS['bg_elevated_1']}; border: none; border-radius: 13px; }}"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 11, 0)
        lay.setSpacing(6)
        self._dot = QWidget(self)
        self._dot.setFixedSize(6, 6)
        self._lbl = QLabel("离线", self)
        self._lbl.setStyleSheet(f"color: {TOKENS['text_secondary']}; font-size: 12px; font-weight: 600; background: transparent;")
        lay.addWidget(self._dot)
        lay.addWidget(self._lbl)
        self.set_offline()

    def set_online(self):
        self._dot.setStyleSheet(f"background-color: {TOKENS['dot_online']}; border-radius: 3px;")
        self._lbl.setText("在线")
        self._lbl.setStyleSheet(f"color: {TOKENS['text_primary']}; font-size: 12px; font-weight: 600; background: transparent;")

    def set_offline(self):
        self._dot.setStyleSheet(f"background-color: {TOKENS['dot_offline']}; border-radius: 3px;")
        self._lbl.setText("离线")
        self._lbl.setStyleSheet(f"color: {TOKENS['text_secondary']}; font-size: 12px; font-weight: 600; background: transparent;")


# -------------------------------------------------------------------------
# 2. Square App Card (图标为圆角方框 文字居中在框外)
# -------------------------------------------------------------------------
class SquareAppCard(QWidget):
    """ 纯净 Fluent 2 应用卡片：无外层多余灰框，仅应用图标为圆角方框，文字居中在框外 """
    def __init__(self, app: Dict, icon: QIcon, on_click_callback, parent=None):
        super().__init__(None)
        self.app = app
        self.on_click_callback = on_click_callback
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setFixedSize(94, 98)
        self.setToolTip(f"{app['name']}\n{app['pkg']}\n点击在桌面独立开窗运行")

        self.setStyleSheet("""
            SquareAppCard {
                background: transparent;
                border: none;
            }
            SquareAppCard:hover {
                background: rgba(255, 255, 255, 0.08);
                border-radius: 10px;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 6, 4, 6)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # 56x56 HD Icon (应用的框)
        self.icon_lbl = QLabel(self)
        self.icon_lbl.setPixmap(icon.pixmap(56, 56))
        self.icon_lbl.setFixedSize(56, 56)
        self.icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_lbl.setStyleSheet("background: transparent; border: none;")
        layout.addWidget(self.icon_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

        # Name label (字体在框外)
        display_name = app["name"]
        self.name_lbl = QLabel(display_name, self)
        self.name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name_lbl.setStyleSheet("""
            QLabel {
                font-weight: 500;
                font-size: 12px;
                color: #FFFFFF;
                background: transparent;
                border: none;
            }
        """)
        self.name_lbl.setFixedWidth(86)
        layout.addWidget(self.name_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.on_click_callback(self.app)
        super().mousePressEvent(event)


# -------------------------------------------------------------------------
# 4. Workspace Interface (协同主页 - 纯粹聚焦跨屏体验 零括号)
# -------------------------------------------------------------------------
class WorkspaceInterface(ScrollArea):
    def __init__(self, main_win, parent=None):
        super().__init__(None)
        self.main_win = main_win
        self.setObjectName("workspaceInterface")
        self.view = AmbientBackdropWidget(self)
        self.view.setObjectName("borderlessCanvas")
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.enableTransparentBackground()

        self.layout = QVBoxLayout(self.view)
        self.layout.setContentsMargins(32, 24, 32, 24)
        self.layout.setSpacing(20)

        # Top Header Row + Command Palette Trigger
        top_row = QHBoxLayout()
        header_box = create_page_header("协同主页", "极简无边框跨屏协同 · 支持高帧率音频回传与全局命令面板", self.view)
        top_row.addLayout(header_box)
        top_row.addStretch()

        self.btn_palette = QPushButton("命令面板  Ctrl+K", self.view)
        self.btn_palette.setProperty("airlinkCta", "secondary")
        self.btn_palette.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_palette.setFixedHeight(34)
        self.btn_palette.clicked.connect(self.main_win.open_command_palette)
        top_row.addWidget(self.btn_palette, alignment=Qt.AlignmentFlag.AlignVCenter)
        self.layout.addLayout(top_row)

        # Device Status Strip (无边框通栏)
        self.device_card = QWidget(self.view)
        d_layout = QHBoxLayout(self.device_card)
        d_layout.setContentsMargins(0, 4, 0, 4)
        d_layout.setSpacing(14)

        self.status_capsule = StatusCapsule(self.device_card)
        d_layout.addWidget(self.status_capsule)

        dev_text_box = QVBoxLayout()
        dev_text_box.setSpacing(2)
        self.lbl_device_name = SubtitleLabel("未检测到在线设备", self.device_card)
        self.lbl_device_details = CaptionLabel("请使用 USB 数据线连接手机 或点击右侧无线配对向导接入", self.device_card)
        self.lbl_device_details.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        dev_text_box.addWidget(self.lbl_device_name)
        dev_text_box.addWidget(self.lbl_device_details)
        d_layout.addLayout(dev_text_box)

        d_layout.addStretch()

        self.combo_devices = ComboBox(self.device_card)
        self.combo_devices.setFixedWidth(160)
        self.combo_devices.currentIndexChanged.connect(self.main_win.on_device_combobox_changed)
        self.combo_devices.setVisible(False)
        d_layout.addWidget(self.combo_devices)

        self.btn_pair = QPushButton("无线配对向导", self.device_card)
        self.btn_pair.setProperty("airlinkCta", "secondary")
        self.btn_pair.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_pair.clicked.connect(self.main_win.open_pair_dialog)
        d_layout.addWidget(self.btn_pair)

        self.btn_refresh = QPushButton("扫描刷新", self.device_card)
        self.btn_refresh.setProperty("airlinkCta", "ghost")
        self.btn_refresh.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_refresh.clicked.connect(self.main_win.manual_refresh_devices)
        d_layout.addWidget(self.btn_refresh)

        self.layout.addWidget(self.device_card)

        # mDNS 无线设备发现轻量浮条
        self.mdns_card = QWidget(self.view)
        self.mdns_card.setObjectName("mdnsStrip")
        self.mdns_card.setStyleSheet(
            f"QWidget#mdnsStrip {{ background-color: {TOKENS['bg_elevated_1']}; border: none; border-radius: 12px; }}"
        )
        m_layout = QHBoxLayout(self.mdns_card)
        m_layout.setContentsMargins(16, 10, 16, 10)
        self.lbl_mdns_info = CaptionLabel("发现局域网无线调试设备", self.mdns_card)
        self.lbl_mdns_info.setStyleSheet(f"color: {TOKENS['text_primary']}; font-weight: 600; font-size: 13px; background: transparent;")
        m_layout.addWidget(self.lbl_mdns_info)
        m_layout.addStretch()
        self.btn_mdns_connect = QPushButton("一键直连", self.mdns_card)
        self.btn_mdns_connect.setProperty("airlinkCta", "primary")
        self.btn_mdns_connect.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_mdns_connect.setFixedHeight(32)
        self.btn_mdns_connect.clicked.connect(self.main_win.connect_discovered_mdns)
        m_layout.addWidget(self.btn_mdns_connect)
        self.mdns_card.setVisible(False)
        self.layout.addWidget(self.mdns_card)

        self.layout.addWidget(HairlineDivider(self.view))

        # Hero Screen Mirror Section (无边框高对比主 CTA)
        self.hero_card = QWidget(self.view)
        hero_layout = QVBoxLayout(self.hero_card)
        hero_layout.setContentsMargins(0, 4, 0, 4)
        hero_layout.setSpacing(14)

        hero_top = QHBoxLayout()
        hero_text = QVBoxLayout()
        hero_text.setSpacing(3)
        h_title = SubtitleLabel("跨屏协同体验", self.hero_card)
        h_desc = CaptionLabel("Direct3D 11 硬件硬解 · 支持无边框投屏、息屏操控、音频回传与物理键盘直通", self.hero_card)
        h_desc.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        hero_text.addWidget(h_title)
        hero_text.addWidget(h_desc)
        hero_top.addLayout(hero_text)

        hero_top.addStretch()

        self.btn_launch_desktop = QPushButton("平板与桌面模式", self.hero_card)
        self.btn_launch_desktop.setProperty("airlinkCta", "secondary")
        self.btn_launch_desktop.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_launch_desktop.setFixedHeight(38)
        self.btn_launch_desktop.clicked.connect(self.main_win.launch_desktop_mode)
        hero_top.addWidget(self.btn_launch_desktop)

        self.btn_launch_mirror = QPushButton("启动主屏协同", self.hero_card)
        self.btn_launch_mirror.setProperty("airlinkCta", "primary")
        self.btn_launch_mirror.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_launch_mirror.setFixedHeight(38)
        self.btn_launch_mirror.clicked.connect(self.main_win.launch_main_mirror)
        hero_top.addWidget(self.btn_launch_mirror)
        hero_layout.addLayout(hero_top)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(12)
        self.sw_screen_off = SwitchButton(self.hero_card)
        self.sw_screen_off.setChecked(True)
        self.sw_screen_off.setOnText("")
        self.sw_screen_off.setOffText("")
        ctrl_row.addWidget(BodyLabel("息屏启动:", self.hero_card))
        ctrl_row.addWidget(self.sw_screen_off)
        ctrl_row.addStretch()
        hero_layout.addLayout(ctrl_row)
        self.layout.addWidget(self.hero_card)

        self.layout.addWidget(HairlineDivider(self.view))

        # Quick Actions Section (无边框轻量药丸组)
        self.tools_card = QWidget(self.view)
        tools_layout = QVBoxLayout(self.tools_card)
        tools_layout.setContentsMargins(0, 4, 0, 4)
        tools_layout.setSpacing(12)

        t_title = SubtitleLabel("设备快捷操作", self.tools_card)
        t_desc = CaptionLabel("截屏直存、屏幕旋转、剪贴板链接瞬移至手机与无线模式切换", self.tools_card)
        t_desc.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        tools_layout.addWidget(t_title)
        tools_layout.addWidget(t_desc)

        tools_row = QHBoxLayout()
        tools_row.setSpacing(10)

        self.btn_screenshot = QPushButton("截屏直存桌面", self.tools_card)
        self.btn_screenshot.setProperty("airlinkCta", "secondary")
        self.btn_screenshot.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_screenshot.clicked.connect(self.main_win.take_screenshot)
        tools_row.addWidget(self.btn_screenshot)

        self.btn_rotate = QPushButton("旋转屏幕", self.tools_card)
        self.btn_rotate.setProperty("airlinkCta", "secondary")
        self.btn_rotate.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_rotate.clicked.connect(self.main_win.rotate_screen)
        tools_row.addWidget(self.btn_rotate)

        self.btn_open_url_phone = QPushButton("手机打开链接", self.tools_card)
        self.btn_open_url_phone.setProperty("airlinkCta", "secondary")
        self.btn_open_url_phone.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_open_url_phone.setToolTip("读取输入框或剪贴板中的链接，直接在手机浏览器打开")
        self.btn_open_url_phone.clicked.connect(lambda: self.main_win.push_url_to_phone_action())
        tools_row.addWidget(self.btn_open_url_phone)

        self.btn_switch_wireless = QPushButton("一键转无线", self.tools_card)
        self.btn_switch_wireless.setProperty("airlinkCta", "secondary")
        self.btn_switch_wireless.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_switch_wireless.clicked.connect(self.main_win.switch_to_wireless)
        tools_row.addWidget(self.btn_switch_wireless)

        self.btn_disconnect = QPushButton("断开连接", self.tools_card)
        self.btn_disconnect.setProperty("airlinkCta", "ghost")
        self.btn_disconnect.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_disconnect.clicked.connect(self.main_win.disconnect_device)
        tools_row.addWidget(self.btn_disconnect)

        tools_row.addStretch()
        tools_layout.addLayout(tools_row)
        self.layout.addWidget(self.tools_card)

        self.layout.addWidget(HairlineDivider(self.view))

        # Quick Text & URL Injection Section
        self.text_inject_card = QWidget(self.view)
        ti_layout = QVBoxLayout(self.text_inject_card)
        ti_layout.setContentsMargins(0, 4, 0, 4)
        ti_layout.setSpacing(10)

        ti_title = SubtitleLabel("快捷文本与链接直投", self.text_inject_card)
        ti_desc = CaptionLabel("使用电脑输入法打字按回车投递至手机当前光标处，或粘贴链接点击手机打开", self.text_inject_card)
        ti_desc.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        ti_layout.addWidget(ti_title)
        ti_layout.addWidget(ti_desc)

        ti_row = QHBoxLayout()
        ti_row.setSpacing(10)
        self.input_text = LineEdit(self.text_inject_card)
        self.input_text.setPlaceholderText("在此输入中文文本或 http/https 网址，按回车立即直投手机...")
        self.input_text.returnPressed.connect(self.main_win.send_quick_text)
        ti_row.addWidget(self.input_text)

        self.btn_send_text = QPushButton("发送到手机", self.text_inject_card)
        self.btn_send_text.setProperty("airlinkCta", "primary")
        self.btn_send_text.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_send_text.setFixedHeight(34)
        self.btn_send_text.clicked.connect(self.main_win.send_quick_text)
        ti_row.addWidget(self.btn_send_text)

        ti_layout.addLayout(ti_row)
        self.layout.addWidget(self.text_inject_card)

        self.layout.addStretch()

    def update_device_info(self, target: Optional[Dict]):
        if not target:
            self.status_capsule.set_offline()
            self.lbl_device_name.setText("未检测到在线设备")
            self.lbl_device_details.setText("请使用 USB 数据线连接手机 或点击右侧无线配对向导接入")
            self.btn_launch_mirror.setEnabled(False)
            self.btn_launch_desktop.setEnabled(False)
            self.btn_screenshot.setEnabled(False)
            self.btn_rotate.setEnabled(False)
            self.btn_open_url_phone.setEnabled(False)
            self.btn_switch_wireless.setEnabled(False)
            self.btn_disconnect.setEnabled(False)
            self.input_text.setEnabled(False)
            self.btn_send_text.setEnabled(False)
        else:
            self.status_capsule.set_online()
            conn_str = f"5GHz Wi-Fi {target['ip']}" if target["is_wireless"] else "USB 高速直连"
            bat_str = f" · 电池 {target['battery']['level']}%" if target.get("battery") else ""
            lat_str = f" · 延迟 {target['latency_ms']}ms" if target.get("latency_ms") else ""

            self.lbl_device_name.setText(f"{target['brand']} {target['model']}")
            self.lbl_device_details.setText(f"设备号 {target['id']} · {conn_str}{bat_str}{lat_str}")

            self.btn_launch_mirror.setEnabled(True)
            self.btn_launch_desktop.setEnabled(True)
            self.btn_screenshot.setEnabled(True)
            self.btn_rotate.setEnabled(True)
            self.btn_open_url_phone.setEnabled(True)
            self.btn_switch_wireless.setEnabled(not target["is_wireless"])
            self.btn_disconnect.setEnabled(True)
            self.input_text.setEnabled(True)
            self.btn_send_text.setEnabled(True)


# -------------------------------------------------------------------------

# -------------------------------------------------------------------------
# 4.5 Asynchronous Loaders (0 主线程阻塞异步并发加载管线)
# -------------------------------------------------------------------------
class _AsyncTaskThread(QThread):
    """通用轻量后台任务线程，避免任何 ADB / 文件 / 系统通知调用阻塞 Qt 主线程"""
    finished_result = Signal(object)

    def __init__(self, fn: Callable[[], Any], parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        try:
            res = self._fn()
            self.finished_result.emit(("ok", res))
        except Exception as e:
            self.finished_result.emit(("err", str(e)))


class AppLoaderThread(QThread):
    """ 后台异步获取已安装应用列表并在后台预热图标 杜绝阻塞 GUI 主线程 """
    apps_loaded = Signal(list)

    def __init__(self, device_id: str, force_refresh: bool = False, parent=None):
        super().__init__(None)
        self.device_id = device_id
        self.force_refresh = force_refresh
        self._is_stopped = False

    def stop(self):
        self._is_stopped = True

    def run(self):
        if not self.device_id or self._is_stopped:
            self.apps_loaded.emit([])
            return
        apps = AdbEngine.get_installed_apps(self.device_id, force_refresh=self.force_refresh)
        if self._is_stopped:
            return
        # 严禁在后台线程构造 QPixmap/QIcon；仅由 get_installed_apps 在后台完成磁盘图标提取，主线程再加载 QPixmap
        if not self._is_stopped:
            self.apps_loaded.emit(apps)


class PhotoIndexerThread(QThread):
    """ 后台异步索引手机全量相册与截屏列表线程 杜绝阻塞 GUI 主线程 """
    photos_indexed = Signal(list)

    def __init__(self, device_id: str, parent=None):
        super().__init__(None)
        self.device_id = device_id
        self._is_stopped = False

    def stop(self):
        self._is_stopped = True

    def run(self):
        if not self.device_id or self._is_stopped:
            self.photos_indexed.emit([])
            return
        names = MediaHub.get_all_photo_names(self.device_id)
        if not self._is_stopped:
            self.photos_indexed.emit(names)


# 5. App Hub Interface (应用中心：原装图标 + 响应式密集自适应网格)
# -------------------------------------------------------------------------
class AppHubInterface(ScrollArea):
    def __init__(self, main_win, parent=None):
        super().__init__(None)
        self.main_win = main_win
        self.setObjectName("appHubInterface")
        self.view = QWidget(self)
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.enableTransparentBackground()

        self.layout = QVBoxLayout(self.view)
        self.layout.setContentsMargins(28, 20, 28, 20)
        self.layout.setSpacing(16)

        # Header
        header_row = QHBoxLayout()
        title_box = create_page_header("应用中心", "在 Windows 桌面上以独立窗口多任务运行手机应用 原装图标与响应式网格", self.view)
        header_row.addLayout(title_box)

        header_row.addStretch()

        self.search_input = SearchLineEdit(self.view)
        self.search_input.setPlaceholderText("搜索应用名称或包名...")
        self.search_input.setFixedWidth(240)
        self._pending_query = ""
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(120)
        self._search_timer.timeout.connect(lambda: self.filter_apps(self._pending_query))
        self.search_input.textChanged.connect(self._on_search_text_changed)
        header_row.addWidget(self.search_input)

        self.btn_refresh = PushButton("刷新列表", self.view, FIF.SYNC)
        self.btn_refresh.clicked.connect(lambda: self.main_win.load_installed_apps(force_refresh=True))
        header_row.addWidget(self.btn_refresh)

        self.layout.addLayout(header_row)

        # App Grid Widget
        self.grid_widget = QWidget(self.view)
        self.grid_layout = QGridLayout(self.grid_widget)
        self.grid_layout.setContentsMargins(0, 0, 0, 0)
        self.grid_layout.setHorizontalSpacing(14)
        self.grid_layout.setVerticalSpacing(16)
        self.grid_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.layout.addWidget(self.grid_widget)
        self.layout.addStretch()

        self.app_cards: List[SquareAppCard] = []
        self._last_cols = 0
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(80)
        self._resize_timer.timeout.connect(self._on_resize_debounced)

    def calculate_cols(self) -> int:
        w = self.viewport().width()
        if w < 500:
            w = max(600, self.main_win.width() - 240)
        return max(6, (w - 20) // 108)

    def show_loading(self):
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.app_cards.clear()
        
        loading_box = QWidget(self.grid_widget)
        l_layout = QVBoxLayout(loading_box)
        l_layout.setContentsMargins(20, 48, 20, 48)
        l_lbl = SubtitleLabel("正在快速同步已安装应用列表与原生图标...", loading_box)
        l_lbl.setStyleSheet(f"color: {TOKENS['text_secondary']};")
        l_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        l_layout.addWidget(l_lbl)
        self.grid_layout.addWidget(loading_box, 0, 0)

    def _on_search_text_changed(self, text: str):
        self._pending_query = text
        self._search_timer.start()

    def _on_resize_debounced(self):
        cols = self.calculate_cols()
        if cols != self._last_cols and self.app_cards:
            self.reflow_grid()

    def render_apps(self, apps: List[Dict]):
        self.grid_widget.setUpdatesEnabled(False)
        try:
            while self.grid_layout.count():
                item = self.grid_layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            self.app_cards.clear()

            if not apps:
                empty_box = QWidget(self.grid_widget)
                e_layout = QVBoxLayout(empty_box)
                e_layout.setContentsMargins(20, 48, 20, 48)
                e_lbl = SubtitleLabel("暂未检测到应用列表 请先连接设备并点击扫描刷新", empty_box)
                e_lbl.setStyleSheet(f"color: {TOKENS['text_secondary']};")
                e_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                e_layout.addWidget(e_lbl)
                self.grid_layout.addWidget(empty_box, 0, 0)
                return

            cols = self.calculate_cols()
            self._last_cols = cols
            device_id = self.main_win.selected_device["id"] if self.main_win.selected_device else ""

            for idx, app in enumerate(apps):
                r = idx // cols
                c = idx % cols
                icon = IconExtractor.get_app_icon(device_id, app["pkg"])
                card = SquareAppCard(app, icon, self.main_win.launch_app_window, self.grid_widget)
                self.grid_layout.addWidget(card, r, c)
                self.app_cards.append(card)
        finally:
            self.grid_widget.setUpdatesEnabled(True)

    def reflow_grid(self):
        if not self.app_cards:
            return
        self.grid_widget.setUpdatesEnabled(False)
        try:
            cols = self.calculate_cols()
            self._last_cols = cols
            visible_idx = 0
            for card in self.app_cards:
                if card.isVisible():
                    r = visible_idx // cols
                    c = visible_idx % cols
                    self.grid_layout.addWidget(card, r, c)
                    visible_idx += 1
        finally:
            self.grid_widget.setUpdatesEnabled(True)

    def filter_apps(self, query: str):
        q = query.strip().lower()
        self.grid_widget.setUpdatesEnabled(False)
        try:
            cols = self.calculate_cols()
            visible_idx = 0

            for card in self.app_cards:
                match = (not q) or (q in card.app["name"].lower() or q in card.app["pkg"].lower())
                card.setVisible(match)
                if match:
                    r = visible_idx // cols
                    c = visible_idx % cols
                    self.grid_layout.addWidget(card, r, c)
                    visible_idx += 1
        finally:
            self.grid_widget.setUpdatesEnabled(True)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(60, self.reflow_grid)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.app_cards:
            self._resize_timer.start()


# -------------------------------------------------------------------------
# 7. Dedicated File Transfer Interface (全量文件目录浏览器 + 拖拽复制进手机)
# -------------------------------------------------------------------------
class FileTransferInterface(ScrollArea):
    """ 文件传输板块：集成手机内部存储全量文件浏览器 支持拖拽复制进目录 """
    def __init__(self, main_win, parent=None):
        super().__init__(None)
        self.main_win = main_win
        self.setObjectName("fileTransferInterface")
        self.view = QWidget(self)
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.enableTransparentBackground()

        self.layout = QVBoxLayout(self.view)
        self.layout.setContentsMargins(28, 20, 28, 20)
        self.layout.setSpacing(16)

        # Header
        header_box = create_page_header("文件传输", "电脑与手机极速互传文件 浏览内部存储并支持拖拽上传与下载", self.view)
        self.layout.addLayout(header_box)

        # File Explorer Component
        self.explorer = FileExplorerWidget(self.main_win, self.view)
        self.layout.addWidget(self.explorer, stretch=1)

    def update_device(self, device_id: str):
        self.explorer.set_device_id(device_id)


# -------------------------------------------------------------------------
# 8. Settings Interface (偏好设置 严格零括号)
# -------------------------------------------------------------------------
class SettingsInterface(ScrollArea):
    def __init__(self, main_win, parent=None):
        super().__init__(None)
        self.main_win = main_win
        self.setObjectName("settingsInterface")
        self.view = QWidget(self)
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.enableTransparentBackground()

        self.layout = QVBoxLayout(self.view)
        self.layout.setContentsMargins(28, 20, 28, 20)
        self.layout.setSpacing(16)

        # Header
        header_box = create_page_header("偏好设置", "根据网络环境与设备性能微调画质与高级选项 配置自动持久化保存", self.view)
        self.layout.addLayout(header_box)

        # Quality Section (无边框分区)
        q_card = QWidget(self.view)
        ql = QVBoxLayout(q_card)
        ql.setContentsMargins(0, 6, 0, 6)
        ql.setSpacing(14)
        ql.addWidget(SubtitleLabel("画质与性能预设", q_card))

        # Resolution Row
        r_row = QHBoxLayout()
        r_row.addWidget(BodyLabel("副屏与多窗口分辨率:", q_card))
        r_row.addStretch()
        self.combo_res = ComboBox(q_card)
        self.combo_res.addItems([
            "720x1600 推荐竖屏",
            "1080x2400 超清竖屏",
            "1920x1080 平板桌面横屏推荐",
            "2560x1440 2K大屏桌面"
        ])
        self.combo_res.setFixedWidth(240)
        self.combo_res.currentIndexChanged.connect(self.save_config)
        r_row.addWidget(self.combo_res)
        ql.addLayout(r_row)

        # FPS Row
        f_row = QHBoxLayout()
        f_row.addWidget(BodyLabel("最大帧率 硬件加速:", q_card))
        f_row.addStretch()
        self.combo_fps = ComboBox(q_card)
        self.combo_fps.addItems(["120 FPS 极速高刷", "60 FPS 流畅推荐", "30 FPS 省电模式"])
        self.combo_fps.setFixedWidth(240)
        self.combo_fps.currentIndexChanged.connect(self.save_config)
        f_row.addWidget(self.combo_fps)
        ql.addLayout(f_row)

        # Bitrate Row
        b_row = QHBoxLayout()
        b_row.addWidget(BodyLabel("传输码率:", q_card))
        b_row.addStretch()
        self.combo_bitrate = ComboBox(q_card)
        self.combo_bitrate.addItems(["24M 原画超清", "16M 超清推荐", "8M 低带宽"])
        self.combo_bitrate.setFixedWidth(240)
        self.combo_bitrate.currentIndexChanged.connect(self.save_config)
        b_row.addWidget(self.combo_bitrate)
        ql.addLayout(b_row)

        # Keyboard Mode Row (键盘输入模式)
        k_row = QHBoxLayout()
        k_row.addWidget(BodyLabel("键盘输入模式:", q_card))
        k_row.addStretch()
        self.combo_kbd = ComboBox(q_card)
        self.combo_kbd.addItems([
            "UHID 物理内核键盘 推荐 配合手机输入法",
            "SDK 软件注入模式 兼容模式"
        ])
        self.combo_kbd.setFixedWidth(240)
        self.combo_kbd.currentIndexChanged.connect(self.save_config)
        k_row.addWidget(self.combo_kbd)
        ql.addLayout(k_row)

        self.layout.addWidget(q_card)
        self.layout.addWidget(HairlineDivider(self.view))

        # Features Section (无边框分区)
        f_card = QWidget(self.view)
        fl = QVBoxLayout(f_card)
        fl.setContentsMargins(0, 6, 0, 6)
        fl.setSpacing(14)
        fl.addWidget(SubtitleLabel("系统级协同特性", f_card))

        # Stay awake
        sw1_row = QHBoxLayout()
        sw1_row.addWidget(BodyLabel("系统防休眠 保持后台稳定连接:", f_card))
        sw1_row.addStretch()
        self.sw_stay_awake = SwitchButton(f_card)
        self.sw_stay_awake.setChecked(True)
        self.sw_stay_awake.setOnText("")
        self.sw_stay_awake.setOffText("")
        self.sw_stay_awake.checkedChanged.connect(self.save_config)
        sw1_row.addWidget(self.sw_stay_awake)
        fl.addLayout(sw1_row)

        # Audio
        sw2_row = QHBoxLayout()
        sw2_row.addWidget(BodyLabel("声音回传 手机音频在电脑实时播放:", f_card))
        sw2_row.addStretch()
        self.sw_audio = SwitchButton(f_card)
        self.sw_audio.setChecked(True)
        self.sw_audio.setOnText("")
        self.sw_audio.setOffText("")
        self.sw_audio.checkedChanged.connect(self.save_config)
        sw2_row.addWidget(self.sw_audio)
        fl.addLayout(sw2_row)

        # Window Always on Top
        sw3_row = QHBoxLayout()
        sw3_row.addWidget(BodyLabel("窗口置顶 协同窗口始终置顶显示:", f_card))
        sw3_row.addStretch()
        self.sw_top = SwitchButton(f_card)
        self.sw_top.setChecked(True)
        self.sw_top.setOnText("")
        self.sw_top.setOffText("")
        self.sw_top.checkedChanged.connect(self.save_config)
        sw3_row.addWidget(self.sw_top)
        fl.addLayout(sw3_row)

        # Notification Switch
        sw4_row = QHBoxLayout()
        sw4_row.addWidget(BodyLabel("手机通知流转 Windows 原生通知提醒:", f_card))
        sw4_row.addStretch()
        self.sw_notification = SwitchButton(f_card)
        self.sw_notification.setChecked(True)
        self.sw_notification.setOnText("")
        self.sw_notification.setOffText("")
        self.sw_notification.checkedChanged.connect(self.save_config)
        sw4_row.addWidget(self.sw_notification)
        fl.addLayout(sw4_row)

        # Borderless Mirror Switch
        sw5_row = QHBoxLayout()
        sw5_row.addWidget(BodyLabel("无边框投屏窗口 隐藏系统标题栏与窗框:", f_card))
        sw5_row.addStretch()
        self.sw_borderless = SwitchButton(f_card)
        self.sw_borderless.setChecked(True)
        self.sw_borderless.setOnText("")
        self.sw_borderless.setOffText("")
        self.sw_borderless.checkedChanged.connect(self.save_config)
        sw5_row.addWidget(self.sw_borderless)
        fl.addLayout(sw5_row)

        # OTP Auto-Extraction & 60s Auto-Wipe Switch
        sw6_row = QHBoxLayout()
        sw6_row.addWidget(BodyLabel("验证码自动提取 静默复制并在 60 秒后自动清除:", f_card))
        sw6_row.addStretch()
        self.sw_otp_auto = SwitchButton(f_card)
        self.sw_otp_auto.setChecked(True)
        self.sw_otp_auto.setOnText("")
        self.sw_otp_auto.setOffText("")
        self.sw_otp_auto.checkedChanged.connect(self.save_config)
        sw6_row.addWidget(self.sw_otp_auto)
        fl.addLayout(sw6_row)

        # Bidirectional URL Handoff Switch
        sw7_row = QHBoxLayout()
        sw7_row.addWidget(BodyLabel("链接双向瞬移 手机复制网址时在电脑一键打开:", f_card))
        sw7_row.addStretch()
        self.sw_url_handoff = SwitchButton(f_card)
        self.sw_url_handoff.setChecked(True)
        self.sw_url_handoff.setOnText("")
        self.sw_url_handoff.setOffText("")
        self.sw_url_handoff.checkedChanged.connect(self.save_config)
        sw7_row.addWidget(self.sw_url_handoff)
        fl.addLayout(sw7_row)

        self.layout.addWidget(f_card)
        self.layout.addStretch()

        self.load_config()

    def get_config(self) -> dict:
        return {
            "new_display": self.combo_res.currentText().split(" ")[0],
            "max_fps": int(self.combo_fps.currentText().split(" ")[0]),
            "bitrate": self.combo_bitrate.currentText().split(" ")[0],
            "keyboard_mode": "uhid" if "UHID" in self.combo_kbd.currentText() else "sdk",
            "stay_awake": self.sw_stay_awake.isChecked(),
            "audio": self.sw_audio.isChecked(),
            "always_on_top": self.sw_top.isChecked(),
            "notifications": self.sw_notification.isChecked(),
            "borderless_mirror": self.sw_borderless.isChecked(),
            "otp_auto_copy": self.sw_otp_auto.isChecked(),
            "url_handoff": self.sw_url_handoff.isChecked(),
        }

    def save_config(self):
        cfg = self.get_config()
        if hasattr(self.main_win, "notif_worker"):
            self.main_win.notif_worker.set_enabled(cfg.get("notifications", True))
        cfg["schema_version"] = 1
        try:
            atomic_write_json(SETTINGS_FILE, cfg)
        except Exception as e:
            _log.warning("Failed to save settings: %s", e)

    def load_config(self):
        if not os.path.exists(SETTINGS_FILE):
            return
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)

            res_val = cfg.get("new_display", "720x1600")
            for i in range(self.combo_res.count()):
                if res_val in self.combo_res.itemText(i):
                    self.combo_res.setCurrentIndex(i)
                    break

            fps_val = str(cfg.get("max_fps", 60))
            for i in range(self.combo_fps.count()):
                if fps_val in self.combo_fps.itemText(i):
                    self.combo_fps.setCurrentIndex(i)
                    break

            bit_val = cfg.get("bitrate", "16M")
            for i in range(self.combo_bitrate.count()):
                if bit_val in self.combo_bitrate.itemText(i):
                    self.combo_bitrate.setCurrentIndex(i)
                    break

            kbd_val = cfg.get("keyboard_mode", "uhid")
            for i in range(self.combo_kbd.count()):
                if ("UHID" in self.combo_kbd.itemText(i) and kbd_val == "uhid") or ("SDK" in self.combo_kbd.itemText(i) and kbd_val == "sdk"):
                    self.combo_kbd.setCurrentIndex(i)
                    break

            self.sw_stay_awake.setChecked(cfg.get("stay_awake", True))
            self.sw_audio.setChecked(cfg.get("audio", True))
            self.sw_top.setChecked(cfg.get("always_on_top", True))
            notif_en = cfg.get("notifications", True)
            self.sw_notification.setChecked(notif_en)
            self.sw_borderless.setChecked(cfg.get("borderless_mirror", True))
            self.sw_otp_auto.setChecked(cfg.get("otp_auto_copy", True))
            self.sw_url_handoff.setChecked(cfg.get("url_handoff", True))
            if hasattr(self.main_win, "notif_worker"):
                self.main_win.notif_worker.set_enabled(notif_en)
        except Exception:
            pass


# -------------------------------------------------------------------------
# 9. Main Window: FluentWindow
# -------------------------------------------------------------------------
class FluentMainWindow(FluentWindow):
    _otp_dispatch_signal = Signal(object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("AirLink Pro")
        self.resize(1060, 740)
        self.setMinimumSize(880, 580)

        self.session_mgr = SessionManager()
        self.transfer_mgr = TransferQueueManager(self)
        self._force_quit = False
        self._tray_hint_shown = False

        self.devices: List[Dict] = []
        self.selected_device: Optional[Dict] = None
        self.installed_apps: List[Dict] = []
        self.discovered_mdns_devices: List[Dict] = []
        self._loaded_device_id: Optional[str] = None
        self.app_loader_thread: Optional[AppLoaderThread] = None
        self.photo_indexer_thread: Optional[PhotoIndexerThread] = None
        self._closing: bool = False
        self._apps_epoch: int = 0
        self._photos_epoch: int = 0
        self._current_mdns_candidate: Optional[Dict] = None
        self._preview_dialogs: List[PhotoPreviewDialog] = []
        self._async_tasks: set = set()
        self._focus_mode: bool = False
        self._global_hotkey_registered: bool = False

        self.setAcceptDrops(True)
        self.init_interfaces()
        self.setStyleSheet(build_borderless_qss())

        # OTP 剪贴板 60 秒安全自动清除守护（跨线程回主线程执行）
        self._otp_dispatch_signal.connect(lambda fn: fn())
        self.otp_guard = OtpClipboardGuard(
            ttl_seconds=60.0,
            dispatch_fn=self._otp_dispatch_signal.emit,
            on_wiped=self._on_otp_wiped,
        )

        # 全局命令面板 + 应用内快捷键 (Ctrl+K / Ctrl+S) + Windows 全局 Alt+Space
        self.command_palette = CommandPaletteDialog(self)
        self.command_palette.action_triggered.connect(self._on_palette_action)
        self._sc_palette = QShortcut(QKeySequence("Ctrl+K"), self)
        self._sc_palette.activated.connect(self.open_command_palette)
        self._sc_focus = QShortcut(QKeySequence("Ctrl+S"), self)
        self._sc_focus.activated.connect(self.toggle_focus_mode)
        self._register_global_hotkey()

        # Unified 28px Bottom Status Bar & Transfer Queue Drawer
        self.transfer_drawer = TransferQueueDrawer(self.transfer_mgr, self)
        self.bottom_status_bar = BottomStatusBar(self)
        self.bottom_status_bar.transfer_pill_clicked.connect(self.toggle_transfer_drawer)
        if hasattr(self, "widgetLayout") and self.widgetLayout is not None:
            self.widgetLayout.addWidget(self.bottom_status_bar)
        elif hasattr(self, "stackedWidget") and self.stackedWidget and self.stackedWidget.parentWidget():
            parent_layout = self.stackedWidget.parentWidget().layout()
            if parent_layout is not None:
                parent_layout.addWidget(self.bottom_status_bar)
        self.transfer_mgr.queue_summary_changed.connect(self.bottom_status_bar.update_queue_summary)
        self.transfer_mgr.task_finished.connect(self._on_transfer_task_finished)
        self.session_mgr.session_started.connect(self._refresh_session_badge)
        self.session_mgr.session_closed.connect(self._refresh_session_badge)

        # System Tray Resident Icon & Quick Action Popover
        self.tray_mgr = AirLinkTrayManager(self)

        # Background Device Scanner
        self.scan_worker = DeviceScanWorker(None)
        self.scan_worker.devices_updated.connect(self.on_devices_updated)
        self.scan_worker.mdns_updated.connect(self.on_mdns_updated)
        self.scan_worker.start()

        # Background Clipboard Sync Worker (支持手机剪贴板 URL 瞬移提示)
        self.clip_worker = ClipboardSyncWorker("", None)
        self.clip_worker.remote_url_detected.connect(self.on_remote_url_detected)
        self.clip_worker.start()

        # Background Notification Worker (严格同步偏好设置开闭状态)
        self.notif_worker = NotificationWorker("", None)
        self.notif_worker.set_enabled(self.settings_interface.sw_notification.isChecked())
        self.notif_worker.notification_received.connect(self.on_notification_received)
        self.notif_worker.start()

    def _run_async(self, fn: Callable[[], Any], on_done: Optional[Callable[[bool, Any], None]] = None):
        """在后台线程执行阻塞任务，完成后安全回到 Qt 主线程回调"""
        worker = _AsyncTaskThread(fn)
        self._async_tasks.add(worker)

        def _handle(payload):
            if self._closing:
                return
            status, value = payload
            if on_done:
                on_done(status == "ok", value)

        def _cleanup():
            self._async_tasks.discard(worker)
            worker.deleteLater()

        worker.finished_result.connect(_handle)
        worker.finished.connect(_cleanup)
        worker.start()

    def toggle_transfer_drawer(self):
        if self.transfer_drawer.isVisible():
            self.transfer_drawer.hide()
        else:
            self.transfer_drawer.show()
            self.transfer_drawer.raise_()
            self.transfer_drawer.activateWindow()

    def _on_transfer_task_finished(self, task):
        if task.status == "done" and task.kind == "upload":
            if hasattr(self, "file_transfer_interface") and self.file_transfer_interface:
                self.file_transfer_interface.explorer.refresh()
        elif task.status == "failed":
            InfoBar.error("传输失败", f"{task.filename}: {task.message}", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

    def _refresh_session_badge(self, *_args):
        count = len(self.session_mgr.get_active_sessions())
        self.bottom_status_bar.update_sessions(count)

    def restore_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_application(self):
        self._force_quit = True
        self.close()
        QApplication.instance().quit()

    def init_interfaces(self):
        # 1. Workspace
        self.workspace_interface = WorkspaceInterface(self, self)
        self.addSubInterface(self.workspace_interface, FIF.HOME, "协同主页", NavigationItemPosition.TOP)

        # 2. App Hub
        self.app_hub_interface = AppHubInterface(self, self)
        self.addSubInterface(self.app_hub_interface, FIF.APPLICATION, "应用中心", NavigationItemPosition.TOP)

        # 3. Dedicated Photo Gallery
        self.photo_gallery_interface = VirtualPhotoGalleryInterface(self, self)
        self.addSubInterface(self.photo_gallery_interface, FIF.PHOTO, "手机相册", NavigationItemPosition.TOP)

        # 4. Dedicated File Transfer with Full Android File Explorer
        self.file_transfer_interface = FileTransferInterface(self, self)
        self.addSubInterface(self.file_transfer_interface, FIF.FOLDER, "文件传输", NavigationItemPosition.TOP)

        # 5. Phone-as-PC-Webcam Prototype
        self.webcam_interface = WebcamInterface(self, self)
        self.addSubInterface(self.webcam_interface, FIF.CAMERA, "手机摄像头", NavigationItemPosition.TOP)

        # 5. Settings
        self.settings_interface = SettingsInterface(self, self)
        self.addSubInterface(self.settings_interface, FIF.SETTING, "偏好设置", NavigationItemPosition.BOTTOM)

        self.navigationInterface.setExpandWidth(188)
        if hasattr(self.navigationInterface, "setCollapsible"):
            self.navigationInterface.setCollapsible(True)
        if hasattr(self.navigationInterface, "setMinimumExpandWidth"):
            self.navigationInterface.setMinimumExpandWidth(1180)


    # -------------------------------------------------------------
    # V3: Global Command Palette, Focus Mode, URL Handoff, OTP Wipe
    # -------------------------------------------------------------
    def _register_global_hotkey(self):
        if os.name != "nt":
            return
        try:
            import ctypes
            MOD_ALT = 0x0001
            VK_SPACE = 0x20
            hwnd = int(self.winId())
            if ctypes.windll.user32.RegisterHotKey(hwnd, _HOTKEY_ID_PALETTE, MOD_ALT, VK_SPACE):
                self._global_hotkey_registered = True
        except Exception as e:
            _log.debug("Global hotkey Alt+Space registration skipped: %s", e)

    def _unregister_global_hotkey(self):
        if os.name != "nt" or not self._global_hotkey_registered:
            return
        try:
            import ctypes
            ctypes.windll.user32.UnregisterHotKey(int(self.winId()), _HOTKEY_ID_PALETTE)
        except Exception:
            pass
        self._global_hotkey_registered = False

    def open_command_palette(self):
        dev_id = self.selected_device["id"] if self.selected_device else ""
        self.command_palette.set_context(dev_id, self.installed_apps)
        self.command_palette.open_centered(self)

    def toggle_focus_mode(self):
        self._focus_mode = not self._focus_mode
        self.navigationInterface.setVisible(not self._focus_mode)
        msg = "已进入极简专注模式，按 Ctrl+S 恢复侧边导航" if self._focus_mode else "已恢复侧边导航栏"
        InfoBar.info("界面模式", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2000)

    def _on_palette_action(self, kind: str, payload: str):
        if kind == "app":
            parts = payload.split("|", 1)
            pkg = parts[0]
            name = parts[1] if len(parts) > 1 else pkg
            self.launch_app_window({"pkg": pkg, "name": name})
        elif kind == "url":
            self.push_url_to_phone_action(payload)
        elif kind == "action":
            if payload == "launch_mirror":
                self.launch_main_mirror()
            elif payload == "launch_desktop":
                self.launch_desktop_mode()
            elif payload == "screenshot":
                self.take_screenshot()
            elif payload == "push_clipboard_url":
                self.push_url_to_phone_action()
            elif payload == "open_webcam":
                self.switchTo(self.webcam_interface)
            elif payload == "open_pair":
                self.open_pair_dialog()
            elif payload == "toggle_focus":
                self.toggle_focus_mode()

    def push_url_to_phone_action(self, explicit_url: Optional[str] = None):
        if not self.selected_device:
            InfoBar.warning("提示", "请先连接一台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        candidate = (explicit_url or "").strip()
        if not candidate:
            box_txt = self.workspace_interface.input_text.text().strip()
            if extract_safe_url(box_txt):
                candidate = box_txt
        if not candidate:
            clip = QApplication.clipboard()
            candidate = clip.text().strip() if clip else ""

        safe_url = extract_safe_url(candidate)
        if not safe_url:
            InfoBar.warning("未检测到有效链接", "请先复制或输入以 http:// 或 https:// 开头的网址", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2800)
            return

        dev_id = self.selected_device["id"]

        def _done(ok_run: bool, res):
            if ok_run and isinstance(res, tuple) and res[0]:
                InfoBar.success("链接已送达手机", f"已在手机浏览器打开 {safe_url[:48]}", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2800)
            else:
                msg = res[1] if (ok_run and isinstance(res, tuple)) else str(res)
                InfoBar.error("打开链接失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3200)

        self._run_async(lambda: push_url_to_phone(dev_id, safe_url), _done)

    def on_remote_url_detected(self, url: str):
        cfg = self.settings_interface.get_config()
        if not cfg.get("url_handoff", True):
            return
        safe_url = extract_safe_url(url)
        if not safe_url:
            return
        bar = InfoBar.info(
            title="检测到手机复制链接",
            content=safe_url[:64] + ("..." if len(safe_url) > 64 else ""),
            parent=self,
            position=InfoBarPosition.TOP_RIGHT,
            duration=8000,
            isClosable=True,
        )
        btn = QPushButton("浏览器打开", bar)
        btn.setProperty("airlinkCta", "primary")
        btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        btn.setFixedHeight(28)
        btn.clicked.connect(lambda: (open_url_on_pc(safe_url), bar.close()))
        bar.addWidget(btn)

    def _on_otp_wiped(self):
        if self._closing:
            return
        InfoBar.info("验证码已自动清除", "60 秒已到，剪贴板中的一次性验证码已安全清空", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)

    # -------------------------------------------------------------
    # Device State Management
    # -------------------------------------------------------------
    def on_devices_updated(self, devices: List[Dict]):
        self.devices = devices

        prev_selected_id = self.selected_device["id"] if self.selected_device else None
        self.workspace_interface.combo_devices.blockSignals(True)
        self.workspace_interface.combo_devices.clear()
        restore_idx = 0
        for idx_d, d in enumerate(devices):
            self.workspace_interface.combo_devices.addItem(f"{d['brand']} {d['model']}", d["id"])
            if prev_selected_id and d["id"] == prev_selected_id:
                restore_idx = idx_d
        if devices:
            self.workspace_interface.combo_devices.setCurrentIndex(restore_idx)
        self.workspace_interface.combo_devices.setVisible(len(devices) > 1)
        self.workspace_interface.combo_devices.blockSignals(False)

        if not devices:
            self.selected_device = None
            self._loaded_device_id = None
            self.workspace_interface.update_device_info(None)
            self.file_transfer_interface.update_device("")
            self.webcam_interface.update_device("")
            self.clip_worker.update_device("")
            self.notif_worker.update_device("")
            self.bottom_status_bar.update_device(None)
            self.tray_mgr.update_device(None)
            return

        current_id = self.selected_device["id"] if self.selected_device else None
        target = next((d for d in devices if d["id"] == current_id), devices[0])
        
        need_load = (self._loaded_device_id is None or self._loaded_device_id != target["id"])
        self.selected_device = target
        self.scan_worker.set_active_device(target["id"])
        self.clip_worker.update_device(target["id"])
        self.notif_worker.update_device(target["id"])

        self.workspace_interface.update_device_info(target)
        self.bottom_status_bar.update_device(target)
        self.tray_mgr.update_device(target)

        if need_load:
            self._loaded_device_id = target["id"]
            self.file_transfer_interface.update_device(target["id"])
            self.webcam_interface.update_device(target["id"])
            self.load_installed_apps()
            self.load_all_photos()

    def on_device_combobox_changed(self, idx: int):
        if idx < 0 or idx >= len(self.devices):
            return
        target = self.devices[idx]
        self.selected_device = target
        self._loaded_device_id = target["id"]
        self.scan_worker.set_active_device(target["id"])
        self.clip_worker.update_device(target["id"])
        self.notif_worker.update_device(target["id"])
        self.file_transfer_interface.update_device(target["id"])
        self.webcam_interface.update_device(target["id"])
        self.workspace_interface.update_device_info(target)
        self.bottom_status_bar.update_device(target)
        self.tray_mgr.update_device(target)
        self.load_installed_apps()
        self.load_all_photos()

    def on_mdns_updated(self, discovered_list: List[Dict]):
        self.discovered_mdns_devices = discovered_list
        connected_ips = [d["ip"] for d in self.devices if d.get("ip")]

        candidates = [m for m in discovered_list if m["ip"] not in connected_ips and "tls-connect" in m.get("service", "")]
        if not candidates:
            candidates = [m for m in discovered_list if m["ip"] not in connected_ips]

        if candidates:
            first = candidates[0]
            self._current_mdns_candidate = first
            self.workspace_interface.lbl_mdns_info.setText(f"发现局域网无线调试设备: {first['ip']}:{first['port']} {first['name'][:16]}")
            self.workspace_interface.mdns_card.setVisible(True)
        else:
            self._current_mdns_candidate = None
            self.workspace_interface.mdns_card.setVisible(False)

    def connect_discovered_mdns(self):
        target = self._current_mdns_candidate or (self.discovered_mdns_devices[0] if self.discovered_mdns_devices else None)
        if not target:
            return
        ip, port = target["ip"], target["port"]
        InfoBar.info("正在连接", f"正在直连 {ip}:{port}...", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2000)

        def _done(ok_run: bool, res):
            if ok_run and isinstance(res, tuple) and res[0]:
                InfoBar.success("无线直连成功", res[1], parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)
                self.manual_refresh_devices()
            else:
                msg = res[1] if (ok_run and isinstance(res, tuple)) else str(res)
                InfoBar.error("直连失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

        self._run_async(lambda: AdbEngine.connect_tcp(ip, port), _done)

    def on_notification_received(self, notif_data: Dict):
        if not self.settings_interface.sw_notification.isChecked() or not getattr(self.notif_worker, "enabled", False):
            return

        cfg = self.settings_interface.get_config()
        if cfg.get("otp_auto_copy", True):
            otp_code = notif_data.get("otp_code")
            if otp_code:
                if self.otp_guard.copy_otp(otp_code):
                    InfoBar.success(
                        title="验证码已自动复制",
                        content=f"验证码 {otp_code} 已安全写入剪贴板，60 秒后自动清除",
                        parent=self,
                        position=InfoBarPosition.TOP_RIGHT,
                        duration=5000,
                    )
            elif notif_data.get("otp_redacted"):
                InfoBar.warning(
                    title="敏感验证码通知已脱敏",
                    content="Android 15+ 系统隐藏了该条验证码正文，请在手机屏幕查看",
                    parent=self,
                    position=InfoBarPosition.TOP_RIGHT,
                    duration=4500,
                )

        pkg = notif_data["pkg"]
        app_name = AdbEngine.get_app_name(pkg)
        title = f"{app_name}" if app_name else "AirLink 手机通知"
        body = f"{notif_data['title']}: {notif_data['text']}" if notif_data["text"] else notif_data["title"]
        icon_path = IconExtractor.get_app_icon_path(pkg) or os.path.join(get_icon_dir(), f"{pkg}.png")

        # 后台线程触发系统原生 Toast，杜绝 win11toast COM 调用卡顿主线程；失败时回退至应用内 InfoBar
        def _send_toast():
            import win11toast
            toast_args = {
                "title": title,
                "body": body,
                "app_id": APP_AUMID,
            }
            if os.path.exists(icon_path):
                toast_args["icon"] = icon_path
            win11toast.toast(**toast_args)
            return True

        def _done(ok_run: bool, _res):
            if not ok_run:
                InfoBar.info(
                    title=f"手机通知 · {app_name}",
                    content=body,
                    parent=self,
                    position=InfoBarPosition.TOP_RIGHT,
                    duration=4500,
                )

        self._run_async(_send_toast, _done)

    def manual_refresh_devices(self):
        def _done(ok_run: bool, devices):
            if ok_run and isinstance(devices, list):
                self.on_devices_updated(devices)
                InfoBar.success("刷新完成", f"已检索到 {len(devices)} 台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2000)
            else:
                InfoBar.error("刷新失败", str(devices), parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)

        self._run_async(AdbEngine.get_devices, _done)

    def open_pair_dialog(self):
        dlg = FluentPairDialog(self)
        if dlg.exec():
            valid, params, err = dlg.get_pair_params()
            if not valid or params is None:
                InfoBar.error("配对失败", err, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=4000)
                return
            InfoBar.info("正在配对", "正在后台执行无线调试配对并连接...", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)

            def _done(ok_run: bool, res):
                if ok_run and isinstance(res, tuple) and res[0]:
                    InfoBar.success("配对成功", res[1], parent=self, position=InfoBarPosition.TOP_RIGHT, duration=4000)
                    self.manual_refresh_devices()
                else:
                    msg = res[1] if (ok_run and isinstance(res, tuple)) else str(res)
                    InfoBar.error("配对失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=4000)

            self._run_async(lambda: AdbEngine.pair_and_connect(*params), _done)

    def switch_to_wireless(self):
        if not self.selected_device:
            return
        dev_id = self.selected_device["id"]
        InfoBar.info("正在切换", "正在开启无线调试通道...", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2000)

        def _done(ok_run: bool, res):
            if ok_run and isinstance(res, tuple) and res[0]:
                InfoBar.success("切换成功", res[1], parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)
                self.manual_refresh_devices()
            else:
                msg = res[1] if (ok_run and isinstance(res, tuple)) else str(res)
                InfoBar.error("切换失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

        self._run_async(lambda: AdbEngine.switch_to_tcpip(dev_id), _done)

    def disconnect_device(self):
        if not self.selected_device:
            return
        dev_id = self.selected_device["id"]

        def _done(_ok_run: bool, _res):
            InfoBar.info("断开设备", f"已断开 {dev_id}", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            self.manual_refresh_devices()

        self._run_async(lambda: AdbEngine.disconnect_tcp(dev_id), _done)

    # -------------------------------------------------------------
    # Quick Tools
    # -------------------------------------------------------------
    def take_screenshot(self):
        if not self.selected_device:
            return
        dev_id = self.selected_device["id"]
        InfoBar.info("正在截屏", "正在抓取手机屏幕并保存至桌面...", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=1800)

        def _done(ok_run: bool, res):
            if ok_run and isinstance(res, tuple) and res[0]:
                InfoBar.success("截屏成功", res[1], parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)
                self.load_all_photos()
            else:
                msg = res[1] if (ok_run and isinstance(res, tuple)) else str(res)
                InfoBar.error("截屏失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)

        self._run_async(lambda: MediaHub.take_screenshot_to_desktop(dev_id), _done)

    def rotate_screen(self):
        if not self.selected_device:
            return
        dev_id = self.selected_device["id"]

        def _done(_ok_run: bool, _res):
            InfoBar.info("旋转", "已向手机发送屏幕旋转指令", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2000)

        self._run_async(lambda: MediaHub.rotate_screen(dev_id), _done)

    # -------------------------------------------------------------
    # Photo Gallery & Direct Preview with Infinite Scroll (异步后台索引 0 阻塞)
    # -------------------------------------------------------------
    def load_all_photos(self):
        if not self.selected_device:
            return
        dev_id = self.selected_device["id"]

        self._photos_epoch += 1
        epoch = self._photos_epoch
        if self.photo_indexer_thread and self.photo_indexer_thread.isRunning():
            self.photo_indexer_thread.stop()

        self.photo_gallery_interface.lbl_status.setText("正在快速建立手机相册索引...")
        thread = PhotoIndexerThread(dev_id, None)
        self.photo_indexer_thread = thread
        thread.photos_indexed.connect(lambda names, ep=epoch: self.on_photos_indexed(names, ep))
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def on_photos_indexed(self, photo_names: List[str], epoch: Optional[int] = None):
        if self._closing or (epoch is not None and epoch != self._photos_epoch):
            return
        self.photo_gallery_interface.reset_and_index(photo_names)

    def _open_preview_dialog(self, local_path: str, name: str, dev_id: str, remote_paths: list):
        if self._closing:
            return
        dlg = PhotoPreviewDialog(local_path, name, dev_id, remote_paths, self)
        self._preview_dialogs.append(dlg)
        dlg.destroyed.connect(lambda _obj=None, d=dlg: self._preview_dialogs.remove(d) if d in self._preview_dialogs else None)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def preview_photo(self, photo: Dict):
        """即点即看：优先秒开本地缓存，否则后台异步拉取高清大图并弹出非模态预览"""
        if not self.selected_device:
            return
        dev_id = self.selected_device["id"]
        remote_paths = photo.get("remote_paths", [])
        name = photo.get("name", "")

        cached = MediaHub.get_cached_preview_path(dev_id, remote_paths, name)
        if cached:
            self._open_preview_dialog(cached, name, dev_id, remote_paths)
            return

        InfoBar.info("正在加载原图", f"正在后台提取 {name}...", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=1800)

        def _done(ok_run: bool, local_path):
            if not ok_run or not local_path or not os.path.exists(local_path):
                InfoBar.error("预览失败", "未能从手机提取该照片原图", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
                return
            self._open_preview_dialog(local_path, name, dev_id, remote_paths)

        self._run_async(lambda: MediaHub.pull_photo_for_preview(dev_id, remote_paths, name), _done)

    # -------------------------------------------------------------
    # App Hub (异步后台加载与图标预热 0 阻塞)
    # -------------------------------------------------------------
    def load_installed_apps(self, force_refresh: bool = False):
        if not self.selected_device:
            return
        dev_id = self.selected_device["id"]

        self._apps_epoch += 1
        epoch = self._apps_epoch
        if self.app_loader_thread and self.app_loader_thread.isRunning():
            self.app_loader_thread.stop()

        self.app_hub_interface.show_loading()
        thread = AppLoaderThread(dev_id, force_refresh=force_refresh, parent=None)
        self.app_loader_thread = thread
        thread.apps_loaded.connect(lambda apps, ep=epoch: self.on_apps_loaded(apps, ep))
        thread.finished.connect(thread.deleteLater)
        thread.start()

    def on_apps_loaded(self, apps: List[Dict], epoch: Optional[int] = None):
        if self._closing or (epoch is not None and epoch != self._apps_epoch):
            return
        self.installed_apps = apps
        self.app_hub_interface.render_apps(apps)

    # -------------------------------------------------------------
    # Launch Sessions
    # -------------------------------------------------------------
    def launch_main_mirror(self):
        if not self.selected_device:
            InfoBar.warning("提示", "请先连接一台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        cfg = self.settings_interface.get_config()
        turn_off = self.workspace_interface.sw_screen_off.isChecked()
        self.session_mgr.start_session(
            device_id=self.selected_device["id"],
            mode="mirror",
            turn_screen_off=turn_off,
            stay_awake=cfg["stay_awake"],
            audio=cfg["audio"],
            audio_source="output",
            bitrate=cfg["bitrate"],
            max_fps=cfg["max_fps"],
            always_on_top=cfg["always_on_top"],
            keyboard_mode=cfg.get("keyboard_mode", "uhid"),
            borderless=cfg.get("borderless_mirror", True),
        )
        InfoBar.success("已启动", "主屏物理息屏协同已呈现 窗口内直接打字", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

    def launch_desktop_mode(self):
        """平板与桌面模式：弹出应用选择器，防止空白虚拟副屏"""
        if not self.selected_device:
            InfoBar.warning("提示", "请先连接一台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        if not self.installed_apps:
            dev_id = self.selected_device["id"]
            InfoBar.info("正在加载应用列表", "请稍候...", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=1500)

            def _done(ok_run: bool, apps):
                if ok_run and isinstance(apps, list):
                    self.installed_apps = apps
                self._open_desktop_picker()

            self._run_async(lambda: AdbEngine.get_installed_apps(dev_id), _done)
            return

        self._open_desktop_picker()

    def _open_desktop_picker(self):
        if not self.selected_device:
            return
        dlg = TabletAppPickerDialog(self.selected_device["id"], self.installed_apps, self)
        if dlg.exec():
            cfg = self.settings_interface.get_config()
            if dlg.is_main_screen_landscape:
                # 镜像主屏横屏旋转模式
                self.session_mgr.start_session(
                    device_id=self.selected_device["id"],
                    mode="mirror",
                    turn_screen_off=False,
                    stay_awake=cfg["stay_awake"],
                    audio=cfg["audio"],
                    audio_source="output",
                    bitrate=cfg["bitrate"],
                    max_fps=cfg["max_fps"],
                    always_on_top=cfg["always_on_top"],
                    keyboard_mode=cfg.get("keyboard_mode", "uhid"),
                    borderless=cfg.get("borderless_mirror", True),
                )
                InfoBar.success("已启动", "主屏横屏协同已开启", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)
            elif dlg.selected_pkg:
                # 在 1080P 高清宽屏副屏中启动目标应用
                desktop_res = "1920x1080/240"
                self.session_mgr.start_session(
                    device_id=self.selected_device["id"],
                    mode="desktop",
                    turn_screen_off=False,
                    stay_awake=cfg["stay_awake"],
                    audio=cfg["audio"],
                    audio_source="output",
                    bitrate=cfg["bitrate"],
                    max_fps=cfg["max_fps"],
                    new_display=desktop_res,
                    target_app=dlg.selected_pkg,
                    app_name=dlg.selected_name,
                    always_on_top=cfg["always_on_top"],
                    keyboard_mode=cfg.get("keyboard_mode", "uhid"),
                    borderless=cfg.get("borderless_mirror", True),
                )
                InfoBar.success("已启动", f"{dlg.selected_name} 平板大屏模式协同已开启", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

    def launch_app_window(self, app: Dict):
        if not self.selected_device:
            InfoBar.warning("提示", "请先连接一台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        if self.session_mgr.active_virtual_display_count() >= 3:
            InfoBar.warning("多开提示", "当前已开启 3 个及以上虚拟应用窗口，过多虚拟屏可能影响手机性能与续航", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

        cfg = self.settings_interface.get_config()
        self.session_mgr.start_session(
            device_id=self.selected_device["id"],
            mode="virtual_display",
            turn_screen_off=False,
            stay_awake=cfg["stay_awake"],
            audio=cfg["audio"],
            audio_source="output",
            bitrate=cfg["bitrate"],
            max_fps=cfg["max_fps"],
            new_display=cfg["new_display"],
            target_app=app["pkg"],
            app_name=app["name"],
            always_on_top=cfg["always_on_top"],
            keyboard_mode=cfg.get("keyboard_mode", "uhid"),
            borderless=cfg.get("borderless_mirror", True),
        )
        InfoBar.success("已开窗", f"应用 {app['name']} 独立窗口已启动", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)

    def send_quick_text(self):
        if not self.selected_device:
            InfoBar.warning("提示", "请先连接一台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        text = self.workspace_interface.input_text.text().strip()
        if not text:
            return

        dev_id = self.selected_device["id"]
        self.workspace_interface.btn_send_text.setEnabled(False)

        def _done(ok_run: bool, res):
            self.workspace_interface.btn_send_text.setEnabled(self.selected_device is not None)
            if ok_run and isinstance(res, tuple) and res[0]:
                self.workspace_interface.input_text.clear()
                preview = text if len(text) <= 15 else text[:15] + "..."
                InfoBar.success("直投成功", f"文本已发送至手机光标位置: {preview}", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            else:
                msg = res[1] if (ok_run and isinstance(res, tuple)) else str(res)
                InfoBar.error("直投失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

        self._run_async(lambda: ImeInjector.send_text_to_device(dev_id, text), _done)

    # -------------------------------------------------------------
    # Global Drag & Drop Everywhere on Window
    # -------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        if not self.selected_device:
            InfoBar.warning("提示", "请先连接设备再拖拽传输文件", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        urls = event.mimeData().urls()
        dest_dir = self.file_transfer_interface.explorer.current_path or "/sdcard/Download"
        queued = 0
        for u in urls:
            local_path = u.toLocalFile()
            if os.path.isfile(local_path):
                self.transfer_mgr.enqueue_upload(self.selected_device["id"], local_path, dest_dir)
                queued += 1

        if queued > 0:
            InfoBar.info("已加入传输队列", f"正在后台向 {dest_dir} 推送 {queued} 个文件，可在底部状态栏查看进度", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)

    def nativeEvent(self, eventType, message):
        # 监听 Windows 休眠唤醒事件 (WM_POWERBROADCAST)，主动重置半开 Socket 并刷新设备
        if os.name == "nt" and eventType == b"windows_generic_MSG" and message is not None:
            try:
                addr = int(message)
                if addr != 0:
                    import ctypes
                    from ctypes import wintypes

                    class _MSG(ctypes.Structure):
                        _fields_ = [
                            ("hwnd", wintypes.HWND),
                            ("message", wintypes.UINT),
                            ("wParam", wintypes.WPARAM),
                            ("lParam", wintypes.LPARAM),
                            ("time", wintypes.DWORD),
                            ("pt", wintypes.POINT),
                        ]

                    msg = _MSG.from_address(addr)
                    WM_HOTKEY = 0x0312
                    if msg.message == WM_HOTKEY and msg.wParam == _HOTKEY_ID_PALETTE:
                        QTimer.singleShot(0, self.open_command_palette)
                        return True, 0

                    WM_POWERBROADCAST = 0x0218
                    PBT_APMRESUMESUSPEND = 0x0007
                    PBT_APMRESUMEAUTOMATIC = 0x0012
                    if msg.message == WM_POWERBROADCAST and msg.wParam in (PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC):
                        _log.info("System resume detected; resetting daemon sockets and refreshing devices")
                        threading.Thread(
                            target=default_daemon.close_all_connections,
                            name="wake-reset-daemon",
                            daemon=True,
                        ).start()
                        QTimer.singleShot(800, self.manual_refresh_devices)
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def closeEvent(self, event):
        # 默认最小化到系统托盘，仅在用户从托盘右键点击“退出”时彻底关闭
        if not self._force_quit and hasattr(self, "tray_mgr") and self.tray_mgr.tray and self.tray_mgr.tray.isVisible():
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray_mgr.tray.showMessage(
                    APP_DISPLAY_NAME,
                    "已最小化至系统托盘并在后台保持连接，左键托盘图标可快速协同。",
                    self.tray_mgr.tray.MessageIcon.Information,
                    2500,
                )
            return

        self._closing = True
        try:
            self._unregister_global_hotkey()
            if hasattr(self, "otp_guard") and self.otp_guard:
                self.otp_guard.cancel()
            default_daemon.close_all_connections()
            if hasattr(self, "tray_mgr") and self.tray_mgr:
                self.tray_mgr.hide(destroy=True)
            if hasattr(self, "webcam_interface") and self.webcam_interface:
                self.webcam_interface.stop_webcam()
            if hasattr(self, "session_mgr") and self.session_mgr:
                self.session_mgr.stop_all()
            if hasattr(self, "transfer_mgr") and self.transfer_mgr:
                self.transfer_mgr.stop()
            if hasattr(self, "photo_gallery_interface") and hasattr(self.photo_gallery_interface, "stop_loader"):
                self.photo_gallery_interface.stop_loader()
            if hasattr(self, "file_transfer_interface") and hasattr(self.file_transfer_interface, "explorer"):
                self.file_transfer_interface.explorer.stop_workers()
            if hasattr(self, "scan_worker") and self.scan_worker:
                self.scan_worker.stop()
            if hasattr(self, "notif_worker") and self.notif_worker:
                self.notif_worker.stop()
            if hasattr(self, "clip_worker") and self.clip_worker:
                self.clip_worker.stop()
            if hasattr(self, "app_loader_thread") and self.app_loader_thread:
                try:
                    self.app_loader_thread.apps_loaded.disconnect()
                except Exception:
                    pass
                if self.app_loader_thread.isRunning():
                    self.app_loader_thread.stop()
                    self.app_loader_thread.wait(1500)
            if hasattr(self, "photo_indexer_thread") and self.photo_indexer_thread:
                try:
                    self.photo_indexer_thread.photos_indexed.disconnect()
                except Exception:
                    pass
                if self.photo_indexer_thread.isRunning():
                    self.photo_indexer_thread.stop()
                    self.photo_indexer_thread.wait(1500)
            for t in list(getattr(self, "_async_tasks", ())):
                try:
                    t.finished_result.disconnect()
                except Exception:
                    pass
                if t.isRunning():
                    t.wait(1000)
        except Exception:
            pass
        super().closeEvent(event)
