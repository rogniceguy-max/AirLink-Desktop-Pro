import os
import json
import time
from typing import List, Dict, Optional
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QGridLayout, QFrame, QSizePolicy, QApplication, QFileDialog
)
from PyQt6.QtCore import Qt, QSize, QPoint, QMimeData, QUrl, QTimer, QThread, pyqtSignal as Signal
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QIcon, QPixmap, QCursor, QDrag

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

SUBTITLE_COLOR = "rgba(255, 255, 255, 0.6)"
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "cache", "settings.json")

def create_page_header(title_text: str, subtitle_text: str, parent: QWidget) -> QVBoxLayout:
    """ 创建全界面统一规范的页面头部 严格无任何括号 """
    header_box = QVBoxLayout()
    header_box.setSpacing(2)
    
    title = TitleLabel(title_text, parent)
    title.setStyleSheet("font-size: 22px; font-weight: 600; color: #ffffff;")
    header_box.addWidget(title)
    
    subtitle = CaptionLabel(subtitle_text, parent)
    subtitle.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
    header_box.addWidget(subtitle)
    
    return header_box


# -------------------------------------------------------------------------
# 1. Custom Status Capsule
# -------------------------------------------------------------------------
class StatusCapsule(QLabel):
    """ 设备在线/离线状态胶囊 """
    def __init__(self, parent=None):
        super().__init__(None)
        self.setFixedHeight(30)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_offline()

    def set_online(self):
        self.setText("● 在线")
        self.setStyleSheet("""
            StatusCapsule {
                background-color: rgba(16, 185, 129, 0.15);
                border: 1px solid rgba(16, 185, 129, 0.4);
                border-radius: 15px;
                color: #34d399;
                font-size: 13px;
                font-weight: 600;
                padding: 0px 14px;
            }
        """)

    def set_offline(self):
        self.setText("● 离线")
        self.setStyleSheet("""
            StatusCapsule {
                background-color: rgba(239, 68, 68, 0.15);
                border: 1px solid rgba(239, 68, 68, 0.4);
                border-radius: 15px;
                color: #f87171;
                font-size: 13px;
                font-weight: 600;
                padding: 0px 14px;
            }
        """)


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


