"""
Virtualized Photo Gallery (Phase 2).

Replaces per-photo QWidget CardWidget grids with:
  - `PhotoGalleryModel(QAbstractListModel)` + bounded LRU QPixmap cache
  - `PhotoTileDelegate(QStyledItemDelegate)` using pure QPainter rendering
  - `VirtualPhotoListView(QListView)` in IconMode with Space Quick Look & Explorer drag-out
  - Background `PhotoThumbBatchWorker` powered by `MediaHub` (daemon thumbnails or direct ADB TCP)
"""

from collections import OrderedDict
import os
from typing import Dict, List, Optional

from PyQt6.QtCore import (
    QAbstractListModel,
    QMimeData,
    QModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    QThread,
    QUrl,
    pyqtSignal as Signal,
)
from PyQt6.QtGui import (
    QColor,
    QDrag,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon as FIF,
    PushButton,
    SubtitleLabel,
    TitleLabel,
)

from core.media_hub import MediaHub, THUMB_DIR

SUBTITLE_COLOR = "rgba(255, 255, 255, 0.58)"
TILE_W = 128
TILE_H = 148
THUMB_SIZE = 112


class PhotoThumbBatchWorker(QThread):
    """Background worker that populates thumbnails via MediaHub (daemon or direct ADB TCP)."""

    thumb_ready = Signal(int, str)  # row_index, local_thumb_path
    batch_finished = Signal()

    def __init__(self, device_id: str, photo_names: List[str], start_idx: int, page_size: int = 36, parent=None):
        super().__init__(parent)
        self.device_id = device_id
        self.photo_names = photo_names
        self.start_idx = start_idx
        self.page_size = page_size
        self._stopped = False

    def stop(self):
        self._stopped = True

    def run(self):
        end_idx = min(len(self.photo_names), self.start_idx + self.page_size)
        for idx in range(self.start_idx, end_idx):
            if self._stopped:
                break
            name = self.photo_names[idx]
            items = MediaHub.get_photo_items_page(self.device_id, [name], 0, 1)
            if not self._stopped and items:
                self.thumb_ready.emit(idx, items[0]["thumb_local"])
        if not self._stopped:
            self.batch_finished.emit()


class PhotoGalleryModel(QAbstractListModel):
    """Lightweight model with bounded LRU QPixmap cache for smooth 5000+ photo scrolling."""

    ITEM_ROLE = Qt.ItemDataRole.UserRole + 1
    PIXMAP_ROLE = Qt.ItemDataRole.UserRole + 2

    def __init__(self, max_pixmap_cache: int = 240, parent=None):
        super().__init__(parent)
        self._items: List[Dict] = []
        self._pix_cache: "OrderedDict[str, QPixmap]" = OrderedDict()
        self._max_cache = max_pixmap_cache

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        item = self._items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return item["name"]
        if role == self.ITEM_ROLE:
            return item
        if role == self.PIXMAP_ROLE:
            return self._get_pixmap(item["thumb_local"])
        return None

    def _get_pixmap(self, path: str) -> Optional[QPixmap]:
        if not path:
            return None
        if path in self._pix_cache:
            self._pix_cache.move_to_end(path)
            return self._pix_cache[path]
        if os.path.exists(path) and os.path.getsize(path) > 100:
            pix = QPixmap(path)
            if not pix.isNull():
                scaled = pix.scaled(
                    THUMB_SIZE,
                    THUMB_SIZE,
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                # Center-crop to square
                x = max(0, (scaled.width() - THUMB_SIZE) // 2)
                y = max(0, (scaled.height() - THUMB_SIZE) // 2)
                cropped = scaled.copy(x, y, THUMB_SIZE, THUMB_SIZE)
                self._pix_cache[path] = cropped
                while len(self._pix_cache) > self._max_cache:
                    self._pix_cache.popitem(last=False)
                return cropped
        return None

    def reset_items(self, items: List[Dict]):
        self.beginResetModel()
        self._items = items
        self._pix_cache.clear()
        self.endResetModel()

    def notify_thumb_updated(self, row: int, thumb_path: str):
        if 0 <= row < len(self._items):
            self._items[row]["thumb_local"] = thumb_path
            self._pix_cache.pop(thumb_path, None)
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx, [self.PIXMAP_ROLE])

    def item_at(self, row: int) -> Optional[Dict]:
        if 0 <= row < len(self._items):
            return self._items[row]
        return None


class PhotoTileDelegate(QStyledItemDelegate):
    """Pure-QPainter Fluent 2 photo tile delegate (zero per-item QWidget overhead)."""

    def sizeHint(self, option, index) -> QSize:
        return QSize(TILE_W, TILE_H)

    def paint(self, painter: QPainter, option, index: QModelIndex):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect: QRect = option.rect.adjusted(4, 4, -4, -4)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)

        # Subtle Fluent surface
        bg_path = QPainterPath()
        bg_path.addRoundedRect(QRectF(rect), 10, 10)
        if selected:
            painter.fillPath(bg_path, QColor(96, 165, 250, 42))
            painter.setPen(QPen(QColor(96, 165, 250, 180), 1.4))
            painter.drawPath(bg_path)
        elif hovered:
            painter.fillPath(bg_path, QColor(255, 255, 255, 16))
            painter.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
            painter.drawPath(bg_path)
        else:
            painter.fillPath(bg_path, QColor(255, 255, 255, 8))

        # Thumbnail box
        thumb_x = rect.left() + (rect.width() - THUMB_SIZE) // 2
        thumb_y = rect.top() + 5
        thumb_rect = QRectF(thumb_x, thumb_y, THUMB_SIZE, THUMB_SIZE)

        clip_path = QPainterPath()
        clip_path.addRoundedRect(thumb_rect, 8, 8)
        painter.save()
        painter.setClipPath(clip_path)

        pix: Optional[QPixmap] = index.data(PhotoGalleryModel.PIXMAP_ROLE)
        if pix is not None and not pix.isNull():
            painter.drawPixmap(thumb_rect.toRect(), pix)
        else:
            painter.fillRect(thumb_rect, QColor(42, 46, 54))
            painter.setPen(QColor(255, 255, 255, 90))
            font = QFont()
            font.setPointSize(8)
            painter.setFont(font)
            painter.drawText(thumb_rect, Qt.AlignmentFlag.AlignCenter, "加载中")
        painter.restore()

        # Filename caption
        name = index.data(Qt.ItemDataRole.DisplayRole) or ""
        text_rect = QRect(rect.left() + 6, int(thumb_rect.bottom()) + 4, rect.width() - 12, 18)
        font = QFont()
        font.setPointSize(8)
        painter.setFont(font)
        fm = QFontMetrics(font)
        elided = fm.elidedText(name, Qt.TextElideMode.ElideMiddle, text_rect.width())
        painter.setPen(QColor(235, 238, 245, 210))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, elided)

        painter.restore()


