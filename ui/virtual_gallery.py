"""
Virtualized Photo Gallery — Performance-Hardened.

Fixes applied from audit:
  - Zero main-thread disk I/O or QPixmap scaling inside `paint()`/`data()`:
    thumbnails are decoded, center-cropped, and HiDPI-scaled to `QImage` inside
    `PhotoThumbBatchWorker` on the background thread.
  - Batch page fetch via `MediaHub.get_photo_items_page` (1 daemon RPC per page).
  - Epoch/generation guard + `deleteLater()` prevents stale worker writes on rapid refresh.
  - Byte-budgeted HiDPI LRU cache (32 MB cap) with proper `devicePixelRatio`.
  - Non-blocking Explorer drag-out: uses cached original immediately or queues async download.
"""

from collections import OrderedDict
import os
from typing import Dict, List, Optional, Tuple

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
    QImage,
    QImageReader,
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
    InfoBar,
    InfoBarPosition,
    PushButton,
    TitleLabel,
)

from core.media_hub import MediaHub

SUBTITLE_COLOR = "rgba(255, 255, 255, 0.58)"
TILE_W = 128
TILE_H = 148
THUMB_SIZE = 112
_PIXMAP_CACHE_MAX_BYTES = 32 * 1024 * 1024  # 32 MB HiDPI budget


