"""
AirLink Pro V3 — YouTube 式无边框极简视觉 Token、QSS 样式与轻量组件库。
- 4 级暗色明度阶梯（#0B0B0D -> #141417 -> #1E1E23 -> #2A2A31），全面替代 4 边硬线框卡片。
- Monochrome 高对比主操作药丸（#F2F2F5），语义色仅用于 6px 状态小圆点。
- 提供 ChipBar（YouTube 横向圆角筛选条）、HairlineDivider（单像素极淡分隔线）与 AmbientBackdropWidget（零帧率损耗环境光晕）。
"""

from typing import List, Optional, Tuple
from PyQt6.QtCore import Qt, pyqtSignal as Signal
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPixmap, QRadialGradient
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QSizePolicy,
    QWidget,
)


TOKENS = {
    "bg_canvas": "#0B0B0D",
    "bg_elevated_1": "#141417",
    "bg_elevated_2": "#1E1E23",
    "bg_elevated_3": "#2A2A31",
    "divider_subtle": "rgba(255, 255, 255, 0.06)",
    "border_focus": "rgba(255, 255, 255, 0.18)",
    "text_primary": "rgba(255, 255, 255, 0.94)",
    "text_secondary": "rgba(255, 255, 255, 0.62)",
    "text_muted": "rgba(255, 255, 255, 0.38)",
    "cta_primary_bg": "#F2F2F5",
    "cta_primary_hover": "#FFFFFF",
    "cta_primary_fg": "#0B0B0D",
    "dot_online": "#22C55E",
    "dot_offline": "#EF4444",
    "hud_bg": "rgba(20, 20, 24, 0.80)",
    "hud_border": "rgba(255, 255, 255, 0.10)",
}


def build_borderless_qss() -> str:
    """生成全局无边框极简 QSS，与 FluentWindow 暗色主题无缝融合。"""
    t = TOKENS
    return f"""
    QWidget#workspaceInterface,
    QWidget#appHubInterface,
    QWidget#photoGalleryInterface,
    QWidget#fileTransferInterface,
    QWidget#webcamInterface,
    QWidget#settingsInterface,
    QWidget#borderlessCanvas {{
        background-color: {t['bg_canvas']};
        border: none;
    }}

    QScrollArea#borderlessScroll,
    QScrollArea#borderlessScroll > QWidget > QWidget {{
        background-color: transparent;
        border: none;
    }}

    /* YouTube 横向无边框筛选 Chip */
    QPushButton[airlinkChip="true"] {{
        background-color: {t['bg_elevated_1']};
        color: {t['text_primary']};
        border: none;
        border-radius: 15px;
        padding: 5px 14px;
        font-size: 12px;
        font-weight: 500;
    }}
    QPushButton[airlinkChip="true"]:hover {{
        background-color: {t['bg_elevated_2']};
    }}
    QPushButton[airlinkChip="true"]:checked {{
        background-color: {t['cta_primary_bg']};
        color: {t['cta_primary_fg']};
        font-weight: 600;
    }}

    /* Raycast / YouTube 单色高对比主操作药丸 */
    QPushButton[airlinkCta="primary"] {{
        background-color: {t['cta_primary_bg']};
        color: {t['cta_primary_fg']};
        border: none;
        border-radius: 18px;
        padding: 8px 20px;
        font-size: 13px;
        font-weight: 600;
    }}
    QPushButton[airlinkCta="primary"]:hover {{
        background-color: {t['cta_primary_hover']};
    }}
    QPushButton[airlinkCta="primary"]:disabled {{
        background-color: {t['bg_elevated_2']};
        color: {t['text_muted']};
    }}

    /* 轻量次级药丸按钮（无硬线框） */
    QPushButton[airlinkCta="secondary"] {{
        background-color: {t['bg_elevated_1']};
        color: {t['text_primary']};
        border: none;
        border-radius: 18px;
        padding: 8px 16px;
        font-size: 13px;
        font-weight: 500;
    }}
    QPushButton[airlinkCta="secondary"]:hover {{
        background-color: {t['bg_elevated_2']};
    }}
    QPushButton[airlinkCta="secondary"]:disabled {{
        color: {t['text_muted']};
    }}

    /* 极简幽灵按钮 */
    QPushButton[airlinkCta="ghost"] {{
        background-color: transparent;
        color: {t['text_secondary']};
        border: none;
        border-radius: 14px;
        padding: 5px 12px;
        font-size: 12px;
    }}
    QPushButton[airlinkCta="ghost"]:hover {{
        background-color: {t['bg_elevated_1']};
        color: {t['text_primary']};
    }}

    /* 无边框极简数据表 */
    QTableWidget#borderlessFileTable {{
        background-color: transparent;
        border: none;
        outline: none;
        color: {t['text_primary']};
        gridline-color: transparent;
        selection-background-color: rgba(255, 255, 255, 0.08);
        selection-color: {t['text_primary']};
    }}
    QTableWidget#borderlessFileTable::item {{
        padding: 8px 10px;
        border: none;
        border-bottom: 1px solid rgba(255, 255, 255, 0.035);
    }}
    QTableWidget#borderlessFileTable::item:hover {{
        background-color: rgba(255, 255, 255, 0.05);
    }}
    QTableWidget#borderlessFileTable::item:selected {{
        background-color: rgba(255, 255, 255, 0.09);
    }}
    QTableWidget#borderlessFileTable QHeaderView::section {{
        background-color: transparent;
        color: {t['text_muted']};
        border: none;
        border-bottom: 1px solid {t['divider_subtle']};
        padding: 7px 10px;
        font-size: 11px;
        font-weight: 600;
    }}
    """