class VirtualPhotoListView(QListView):
    """Virtualized IconMode QListView with Space Quick Look and native Explorer drag-out."""

    photo_activated = Signal(dict)

    def __init__(self, main_win, parent=None):
        super().__init__(parent)
        self.main_win = main_win
        self._drag_start_pos = QPoint()

        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setSpacing(6)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(28)
        self.setFrameShape(QListView.Shape.NoFrame)
        self.setStyleSheet("QListView { background: transparent; border: none; outline: none; }")

        self.doubleClicked.connect(self._on_index_activated)

    def _on_index_activated(self, index: QModelIndex):
        item = index.data(PhotoGalleryModel.ITEM_ROLE)
        if item:
            self.photo_activated.emit(item)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            idx = self.currentIndex()
            if idx.isValid():
                item = idx.data(PhotoGalleryModel.ITEM_ROLE)
                if item:
                    self.photo_activated.emit(item)
                    return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_pos = event.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            super().mouseMoveEvent(event)
            return
        if (event.pos() - self._drag_start_pos).manhattanLength() < 16:
            return

        idx = self.indexAt(self._drag_start_pos)
        if not idx.isValid():
            return
        item = idx.data(PhotoGalleryModel.ITEM_ROLE)
        device_id = self.main_win.selected_device["id"] if self.main_win.selected_device else ""
        if not item or not device_id:
            return

        # Pre-cache original file to PREVIEW_DIR for smooth drag-out to Windows Explorer
        local_path = MediaHub.pull_photo_for_preview(device_id, item["remote_paths"], item["name"])
        if not local_path or not os.path.exists(local_path):
            return

        drag = QDrag(self)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(os.path.abspath(local_path))])
        drag.setMimeData(mime)
        pix = idx.data(PhotoGalleryModel.PIXMAP_ROLE)
        if isinstance(pix, QPixmap) and not pix.isNull():
            drag.setPixmap(pix.scaled(72, 72, Qt.AspectRatioMode.KeepAspectRatio))
        drag.exec(Qt.DropAction.CopyAction)


