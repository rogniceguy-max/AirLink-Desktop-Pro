"""
AirLink Pro V3 — 全局命令面板（Raycast / Spotlight 风格，支持 Ctrl+K / Alt+Space）。
- 无边框暗色浮层，支持键盘上下键选择、回车即执行、Esc 秒关。
- 即时模糊检索：
  1. 已安装手机应用（回车直接以无边框虚拟副屏独立窗口启动）
  2. 核心快捷指令（主屏投屏、桌面协同、截屏直存桌面、发送剪贴板链接到手机、无线配对、专注模式）
  3. 直粘 URL 识别（输入或粘贴 http/https 链接，回车一键在手机浏览器打开）
"""

from typing import Dict, List, Optional
from PyQt6.QtCore import QEvent, QSize, Qt, pyqtSignal as Signal
from PyQt6.QtGui import QColor, QFont, QIcon
from PyQt6.QtWidgets import (
    QDialog,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.icon_extractor import IconExtractor
from core.url_handoff import extract_safe_url
from ui.theme_tokens import TOKENS


class CommandPaletteDialog(QDialog):
    """无边框极简全局命令面板。"""

    action_triggered = Signal(str, str)  # (kind, payload): "app"|"action"|"url"

    _BUILTIN_ACTIONS = (
        ("主屏协同投屏", "启动或前置当前设备主屏窗口", "action", "launch_mirror"),
        ("电脑桌面 / 平板协同", "开启独立高分虚拟桌面窗口", "action", "launch_desktop"),
        ("截屏直存桌面", "将手机当前画面无损保存至电脑桌面", "action", "screenshot"),
        ("发送剪贴板链接到手机", "在手机默认浏览器直接打开当前复制的链接", "action", "push_clipboard_url"),
        ("手机变电脑摄像头", "打开零 APK 手机镜头取景器与虚拟摄像头面板", "action", "open_webcam"),
        ("无线配对新设备", "打开 Android 无线调试配对窗口", "action", "open_pair"),
        ("切换极简专注模式", "收起或展开左侧极窄导航栏 (Ctrl+S)", "action", "toggle_focus"),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(560)
        self._apps: List[Dict] = []
        self._device_id: str = ""

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)

        self.panel = QWidget(self)
        self.panel.setObjectName("commandPalettePanel")
        self.panel.setStyleSheet(
            f"""
            QWidget#commandPalettePanel {{
                background-color: {TOKENS['bg_elevated_1']};
                border: 1px solid rgba(255, 255, 255, 0.10);
                border-radius: 16px;
            }}
            """
        )

        shadow = QGraphicsDropShadowEffect(self.panel)
        shadow.setBlurRadius(32)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(0, 0, 0, 170))
        self.panel.setGraphicsEffect(shadow)

        lay = QVBoxLayout(self.panel)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        # 顶部搜索行
        top_row = QHBoxLayout()
        top_row.setContentsMargins(4, 2, 4, 2)
        top_row.setSpacing(8)

        self.search_input = QLineEdit(self.panel)
        self.search_input.setPlaceholderText("搜索手机应用、执行快捷操作，或粘贴链接直接推到手机...")
        self.search_input.setStyleSheet(
            f"""
            QLineEdit {{
                background: transparent;
                border: none;
                color: {TOKENS['text_primary']};
                font-size: 14px;
                padding: 6px 2px;
            }}
            """
        )
        self.search_input.textChanged.connect(self._rebuild_list)
        self.search_input.installEventFilter(self)
        top_row.addWidget(self.search_input, 1)

        esc_hint = QLabel("ESC", self.panel)
        esc_hint.setStyleSheet(
            f"background-color: {TOKENS['bg_elevated_2']}; color: {TOKENS['text_muted']};"
            "border-radius: 6px; padding: 2px 7px; font-size: 10px; font-weight: 600;"
        )
        top_row.addWidget(esc_hint)
        lay.addLayout(top_row)

        # 极淡分隔线
        sep = QWidget(self.panel)
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background-color: {TOKENS['divider_subtle']};")
        lay.addWidget(sep)

        # 结果列表
        self.list_widget = QListWidget(self.panel)
        self.list_widget.setIconSize(QSize(24, 24))
        self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_widget.setMaximumHeight(340)
        self.list_widget.setStyleSheet(
            f"""
            QListWidget {{
                background: transparent;
                border: none;
                outline: none;
                color: {TOKENS['text_primary']};
                font-size: 13px;
            }}
            QListWidget::item {{
                padding: 9px 10px;
                border-radius: 10px;
                margin: 1px 0px;
            }}
            QListWidget::item:hover {{
                background-color: rgba(255, 255, 255, 0.05);
            }}
            QListWidget::item:selected {{
                background-color: {TOKENS['bg_elevated_2']};
                color: {TOKENS['text_primary']};
            }}
            """
        )
        self.list_widget.itemActivated.connect(self._activate_item)
        self.list_widget.itemClicked.connect(self._activate_item)
        lay.addWidget(self.list_widget)

        # 底部轻提示
        foot = QLabel("回车执行  |  上下键切换  |  支持直接粘贴 http/https 链接", self.panel)
        foot.setStyleSheet(f"color: {TOKENS['text_muted']}; font-size: 11px; padding: 2px 4px;")
        lay.addWidget(foot)

        outer.addWidget(self.panel)

    def set_context(self, device_id: str, apps: List[Dict]) -> None:
        self._device_id = device_id or ""
        self._apps = list(apps or [])

    def open_centered(self, anchor_widget: Optional[QWidget] = None) -> None:
        self.search_input.clear()
        self._rebuild_list("")
        self.adjustSize()
        if anchor_widget is not None and anchor_widget.isVisible():
            geo = anchor_widget.frameGeometry()
            x = geo.center().x() - self.width() // 2
            y = geo.top() + max(64, int(geo.height() * 0.14))
            self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()
        self.search_input.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def eventFilter(self, obj, event):
        if obj is self.search_input and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key == Qt.Key.Key_Down:
                row = self.list_widget.currentRow()
                if row < self.list_widget.count() - 1:
                    self.list_widget.setCurrentRow(row + 1)
                return True
            if key == Qt.Key.Key_Up:
                row = self.list_widget.currentRow()
                if row > 0:
                    self.list_widget.setCurrentRow(row - 1)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                cur = self.list_widget.currentItem()
                if cur is not None:
                    self._activate_item(cur)
                return True
            if key == Qt.Key.Key_Escape:
                self.close()
                return True
        return super().eventFilter(obj, event)

    def _rebuild_list(self, query: str) -> None:
        self.list_widget.clear()
        q = (query or "").strip()
        q_low = q.lower()

        # 1. 若输入包含合法 URL，置顶“推送到手机浏览器打开”
        safe_url = extract_safe_url(q) if q else None
        if safe_url:
            item = QListWidgetItem(f"在手机浏览器打开: {safe_url[:62]}")
            item.setData(Qt.ItemDataRole.UserRole, ("url", safe_url))
            self.list_widget.addItem(item)

        # 2. 匹配已安装手机应用（输入关键词时优先显示应用，空输入时先显示快捷操作+前 12 个常用应用）
        matched_apps = []
        for app in self._apps:
            name = str(app.get("name", ""))
            pkg = str(app.get("pkg", ""))
            if not q_low or q_low in name.lower() or q_low in pkg.lower():
                matched_apps.append((name, pkg))

        def _append_apps(limit: int):
            for name, pkg in matched_apps[:limit]:
                it = QListWidgetItem(f"{name}   ({pkg})")
                icon_path = IconExtractor.get_app_icon_path(pkg)
                if icon_path:
                    it.setIcon(QIcon(icon_path))
                it.setData(Qt.ItemDataRole.UserRole, ("app", f"{pkg}|{name}"))
                self.list_widget.addItem(it)

        def _append_actions():
            for title, desc, kind, payload in self._BUILTIN_ACTIONS:
                if not q_low or q_low in title.lower() or q_low in desc.lower() or q_low in payload.lower():
                    it = QListWidgetItem(f"{title}  —  {desc}")
                    it.setData(Qt.ItemDataRole.UserRole, (kind, payload))
                    self.list_widget.addItem(it)

        if q_low:
            _append_apps(16)
            _append_actions()
        else:
            _append_actions()
            _append_apps(10)

        if self.list_widget.count() > 0:
            self.list_widget.setCurrentRow(0)

    def _activate_item(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        self.close()
        if isinstance(data, tuple) and len(data) == 2:
            self.action_triggered.emit(data[0], data[1])
