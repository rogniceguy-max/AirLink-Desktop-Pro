import os
from typing import List, Dict, Optional
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QGridLayout, QFrame, QSizePolicy
)
from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QIcon, QPixmap, QCursor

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
from ui.fluent_pair_dialog import FluentPairDialog

# -------------------------------------------------------------------------
# Global Typography & Style Helpers
# -------------------------------------------------------------------------
SUBTITLE_COLOR = "rgba(255, 255, 255, 0.6)"

def create_page_header(title_text: str, subtitle_text: str, parent: QWidget) -> QVBoxLayout:
    """ 创建全界面统一规范的页面头部 """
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
# 1. Custom Status Capsule (Fluent 2 Standard)
# -------------------------------------------------------------------------
class StatusCapsule(QLabel):
    """ 设备在线/离线状态胶囊 (纯正 Fluent 2 规范，舒适尺寸) """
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
# 2. Clickable App Card
# -------------------------------------------------------------------------
class ClickableAppCard(CardWidget):
    """ 纯正 Fluent 2 规范的应用卡片 (点击整卡直接独立开窗) """
    def __init__(self, app: Dict, icon: QIcon, on_click_callback, parent=None):
        super().__init__(parent)
        self.app = app
        self.on_click_callback = on_click_callback
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setFixedHeight(64)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(12)

        # App Icon
        icon_lbl = QLabel(self)
        icon_lbl.setPixmap(icon.pixmap(36, 36))
        icon_lbl.setFixedSize(36, 36)
        layout.addWidget(icon_lbl)

        # App Name & Package
        info_box = QVBoxLayout()
        info_box.setSpacing(2)
        
        name_lbl = BodyLabel(app["name"], self)
        name_lbl.setStyleSheet("font-weight: 600; font-size: 13px;")
        info_box.addWidget(name_lbl)

        pkg_lbl = CaptionLabel(app["pkg"], self)
        pkg_lbl.setStyleSheet(f"font-size: 10px; color: {SUBTITLE_COLOR};")
        info_box.addWidget(pkg_lbl)

        layout.addLayout(info_box)
        layout.addStretch()

        hint_lbl = CaptionLabel("独立开窗", self)
        hint_lbl.setTextColor("#0078d4", "#4cc2ff")
        hint_lbl.setStyleSheet("font-size: 11px; font-weight: 600;")
        layout.addWidget(hint_lbl)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.on_click_callback(self.app)
        super().mousePressEvent(event)