def _decode_square_qimage(path: str, pixel_size: int) -> Optional[QImage]:
    """Decode & center-crop a thumbnail to `QImage` off the GUI thread."""
    if not path or not os.path.exists(path) or os.path.getsize(path) <= 100:
        return None
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    img = reader.read()
    if img.isNull():
        return None
    scaled = img.scaled(
        pixel_size,
        pixel_size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x = max(0, (scaled.width() - pixel_size) // 2)
    y = max(0, (scaled.height() - pixel_size) // 2)
    return scaled.copy(x, y, pixel_size, pixel_size)


class PhotoThumbBatchWorker(QThread):
    """Fetches a page of thumbnails in batch and decodes HiDPI QImages off the GUI thread."""

    thumb_ready = Signal(int, int, str, object)  # epoch, row_index, thumb_path, QImage
    batch_finished = Signal(int)                 # epoch

    def __init__(
        self,
        epoch: int,
        device_id: str,
        photo_names: List[str],
        start_idx: int,
        page_size: int = 36,
        dpr: float = 1.0,
        parent=None,
    ):
        super().__init__(parent)
        self.epoch = epoch
        self.device_id = device_id
        self.photo_names = photo_names
        self.start_idx = start_idx
        self.page_size = page_size
        self.pixel_size = max(THUMB_SIZE, int(round(THUMB_SIZE * max(1.0, dpr))))
        self._stopped = False

    def stop(self):
        self._stopped = True

    def run(self):
        items = MediaHub.get_photo_items_page(
            self.device_id, self.photo_names, self.start_idx, self.page_size
        )
        for rel_idx, item in enumerate(items):
            if self._stopped:
                break
            row_idx = self.start_idx + rel_idx
            thumb_path = item["thumb_local"]
            qimg = _decode_square_qimage(thumb_path, self.pixel_size)
            if not self._stopped and qimg is not None:
                self.thumb_ready.emit(self.epoch, row_idx, thumb_path, qimg)
        if not self._stopped:
            self.batch_finished.emit(self.epoch)


class PhotoGalleryModel(QAbstractListModel):
    """Pure memory-backed model (zero disk I/O or scaling in `data()`/`paint()`)."""

    ITEM_ROLE = Qt.ItemDataRole.UserRole + 1
    PIXMAP_ROLE = Qt.ItemDataRole.UserRole + 2

    def __init__(self, max_bytes: int = _PIXMAP_CACHE_MAX_BYTES, parent=None):
        super().__init__(parent)
        self._items: List[Dict] = []
        # path -> (QPixmap, byte_size)
        self._pix_cache: "OrderedDict[str, Tuple[QPixmap, int]]" = OrderedDict()
        self._cache_bytes = 0
        self._max_bytes = max_bytes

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
            path = item.get("thumb_local", "")
            entry = self._pix_cache.get(path)
            if entry is not None:
                self._pix_cache.move_to_end(path)
                return entry[0]
            return None
        return None

    def reset_items(self, items: List[Dict]):
        self.beginResetModel()
        self._items = items
        self._pix_cache.clear()
        self._cache_bytes = 0
        self.endResetModel()

    def set_decoded_thumb(self, row: int, thumb_path: str, qimg: QImage, dpr: float = 1.0):
        if not (0 <= row < len(self._items)) or qimg.isNull():
            return
        pix = QPixmap.fromImage(qimg)
        if pix.isNull():
            return
        if dpr > 1.0:
            pix.setDevicePixelRatio(dpr)

        byte_sz = pix.width() * pix.height() * 4
        if thumb_path in self._pix_cache:
            _, old_sz = self._pix_cache.pop(thumb_path)
            self._cache_bytes -= old_sz
        self._pix_cache[thumb_path] = (pix, byte_sz)
        self._cache_bytes += byte_sz
        while self._cache_bytes > self._max_bytes and len(self._pix_cache) > 16:
            _, (_, evicted_sz) = self._pix_cache.popitem(last=False)
            self._cache_bytes -= evicted_sz

        self._items[row]["thumb_local"] = thumb_path
        idx = self.index(row, 0)
        self.dataChanged.emit(idx, idx, [self.PIXMAP_ROLE])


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
    """Virtualized IconMode QListView with Space Quick Look and non-blocking Explorer drag-out."""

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

        # Non-blocking cache check only; never freeze UI thread pulling multi-MB photo inside mouseMoveEvent
        local_path = MediaHub.get_cached_preview_path(device_id, item["remote_paths"], item["name"])
        if not local_path:
            if hasattr(self.main_win, "transfer_mgr") and self.main_win.transfer_mgr and item["remote_paths"]:
                desktop_dir = MediaHub.get_desktop_dir()
                self.main_win.transfer_mgr.enqueue_download(device_id, item["remote_paths"][0], desktop_dir)
                InfoBar.info(
                    "正在后台导出",
                    f"{item['name']} 尚未缓存，已加入传输队列导出至桌面",
                    parent=self.main_win,
                    position=InfoBarPosition.TOP_RIGHT,
                    duration=2800,
                )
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
    """手机相册板块（虚拟化 + 后台 HiDPI 解码 + 世代防串行刷新）"""

    def __init__(self, main_win, parent=None):
        super().__init__(parent)
        self.main_win = main_win
        self.setObjectName("photoGalleryInterface")

        self.all_photo_names: List[str] = []
        self.loaded_up_to = 0
        self.page_size = 36
        self.is_loading = False
        self._epoch = 0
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

    def _detach_loader(self):
        old = self.loader_thread
        if old is not None:
            old.stop()
            try:
                old.thumb_ready.disconnect()
                old.batch_finished.disconnect()
            except Exception:
                pass
            old.finished.connect(old.deleteLater)
            self.loader_thread = None

    def reset_and_index(self, photo_names: List[str]):
        self._epoch += 1
        self._detach_loader()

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
                "thumb_local": MediaHub.get_thumb_cache_path(device_id, name),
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

        dpr = float(self.devicePixelRatioF()) if hasattr(self, "devicePixelRatioF") else 1.0
        worker = PhotoThumbBatchWorker(
            epoch=self._epoch,
            device_id=device_id,
            photo_names=self.all_photo_names,
            start_idx=start_idx,
            page_size=self.page_size,
            dpr=dpr,
            parent=self,
        )
        worker.thumb_ready.connect(self._on_thumb_ready)
        worker.batch_finished.connect(self._on_batch_finished)
        worker.finished.connect(worker.deleteLater)
        self.loader_thread = worker
        worker.start()

    def _on_thumb_ready(self, epoch: int, row: int, thumb_path: str, qimg: QImage):
        if epoch != self._epoch:
            return
        dpr = float(self.devicePixelRatioF()) if hasattr(self, "devicePixelRatioF") else 1.0
        self.model.set_decoded_thumb(row, thumb_path, qimg, dpr=dpr)

    def _on_batch_finished(self, epoch: int):
        if epoch != self._epoch:
            return
        self.is_loading = False
        self.loader_thread = None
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
        self._epoch += 1
        old = self.loader_thread
        self._detach_loader()
        if old is not None and old.isRunning():
            old.wait(800)
