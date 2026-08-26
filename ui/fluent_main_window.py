import os
import json
import time
from typing import List, Dict, Optional
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QGridLayout, QFrame, QSizePolicy, QApplication, QFileDialog
)
from PyQt6.QtCore import Qt, QSize, QPoint, QMimeData, QUrl, QTimer
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QIcon, QPixmap, QCursor, QDrag

from qfluentwidgets import (
    FluentWindow, NavigationItemPosition, ScrollArea,
    CardWidget, ElevatedCardWidget, SimpleCardWidget,
    PrimaryPushButton, PushButton, SwitchButton, SearchLineEdit, ComboBox,
    TitleLabel, SubtitleLabel, BodyLabel, CaptionLabel,
    InfoBar, InfoBarPosition, FluentIcon as FIF, setTheme, Theme
)

from core.adb_worker import AdbEngine, DeviceScanWorker
from core.window_manager import SessionManager
from core.icon_extractor import IconExtractor
from core.media_hub import MediaHub
from core.clipboard_sync import ClipboardSyncWorker
from core.notification_worker import NotificationWorker
from ui.fluent_pair_dialog import FluentPairDialog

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
        super().__init__(parent)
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
        super().__init__(parent)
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

        if os.path.exists(photo.get("thumb_local", "")) and os.path.getsize(photo["thumb_local"]) > 0:
            pix = QPixmap(photo["thumb_local"])
            self.thumb_lbl.setPixmap(pix.scaled(104, 104, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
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
        super().__init__(parent)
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
        ctrl_row.addWidget(BodyLabel("物理息屏 手机屏幕保持关闭:", self.hero_card))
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


# -------------------------------------------------------------------------
# 5. App Hub Interface (应用中心：原装图标 + 响应式密集自适应网格)
# -------------------------------------------------------------------------
class AppHubInterface(ScrollArea):
    def __init__(self, main_win, parent=None):
        super().__init__(parent)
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
        self.btn_refresh.clicked.connect(self.main_win.load_installed_apps)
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
# 6. Dedicated Photo Gallery Interface (板块 1: 手机相册 全量大图网格 + 点击即看)
# -------------------------------------------------------------------------
class PhotoGalleryInterface(ScrollArea):
    """ 手机相册板块：全景瀑布流浏览 + 点击直接全屏大图预览 + 长按拖拽导出 """
    def __init__(self, main_win, parent=None):
        super().__init__(parent)
        self.main_win = main_win
        self.setObjectName("photoGalleryInterface")
        self.view = QWidget(self)
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.enableTransparentBackground()

        self.layout = QVBoxLayout(self.view)
        self.layout.setContentsMargins(28, 20, 28, 20)
        self.layout.setSpacing(16)

        # Header
        header_row = QHBoxLayout()
        title_box = create_page_header("手机相册", "浏览手机照片与截屏 点击直接查看高清大图 支持拖拽导出", self.view)
        header_row.addLayout(title_box)

        header_row.addStretch()

        self.btn_refresh = PushButton("刷新相册", self.view, FIF.SYNC)
        self.btn_refresh.clicked.connect(self.main_win.load_recent_photos)
        header_row.addWidget(self.btn_refresh)

        self.layout.addLayout(header_row)

        # Photos Grid Card
        self.grid_card = CardWidget(self.view)
        self.grid_card_layout = QVBoxLayout(self.grid_card)
        self.grid_card_layout.setContentsMargins(18, 16, 18, 16)
        self.grid_card_layout.setSpacing(14)

        card_top = QHBoxLayout()
        card_text = QVBoxLayout()
        card_text.setSpacing(2)
        p_title = SubtitleLabel("全部相册与截屏", self.grid_card)
        p_desc = CaptionLabel("点击任意照片即刻大图预览 也可直接按住拖拽至电脑桌面或聊天窗口", self.grid_card)
        p_desc.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        card_text.addWidget(p_title)
        card_text.addWidget(p_desc)
        card_top.addLayout(card_text)
        card_top.addStretch()
        self.grid_card_layout.addLayout(card_top)

        # Inner Grid
        self.photo_grid_widget = QWidget(self.grid_card)
        self.photo_grid_layout = QGridLayout(self.photo_grid_widget)
        self.photo_grid_layout.setContentsMargins(0, 0, 0, 0)
        self.photo_grid_layout.setHorizontalSpacing(14)
        self.photo_grid_layout.setVerticalSpacing(14)
        self.photo_grid_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.grid_card_layout.addWidget(self.photo_grid_widget)

        self.layout.addWidget(self.grid_card)
        self.layout.addStretch()

        self.photo_cards: List[DraggablePhotoCard] = []

    def update_photos(self, photos: List[Dict]):
        while self.photo_grid_layout.count():
            item = self.photo_grid_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.photo_cards.clear()

        if not photos:
            lbl = CaptionLabel("暂无相册记录 请先连接设备并点击右上角刷新", self.grid_card)
            lbl.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
            self.photo_grid_layout.addWidget(lbl, 0, 0)
            return

        device_id = self.main_win.selected_device["id"] if self.main_win.selected_device else ""
        cols = max(4, (self.width() - 80) // 132)

        for idx, p in enumerate(photos):
            r = idx // cols
            c = idx % cols
            card = DraggablePhotoCard(p, device_id, self.main_win.preview_photo, self.photo_grid_widget)
            self.photo_grid_layout.addWidget(card, r, c)
            self.photo_cards.append(card)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.photo_cards:
            return
        cols = max(4, (self.width() - 80) // 132)
        for idx, card in enumerate(self.photo_cards):
            r = idx // cols
            c = idx % cols
            self.photo_grid_layout.addWidget(card, r, c)


# -------------------------------------------------------------------------
# 7. Dedicated File Transfer Interface (板块 2: 文件传输 电脑手机互传与应用安装)
# -------------------------------------------------------------------------
class FileTransferInterface(ScrollArea):
    """ 文件传输板块：文件互传中转站 + 安装应用包 + 存储目录速达 """
    def __init__(self, main_win, parent=None):
        super().__init__(parent)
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
        header_box = create_page_header("文件传输", "电脑与手机极速互传文件 浏览内部存储并支持批量安装应用", self.view)
        self.layout.addLayout(header_box)

        # Section 1: Drag & Drop Zone Card
        self.drop_card = CardWidget(self.view)
        drop_layout = QVBoxLayout(self.drop_card)
        drop_layout.setContentsMargins(24, 28, 24, 28)
        drop_layout.setSpacing(16)
        drop_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon_lbl = QLabel(self.drop_card)
        icon_lbl.setPixmap(FIF.FOLDER.icon(Theme.DARK).pixmap(52, 52))
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        drop_layout.addWidget(icon_lbl)

        d_title = SubtitleLabel("双向传输中转站", self.drop_card)
        d_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d_desc = CaptionLabel("拖入电脑文件或安装包 自动极速推送到手机下载目录", self.drop_card)
        d_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d_desc.setStyleSheet(f"font-size: 13px; color: {SUBTITLE_COLOR};")
        drop_layout.addWidget(d_title)
        drop_layout.addWidget(d_desc)

        # Buttons Row
        btn_row = QHBoxLayout()
        btn_row.setSpacing(14)
        btn_row.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.btn_send_files = PrimaryPushButton("发送文件到手机", self.drop_card, FIF.DOCUMENT)
        self.btn_send_files.setFixedHeight(38)
        self.btn_send_files.clicked.connect(self.main_win.choose_files_to_send)
        btn_row.addWidget(self.btn_send_files)

        self.btn_install_apk = PushButton("安装应用到手机", self.drop_card, FIF.APPLICATION)
        self.btn_install_apk.setFixedHeight(38)
        self.btn_install_apk.clicked.connect(self.main_win.choose_apk_to_install)
        btn_row.addWidget(self.btn_install_apk)

        drop_layout.addLayout(btn_row)
        self.layout.addWidget(self.drop_card)

        # Section 2: Instructions Card
        info_card = CardWidget(self.view)
        info_layout = QVBoxLayout(info_card)
        info_layout.setContentsMargins(18, 16, 18, 16)
        info_layout.setSpacing(8)

        i_title = SubtitleLabel("传输目录说明", info_card)
        i_desc1 = CaptionLabel("• 电脑传输到手机的文件默认保存在: /sdcard/Download/", info_card)
        i_desc1.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        i_desc2 = CaptionLabel("• APK 安装包拖入后会自动在手机后台执行免确认安装", info_card)
        i_desc2.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        info_layout.addWidget(i_title)
        info_layout.addWidget(i_desc1)
        info_layout.addWidget(i_desc2)

        self.layout.addWidget(info_card)
        self.layout.addStretch()


# -------------------------------------------------------------------------
# 8. Settings Interface (偏好设置 严格零括号)
# -------------------------------------------------------------------------
class SettingsInterface(ScrollArea):
    def __init__(self, main_win, parent=None):
        super().__init__(parent)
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
            "stay_awake": self.sw_stay_awake.isChecked(),
            "audio": self.sw_audio.isChecked(),
            "always_on_top": self.sw_top.isChecked(),
            "notifications": self.sw_notification.isChecked()
        }

    def save_config(self):
        cfg = self.get_config()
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

            self.sw_stay_awake.setChecked(cfg.get("stay_awake", True))
            self.sw_audio.setChecked(cfg.get("audio", True))
            self.sw_top.setChecked(cfg.get("always_on_top", True))
            self.sw_notification.setChecked(cfg.get("notifications", True))
        except Exception:
            pass


# -------------------------------------------------------------------------
# 9. Main Window: FluentWindow (拆分相册与文件两个独立板块 零括号)
# -------------------------------------------------------------------------
class FluentMainWindow(FluentWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AirLink Pro")
        self.resize(1060, 740)
        self.setMinimumSize(880, 580)

        self.session_mgr = SessionManager()

        self.devices: List[Dict] = []
        self.selected_device: Optional[Dict] = None
        self.installed_apps: List[Dict] = []
        self.discovered_mdns_devices: List[Dict] = []

        self.setAcceptDrops(True)
        self.init_interfaces()

        # Background Device Scanner
        self.scan_worker = DeviceScanWorker(self)
        self.scan_worker.devices_updated.connect(self.on_devices_updated)
        self.scan_worker.mdns_updated.connect(self.on_mdns_updated)
        self.scan_worker.start()

        # Background Clipboard Sync Worker
        self.clip_worker = ClipboardSyncWorker("", self)
        self.clip_worker.start()

        # Background Notification Worker
        self.notif_worker = NotificationWorker("", self)
        self.notif_worker.notification_received.connect(self.on_notification_received)
        self.notif_worker.start()

    def init_interfaces(self):
        # 1. Workspace
        self.workspace_interface = WorkspaceInterface(self, self)
        self.addSubInterface(self.workspace_interface, FIF.HOME, "协同主页", NavigationItemPosition.TOP)

        # 2. App Hub
        self.app_hub_interface = AppHubInterface(self, self)
        self.addSubInterface(self.app_hub_interface, FIF.APPLICATION, "应用中心", NavigationItemPosition.TOP)

        # 3. Dedicated Photo Gallery
        self.photo_gallery_interface = PhotoGalleryInterface(self, self)
        self.addSubInterface(self.photo_gallery_interface, FIF.PHOTO, "手机相册", NavigationItemPosition.TOP)

        # 4. Dedicated File Transfer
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
            self.workspace_interface.update_device_info(None)
            self.clip_worker.update_device("")
            self.notif_worker.update_device("")
            return

        current_id = self.selected_device["id"] if self.selected_device else None
        target = next((d for d in devices if d["id"] == current_id), devices[0])
        
        need_load = (self.selected_device is None or self.selected_device["id"] != target["id"])
        self.selected_device = target
        self.clip_worker.update_device(target["id"])
        self.notif_worker.update_device(target["id"])

        self.workspace_interface.update_device_info(target)

        if need_load:
            self.load_installed_apps()
            self.load_recent_photos()

    def on_device_combobox_changed(self, idx: int):
        if idx < 0 or idx >= len(self.devices):
            return
        target = self.devices[idx]
        self.selected_device = target
        self.clip_worker.update_device(target["id"])
        self.notif_worker.update_device(target["id"])
        self.workspace_interface.update_device_info(target)
        self.load_installed_apps()
        self.load_recent_photos()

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
        cfg = self.settings_interface.get_config()
        if not cfg.get("notifications", True):
            return

        pkg = notif_data["pkg"]
        app_name = AdbEngine.get_app_name(pkg)
        title = f"{app_name}" if app_name else "AirLink 手机通知"
        body = f"{notif_data['title']}: {notif_data['text']}" if notif_data["text"] else notif_data["title"]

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
            pass

        InfoBar.info(
            title=f"手机通知 · {app_name}",
            content=body,
            parent=self,
            position=InfoBarPosition.TOP_RIGHT,
            duration=5000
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
            self.load_recent_photos()
        else:
            InfoBar.error("截屏失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)

    def rotate_screen(self):
        if not self.selected_device: return
        MediaHub.rotate_screen(self.selected_device["id"])
        InfoBar.info("旋转", "已向手机发送屏幕旋转指令", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2000)

    # -------------------------------------------------------------
    # Photo Gallery & Direct Preview
    # -------------------------------------------------------------
    def load_recent_photos(self):
        if not self.selected_device: return
        photos = MediaHub.get_recent_photos(self.selected_device["id"], limit=36)
        self.photo_gallery_interface.update_photos(photos)

    def preview_photo(self, photo: Dict):
        """ 即点即看：拉取高清大图并直接弹出沉浸式大图灯箱预览 """
        if not self.selected_device: return
        dev_id = self.selected_device["id"]
        local_path = MediaHub.pull_photo_for_preview(dev_id, photo["remote_paths"], photo["name"])
        if not local_path or not os.path.exists(local_path):
            InfoBar.error("预览失败", "未能从手机提取该照片原图", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        from ui.fluent_photo_preview import PhotoPreviewDialog
        dlg = PhotoPreviewDialog(local_path, photo["name"], dev_id, photo["remote_paths"], self)
        dlg.exec()

    # -------------------------------------------------------------
    # File Transfer
    # -------------------------------------------------------------
    def choose_files_to_send(self):
        if not self.selected_device:
            InfoBar.warning("提示", "请先连接一台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return
        files, _ = QFileDialog.getOpenFileNames(self, "选择要发送到手机的文件", "", "所有文件 (*.*)")
        if not files: return

        count = 0
        for f in files:
            ok, _ = AdbEngine.push_file(self.selected_device["id"], f)
            if ok: count += 1
        InfoBar.success("传输完成", f"已成功向手机推送 {count} 个文件", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)

    def choose_apk_to_install(self):
        if not self.selected_device:
            InfoBar.warning("提示", "请先连接一台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return
        files, _ = QFileDialog.getOpenFileNames(self, "选择要安装到手机的 APK 文件", "", "APK 安装包 (*.apk)")
        if not files: return

        for f in files:
            ok, msg = AdbEngine.install_apk(self.selected_device["id"], f)
            if ok:
                InfoBar.success("安装成功", f"应用已成功安装至手机: {os.path.basename(f)}", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)
            else:
                InfoBar.error("安装失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)
        self.load_installed_apps()

    # -------------------------------------------------------------
    # App Hub
    # -------------------------------------------------------------
    def load_installed_apps(self):
        if not self.selected_device: return
        self.installed_apps = AdbEngine.get_installed_apps(self.selected_device["id"])
        self.app_hub_interface.render_apps(self.installed_apps)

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
            always_on_top=cfg["always_on_top"]
        )
        InfoBar.success("已启动", "主屏物理息屏协同已呈现 窗口内直接打字", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

    def launch_desktop_mode(self):
        if not self.selected_device:
            InfoBar.warning("提示", "请先连接一台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        cfg = self.settings_interface.get_config()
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
            always_on_top=cfg["always_on_top"]
        )
        InfoBar.success("已启动", "平板与电脑桌面横屏协同工作台已开启", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

    def launch_app_window(self, app: Dict):
        if not self.selected_device:
            InfoBar.warning("提示", "请先连接一台设备", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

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
            always_on_top=cfg["always_on_top"]
        )
        InfoBar.success("已开窗", f"应用 {app['name']} 独立窗口已启动", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)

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
        count = len(urls)
        for u in urls:
            local_path = u.toLocalFile()
            if os.path.exists(local_path):
                if local_path.lower().endswith(".apk"):
                    ok, msg = AdbEngine.install_apk(self.selected_device["id"], local_path)
                else:
                    ok, msg = AdbEngine.push_file(self.selected_device["id"], local_path)

        InfoBar.success("传输完成", f"已成功向手机推送 {count} 个文件", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)

    def closeEvent(self, event):
        try:
            if hasattr(self, "scan_worker") and self.scan_worker.isRunning():
                self.scan_worker.terminate()
            if hasattr(self, "clip_worker") and self.clip_worker.isRunning():
                self.clip_worker.terminate()
            if hasattr(self, "notif_worker") and self.notif_worker.isRunning():
                self.notif_worker.terminate()
        except Exception:
            pass
        super().closeEvent(event)