# -------------------------------------------------------------------------
# 3. Workspace Interface (协同主页 - 清爽强聚焦)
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

        # Page Header (纯净干练)
        header_box = create_page_header("协同主页", "管理并操控您的移动设备，畅享高效跨屏协同", self.view)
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
        self.lbl_device_details = CaptionLabel("请使用 USB 数据线连接手机，或使用无线配对向导接入", self.device_card)
        self.lbl_device_details.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        dev_text_box.addWidget(self.lbl_device_name)
        dev_text_box.addWidget(self.lbl_device_details)
        d_layout.addLayout(dev_text_box)

        d_layout.addStretch()

        self.btn_pair = PushButton("无线配对向导", self.device_card, FIF.WIFI)
        self.btn_pair.clicked.connect(self.main_win.open_pair_dialog)
        d_layout.addWidget(self.btn_pair)

        self.btn_refresh = PushButton("扫描刷新", self.device_card, FIF.SYNC)
        self.btn_refresh.clicked.connect(self.main_win.manual_refresh_devices)
        d_layout.addWidget(self.btn_refresh)

        self.layout.addWidget(self.device_card)

        # Hero Screen Mirror Card (统一标准 CardWidget，无浮动动效)
        self.hero_card = CardWidget(self.view)
        hero_layout = QVBoxLayout(self.hero_card)
        hero_layout.setContentsMargins(18, 16, 18, 16)
        hero_layout.setSpacing(12)

        hero_top = QHBoxLayout()
        hero_text = QVBoxLayout()
        hero_text.setSpacing(2)
        h_title = SubtitleLabel("主屏协同", self.hero_card)
        h_desc = CaptionLabel("物理息屏运行，支持 Windows 微软拼音与搜狗输入法直接打字", self.hero_card)
        h_desc.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        hero_text.addWidget(h_title)
        hero_text.addWidget(h_desc)
        hero_top.addLayout(hero_text)

        hero_top.addStretch()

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
        ctrl_row.addWidget(BodyLabel("物理息屏:", self.hero_card))
        ctrl_row.addWidget(self.sw_screen_off)
        ctrl_row.addStretch()

        hero_layout.addLayout(ctrl_row)
        self.layout.addWidget(self.hero_card)

        # Quick Actions Card
        self.tools_card = CardWidget(self.view)
        tools_layout = QVBoxLayout(self.tools_card)
        tools_layout.setContentsMargins(18, 16, 18, 16)
        tools_layout.setSpacing(12)

        t_title = SubtitleLabel("快捷控制", self.tools_card)
        t_desc = CaptionLabel("截屏直存、屏幕旋转与剪贴板实时同步", self.tools_card)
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
            self.lbl_device_details.setText("请使用 USB 数据线连接手机，或使用右上角无线配对向导接入")
            self.btn_launch_mirror.setEnabled(False)
            self.btn_screenshot.setEnabled(False)
            self.btn_rotate.setEnabled(False)
            self.btn_switch_wireless.setEnabled(False)
            self.btn_disconnect.setEnabled(False)
        else:
            self.status_capsule.set_online()
            conn_str = f"5GHz Wi-Fi ({target['ip']})" if target["is_wireless"] else "USB 高速直连"
            bat_str = f" • 电池: {target['battery']['level']}%" if target["battery"] else ""
            lat_str = f" • 延迟: {target['latency_ms']}ms" if target.get("latency_ms") else ""

            self.lbl_device_name.setText(f"{target['brand']} {target['model']}")
            self.lbl_device_details.setText(f"设备号: {target['id']} • 方式: {conn_str}{bat_str}{lat_str}")

            self.btn_launch_mirror.setEnabled(True)
            self.btn_screenshot.setEnabled(True)
            self.btn_rotate.setEnabled(True)
            self.btn_switch_wireless.setEnabled(not target["is_wireless"])
            self.btn_disconnect.setEnabled(True)