class VirtualPhotoGalleryInterface(QWidget):
    """
    手机相册板块（Phase 2 虚拟化升级版）：
    - 纯 QListView + QAbstractListModel + QStyledItemDelegate 渲染，数千张照片丝滑滚动。
    - 支持双击或按空格键（Space）快速预览高清大图、直接拖出到 Windows 资源管理器。
    """

    def __init__(self, main_win, parent=None):
        super().__init__(parent)
        self.main_win = main_win
        self.setObjectName("photoGalleryInterface")

        self.all_photo_names: List[str] = []
        self.loaded_up_to = 0
        self.page_size = 36
        self.is_loading = False
        self.loader_thread: Optional[PhotoThumbBatchWorker] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(28, 20, 28, 12)
        root.setSpacing(12)

        header_row = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        t_lbl = TitleLabel("手机相册", self)
        t_lbl.setStyleSheet("font-size: 22px; font-weight: 600;")
        s_lbl = CaptionLabel("虚拟化高速浏览 双击或按空格键快速预览 支持直接拖出到桌面或文件夹", self)
        s_lbl.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR};")
        title_box.addWidget(t_lbl)
        title_box.addWidget(s_lbl)
        header_row.addLayout(title_box)
        header_row.addStretch()

        self.btn_refresh = PushButton("刷新相册", self, FIF.SYNC)
        self.btn_refresh.clicked.connect(self.main_win.load_all_photos)
        header_row.addWidget(self.btn_refresh)
        root.addLayout(header_row)

        self.model = PhotoGalleryModel(parent=self)
        self.delegate = PhotoTileDelegate(self)
        self.list_view = VirtualPhotoListView(main_win, self)
        self.list_view.setModel(self.model)
        self.list_view.setItemDelegate(self.delegate)
        self.list_view.photo_activated.connect(self.main_win.preview_photo)
        self.list_view.verticalScrollBar().valueChanged.connect(self._on_scroll_changed)
        root.addWidget(self.list_view, 1)

        self.lbl_status = CaptionLabel("正在索引相册内容...", self)
        self.lbl_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_status.setStyleSheet(f"font-size: 12px; color: {SUBTITLE_COLOR}; padding: 4px 0;")
        root.addWidget(self.lbl_status)

    def reset_and_index(self, photo_names: List[str]):
        if self.loader_thread and self.loader_thread.isRunning():
            self.loader_thread.stop()
            self.loader_thread.wait(500)

        self.all_photo_names = photo_names
        self.loaded_up_to = 0
        self.is_loading = False

        if not photo_names:
            self.model.reset_items([])
            self.lbl_status.setText("暂无相册记录 请先连接设备并点击右上角刷新")
            return

        device_id = self.main_win.selected_device["id"] if self.main_win.selected_device else ""
        items = [
            {
                "name": name,
                "remote_paths": MediaHub.resolve_remote_paths(device_id, name),
                "thumb_local": os.path.join(THUMB_DIR, f"thumb_{name}"),
            }
            for name in photo_names
        ]
        self.model.reset_items(items)
        self.load_next_page()

    def load_next_page(self):
        if self.is_loading or not self.all_photo_names:
            return
        if self.loaded_up_to >= len(self.all_photo_names):
            self.lbl_status.setText(f"已索引全部 {len(self.all_photo_names)} 张照片与截屏")
            return

        device_id = self.main_win.selected_device["id"] if self.main_win.selected_device else ""
        if not device_id:
            return

        self.is_loading = True
        start_idx = self.loaded_up_to
        self.loaded_up_to = min(len(self.all_photo_names), start_idx + self.page_size)
        self.lbl_status.setText(
            f"已加载 {self.loaded_up_to} / {len(self.all_photo_names)} 张照片 • 向下滚动自动加载更多"
        )

        self.loader_thread = PhotoThumbBatchWorker(
            device_id=device_id,
            photo_names=self.all_photo_names,
            start_idx=start_idx,
            page_size=self.page_size,
            parent=self,
        )
        self.loader_thread.thumb_ready.connect(self.model.notify_thumb_updated)
        self.loader_thread.batch_finished.connect(self._on_batch_finished)
        self.loader_thread.start()

    def _on_batch_finished(self):
        self.is_loading = False
        if self.loaded_up_to >= len(self.all_photo_names):
            self.lbl_status.setText(f"已加载全部 {len(self.all_photo_names)} 张照片与截屏")
        else:
            self.lbl_status.setText(
                f"已加载 {self.loaded_up_to} / {len(self.all_photo_names)} 张照片 • 向下滚动自动加载更多"
            )

    def _on_scroll_changed(self, value: int):
        sb = self.list_view.verticalScrollBar()
        if sb.maximum() > 0 and value >= sb.maximum() - 220:
            self.load_next_page()

    def stop_loader(self):
        if self.loader_thread and self.loader_thread.isRunning():
            self.loader_thread.stop()
            self.loader_thread.wait(500)
