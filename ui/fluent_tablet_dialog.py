import os
from typing import List, Dict, Optional
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QWidget, QGridLayout, QScrollArea
)
from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QCursor, QIcon

from qfluentwidgets import (
    SubtitleLabel, CaptionLabel, SearchLineEdit, PushButton, PrimaryPushButton,
    CardWidget, SimpleCardWidget, FluentIcon as FIF, Theme
)
from core.icon_extractor import IconExtractor

SUBTITLE_COLOR = "rgba(255, 255, 255, 0.6)"

class TabletAppPickerDialog(QDialog):
    """ 平板与桌面大屏模式应用选择器：防止空白虚拟副屏，选择具体应用以高清横屏开窗 """
    def __init__(self, device_id: str, installed_apps: List[Dict], parent=None):
        super().__init__(parent)
        self.device_id = device_id
        self.installed_apps = installed_apps
        self.selected_pkg = None
        self.selected_name = None
        self.is_main_screen_landscape = False

        self.setWindowTitle("选择平板与桌面模式应用")
        self.resize(720, 560)
        self.setMinimumSize(600, 440)

        self.setStyleSheet("""
            TabletAppPickerDialog {
                background-color: #1e1e1e;
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 12px;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        # Header
        header_row = QHBoxLayout()
        header_text = QVBoxLayout()
        header_text.setSpacing(2)
        title_lbl = SubtitleLabel("选择平板与桌面大屏模式应用", self)
        title_lbl.setStyleSheet("color: #FFFFFF; font-size: 17px; font-weight: 600;")
        sub_lbl = CaptionLabel("以 1080P 超清宽屏平板布局独立开窗运行 支持双栏与大屏协同", self)
        sub_lbl.setStyleSheet(f"color: {SUBTITLE_COLOR}; font-size: 12px;")
        header_text.addWidget(title_lbl)
        header_text.addWidget(sub_lbl)
        header_row.addLayout(header_text)
        header_row.addStretch()

        btn_close = PushButton("取消", self, FIF.CLOSE)
        btn_close.clicked.connect(self.reject)
        header_row.addWidget(btn_close)
        layout.addLayout(header_row)

        # Quick recommendations
        rec_card = CardWidget(self)
        rec_layout = QVBoxLayout(rec_card)
        rec_layout.setContentsMargins(14, 12, 14, 12)
        rec_layout.setSpacing(8)

        rec_lbl = CaptionLabel("快捷推荐大屏模式:", rec_card)
        rec_lbl.setStyleSheet(f"color: {SUBTITLE_COLOR}; font-size: 11px;")
        rec_layout.addWidget(rec_lbl)

        rec_btns_row = QHBoxLayout()
        rec_btns_row.setSpacing(8)

        btn_full_land = PrimaryPushButton("横屏主屏协同", rec_card, FIF.VIDEO)
        btn_full_land.clicked.connect(self.choose_landscape_mirror)
        rec_btns_row.addWidget(btn_full_land)

        rec_apps = [
            ("哔哩哔哩", "tv.danmaku.bili"),
            ("Chrome 浏览器", "com.android.chrome"),
            ("微信", "com.tencent.mm"),
            ("系统设置", "com.android.settings")
        ]
        for name, pkg in rec_apps:
            btn = PushButton(name, rec_card)
            btn.clicked.connect(lambda _, p=pkg, n=name: self.choose_app(p, n))
            rec_btns_row.addWidget(btn)

        rec_layout.addLayout(rec_btns_row)
        layout.addWidget(rec_card)

        # Search box
        self.search_box = SearchLineEdit(self)
        self.search_box.setPlaceholderText("在手机已安装应用中搜索...")
        self.search_box.textChanged.connect(self.filter_apps)
        layout.addWidget(self.search_box)

        # Apps Grid ScrollArea
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")

        self.apps_container = QWidget(scroll)
        self.grid = QGridLayout(self.apps_container)
        self.grid.setContentsMargins(4, 4, 4, 4)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(10)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

        scroll.setWidget(self.apps_container)
        layout.addWidget(scroll, stretch=1)

        self.app_buttons = []
        self.render_app_list()

    def render_app_list(self):
        cols = 4
        for idx, app in enumerate(self.installed_apps):
            r = idx // cols
            c = idx % cols

            btn = PushButton(app["name"], self.apps_container)
            btn.setFixedSize(150, 42)
            icon = IconExtractor.get_app_icon(self.device_id, app["pkg"])
            btn.setIcon(icon)
            btn.setIconSize(QSize(24, 24))
            btn.clicked.connect(lambda _, p=app["pkg"], n=app["name"]: self.choose_app(p, n))

            self.grid.addWidget(btn, r, c)
            self.app_buttons.append((btn, app))

    def filter_apps(self, text: str):
        q = text.strip().lower()
        cols = 4
        visible_idx = 0
        for btn, app in self.app_buttons:
            match = (not q) or (q in app["name"].lower() or q in app["pkg"].lower())
            btn.setVisible(match)
            if match:
                r = visible_idx // cols
                c = visible_idx % cols
                self.grid.addWidget(btn, r, c)
                visible_idx += 1

    def choose_app(self, pkg: str, name: str):
        self.selected_pkg = pkg
        self.selected_name = name
        self.is_main_screen_landscape = False
        self.accept()

    def choose_landscape_mirror(self):
        self.is_main_screen_landscape = True
        self.accept()
