import os
import shutil
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QSizePolicy
)
from PyQt6.QtCore import Qt, QTimer, QSize
from PyQt6.QtGui import QPixmap, QImageReader

from qfluentwidgets import (
    SubtitleLabel, CaptionLabel, PrimaryPushButton, PushButton,
    CardWidget, FluentIcon as FIF, InfoBar, InfoBarPosition
)


def _load_capped_pixmap(photo_path: str, max_edge: int = 2560) -> QPixmap:
    """使用 QImageReader 按上限尺寸解码，防止 50MP 原图造成主线程卡顿与 200MB 内存暴涨"""
    if not photo_path or not os.path.exists(photo_path):
        return QPixmap()
    reader = QImageReader(photo_path)
    reader.setAutoTransform(True)
    orig_size = reader.size()
    if orig_size.isValid() and (orig_size.width() > max_edge or orig_size.height() > max_edge):
        scaled_size = orig_size.scaled(
            QSize(max_edge, max_edge),
            Qt.AspectRatioMode.KeepAspectRatio,
        )
        reader.setScaledSize(scaled_size)
    img = reader.read()
    if img.isNull():
        return QPixmap(photo_path)
    return QPixmap.fromImage(img)


class PhotoPreviewDialog(QDialog):
    """沉浸式相册大图预览窗口：即点即看高清大图，支持系统打开与保存到桌面"""

    def __init__(self, photo_path: str, photo_name: str, device_id: str, remote_paths: list, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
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

        file_size_mb = os.path.getsize(photo_path) / (1024 * 1024) if os.path.exists(photo_path) else 0.0
        subtitle_lbl = CaptionLabel(
            f"大小: {file_size_mb:.2f} MB · 点击下方按钮可在 Windows 默认查看器中打开",
            self,
        )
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

        self.pixmap_original = _load_capped_pixmap(photo_path, max_edge=2560)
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

        # 防抖平滑缩放定时器：拖动窗口时使用 FastTransformation，停稳 100ms 后平滑重绘
        self._smooth_timer = QTimer(self)
        self._smooth_timer.setSingleShot(True)
        self._smooth_timer.setInterval(100)
        self._smooth_timer.timeout.connect(lambda: self.update_image_display(smooth=True))

        self.update_image_display(smooth=True)

    def update_image_display(self, smooth: bool = True):
        if self.pixmap_original.isNull():
            return
        avail_w = max(400, self.width() - 80)
        avail_h = max(300, self.height() - 150)
        mode = (
            Qt.TransformationMode.SmoothTransformation
            if smooth
            else Qt.TransformationMode.FastTransformation
        )
        scaled = self.pixmap_original.scaled(
            avail_w,
            avail_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            mode,
        )
        self.img_lbl.setPixmap(scaled)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_image_display(smooth=False)
        self._smooth_timer.start()

    def closeEvent(self, event):
        if hasattr(self, "_smooth_timer") and self._smooth_timer:
            self._smooth_timer.stop()
        self.pixmap_original = QPixmap()
        if hasattr(self, "img_lbl") and self.img_lbl:
            self.img_lbl.clear()
        super().closeEvent(event)

    def open_in_system(self):
        try:
            os.startfile(self.photo_path)
        except Exception as e:
            InfoBar.error("打开失败", str(e), parent=self, position=InfoBarPosition.TOP_RIGHT, duration=2500)

    def export_to_desktop(self):
        from core.media_hub import MediaHub
        from core.app_paths import safe_unique_path
        desktop_dir = MediaHub.get_desktop_dir()
        target_path = safe_unique_path(desktop_dir, self.photo_name, overwrite=False)
        saved_name = os.path.basename(target_path)

        # 本地预览图本身即原图，直接零延迟本地拷贝，杜绝二次阻塞 ADB 拉取
        if self.photo_path and os.path.exists(self.photo_path):
            try:
                shutil.copy2(self.photo_path, target_path)
                InfoBar.success(
                    "已导出",
                    f"已保存至桌面: {saved_name}",
                    parent=self,
                    position=InfoBarPosition.TOP_RIGHT,
                    duration=3000,
                )
                return
            except Exception as e:
                InfoBar.error("导出失败", str(e), parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)
                return

        # 兜底：若本地缓存被清理，交给后台传输队列异步下载
        parent_win = self.parent()
        if parent_win and hasattr(parent_win, "transfer_mgr") and parent_win.transfer_mgr and self.remote_paths:
            parent_win.transfer_mgr.enqueue_download(self.device_id, self.remote_paths[0], desktop_dir)
            InfoBar.info(
                "已加入传输队列",
                f"正在后台保存 {self.photo_name} 至桌面",
                parent=self,
                position=InfoBarPosition.TOP_RIGHT,
                duration=2800,
            )
            return

        InfoBar.error("导出失败", "本地原图缓存不存在且无可用传输队列", parent=self, position=InfoBarPosition.TOP_RIGHT, duration=3000)
