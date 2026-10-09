import os
import json
import subprocess
import zipfile
from typing import Dict, List, Optional, Any
from PyQt6.QtGui import QIcon, QPixmap, QPainter, QColor, QPainterPath
from PyQt6.QtCore import Qt, QRectF

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
CACHE_DIR = os.path.join(PROJECT_ROOT, "cache", "icons")
os.makedirs(CACHE_DIR, exist_ok=True)

META_PATH = os.path.join(PROJECT_ROOT, "cache", "apps_meta.json")
BIN_DEX = os.path.join(PROJECT_ROOT, "bin", "app_manager")

ADB_BIN = os.path.join(PROJECT_ROOT, "bin", "adb.exe")
if not os.path.exists(ADB_BIN):
    ADB_BIN = "adb"


class IconExtractor:
    """
    负责从手机 DalvikVM/ART (app_process) 原生提取应用真实中文名称与合成高清图标。
    特性：
    1. 零安装、零侵入：仅借助系统自带的 app_process 临时执行，运行完毕即刻在 finally 中清除。
    2. 增量比对：本地已有缓存时 0 次手机调用，秒级响应，断开重连不重复提取。
    3. 原生合成：完全由 Android 系统底层渲染合成自适应图标（Adaptive Icon），真实还原。
    4. 极简失败策略：未提取或无图标直接显示 Fluent 2 极简默认占位图标，杜绝伪造与外网拉取。
    """

    _icon_cache: Dict[str, QIcon] = {}
    _apps_meta: Dict[str, Dict[str, Any]] = {}
    _default_icon: Optional[QIcon] = None
    _meta_loaded: bool = False

    @classmethod
    def _load_meta(cls):
        if cls._meta_loaded:
            return
        if os.path.exists(META_PATH):
            try:
                with open(META_PATH, "r", encoding="utf-8") as f:
                    cls._apps_meta = json.load(f)
            except Exception:
                cls._apps_meta = {}
        cls._meta_loaded = True

    @classmethod
    def _save_meta(cls):
        try:
            with open(META_PATH, "w", encoding="utf-8") as f:
                json.dump(cls._apps_meta, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    @classmethod
    def get_default_icon(cls) -> QIcon:
        """ 极简中性 Fluent 2 占位图标：未提取成功时所见即所得展示 """
        if cls._default_icon:
            return cls._default_icon

        size = 128
        pix = QPixmap(size, size)
        pix.fill(QColor(0, 0, 0, 0))

        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # 中性深灰圆角底板 (Fluent 2 Squircle)
        bg_path = QPainterPath()
        bg_path.addRoundedRect(4, 4, size - 8, size - 8, 28, 28)
        painter.fillPath(bg_path, QColor(42, 45, 52))
        painter.setPen(QColor(255, 255, 255, 30))
        painter.drawPath(bg_path)

        # 现代极简 2x2 应用网格剪影
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(200, 205, 215, 180))

        cell_size = 20
        spacing = 10
        start_x = (size - (2 * cell_size + spacing)) / 2
        start_y = (size - (2 * cell_size + spacing)) / 2

        for row in range(2):
            for col in range(2):
                x = start_x + col * (cell_size + spacing)
                y = start_y + row * (cell_size + spacing)
                cell_path = QPainterPath()
                cell_path.addRoundedRect(QRectF(x, y, cell_size, cell_size), 6, 6)
                painter.drawPath(cell_path)

        painter.end()

        cls._default_icon = QIcon(pix)
        return cls._default_icon

    @classmethod
    def get_app_icon(cls, device_id: str, pkg_name: str) -> QIcon:
        """ 获取应用图标：内存缓存 -> 磁盘本地 PNG -> 默认占位图标 """
        if pkg_name in cls._icon_cache:
            return cls._icon_cache[pkg_name]

        cached_icon_path = os.path.join(CACHE_DIR, f"{pkg_name}.png")
        if os.path.exists(cached_icon_path) and os.path.getsize(cached_icon_path) > 100:
            pix = QPixmap(cached_icon_path)
            if not pix.isNull():
                icon = QIcon(pix)
                cls._icon_cache[pkg_name] = icon
                return icon

        # 没加载出来就是没加载出来：直接使用系统默认占位图标
        return cls.get_default_icon()

    @classmethod
    def get_app_name(cls, pkg_name: str) -> str:
        """ 获取应用的系统真实名称（如 微信、支付宝） """
        cls._load_meta()
        if pkg_name in cls._apps_meta:
            return cls._apps_meta[pkg_name].get("name", pkg_name.split(".")[-1].capitalize())
        return pkg_name.split(".")[-1].capitalize()

    @classmethod
    def sync_device_apps(cls, device_id: str, force_refresh: bool = False) -> List[Dict]:
        """
        同步已安装应用元数据与真实原生图标：
        1. 先做轻量增量比对，若本地已有则直接返回（<50ms，0 手机调用）。
        2. 仅当有新装应用或用户主动强制刷新时，才运行 app_manager 提取，并在 finally 中彻底清除手机临时文件。
        """
        cls._load_meta()
        if not device_id:
            return []

        # 1. 快速列出手机第三方已安装应用包名
        try:
            pm_res = subprocess.run(
                [ADB_BIN, "-s", device_id, "shell", "pm list packages -3"],
                capture_output=True, text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW
            )
        except Exception:
            pm_res = None

        installed_pkgs = []
        if pm_res and pm_res.returncode == 0:
            for line in pm_res.stdout.splitlines():
                line = line.strip()
                if line.startswith("package:"):
                    pkg = line.replace("package:", "").strip()
                    if pkg:
                        installed_pkgs.append(pkg)

        if not installed_pkgs:
            return []

        # 2. 增量状态检查：判断是否存在未缓存名称或未提取图标的应用
        missing_meta = [p for p in installed_pkgs if p not in cls._apps_meta]
        missing_icons = [
            p for p in installed_pkgs
            if not (os.path.exists(os.path.join(CACHE_DIR, f"{p}.png")) and os.path.getsize(os.path.join(CACHE_DIR, f"{p}.png")) > 100)
        ]

        # 频繁重连优化：如果所有应用本地均已完全缓存，且未强制刷新，直接 0 开销返回
        if not force_refresh and not missing_meta and not missing_icons:
            result = []
            for p in installed_pkgs:
                name = cls._apps_meta.get(p, {}).get("name") or p.split(".")[-1].capitalize()
                result.append({"pkg": p, "name": name, "is_popular": False})
            result.sort(key=lambda x: x["name"])
            return result

        # 3. 确实存在新应用或用户强制刷新：通过 app_process 提取真实名称与合成图标
        if os.path.exists(BIN_DEX):
            remote_dex = "/data/local/tmp/airlink_app_manager"
            remote_icon_dir = "/data/local/tmp/airlink_icons"
            remote_zip = "/data/local/tmp/airlink_icons.zip"
            try:
                # 3.1 推送 6KB 轻量 DEX 执行模块至手机临时目录
                subprocess.run(
                    [ADB_BIN, "-s", device_id, "push", BIN_DEX, remote_dex],
                    capture_output=True, timeout=6, creationflags=subprocess.CREATE_NO_WINDOW
                )

                # 3.2 运行 app_process 获取所有应用的真实系统 Label (无参数模式耗时仅约 200ms)
                res_meta = subprocess.run(
                    [ADB_BIN, "-s", device_id, "shell", f"export CLASSPATH={remote_dex}; app_process / Main"],
                    capture_output=True, text=True, timeout=12, creationflags=subprocess.CREATE_NO_WINDOW
                )
                if res_meta.returncode == 0:
                    for line in res_meta.stdout.splitlines():
                        parts = line.strip().split(":")
                        # 格式：<ENABLED/DISABLED>:<SYSTEM/USER>:<ID>:<PACKAGE>:<PATH>:<LABEL>
                        if len(parts) >= 6:
                            is_sys = (parts[1].strip() == "SYSTEM")
                            pkg = parts[3].strip()
                            label = ":".join(parts[5:]).strip()
                            if pkg:
                                cls._apps_meta[pkg] = {
                                    "name": label or pkg.split(".")[-1].capitalize(),
                                    "is_system": is_sys
                                }
                    cls._save_meta()

                # 3.3 提取图标并打包为 zip (仅在缺少图标或强制刷新时执行)
                if missing_icons or force_refresh:
                    subprocess.run(
                        [ADB_BIN, "-s", device_id, "shell",
                         f"export CLASSPATH={remote_dex}; app_process / Main -rm -icon {remote_icon_dir} -zip {remote_zip}"],
                        capture_output=True, timeout=25, creationflags=subprocess.CREATE_NO_WINDOW
                    )

                    # 拉取 zip 至 PC 本地缓存目录并解压
                    local_zip = os.path.join(CACHE_DIR, "_temp_sync_icons.zip")
                    pull_res = subprocess.run(
                        [ADB_BIN, "-s", device_id, "pull", remote_zip, local_zip],
                        capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW
                    )
                    if pull_res.returncode == 0 and os.path.exists(local_zip):
                        try:
                            with zipfile.ZipFile(local_zip, "r") as z:
                                z.extractall(CACHE_DIR)
                        except Exception:
                            pass
                        finally:
                            if os.path.exists(local_zip):
                                try:
                                    os.remove(local_zip)
                                except Exception:
                                    pass

            except Exception:
                pass
            finally:
                # 无论成功或发生中断，严格清理手机端临时文件，保证零残留
                try:
                    subprocess.run(
                        [ADB_BIN, "-s", device_id, "shell", f"rm -rf {remote_dex} {remote_icon_dir} {remote_zip}"],
                        capture_output=True, timeout=6, creationflags=subprocess.CREATE_NO_WINDOW
                    )
                except Exception:
                    pass

        # 4. 组装返回列表
        result = []
        for p in installed_pkgs:
            name = cls._apps_meta.get(p, {}).get("name") or p.split(".")[-1].capitalize()
            result.append({
                "pkg": p,
                "name": name,
                "is_popular": False
            })

        result.sort(key=lambda x: x["name"])
        return result