class HairlineDivider(QFrame):
    """单像素极淡水平分隔线，用于取代四边 CardWidget 框线。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(1)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(f"background-color: {TOKENS['divider_subtle']}; border: none;")


class ChipBar(QWidget):
    """YouTube 风格横向无边框筛选 Chip 条。"""

    chip_selected = Signal(str)

    def __init__(self, items: List[Tuple[str, str]], default_key: Optional[str] = None, parent=None):
        """
        items: [(label, key), ...]
        """
        super().__init__(parent)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons = {}

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        first_key = default_key or (items[0][1] if items else "")
        for label, key in items:
            btn = QPushButton(label, self)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("airlinkChip", "true")
            btn.setFixedHeight(30)
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda checked=False, k=key: self.chip_selected.emit(k))
            self._group.addButton(btn)
            self._buttons[key] = btn
            layout.addWidget(btn)
            if key == first_key:
                btn.setChecked(True)

        layout.addStretch()

    def set_active(self, key: str) -> None:
        btn = self._buttons.get(key)
        if btn:
            btn.setChecked(True)


class AmbientBackdropWidget(QWidget):
    """
    YouTube Ambient Mode 风格柔光背景容器：
    - 默认渲染极柔和的冷蓝/青灰径向环境光，零边框、零帧率开销。
    - 可传入任意图片路径更新环境主色调（离线缩放取色，不逐帧模糊）。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._primary_glow = QColor(56, 130, 246, 36)
        self._secondary_glow = QColor(16, 185, 129, 24)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)

    def set_ambient_from_image(self, image_path: str) -> None:
        """从给定图片采样低分辨率平均色作为环境光晕主色。"""
        if not image_path:
            return
        try:
            pix = QPixmap(image_path)
            if pix.isNull():
                return
            tiny = pix.scaled(4, 4, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation).toImage()
            r_sum = g_sum = b_sum = 0
            for y in range(4):
                for x in range(4):
                    c = tiny.pixelColor(x, y)
                    r_sum += c.red()
                    g_sum += c.green()
                    b_sum += c.blue()
            r = min(255, int(r_sum / 16))
            g = min(255, int(g_sum / 16))
            b = min(255, int(b_sum / 16))
            self._primary_glow = QColor(r, g, b, 42)
            self._secondary_glow = QColor(max(20, r // 2), min(255, g + 24), min(255, b + 36), 22)
            self.update()
        except Exception:
            pass

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = max(1, self.width())
        h = max(1, self.height())

        # 底层画布
        painter.fillRect(self.rect(), QColor(TOKENS["bg_canvas"]))

        # 主柔光（左上偏中，模拟 YouTube 顶部柔光渗出）
        g1 = QRadialGradient(w * 0.28, h * 0.18, max(w, h) * 0.65)
        g1.setColorAt(0.0, self._primary_glow)
        g1.setColorAt(0.55, QColor(self._primary_glow.red(), self._primary_glow.green(), self._primary_glow.blue(), 12))
        g1.setColorAt(1.0, QColor(11, 11, 13, 0))
        painter.fillRect(self.rect(), g1)

        # 副柔光（右上轻度平衡）
        g2 = QRadialGradient(w * 0.82, h * 0.30, max(w, h) * 0.50)
        g2.setColorAt(0.0, self._secondary_glow)
        g2.setColorAt(1.0, QColor(11, 11, 13, 0))
        painter.fillRect(self.rect(), g2)

        # 底部淡出融回纯黑画布
        fade = QLinearGradient(0, h * 0.68, 0, h)
        fade.setColorAt(0.0, QColor(11, 11, 13, 0))
        fade.setColorAt(1.0, QColor(11, 11, 13, 255))
        painter.fillRect(self.rect(), fade)
        painter.end()