# -------------------------------------------------------------------------
# 4. App Hub Interface (应用中心)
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
        title_box = create_page_header("应用中心", "在 Windows 桌面上独立多窗口运行手机应用", self.view)
        header_row.addLayout(title_box)

        header_row.addStretch()

        self.search_input = SearchLineEdit(self.view)
        self.search_input.setPlaceholderText("搜索应用...")
        self.search_input.setFixedWidth(220)
        self.search_input.textChanged.connect(self.filter_apps)
        header_row.addWidget(self.search_input)

        self.btn_refresh = PushButton("刷新列表", self.view, FIF.SYNC)
        self.btn_refresh.clicked.connect(self.main_win.load_installed_apps)
        header_row.addWidget(self.btn_refresh)

        self.layout.addLayout(header_row)

        # App Grid
        self.grid_widget = QWidget(self.view)
        self.grid_layout = QGridLayout(self.grid_widget)
        self.grid_layout.setContentsMargins(0, 0, 0, 0)
        self.grid_layout.setSpacing(10)
        self.layout.addWidget(self.grid_widget)
        self.layout.addStretch()

        self.installed_apps: List[Dict] = []
        self._last_cols = 0

    def render_apps(self, apps: List[Dict]):
        self.installed_apps = apps
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if not apps:
            empty_card = SimpleCardWidget(self.grid_widget)
            e_layout = QVBoxLayout(empty_card)
            e_layout.setContentsMargins(20, 40, 20, 40)
            e_lbl = SubtitleLabel("暂未检测到应用列表 (请先连接设备)", empty_card)
            e_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            e_layout.addWidget(e_lbl)
            self.grid_layout.addWidget(empty_card, 0, 0)
            return

        w = self.width() or 800
        cols = max(3, w // 240)
        self._last_cols = cols
        device_id = self.main_win.selected_device["id"] if self.main_win.selected_device else ""

        for idx, app in enumerate(apps):
            r = idx // cols
            c = idx % cols
            icon = IconExtractor.get_app_icon(device_id, app["pkg"])
            card = ClickableAppCard(app, icon, self.main_win.launch_app_window, self.grid_widget)
            self.grid_layout.addWidget(card, r, c)

    def filter_apps(self, query: str):
        q = query.strip().lower()
        if not q:
            self.render_apps(self.main_win.installed_apps)
            return
        filtered = [a for a in self.main_win.installed_apps if q in a["name"].lower() or q in a["pkg"].lower()]
        self.render_apps(filtered)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        w = self.width() or 800
        cols = max(3, w // 240)
        if cols != self._last_cols and self.installed_apps:
            self.render_apps(self.installed_apps)


# -------------------------------------------------------------------------
# 5. Media & Files Interface (相册与文件)
# -------------------------------------------------------------------------
class MediaFilesInterface(ScrollArea):
    def __init__(self, main_win, parent=None):
        super().__init__(parent)
        self.main_win = main_win
        self.setObjectName("mediaFilesInterface")
        self.view = QWidget(self)
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.enableTransparentBackground()

        self.layout = QVBoxLayout(self.view)
        self.layout.setContentsMargins(28, 20, 28, 20)
        self.layout.setSpacing(16)

        # Header
        header_box = create_page_header("相册与文件", "在电脑与手机之间极速流转照片与传输文件", self.view)
        self.layout.addLayout(header_box)

        # Section 1: Recent Photos
        self.photos_card = CardWidget(self.view)
        p_layout = QVBoxLayout(self.photos_card)
        p_layout.setContentsMargins(18, 16, 18, 16)
        p_layout.setSpacing(12)

        p_header = QHBoxLayout()
        p_text_box = QVBoxLayout()
        p_text_box.setSpacing(2)
        p_title = SubtitleLabel("手机相册", self.photos_card)
        p_desc = CaptionLabel("最近拍摄的照片与截图，点击任意一张直接秒存至 Windows 桌面", self.photos_card)
        p_desc.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        p_text_box.addWidget(p_title)
        p_text_box.addWidget(p_desc)
        p_header.addLayout(p_text_box)
        p_header.addStretch()

        btn_refresh_photos = PushButton("刷新相册", self.photos_card, FIF.SYNC)
        btn_refresh_photos.clicked.connect(self.main_win.load_recent_photos)
        p_header.addWidget(btn_refresh_photos)
        p_layout.addLayout(p_header)

        self.photos_row_layout = QHBoxLayout()
        self.photos_row_layout.setSpacing(10)
        p_layout.addLayout(self.photos_row_layout)

        self.layout.addWidget(self.photos_card)

        # Section 2: Drag & Drop Zone
        self.drop_card = CardWidget(self.view)
        drop_layout = QVBoxLayout(self.drop_card)
        drop_layout.setContentsMargins(18, 20, 18, 20)
        drop_layout.setSpacing(8)

        d_title = SubtitleLabel("文件极速互传", self.drop_card)
        d_desc = CaptionLabel("从 Windows 资源管理器将任意文件或 APK 安装包拖入窗口任意区域，自动推送到手机 /sdcard/Download/", self.drop_card)
        d_desc.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        drop_layout.addWidget(d_title)
        drop_layout.addWidget(d_desc)

        self.layout.addWidget(self.drop_card)
        self.layout.addStretch()

    def update_photos(self, photos: List[Dict]):
        while self.photos_row_layout.count():
            item = self.photos_row_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if not photos:
            lbl = CaptionLabel("暂无相册记录 (请先连接设备)", self.photos_card)
            lbl.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
            self.photos_row_layout.addWidget(lbl)
            return

        for p in photos:
            btn = PushButton(p["name"][:14] + "..", self.photos_card, FIF.PHOTO)
            btn.setFixedHeight(34)
            btn.clicked.connect(lambda _, item=p: self.main_win.export_photo(item))
            self.photos_row_layout.addWidget(btn)

        self.photos_row_layout.addStretch()


# -------------------------------------------------------------------------
# 6. Settings Interface (偏好设置)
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
        header_box = create_page_header("偏好设置", "根据您的网络环境与设备性能，微调协同画质与高级选项", self.view)
        self.layout.addLayout(header_box)

        # Quality Card
        q_card = CardWidget(self.view)
        ql = QVBoxLayout(q_card)
        ql.setContentsMargins(18, 16, 18, 16)
        ql.setSpacing(14)
        ql.addWidget(SubtitleLabel("画质与性能预设", q_card))

        # Resolution Row
        r_row = QHBoxLayout()
        r_row.addWidget(BodyLabel("副屏分辨率预设:", q_card))
        r_row.addStretch()
        self.combo_res = ComboBox(q_card)
        self.combo_res.addItems(["720x1600/320 (推荐竖屏)", "1080x2400/400 (超清竖屏)", "1920x1080/400 (横屏平板)"])
        self.combo_res.setFixedWidth(220)
        r_row.addWidget(self.combo_res)
        ql.addLayout(r_row)

        # FPS Row
        f_row = QHBoxLayout()
        f_row.addWidget(BodyLabel("最大帧率:", q_card))
        f_row.addStretch()
        self.combo_fps = ComboBox(q_card)
        self.combo_fps.addItems(["120 FPS (极速高刷)", "60 FPS (流畅推荐)", "30 FPS (省电模式)"])
        self.combo_fps.setFixedWidth(220)
        f_row.addWidget(self.combo_fps)
        ql.addLayout(f_row)

        # Bitrate Row
        b_row = QHBoxLayout()
        b_row.addWidget(BodyLabel("传输码率:", q_card))
        b_row.addStretch()
        self.combo_bitrate = ComboBox(q_card)
        self.combo_bitrate.addItems(["24M (原画超清)", "16M (超清推荐)", "8M (低带宽)"])
        self.combo_bitrate.setFixedWidth(220)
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
        sw1_row.addWidget(BodyLabel("系统防休眠 (防止手机在后台休眠导致连接中断):", f_card))
        sw1_row.addStretch()
        self.sw_stay_awake = SwitchButton(f_card)
        self.sw_stay_awake.setChecked(True)
        self.sw_stay_awake.setOnText("")
        self.sw_stay_awake.setOffText("")
        sw1_row.addWidget(self.sw_stay_awake)
        fl.addLayout(sw1_row)

        # Audio
        sw2_row = QHBoxLayout()
        sw2_row.addWidget(BodyLabel("声音回传 (将手机音频实时流转至电脑播放):", f_card))
        sw2_row.addStretch()
        self.sw_audio = SwitchButton(f_card)
        self.sw_audio.setChecked(True)
        self.sw_audio.setOnText("")
        self.sw_audio.setOffText("")
        sw2_row.addWidget(self.sw_audio)
        fl.addLayout(sw2_row)

        # Top
        sw3_row = QHBoxLayout()
        sw3_row.addWidget(BodyLabel("窗口置顶 (让协同窗口始终保持在其他窗口顶层):", f_card))
        sw3_row.addStretch()
        self.sw_top = SwitchButton(f_card)
        self.sw_top.setChecked(True)
        self.sw_top.setOnText("")
        self.sw_top.setOffText("")
        sw3_row.addWidget(self.sw_top)
        fl.addLayout(sw3_row)

        self.layout.addWidget(f_card)
        self.layout.addStretch()

    def get_config(self) -> dict:
        return {
            "new_display": self.combo_res.currentText().split(" ")[0],
            "max_fps": int(self.combo_fps.currentText().split(" ")[0]),
            "bitrate": self.combo_bitrate.currentText().split(" ")[0],
            "stay_awake": self.sw_stay_awake.isChecked(),
            "audio": self.sw_audio.isChecked(),
            "always_on_top": self.sw_top.isChecked()
        }


# -------------------------------------------------------------------------
# 7. Main Window: FluentWindow (100% Authentic Fluent 2 Mica Architecture)
# -------------------------------------------------------------------------
class FluentMainWindow(FluentWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AirLink Pro")
        self.resize(1040, 720)
        self.setMinimumSize(880, 580)

        self.session_mgr = SessionManager()

        self.devices: List[Dict] = []
        self.selected_device: Optional[Dict] = None
        self.installed_apps: List[Dict] = []

        self.setAcceptDrops(True)
        self.init_interfaces()

        # Background Device Scanner
        self.scan_worker = DeviceScanWorker(self)
        self.scan_worker.devices_updated.connect(self.on_devices_updated)
        self.scan_worker.start()

        # Background Clipboard Sync Worker
        self.clip_worker = ClipboardSyncWorker("", self)
        self.clip_worker.start()

    def init_interfaces(self):
        # 1. Workspace (Home)
        self.workspace_interface = WorkspaceInterface(self, self)
        self.addSubInterface(self.workspace_interface, FIF.HOME, "协同主页", NavigationItemPosition.TOP)

        # 2. App Hub (Apps)
        self.app_hub_interface = AppHubInterface(self, self)
        self.addSubInterface(self.app_hub_interface, FIF.APPLICATION, "应用中心", NavigationItemPosition.TOP)

        # 3. Media & Files (Files)
        self.media_files_interface = MediaFilesInterface(self, self)
        self.addSubInterface(self.media_files_interface, FIF.FOLDER, "相册与文件", NavigationItemPosition.TOP)

        # 4. Settings (Pinned to bottom)
        self.settings_interface = SettingsInterface(self, self)
        self.addSubInterface(self.settings_interface, FIF.SETTING, "偏好设置", NavigationItemPosition.BOTTOM)

        self.navigationInterface.setExpandWidth(200)

    # -------------------------------------------------------------
    # Device State Management
    # -------------------------------------------------------------
    def on_devices_updated(self, devices: List[Dict]):
        self.devices = devices
        if not devices:
            self.selected_device = None
            self.workspace_interface.update_device_info(None)
            self.clip_worker.update_device("")
            return

        current_id = self.selected_device["id"] if self.selected_device else None
        target = next((d for d in devices if d["id"] == current_id), devices[0])
        
        need_load_apps = (self.selected_device is None or self.selected_device["id"] != target["id"])
        self.selected_device = target
        self.clip_worker.update_device(target["id"])

        self.workspace_interface.update_device_info(target)

        if need_load_apps:
            self.load_installed_apps()
            self.load_recent_photos()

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
        else:
            InfoBar.error("截屏失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)

    def rotate_screen(self):
        if not self.selected_device: return
        MediaHub.rotate_screen(self.selected_device["id"])
        InfoBar.info("旋转", "已向手机发送屏幕旋转指令", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2000)

    def load_recent_photos(self):
        if not self.selected_device: return
        photos = MediaHub.get_recent_photos(self.selected_device["id"], limit=5)
        self.media_files_interface.update_photos(photos)

    def export_photo(self, photo_item: Dict):
        if not self.selected_device: return
        ok, msg = MediaHub.pull_photo_to_desktop(self.selected_device["id"], photo_item["remote_paths"], photo_item["name"])
        if ok:
            InfoBar.success("导出成功", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)
        else:
            InfoBar.error("导出失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)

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
        InfoBar.success("已启动", "主屏物理息屏协同已呈现 (窗口内直接打字)", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3500)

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
        InfoBar.success("已开窗", f"应用 [{app['name']}] 独立窗口已启动", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)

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
