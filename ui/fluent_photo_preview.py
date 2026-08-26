import os
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QWidget, QSizePolicy
)
from PyQt6.QtCore import Qt, QPoint
from PyQt6.QtGui import QPixmap, QCursor

from qfluentwidgets import (
    SubtitleLabel, CaptionLabel, PrimaryPushButton, PushButton,
    CardWidget, FluentIcon as FIF, InfoBar, InfoBarPosition
)

class PhotoPreviewDialog(QDialog):
    """ 沉浸式相册大图预览窗口：即点即看高清大图，支持系统打开与保存到桌面 """
    def __init__(self, photo_path: str, photo_name: str, device_id: str, remote_paths: list, parent=None):
        super().__init__(parent)
        self.photo_path = photo_path
        self.photo_name = photo_name
        self.device_id = device_id
        self.remote_paths = remote_paths

        self.setWindowTitle(photo_name)
        self.resize(880, 680)
        self.setMinimumSize(640, 480)

        self.setStyleSheet("""
            PhotoPreviewDialog {
                background-color: #1c1c1c;
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 12px;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        # Header
        header_row = QHBoxLayout()
        header_text = QVBoxLayout()
        header_text.setSpacing(2)

        title_lbl = SubtitleLabel(photo_name, self)
        title_lbl.setStyleSheet("color: #FFFFFF; font-size: 16px; font-weight: 600;")
        header_text.addWidget(title_lbl)

        file_size_mb = os.path.getsize(photo_path) / (1024 * 1024) if os.path.exists(photo_path) else 0
        subtitle_lbl = CaptionLabel(f"大小: {file_size_mb:.2f} MB • 点击下方按钮可在 Windows 默认查看器中打开", self)
        subtitle_lbl.setStyleSheet("color: rgba(255, 255, 255, 0.6); font-size: 12px;")
        header_text.addWidget(subtitle_lbl)

        header_row.addLayout(header_text)
        header_row.addStretch()

        btn_close_top = PushButton("关闭", self, FIF.CLOSE)
        btn_close_top.clicked.connect(self.close)
        header_row.addWidget(btn_close_top)

        layout.addLayout(header_row)

        # Image Container Card
        self.img_card = CardWidget(self)
        img_card_layout = QVBoxLayout(self.img_card)
        img_card_layout.setContentsMargins(8, 8, 8, 8)
        img_card_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.img_lbl = QLabel(self.img_card)
        self.img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.img_lbl.setStyleSheet("background: transparent; border: none;")

        self.pixmap_original = QPixmap(photo_path)
        img_card_layout.addWidget(self.img_lbl)
        layout.addWidget(self.img_card, stretch=1)

        # Bottom Actions Toolbar
        actions_row = QHBoxLayout()
        actions_row.setSpacing(12)

        btn_open_system = PrimaryPushButton("在系统照片中打开", self, FIF.FOLDER)
        btn_open_system.clicked.connect(self.open_in_system)
        actions_row.addWidget(btn_open_system)

        btn_export = PushButton("另存至电脑桌面", self, FIF.DOWNLOAD)
        btn_export.clicked.connect(self.export_to_desktop)
        actions_row.addWidget(btn_export)

        actions_row.addStretch()

        btn_done = PushButton("完成", self)
        btn_done.clicked.connect(self.accept)
        actions_row.addWidget(btn_done)

        layout.addLayout(actions_row)

        self.update_image_display()

    def update_image_display(self):
        if not self.pixmap_original.isNull():
            avail_w = max(400, self.width() - 80)
            avail_h = max(300, self.height() - 150)
            scaled = self.pixmap_original.scaled(
                avail_w, avail_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
            self.img_lbl.setPixmap(scaled)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_image_display()

    def open_in_system(self):
        try:
            os.startfile(self.photo_path)
        except Exception as e:
            InfoBar.error("打开失败", str(e), parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)

    def export_to_desktop(self):
        from core.media_hub import MediaHub
        ok, msg = MediaHub.pull_photo_to_desktop(self.device_id, self.remote_paths, self.photo_name)
        if ok:
            InfoBar.success("已导出", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)
        else:
            InfoBar.error("导出失败", msg, parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)
