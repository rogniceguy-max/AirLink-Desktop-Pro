import os
from typing import List, Dict, Optional
from core.qt_compat import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QListWidget, QListWidgetItem, QLineEdit, QComboBox, QCheckBox,
    QScrollArea, QGridLayout, QFrame, QMessageBox, QTextEdit, QSplitter,
    Qt, QSize, QFont, QIcon, QColor, QDragEnterEvent, QDropEvent
)

from core.adb_worker import AdbEngine, DeviceScanWorker
from core.window_manager import SessionManager
from ui.pair_dialog import PairDialog

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AirLink Desktop Pro - 手机无线息屏协同与多窗口控制中心")
        self.resize(1180, 780)
        self.setMinimumSize(980, 680)

        self.session_mgr = SessionManager()
        self.session_mgr.session_started.connect(self.on_session_started)
        self.session_mgr.session_closed.connect(self.on_session_closed)
        self.session_mgr.log_message.connect(self.append_log)

        self.devices: List[Dict] = []
        self.selected_device: Optional[Dict] = None
        self.installed_apps: List[Dict] = []

        self.setAcceptDrops(True)
        self.init_ui()
        self.apply_theme()

        self.scan_worker = DeviceScanWorker(self)
        self.scan_worker.devices_updated.connect(self.on_devices_updated)
        self.scan_worker.start()

    def init_ui(self):
        central_widget = QWidget(self)
        self.setCentralWidget(central_widget)

        root_layout = QHBoxLayout(central_widget)
        root_layout.setContentsMargins(16, 16, 16, 16)
        root_layout.setSpacing(16)

        left_panel = QFrame()
        left_panel.setObjectName("sidePanel")
        left_panel.setFixedWidth(300)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(14, 14, 14, 14)
        left_layout.setSpacing(12)

        logo_row = QHBoxLayout()
        logo_label = QLabel("📱 AirLink Pro")
        logo_label.setObjectName("appLogo")
        logo_row.addWidget(logo_label)
        logo_row.addStretch()
        
        btn_pair = QPushButton("📶 无线配对")
        btn_pair.setObjectName("btnPair")
        btn_pair.clicked.connect(self.open_pair_dialog)
        logo_row.addWidget(btn_pair)
        left_layout.addLayout(logo_row)

        dev_header = QHBoxLayout()
        dev_header.addWidget(QLabel("在线设备列表"))
        self.lbl_device_count = QLabel("0 台")
        self.lbl_device_count.setObjectName("badgeCount")
        dev_header.addStretch()
        dev_header.addWidget(self.lbl_device_count)
        left_layout.addLayout(dev_header)

        self.device_list_widget = QListWidget()
        self.device_list_widget.setObjectName("deviceList")
        self.device_list_widget.itemClicked.connect(self.on_device_selected)
        left_layout.addWidget(self.device_list_widget)

        quick_ip_box = QFrame()
        quick_ip_box.setObjectName("quickBox")
        q_layout = QVBoxLayout(quick_ip_box)
        q_layout.setContentsMargins(10, 10, 10, 10)
        q_layout.setSpacing(8)

        q_layout.addWidget(QLabel("⚡ 快速 IP 连接 (5555 端口)"))
        ip_row = QHBoxLayout()
        self.txt_ip = QLineEdit()
        self.txt_ip.setPlaceholderText("192.168.x.x")
        self.txt_port = QLineEdit("5555")
        self.txt_port.setFixedWidth(55)
        btn_connect = QPushButton("连接")
        btn_connect.setObjectName("btnPrimary")
        btn_connect.clicked.connect(self.quick_connect_ip)

        ip_row.addWidget(self.txt_ip)
        ip_row.addWidget(self.txt_port)
        ip_row.addWidget(btn_connect)
        q_layout.addLayout(ip_row)
        left_layout.addWidget(quick_ip_box)

        left_layout.addWidget(QLabel("🗂️ 运行中的独立窗口"))
        self.session_list_widget = QListWidget()
        self.session_list_widget.setObjectName("sessionList")
        self.session_list_widget.setMaximumHeight(140)
        left_layout.addWidget(self.session_list_widget)

        root_layout.addWidget(left_panel)

        right_panel = QFrame()
        right_panel.setObjectName("mainPanel")
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(18, 18, 18, 18)
        right_layout.setSpacing(14)

        self.top_bar = QFrame()
        self.top_bar.setObjectName("topBar")
        top_bar_layout = QHBoxLayout(self.top_bar)
        top_bar_layout.setContentsMargins(14, 10, 14, 10)

        self.lbl_current_device = QLabel("未选中设备 (请在左侧选择)")
        self.lbl_current_device.setObjectName("currentDeviceLabel")
        top_bar_layout.addWidget(self.lbl_current_device)
        top_bar_layout.addStretch()

        self.btn_switch_wireless = QPushButton("🔄 一键转无线(拔线)")
        self.btn_switch_wireless.setObjectName("btnWarning")
        self.btn_switch_wireless.clicked.connect(self.switch_to_wireless)
        self.btn_switch_wireless.setVisible(False)
        top_bar_layout.addWidget(self.btn_switch_wireless)

        self.btn_disconnect = QPushButton("断开连接")
        self.btn_disconnect.setObjectName("btnDanger")
        self.btn_disconnect.clicked.connect(self.disconnect_device)
        self.btn_disconnect.setVisible(False)
        top_bar_layout.addWidget(self.btn_disconnect)

        right_layout.addWidget(self.top_bar)

        hero_box = QFrame()
        hero_box.setObjectName("heroBox")
        hero_layout = QHBoxLayout(hero_box)
        hero_layout.setContentsMargins(16, 16, 16, 16)

        hero_text = QVBoxLayout()
        h_title = QLabel("🖥️ 主屏物理息屏协同 (硬件硬解 120FPS)")
        h_title.setStyleSheet("font-size: 15px; font-weight: bold; color: #ffffff;")
        h_desc = QLabel("手机物理屏幕完全断电熄灭，电脑端 GPU 硬件硬解全功能超低延迟（20~40ms）操控，防窥不发热。")
        h_desc.setStyleSheet("color: #94a3b8; font-size: 12px; margin-top: 4px;")
        hero_text.addWidget(h_title)
        hero_text.addWidget(h_desc)
        hero_layout.addLayout(hero_text)
        hero_layout.addStretch()

        self.btn_launch_mirror = QPushButton("🚀 启动息屏协同")
        self.btn_launch_mirror.setObjectName("btnHero")
        self.btn_launch_mirror.clicked.connect(self.launch_main_mirror)
        hero_layout.addWidget(self.btn_launch_mirror)

        right_layout.addWidget(hero_box)

        settings_frame = QFrame()
        settings_frame.setObjectName("settingsFrame")
        s_layout = QHBoxLayout(settings_frame)
        s_layout.setContentsMargins(12, 10, 12, 10)
        s_layout.setSpacing(16)

        self.chk_turn_off = QCheckBox("物理息屏运行")
        self.chk_turn_off.setChecked(True)
        self.chk_stay_awake = QCheckBox("保持唤醒")
        self.chk_stay_awake.setChecked(True)
        self.chk_audio = QCheckBox("声音回传电脑")
        self.chk_audio.setChecked(True)
        self.chk_always_on_top = QCheckBox("窗口置顶")
        self.chk_always_on_top.setChecked(True)

        s_layout.addWidget(self.chk_turn_off)
        s_layout.addWidget(self.chk_stay_awake)
        s_layout.addWidget(self.chk_audio)
        s_layout.addWidget(self.chk_always_on_top)
        s_layout.addStretch()

        s_layout.addWidget(QLabel("副屏分辨率:"))
        self.combo_resolution = QComboBox()
        self.combo_resolution.addItems(["720x1600/320 (推荐竖屏)", "1080x2400/400 (超清竖屏)", "1920x1080/400 (横屏平板)"])
        s_layout.addWidget(self.combo_resolution)

        s_layout.addWidget(QLabel("帧率:"))
        self.combo_fps = QComboBox()
        self.combo_fps.addItems(["60 FPS", "120 FPS", "30 FPS"])
        s_layout.addWidget(self.combo_fps)

        right_layout.addWidget(settings_frame)

        app_header = QHBoxLayout()
        app_title = QLabel("📱 独立多窗口应用多开器 (点击直接在桌面新开专属独立窗口)")
        app_title.setStyleSheet("font-weight: bold; color: #e2e8f0; font-size: 13px;")
        app_header.addWidget(app_title)
        app_header.addStretch()

        self.txt_app_search = QLineEdit()
        self.txt_app_search.setPlaceholderText("🔍 搜索应用...")
        self.txt_app_search.setFixedWidth(160)
        self.txt_app_search.textChanged.connect(self.filter_apps)
        app_header.addWidget(self.txt_app_search)

        btn_refresh_apps = QPushButton("🔄 刷新应用")
        btn_refresh_apps.setObjectName("btnGhost")
        btn_refresh_apps.clicked.connect(self.load_installed_apps)
        app_header.addWidget(btn_refresh_apps)

        right_layout.addLayout(app_header)

        self.app_scroll = QScrollArea()
        self.app_scroll.setWidgetResizable(True)
        self.app_scroll.setObjectName("appScrollArea")
        self.app_grid_widget = QWidget()
        self.app_grid_layout = QGridLayout(self.app_grid_widget)
        self.app_grid_layout.setContentsMargins(6, 6, 6, 6)
        self.app_grid_layout.setSpacing(10)
        self.app_scroll.setWidget(self.app_grid_widget)

        right_layout.addWidget(self.app_scroll)

        bottom_splitter = QSplitter(Qt.Orientation.Horizontal)
        
        self.drop_frame = QFrame()
        self.drop_frame.setObjectName("dropFrame")
        drop_layout = QVBoxLayout(self.drop_frame)
        drop_layout.setContentsMargins(12, 12, 12, 12)
        drop_lbl_title = QLabel("📥 文件/APK 拖拽直传区")
        drop_lbl_title.setStyleSheet("font-weight: bold; color: #818cf8; font-size: 12px;")
        drop_lbl_sub = QLabel("从电脑直接拖拽任意文件或 APK 到此处\n自动推送到手机 /sdcard/Download/ 目录")
        drop_lbl_sub.setStyleSheet("color: #64748b; font-size: 11px;")
        drop_layout.addWidget(drop_lbl_title)
        drop_layout.addWidget(drop_lbl_sub)
        bottom_splitter.addWidget(self.drop_frame)

        self.log_text = QTextEdit()
        self.log_text.setObjectName("logText")
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumHeight(100)
        self.log_text.setPlaceholderText("系统运行日志...")
        bottom_splitter.addWidget(self.log_text)

        bottom_splitter.setSizes([320, 560])
        right_layout.addWidget(bottom_splitter)

        root_layout.addWidget(right_panel)

    def apply_theme(self):
        self.setStyleSheet("""
            QMainWindow {
                background-color: #0b0d17;
            }
            #sidePanel {
                background-color: #131625;
                border: 1px solid #1e2238;
                border-radius: 16px;
            }
            #mainPanel {
                background-color: #131625;
                border: 1px solid #1e2238;
                border-radius: 16px;
            }
            #appLogo {
                font-size: 16px;
                font-weight: bold;
                color: #818cf8;
            }
            #btnPair {
                background-color: #1e2238;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 5px 10px;
                color: #cbd5e1;
                font-size: 11px;
                font-weight: bold;
            }
            #btnPair:hover {
                background-color: #2e3556;
                border-color: #6366f1;
            }
            #badgeCount {
                background-color: #1e2238;
                border-radius: 10px;
                padding: 2px 8px;
                color: #94a3b8;
                font-size: 11px;
            }
            #deviceList, #sessionList {
                background-color: #0d0f1a;
                border: 1px solid #1e2238;
                border-radius: 10px;
                color: #e2e8f0;
                padding: 4px;
            }
            #deviceList::item, #sessionList::item {
                padding: 8px;
                border-radius: 8px;
                margin-bottom: 4px;
                background-color: #161a2e;
            }
            #deviceList::item:selected {
                background-color: #2d3358;
                border: 1px solid #6366f1;
            }
            #quickBox {
                background-color: #0d0f1a;
                border: 1px solid #1e2238;
                border-radius: 10px;
            }
            #topBar {
                background-color: #1a1e33;
                border: 1px solid #282e4e;
                border-radius: 12px;
            }
            #currentDeviceLabel {
                font-size: 14px;
                font-weight: bold;
                color: #ffffff;
            }
            #heroBox {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1e1b4b, stop:1 #311042);
                border: 1px solid #4338ca;
                border-radius: 14px;
            }
            #btnHero {
                background-color: #6366f1;
                color: #ffffff;
                font-size: 13px;
                font-weight: bold;
                border-radius: 10px;
                padding: 10px 20px;
                border: none;
            }
            #btnHero:hover {
                background-color: #4f46e5;
            }
            #settingsFrame {
                background-color: #0d0f1a;
                border: 1px solid #1e2238;
                border-radius: 10px;
            }
            QCheckBox {
                color: #cbd5e1;
                font-size: 12px;
                spacing: 6px;
            }
            QCheckBox::indicator {
                width: 16px;
                height: 16px;
                border-radius: 4px;
                border: 1px solid #475569;
                background: #1e2238;
            }
            QCheckBox::indicator:checked {
                background: #6366f1;
                border-color: #6366f1;
            }
            QLineEdit, QComboBox {
                background-color: #0d0f1a;
                border: 1px solid #282e4e;
                border-radius: 6px;
                padding: 5px 8px;
                color: #ffffff;
                font-size: 12px;
            }
            QLineEdit:focus, QComboBox:focus {
                border-color: #6366f1;
            }
            #appScrollArea {
                background-color: #0d0f1a;
                border: 1px solid #1e2238;
                border-radius: 12px;
            }
            #dropFrame {
                background-color: #0d0f1a;
                border: 2px dashed #282e4e;
                border-radius: 10px;
            }
            #dropFrame:hover {
                border-color: #6366f1;
            }
            #logText {
                background-color: #08090f;
                border: 1px solid #1e2238;
                border-radius: 10px;
                color: #34d399;
                font-family: Consolas, monospace;
                font-size: 11px;
            }
            #btnPrimary {
                background-color: #6366f1;
                color: #ffffff;
                border-radius: 6px;
                padding: 5px 12px;
                font-weight: bold;
                border: none;
            }
            #btnPrimary:hover { background-color: #4f46e5; }
            #btnWarning {
                background-color: #b45309;
                color: #ffffff;
                border-radius: 6px;
                padding: 5px 10px;
                font-size: 11px;
                font-weight: bold;
                border: none;
            }
            #btnWarning:hover { background-color: #92400e; }
            #btnDanger {
                background-color: #991b1b;
                color: #ffffff;
                border-radius: 6px;
                padding: 5px 10px;
                font-size: 11px;
                font-weight: bold;
                border: none;
            }
            #btnDanger:hover { background-color: #7f1d1d; }
            #btnGhost {
                background-color: #1e2238;
                color: #94a3b8;
                border-radius: 6px;
                padding: 4px 8px;
                font-size: 11px;
                border: 1px solid #334155;
            }
            #btnGhost:hover { color: #ffffff; border-color: #6366f1; }
        """)

    def on_devices_updated(self, devices: List[Dict]):
        self.devices = devices
        self.lbl_device_count.setText(f"{len(devices)} 台")

        current_id = self.selected_device["id"] if self.selected_device else None
        self.device_list_widget.clear()

        for dev in devices:
            is_wireless = dev["is_wireless"]
            type_str = "无线 (Wi-Fi)" if is_wireless else "USB 直连"
            bat_str = f" | 🔋 {dev['battery']['level']}%" if dev["battery"] else ""
            item_text = f"📱 {dev['brand']} {dev['model']}\n[{type_str}]{bat_str}\nID: {dev['id']}"

            item = QListWidgetItem(item_text)
            item.setData(Qt.ItemDataRole.UserRole, dev)
            self.device_list_widget.addItem(item)

            if current_id and dev["id"] == current_id:
                item.setSelected(True)
                self.selected_device = dev

        if not self.selected_device and devices:
            self.device_list_widget.setCurrentRow(0)
            self.on_device_selected(self.device_list_widget.item(0))
        elif not devices:
            self.selected_device = None
            self.update_top_bar()

    def on_device_selected(self, item: QListWidgetItem):
        if not item: return
        dev = item.data(Qt.ItemDataRole.UserRole)
        self.selected_device = dev
        self.update_top_bar()
        self.load_installed_apps()

    def update_top_bar(self):
        if self.selected_device:
            dev = self.selected_device
            type_str = "无线连接 (Wi-Fi)" if dev["is_wireless"] else "USB 连接"
            self.lbl_current_device.setText(f"📱 {dev['brand']} {dev['model']} ({type_str}) - {dev['id']}")
            self.btn_switch_wireless.setVisible(not dev["is_wireless"])
            self.btn_disconnect.setVisible(True)
        else:
            self.lbl_current_device.setText("未选中设备 (请在左侧选择)")
            self.btn_switch_wireless.setVisible(False)
            self.btn_disconnect.setVisible(False)

    def open_pair_dialog(self):
        dlg = PairDialog(self)
        dlg.exec()

    def quick_connect_ip(self):
        ip = self.txt_ip.text().strip()
        port = self.txt_port.text().strip() or "5555"
        if not ip:
            QMessageBox.warning(self, "提示", "请输入手机 IP 地址")
            return

        self.append_log(f"正在连接 {ip}:{port}...")
        ok, msg = AdbEngine.connect_tcp(ip, port)
        if ok:
            QMessageBox.information(self, "成功", msg)
        else:
            QMessageBox.critical(self, "连接失败", msg)

    def switch_to_wireless(self):
        if not self.selected_device: return
        ok, msg = AdbEngine.switch_to_tcpip(self.selected_device["id"])
        if ok:
            QMessageBox.information(self, "成功", msg)
        else:
            QMessageBox.critical(self, "失败", msg)

    def disconnect_device(self):
        if not self.selected_device: return
        AdbEngine.disconnect_tcp(self.selected_device["id"])
        self.append_log(f"已断开设备: {self.selected_device['id']}")

    def load_installed_apps(self):
        if not self.selected_device: return
        self.append_log("正在读取手机已安装应用列表...")
        self.installed_apps = AdbEngine.get_installed_apps(self.selected_device["id"])
        self.render_app_grid(self.installed_apps)

    def render_app_grid(self, apps: List[Dict]):
        while self.app_grid_layout.count():
            item = self.app_grid_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        cols = 5
        for idx, app in enumerate(apps):
            r = idx // cols
            c = idx % cols

            card = QFrame()
            card.setStyleSheet("""
                QFrame {
                    background-color: #181c30;
                    border: 1px solid #282e4e;
                    border-radius: 10px;
                    padding: 8px;
                }
                QFrame:hover {
                    background-color: #252b49;
                    border-color: #6366f1;
                }
            """)
            c_layout = QVBoxLayout(card)
            c_layout.setContentsMargins(6, 6, 6, 6)
            c_layout.setSpacing(4)

            icon_lbl = QLabel("📱")
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_lbl.setStyleSheet("font-size: 20px;")
            c_layout.addWidget(icon_lbl)

            name_lbl = QLabel(app["name"])
            name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            name_lbl.setStyleSheet("font-size: 11px; font-weight: bold; color: #e2e8f0;")
            c_layout.addWidget(name_lbl)

            btn_open = QPushButton("新窗口运行")
            btn_open.setStyleSheet("""
                QPushButton {
                    background-color: #4338ca;
                    color: #ffffff;
                    border-radius: 6px;
                    font-size: 10px;
                    padding: 4px 6px;
                    border: none;
                }
                QPushButton:hover { background-color: #6366f1; }
            """)
            btn_open.clicked.connect(lambda _, a=app: self.launch_app_window(a))
            c_layout.addWidget(btn_open)

            self.app_grid_layout.addWidget(card, r, c)

    def filter_apps(self, query: str):
        q = query.strip().lower()
        if not q:
            self.render_app_grid(self.installed_apps)
            return

        filtered = [a for a in self.installed_apps if q in a["name"].lower() or q in a["pkg"].lower()]
        self.render_app_grid(filtered)

    def get_common_config(self) -> Dict:
        res_str = self.combo_resolution.currentText().split(" ")[0]
        fps = int(self.combo_fps.currentText().split(" ")[0])
        return {
            "turn_screen_off": self.chk_turn_off.isChecked(),
            "stay_awake": self.chk_stay_awake.isChecked(),
            "audio": self.chk_audio.isChecked(),
            "always_on_top": self.chk_always_on_top.isChecked(),
            "new_display": res_str,
            "max_fps": fps,
            "bitrate": "16M"
        }

    def launch_main_mirror(self):
        if not self.selected_device:
            QMessageBox.warning(self, "提示", "请先在左侧选择一台设备")
            return

        cfg = self.get_common_config()
        self.session_mgr.start_session(
            device_id=self.selected_device["id"],
            mode="mirror",
            turn_screen_off=cfg["turn_screen_off"],
            stay_awake=cfg["stay_awake"],
            audio=cfg["audio"],
            bitrate=cfg["bitrate"],
            max_fps=cfg["max_fps"],
            always_on_top=cfg["always_on_top"]
        )

    def launch_app_window(self, app: Dict):
        if not self.selected_device:
            QMessageBox.warning(self, "提示", "请先在左侧选择一台设备")
            return

        cfg = self.get_common_config()
        self.append_log(f"正在为应用 [{app['name']}] 创建独立虚拟竖屏窗口...")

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

    def on_session_started(self, sid: str, title: str):
        self.update_sessions_ui()

    def on_session_closed(self, sid: str, code: int):
        self.update_sessions_ui()

    def update_sessions_ui(self):
        self.session_list_widget.clear()
        sessions = self.session_mgr.get_active_sessions()
        for s in sessions:
            item = QListWidgetItem(f"🪟 {s['title']}")
            self.session_list_widget.addItem(item)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        if not self.selected_device:
            QMessageBox.warning(self, "提示", "请先选择设备再拖拽传输文件")
            return

        urls = event.mimeData().urls()
        for u in urls:
            local_path = u.toLocalFile()
            if os.path.exists(local_path):
                if local_path.lower().endswith(".apk"):
                    self.append_log(f"正在安装 APK: {os.path.basename(local_path)}...")
                    ok, msg = AdbEngine.install_apk(self.selected_device["id"], local_path)
                    self.append_log(f"APK 安装结果: {msg}")
                else:
                    self.append_log(f"正在传输文件: {os.path.basename(local_path)} 至手机...")
                    ok, msg = AdbEngine.push_file(self.selected_device["id"], local_path)
                    self.append_log(f"文件传输结果: {'成功' if ok else '失败 ' + msg}")

        QMessageBox.information(self, "完成", f"已成功处理 {len(urls)} 个拖拽文件！")

    def append_log(self, text: str):
        self.log_text.append(text)
        self.log_text.verticalScrollBar().setValue(self.log_text.verticalScrollBar().maximum())
