import os
import re
import zipfile
import subprocess
from typing import Dict, Optional
from PyQt6.QtGui import QIcon, QPixmap, QPainter, QColor, QFont
from PyQt6.QtCore import Qt, QSize

CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "cache", "icons")
os.makedirs(CACHE_DIR, exist_ok=True)

class IconExtractor:
    """ 负责从手机提取 APK 真实高清图标并进行本地缓存 """
    
    # Pre-cached icons in memory to avoid repeated disk reads
    _icon_cache: Dict[str, QIcon] = {}

    @classmethod
    def get_app_icon(cls, device_id: str, pkg_name: str) -> QIcon:
        if pkg_name in cls._icon_cache:
            return cls._icon_cache[pkg_name]

        cached_icon_path = os.path.join(CACHE_DIR, f"{pkg_name}.png")
        
        # If cached on disk, load and cache in memory
        if os.path.exists(cached_icon_path) and os.path.getsize(cached_icon_path) > 0:
            icon = QIcon(cached_icon_path)
            cls._icon_cache[pkg_name] = icon
            return icon

        # Fast fallback vector icon
        fallback_icon = cls._get_fallback_icon(pkg_name)
        cls._icon_cache[pkg_name] = fallback_icon
        return fallback_icon

    @classmethod
    def _get_fallback_icon(cls, pkg_name: str) -> QIcon:
        pix = QPixmap(48, 48)
        pix.fill(QColor(0, 0, 0, 0))

        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Consistent pleasant hue per package
        h = abs(hash(pkg_name)) % 360
        bg_color = QColor.fromHsl(h, 140, 100)
        painter.setBrush(bg_color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(2, 2, 44, 44, 10, 10)

        # Letter
        painter.setPen(QColor(255, 255, 255))
        font = QFont("Segoe UI", 16, QFont.Weight.Bold)
        painter.setFont(font)
        letter = pkg_name.split(".")[-1][0].upper() if pkg_name else "A"
        painter.drawText(0, 0, 48, 48, Qt.AlignmentFlag.AlignCenter, letter)
        painter.end()

        return QIcon(pix)