# In-Memory RAM Pixmap Cache for 120Hz liquid smooth scrolling
_PHOTO_PIXMAP_CACHE: Dict[str, QPixmap] = {}
# -------------------------------------------------------------------------
# 3. Draggable Photo Card (支持点击直接大图预览 + 鼠标长按拖拽导出)
# -------------------------------------------------------------------------
class DraggablePhotoCard(CardWidget):
    """ 支持双向拖出与点击直接预览的相册缩略图卡片 """
    def __init__(self, photo: Dict, device_id: str, on_preview_callback, parent=None):
        super().__init__(parent)
        self.photo = photo
        self.device_id = device_id
        self.on_preview_callback = on_preview_callback
        self.drag_start_pos = QPoint()
        self.setFixedSize(116, 142)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setToolTip(f"{photo['name']}\n点击直接高清大图预览\n按住可直接拖拽甩出至电脑桌面")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Thumbnail
        self.thumb_lbl = QLabel(self)
        self.thumb_lbl.setFixedSize(104, 104)
        self.thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_lbl.setStyleSheet("background-color: rgba(255, 255, 255, 0.05); border-radius: 8px;")

        thumb_path = photo.get("thumb_local", "")
        if thumb_path in _PHOTO_PIXMAP_CACHE:
            self.thumb_lbl.setPixmap(_PHOTO_PIXMAP_CACHE[thumb_path])
        elif os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 0:
            pix = QPixmap(thumb_path).scaled(104, 104, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            _PHOTO_PIXMAP_CACHE[thumb_path] = pix
            self.thumb_lbl.setPixmap(pix)
        else:
            self.thumb_lbl.setPixmap(FIF.PHOTO.icon(Theme.DARK).pixmap(36, 36))

        layout.addWidget(self.thumb_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

        # Name
        display_name = photo["name"]
        if len(display_name) > 13:
            display_name = display_name[:10] + "..."
        name_lbl = CaptionLabel(display_name, self)
        name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_lbl.setStyleSheet(f"font-size: 11px; color: {SUBTITLE_COLOR};")
        layout.addWidget(name_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

    def update_thumbnail(self, thumb_path: str):
        if thumb_path in _PHOTO_PIXMAP_CACHE:
            self.thumb_lbl.setPixmap(_PHOTO_PIXMAP_CACHE[thumb_path])
        elif os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 0:
            pix = QPixmap(thumb_path).scaled(104, 104, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            _PHOTO_PIXMAP_CACHE[thumb_path] = pix
            self.thumb_lbl.setPixmap(pix)

    def mousePressEvent(self, event):

        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start_pos = event.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        if (event.pos() - self.drag_start_pos).manhattanLength() < QApplication.startDragDistance():
            return

        # Trigger Drag-Out to Windows Explorer / Desktop
        desktop_dir = MediaHub.get_desktop_dir()
        target_path = os.path.join(desktop_dir, self.photo["name"])

        if not os.path.exists(target_path):
            MediaHub.pull_photo_to_desktop(self.device_id, self.photo["remote_paths"], self.photo["name"])

        if os.path.exists(target_path):
            drag = QDrag(self)
            mime_data = QMimeData()
            mime_data.setUrls([QUrl.fromLocalFile(target_path)])
            drag.setMimeData(mime_data)
            drag.exec(Qt.DropAction.CopyAction)

    def mouseReleaseEvent(self, event):
        if (event.pos() - self.drag_start_pos).manhattanLength() < 6:
            self.on_preview_callback(self.photo)
        super().mouseReleaseEvent(event)


# -------------------------------------------------------------------------
# 4. Workspace Interface (协同主页 - 纯粹聚焦跨屏体验 零括号)
# -------------------------------------------------------------------------
class WorkspaceInterface(ScrollArea):
    def __init__(self, main_win, parent=None):
        super().__init__(None)
        self.main_win = main_win
        self.setObjectName("workspaceInterface")
        self.view = QWidget(self)
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.enableTransparentBackground()

        self.layout = QVBoxLayout(self.view)
        self.layout.setContentsMargins(28, 20, 28, 20)
        self.layout.setSpacing(16)

        # Header
        header_box = create_page_header("协同主页", "管理并操控您的移动设备 畅享低延迟多窗口与大屏平板协同", self.view)
        self.layout.addLayout(header_box)

        # Device Status Card
        self.device_card = CardWidget(self.view)
        d_layout = QHBoxLayout(self.device_card)
        d_layout.setContentsMargins(16, 14, 16, 14)
        d_layout.setSpacing(14)

        self.status_capsule = StatusCapsule(self.device_card)
        d_layout.addWidget(self.status_capsule)

        dev_text_box = QVBoxLayout()
        dev_text_box.setSpacing(2)
        self.lbl_device_name = SubtitleLabel("未检测到在线设备", self.device_card)
        self.lbl_device_details = CaptionLabel("请使用 USB 数据线连接手机 或使用右上角无线配对向导接入", self.device_card)
        self.lbl_device_details.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        dev_text_box.addWidget(self.lbl_device_name)
        dev_text_box.addWidget(self.lbl_device_details)
        d_layout.addLayout(dev_text_box)

        d_layout.addStretch()

        # Multi-device ComboBox
        self.combo_devices = ComboBox(self.device_card)
        self.combo_devices.setFixedWidth(160)
        self.combo_devices.currentIndexChanged.connect(self.main_win.on_device_combobox_changed)
        self.combo_devices.setVisible(False)
        d_layout.addWidget(self.combo_devices)

        self.btn_pair = PushButton("无线配对向导", self.device_card, FIF.WIFI)
        self.btn_pair.clicked.connect(self.main_win.open_pair_dialog)
        d_layout.addWidget(self.btn_pair)

        self.btn_refresh = PushButton("扫描刷新", self.device_card, FIF.SYNC)
        self.btn_refresh.clicked.connect(self.main_win.manual_refresh_devices)
        d_layout.addWidget(self.btn_refresh)

        self.layout.addWidget(self.device_card)

        # mDNS 无线设备发现卡片
        self.mdns_card = CardWidget(self.view)
        m_layout = QHBoxLayout(self.mdns_card)
        m_layout.setContentsMargins(16, 10, 16, 10)
        self.lbl_mdns_info = CaptionLabel("发现局域网无线调试设备", self.mdns_card)
        self.lbl_mdns_info.setStyleSheet("color: #38bdf8; font-weight: 600; font-size: 13px;")
        m_layout.addWidget(self.lbl_mdns_info)
        m_layout.addStretch()
        self.btn_mdns_connect = PrimaryPushButton("一键直连", self.mdns_card, FIF.CONNECT)
        self.btn_mdns_connect.setFixedHeight(30)
        self.btn_mdns_connect.clicked.connect(self.main_win.connect_discovered_mdns)
        m_layout.addWidget(self.btn_mdns_connect)
        self.mdns_card.setVisible(False)
        self.layout.addWidget(self.mdns_card)

        # Hero Screen Mirror Card
        self.hero_card = CardWidget(self.view)
        hero_layout = QVBoxLayout(self.hero_card)
        hero_layout.setContentsMargins(18, 16, 18, 16)
        hero_layout.setSpacing(12)

        hero_top = QHBoxLayout()
        hero_text = QVBoxLayout()
        hero_text.setSpacing(2)
        h_title = SubtitleLabel("跨屏协同体验", self.hero_card)
        h_desc = CaptionLabel("Direct3D 11 硬件硬解 支持物理息屏与键盘打字输入直通", self.hero_card)
        h_desc.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        hero_text.addWidget(h_title)
        hero_text.addWidget(h_desc)
        hero_top.addLayout(hero_text)

        hero_top.addStretch()

        self.btn_launch_desktop = PushButton("平板与桌面模式", self.hero_card, FIF.TILES)
        self.btn_launch_desktop.setFixedHeight(38)
        self.btn_launch_desktop.clicked.connect(self.main_win.launch_desktop_mode)
        hero_top.addWidget(self.btn_launch_desktop)

        self.btn_launch_mirror = PrimaryPushButton("启动主屏协同", self.hero_card, FIF.VIDEO)
        self.btn_launch_mirror.setFixedHeight(38)
        self.btn_launch_mirror.clicked.connect(self.main_win.launch_main_mirror)
        hero_top.addWidget(self.btn_launch_mirror)
        hero_layout.addLayout(hero_top)

        # Controls row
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

        # Quick Actions Card
        self.tools_card = CardWidget(self.view)
        tools_layout = QVBoxLayout(self.tools_card)
        tools_layout.setContentsMargins(18, 16, 18, 16)
        tools_layout.setSpacing(12)

        t_title = SubtitleLabel("设备快捷操作", self.tools_card)
        t_desc = CaptionLabel("截屏直存 屏幕旋转与无线模式切换", self.tools_card)
        t_desc.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        tools_layout.addWidget(t_title)
        tools_layout.addWidget(t_desc)

        tools_row = QHBoxLayout()
        tools_row.setSpacing(10)

        self.btn_screenshot = PushButton("截屏直存桌面", self.tools_card, FIF.PHOTO)
        self.btn_screenshot.clicked.connect(self.main_win.take_screenshot)
        tools_row.addWidget(self.btn_screenshot)

        self.btn_rotate = PushButton("旋转屏幕", self.tools_card, FIF.ROTATE)
        self.btn_rotate.clicked.connect(self.main_win.rotate_screen)
        tools_row.addWidget(self.btn_rotate)

        self.btn_switch_wireless = PushButton("一键转无线", self.tools_card, FIF.SHARE)
        self.btn_switch_wireless.clicked.connect(self.main_win.switch_to_wireless)
        tools_row.addWidget(self.btn_switch_wireless)

        self.btn_disconnect = PushButton("断开连接", self.tools_card, FIF.CLOSE)
        self.btn_disconnect.clicked.connect(self.main_win.disconnect_device)
        tools_row.addWidget(self.btn_disconnect)

        tools_layout.addLayout(tools_row)
        self.layout.addWidget(self.tools_card)

        # Quick Text Injection Card (快捷文本直投)
        self.text_inject_card = CardWidget(self.view)
        ti_layout = QVBoxLayout(self.text_inject_card)
        ti_layout.setContentsMargins(18, 16, 18, 16)
        ti_layout.setSpacing(10)

        ti_title = SubtitleLabel("快捷文本直投", self.text_inject_card)
        ti_desc = CaptionLabel("使用电脑微软拼音或搜狗输入法打字 按回车键直接毫秒级投递至手机当前输入框", self.text_inject_card)
        ti_desc.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        ti_layout.addWidget(ti_title)
        ti_layout.addWidget(ti_desc)

        ti_row = QHBoxLayout()
        ti_row.setSpacing(10)
        self.input_text = LineEdit(self.text_inject_card)
        self.input_text.setPlaceholderText("在此输入中文文本或长网址 按回车立即直投手机...")
        self.input_text.returnPressed.connect(self.main_win.send_quick_text)
        ti_row.addWidget(self.input_text)

        self.btn_send_text = PrimaryPushButton("发送到手机", self.text_inject_card, FIF.SEND)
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
            self.lbl_device_details.setText("请使用 USB 数据线连接手机 或使用右上角无线配对向导接入")
            self.btn_launch_mirror.setEnabled(False)
            self.btn_launch_desktop.setEnabled(False)
            self.btn_screenshot.setEnabled(False)
            self.btn_rotate.setEnabled(False)
            self.btn_switch_wireless.setEnabled(False)
            self.btn_disconnect.setEnabled(False)
            self.input_text.setEnabled(False)
            self.btn_send_text.setEnabled(False)
        else:
            self.status_capsule.set_online()
            conn_str = f"5GHz Wi-Fi {target['ip']}" if target["is_wireless"] else "USB 高速直连"
            bat_str = f" • 电池: {target['battery']['level']}%" if target.get("battery") else ""
            lat_str = f" • 延迟: {target['latency_ms']}ms" if target.get("latency_ms") else ""

            self.lbl_device_name.setText(f"{target['brand']} {target['model']}")
            self.lbl_device_details.setText(f"设备号: {target['id']} • 方式: {conn_str}{bat_str}{lat_str}")

            self.btn_launch_mirror.setEnabled(True)
            self.btn_launch_desktop.setEnabled(True)
            self.btn_screenshot.setEnabled(True)
            self.btn_rotate.setEnabled(True)
            self.btn_switch_wireless.setEnabled(not target["is_wireless"])
            self.btn_disconnect.setEnabled(True)
            self.input_text.setEnabled(True)
            self.btn_send_text.setEnabled(True)


# -------------------------------------------------------------------------

# -------------------------------------------------------------------------
# 4.5 Asynchronous Loaders (0 主线程阻塞异步并发加载管线)
# -------------------------------------------------------------------------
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
        # 在后台异步线程中预热图标，主线程取用时 0 毫秒
        for app in apps:
            if self._is_stopped:
                break
            try:
                IconExtractor.get_app_icon(self.device_id, app["pkg"])
            except Exception:
                pass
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
        self.search_input.textChanged.connect(self.filter_apps)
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
        
        loading_card = SimpleCardWidget(self.grid_widget)
        l_layout = QVBoxLayout(loading_card)
        l_layout.setContentsMargins(20, 40, 20, 40)
        l_lbl = SubtitleLabel("正在快速同步已安装应用列表与原生图标...", loading_card)
        l_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        l_layout.addWidget(l_lbl)
        self.grid_layout.addWidget(loading_card, 0, 0)

    def render_apps(self, apps: List[Dict]):
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.app_cards.clear()

        if not apps:
            empty_card = SimpleCardWidget(self.grid_widget)
            e_layout = QVBoxLayout(empty_card)
            e_layout.setContentsMargins(20, 40, 20, 40)
            e_lbl = SubtitleLabel("暂未检测到应用列表 请先连接设备并点击扫描刷新", empty_card)
            e_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            e_layout.addWidget(e_lbl)
            self.grid_layout.addWidget(empty_card, 0, 0)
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

    def reflow_grid(self):
        if not self.app_cards:
            return
        cols = self.calculate_cols()
        self._last_cols = cols
        visible_idx = 0
        for card in self.app_cards:
            if card.isVisible():
                r = visible_idx // cols
                c = visible_idx % cols
                self.grid_layout.addWidget(card, r, c)
                visible_idx += 1

    def filter_apps(self, query: str):
        q = query.strip().lower()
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

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(60, self.reflow_grid)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cols = self.calculate_cols()
        if cols != self._last_cols and self.app_cards:
            self.reflow_grid()


# -------------------------------------------------------------------------
# 6. Dedicated Photo Gallery Interface (沉浸式无限滚动瀑布流 零多余标题 零括号)
# -------------------------------------------------------------------------
class PhotoLoaderThread(QThread):
    """ 异步流式拉取照片缩略图线程 彻底杜绝 UI 卡顿与线程销毁崩溃 """
    photo_ready = Signal(dict, int) # photo_item, global_idx
    batch_finished = Signal()

    def __init__(self, device_id: str, photo_names: List[str], start_idx: int, page_size: int = 24, parent=None):
        super().__init__(None)
        self.device_id = device_id
        self.photo_names = photo_names
        self.start_idx = start_idx
        self.page_size = page_size
        self._is_stopped = False

    def stop(self):
        self._is_stopped = True

    def run(self):
        target_names = self.photo_names[self.start_idx : self.start_idx + self.page_size]
        import subprocess
        from core.media_hub import THUMB_DIR, ADB_BIN

        for rel_idx, name in enumerate(target_names):
            if self._is_stopped:
                break
            global_idx = self.start_idx + rel_idx
            check_paths = MediaHub.resolve_remote_paths(self.device_id, name)
            thumb_local = os.path.join(THUMB_DIR, f"thumb_{name}")


            if not os.path.exists(thumb_local) or os.path.getsize(thumb_local) == 0:
                for rp in check_paths:
                    if self._is_stopped:
                        break
                    pull_res = subprocess.run(
                        [ADB_BIN, "-s", self.device_id, "pull", rp, thumb_local],
                        capture_output=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW
                    )
                    if pull_res.returncode == 0 and os.path.exists(thumb_local):
                        try:
                            from PIL import Image
                            with Image.open(thumb_local) as img:
                                img.thumbnail((200, 200))
                                img.save(thumb_local)
                        except Exception:
                            pass
                        break

            if not self._is_stopped:
                item = {
                    "name": name,
                    "remote_paths": check_paths,
                    "thumb_local": thumb_local
                }
                self.photo_ready.emit(item, global_idx)

        if not self._is_stopped:
            self.batch_finished.emit()


class PhotoGalleryInterface(ScrollArea):
    """ 手机相册板块：单一纯净大标题、无限滚动触底自动加载更多、即点即看高清大图 """
    def __init__(self, main_win, parent=None):
        super().__init__(None)
        self.main_win = main_win
        self.setObjectName("photoGalleryInterface")
        self.view = QWidget(self)
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.enableTransparentBackground()

        self.all_photo_names: List[str] = []
        self.current_loaded_count = 0
        self.page_size = 24
        self.is_loading = False
        self.loader_thread: Optional[PhotoLoaderThread] = None

        self.layout = QVBoxLayout(self.view)
        self.layout.setContentsMargins(28, 20, 28, 20)
        self.layout.setSpacing(16)

        # 唯一的大标题栏（去除内部多余重复标题）
        header_row = QHBoxLayout()
        title_box = create_page_header("手机相册", "浏览手机照片与截屏 点击直接查看高清大图 支持拖拽导出", self.view)
        header_row.addLayout(title_box)

        header_row.addStretch()

        self.btn_refresh = PushButton("刷新相册", self.view, FIF.SYNC)
        self.btn_refresh.clicked.connect(self.main_win.load_all_photos)
        header_row.addWidget(self.btn_refresh)

        self.layout.addLayout(header_row)

        # Photo Grid Directly in View (纯粹无内层嵌套标题)
        self.grid_widget = QWidget(self.view)
        self.grid_layout = QGridLayout(self.grid_widget)
        self.grid_layout.setContentsMargins(0, 0, 0, 0)
        self.grid_layout.setHorizontalSpacing(14)
        self.grid_layout.setVerticalSpacing(14)
        self.grid_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.layout.addWidget(self.grid_widget)

        # Bottom Status Indicator
        self.lbl_status = CaptionLabel("正在索引相册内容...", self.view)
        self.lbl_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_status.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR}; padding: 12px 0;")
        self.layout.addWidget(self.lbl_status)

        self.photo_cards: List[DraggablePhotoCard] = []

        # 开启 Windows 11 原生平滑像素滚动
        self.verticalScrollBar().setSingleStep(22)


        # Connect scrollbar for infinite scroll detection
        self.verticalScrollBar().valueChanged.connect(self.on_scroll_changed)

    def calculate_cols(self) -> int:
        w = self.viewport().width()
        if w < 500:
            w = max(600, self.main_win.width() - 240)
        return max(4, (w - 20) // 132)

    def reset_and_index(self, photo_names: List[str]):
        """ 重置并开始从第 0 页加载 """
        if self.loader_thread and self.loader_thread.isRunning():
            self.loader_thread.stop()
            self.loader_thread.wait(500)

        self.all_photo_names = photo_names
        self.current_loaded_count = 0
        self.is_loading = False

        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.photo_cards.clear()

        if not photo_names:
            self.lbl_status.setText("暂无相册记录 请先连接设备并点击右上角刷新")
            return

        self.load_next_page()

    def load_next_page(self):
        if self.is_loading or not self.all_photo_names:
            return
        if self.loader_thread and self.loader_thread.isRunning():
            return
        if self.current_loaded_count >= len(self.all_photo_names):
            self.lbl_status.setText(f"已加载全部 {len(self.all_photo_names)} 张照片与截屏")
            return

        self.is_loading = True
        device_id = self.main_win.selected_device["id"] if self.main_win.selected_device else ""
        start_idx = self.current_loaded_count
        target_names = self.all_photo_names[start_idx : start_idx + self.page_size]
        cols = self.calculate_cols()

        # 1. 瞬间生成占位卡片或直接呈现已缓存缩略图，杜绝任何页面跳跃卡顿
        from core.media_hub import THUMB_DIR
        for idx, name in enumerate(target_names):
            global_idx = start_idx + idx
            r = global_idx // cols
            c = global_idx % cols
            thumb_local = os.path.join(THUMB_DIR, f"thumb_{name}")
            check_paths = MediaHub.resolve_remote_paths(device_id, name)
            photo_item = {
                "name": name,
                "remote_paths": check_paths,
                "thumb_local": thumb_local
            }
            card = DraggablePhotoCard(photo_item, device_id, self.main_win.preview_photo, self.grid_widget)
            self.grid_layout.addWidget(card, r, c)
            self.photo_cards.append(card)

        self.current_loaded_count += len(target_names)
        self.lbl_status.setText(f"已呈现 {self.current_loaded_count} / {len(self.all_photo_names)} 张照片 • 继续向下滑动自动加载更多")

        # 2. 异步线程并发下载未缓存的缩略图并平滑刷新卡片
        self.loader_thread = PhotoLoaderThread(
            device_id=device_id,
            photo_names=self.all_photo_names,
            start_idx=start_idx,
            page_size=self.page_size,
            parent=None
        )
        self.loader_thread.photo_ready.connect(self.on_photo_ready)
        self.loader_thread.batch_finished.connect(self.on_batch_finished)
        self.loader_thread.start()

    def on_photo_ready(self, item: Dict, global_idx: int):
        if 0 <= global_idx < len(self.photo_cards):
            self.photo_cards[global_idx].update_thumbnail(item["thumb_local"])

    def on_batch_finished(self):
        self.is_loading = False
        if self.current_loaded_count >= len(self.all_photo_names):
            self.lbl_status.setText(f"已加载全部 {len(self.all_photo_names)} 张照片与截屏")
        else:
            self.lbl_status.setText(f"已呈现 {self.current_loaded_count} / {len(self.all_photo_names)} 张照片 • 继续向下滑动自动加载更多")

    def on_scroll_changed(self, value: int):
        # Trigger next page when within 160px from the bottom
        scrollbar = self.verticalScrollBar()
        if scrollbar.maximum() > 0 and value >= scrollbar.maximum() - 160:
            self.load_next_page()

    def reflow_grid(self):
        if not self.photo_cards:
            return
        cols = self.calculate_cols()
        for idx, card in enumerate(self.photo_cards):
            r = idx // cols
            c = idx % cols
            self.grid_layout.addWidget(card, r, c)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow_grid()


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

        # Quality Card
        q_card = CardWidget(self.view)
        ql = QVBoxLayout(q_card)
        ql.setContentsMargins(18, 16, 18, 16)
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

        # Features Card
        f_card = CardWidget(self.view)
        fl = QVBoxLayout(f_card)
        fl.setContentsMargins(18, 16, 18, 16)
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
            "notifications": self.sw_notification.isChecked()
        }

    def save_config(self):
        cfg = self.get_config()
        if hasattr(self.main_win, "notif_worker"):
            self.main_win.notif_worker.set_enabled(cfg.get("notifications", True))
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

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
            if hasattr(self.main_win, "notif_worker"):
                self.main_win.notif_worker.set_enabled(notif_en)
        except Exception:
            pass


# -------------------------------------------------------------------------
# 9. Main Window: FluentWindow
# -------------------------------------------------------------------------
class FluentMainWindow(FluentWindow):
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

        self.setAcceptDrops(True)
        self.init_interfaces()

        # Unified 28px Bottom Status Bar & Transfer Queue Drawer
        self.transfer_drawer = TransferQueueDrawer(self.transfer_mgr, self)
        self.bottom_status_bar = BottomStatusBar(self)
        self.bottom_status_bar.transfer_pill_clicked.connect(self.toggle_transfer_drawer)
        if hasattr(self, "widgetLayout") and self.widgetLayout is not None:
            self.widgetLayout.addWidget(self.bottom_status_bar)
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

        # Background Clipboard Sync Worker
        self.clip_worker = ClipboardSyncWorker("", None)
        self.clip_worker.start()

        # Background Notification Worker (严格同步偏好设置开闭状态)
        self.notif_worker = NotificationWorker("", None)
        self.notif_worker.set_enabled(self.settings_interface.sw_notification.isChecked())
        self.notif_worker.notification_received.connect(self.on_notification_received)
        self.notif_worker.start()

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

        # 5. Settings
        self.settings_interface = SettingsInterface(self, self)
        self.addSubInterface(self.settings_interface, FIF.SETTING, "偏好设置", NavigationItemPosition.BOTTOM)

        self.navigationInterface.setExpandWidth(200)

    # -------------------------------------------------------------
    # Device State Management
    # -------------------------------------------------------------
    def on_devices_updated(self, devices: List[Dict]):
        self.devices = devices

        self.workspace_interface.combo_devices.blockSignals(True)
        self.workspace_interface.combo_devices.clear()
        for d in devices:
            self.workspace_interface.combo_devices.addItem(f"{d['brand']} {d['model']}", d["id"])
        self.workspace_interface.combo_devices.setVisible(len(devices) > 1)
        self.workspace_interface.combo_devices.blockSignals(False)

        if not devices:
            self.selected_device = None
            self._loaded_device_id = None
            self.workspace_interface.update_device_info(None)
            self.file_transfer_interface.update_device("")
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
        self.file_transfer_interface.update_device(target["id"])

        self.workspace_interface.update_device_info(target)
        self.bottom_status_bar.update_device(target)
        self.tray_mgr.update_device(target)

        if need_load:
            self._loaded_device_id = target["id"]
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
            self.workspace_interface.lbl_mdns_info.setText(f"发现局域网无线调试设备: {first['ip']}:{first['port']} {first['name'][:16]}")
            self.workspace_interface.mdns_card.setVisible(True)
        else:
            self.workspace_interface.mdns_card.setVisible(False)

    def connect_discovered_mdns(self):
        if not self.discovered_mdns_devices:
            return
        target = self.discovered_mdns_devices[0]
        ok, msg = AdbEngine.connect_tcp(target["ip"], target["port"])
        if ok:
            InfoBar.success("无线直连成功", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)
            self.manual_refresh_devices()
        else:
            InfoBar.error("直连失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

    def on_notification_received(self, notif_data: Dict):
        if not self.settings_interface.sw_notification.isChecked() or not getattr(self.notif_worker, "enabled", False):
            return

        pkg = notif_data["pkg"]
        app_name = AdbEngine.get_app_name(pkg)
        title = f"{app_name}" if app_name else "AirLink 手机通知"
        body = f"{notif_data['title']}: {notif_data['text']}" if notif_data["text"] else notif_data["title"]

        # 仅触发单次系统原生 Toast，杜绝与应用内 InfoBar 叠加双重提醒
        try:
            import win11toast
            icon_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "cache", "icons", f"{pkg}.png")
            toast_args = {
                "title": title,
                "body": body,
                "app_id": "AirLink Pro"
            }
            if os.path.exists(icon_path):
                toast_args["icon"] = icon_path
            win11toast.toast(**toast_args)
        except Exception:
            InfoBar.info(
                title=f"手机通知 · {app_name}",
                content=body,
                parent=self,
                position=InfoBarPosition.TOP_RIGHT,
                duration=4500
            )

    def manual_refresh_devices(self):
        devices = AdbEngine.get_devices()
        self.on_devices_updated(devices)
        InfoBar.success("刷新完成", f"已检索到 {len(devices)} 台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2000)

    def open_pair_dialog(self):
        dlg = FluentPairDialog(self)
        if dlg.exec():
            ok, msg = dlg.validate_and_pair()
            if ok:
                InfoBar.success("配对成功", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=4000)
                self.manual_refresh_devices()
            else:
                InfoBar.error("配对失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=4000)

    def switch_to_wireless(self):
        if not self.selected_device: return
        ok, msg = AdbEngine.switch_to_tcpip(self.selected_device["id"])
        if ok:
            InfoBar.success("切换成功", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)
            self.manual_refresh_devices()
        else:
            InfoBar.error("切换失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

    def disconnect_device(self):
        if not self.selected_device: return
        AdbEngine.disconnect_tcp(self.selected_device["id"])
        InfoBar.info("断开设备", f"已断开 {self.selected_device['id']}", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
        self.manual_refresh_devices()

    # -------------------------------------------------------------
    # Quick Tools
    # -------------------------------------------------------------
    def take_screenshot(self):
        if not self.selected_device: return
        ok, msg = MediaHub.take_screenshot_to_desktop(self.selected_device["id"])
        if ok:
            InfoBar.success("截屏成功", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)
            self.load_all_photos()
        else:
            InfoBar.error("截屏失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)

    def rotate_screen(self):
        if not self.selected_device: return
        MediaHub.rotate_screen(self.selected_device["id"])
        InfoBar.info("旋转", "已向手机发送屏幕旋转指令", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2000)

    # -------------------------------------------------------------
    # Photo Gallery & Direct Preview with Infinite Scroll (异步后台索引 0 阻塞)
    # -------------------------------------------------------------
    def load_all_photos(self):
        if not self.selected_device: return
        dev_id = self.selected_device["id"]

        if self.photo_indexer_thread and self.photo_indexer_thread.isRunning():
            return

        self.photo_gallery_interface.lbl_status.setText("正在快速建立手机相册索引...")
        self.photo_indexer_thread = PhotoIndexerThread(dev_id, None)
        self.photo_indexer_thread.photos_indexed.connect(self.on_photos_indexed)
        self.photo_indexer_thread.start()

    def on_photos_indexed(self, photo_names: List[str]):
        self.photo_gallery_interface.reset_and_index(photo_names)

    def preview_photo(self, photo: Dict):
        """ 即点即看：拉取高清大图并直接弹出沉浸式大图灯箱预览 """
        if not self.selected_device: return
        dev_id = self.selected_device["id"]
        local_path = MediaHub.pull_photo_for_preview(dev_id, photo["remote_paths"], photo["name"])
        if not local_path or not os.path.exists(local_path):
            InfoBar.error("预览失败", "未能从手机提取该照片原图", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        dlg = PhotoPreviewDialog(local_path, photo["name"], dev_id, photo["remote_paths"], self)
        dlg.exec()

    # -------------------------------------------------------------
    # App Hub (异步后台加载与图标预热 0 阻塞)
    # -------------------------------------------------------------
    def load_installed_apps(self, force_refresh: bool = False):
        if not self.selected_device: return
        dev_id = self.selected_device["id"]

        if self.app_loader_thread and self.app_loader_thread.isRunning():
            return

        self.app_hub_interface.show_loading()
        self.app_loader_thread = AppLoaderThread(dev_id, force_refresh=force_refresh, parent=None)
        self.app_loader_thread.apps_loaded.connect(self.on_apps_loaded)
        self.app_loader_thread.start()

    def on_apps_loaded(self, apps: List[Dict]):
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
            bitrate=cfg["bitrate"],
            max_fps=cfg["max_fps"],
            always_on_top=cfg["always_on_top"],
            keyboard_mode=cfg.get("keyboard_mode", "uhid")
        )
        InfoBar.success("已启动", "主屏物理息屏协同已呈现 窗口内直接打字", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

    def launch_desktop_mode(self):
        """ 平板与桌面模式：弹出应用选择器，防止空白虚拟副屏 """
        if not self.selected_device:
            InfoBar.warning("提示", "请先连接一台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        if not self.installed_apps:
            self.installed_apps = AdbEngine.get_installed_apps(self.selected_device["id"])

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
                    bitrate=cfg["bitrate"],
                    max_fps=cfg["max_fps"],
                    always_on_top=cfg["always_on_top"],
                    keyboard_mode=cfg.get("keyboard_mode", "uhid")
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
                    bitrate=cfg["bitrate"],
                    max_fps=cfg["max_fps"],
                    new_display=desktop_res,
                    target_app=dlg.selected_pkg,
                    app_name=dlg.selected_name,
                    always_on_top=cfg["always_on_top"],
                    keyboard_mode=cfg.get("keyboard_mode", "uhid")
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
            bitrate=cfg["bitrate"],
            max_fps=cfg["max_fps"],
            new_display=cfg["new_display"],
            target_app=app["pkg"],
            app_name=app["name"],
            always_on_top=cfg["always_on_top"],
            keyboard_mode=cfg.get("keyboard_mode", "uhid")
        )
        InfoBar.success("已开窗", f"应用 {app['name']} 独立窗口已启动", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)

    def send_quick_text(self):
        if not self.selected_device:
            InfoBar.warning("提示", "请先连接一台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        text = self.workspace_interface.input_text.text().strip()
        if not text:
            return

        ok, msg = ImeInjector.send_text_to_device(self.selected_device["id"], text)
        if ok:
            self.workspace_interface.input_text.clear()
            preview = text if len(text) <= 15 else text[:15] + "..."
            InfoBar.success("直投成功", f"文本已发送至手机光标位置: {preview}", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
        else:
            InfoBar.error("直投失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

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

    def closeEvent(self, event):
        # 默认最小化到系统托盘，仅在用户从托盘右键点击“退出”时彻底关闭
        if not self._force_quit and hasattr(self, "tray_mgr") and self.tray_mgr.tray and self.tray_mgr.tray.isVisible():
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray_mgr.tray.showMessage(
                    "AirLink Desktop Pro",
                    "已最小化至系统托盘并在后台保持连接，左键托盘图标可快速协同。",
                    self.tray_mgr.tray.MessageIcon.Information,
                    2500,
                )
            return

        try:
            if hasattr(self, "tray_mgr") and self.tray_mgr:
                self.tray_mgr.hide()
            if hasattr(self, "transfer_mgr") and self.transfer_mgr:
                self.transfer_mgr.stop()
            if hasattr(self, "photo_gallery_interface") and hasattr(self.photo_gallery_interface, "stop_loader"):
                self.photo_gallery_interface.stop_loader()
            if hasattr(self, "scan_worker") and self.scan_worker:
                self.scan_worker.stop()
            if hasattr(self, "notif_worker") and self.notif_worker:
                self.notif_worker.stop()
            if hasattr(self, "clip_worker") and self.clip_worker:
                self.clip_worker.stop()
            if hasattr(self, "app_loader_thread") and self.app_loader_thread:
                self.app_loader_thread.stop()
                self.app_loader_thread.quit()
            if hasattr(self, "photo_indexer_thread") and self.photo_indexer_thread:
                self.photo_indexer_thread.stop()
                self.photo_indexer_thread.quit()
        except Exception:
            pass
        super().closeEvent(event)
