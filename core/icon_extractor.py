import hashlib
import json
import os
import re
import zipfile
from typing import Any, Dict, List, Optional, Tuple
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPixmap

from core.adb_protocol import default_adb
from core.daemon_client import default_daemon

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
CACHE_DIR = os.path.join(PROJECT_ROOT, "cache", "icons")
os.makedirs(CACHE_DIR, exist_ok=True)

META_PATH = os.path.join(PROJECT_ROOT, "cache", "apps_meta.json")
BIN_DEX = os.path.join(PROJECT_ROOT, "bin", "app_manager")


class IconExtractor:
    """
    负责从手机 DalvikVM/ART (app_process) 原生提取应用真实中文名称与合成高清图标（Phase 1 升级版）：
    1. 持久化带版本哈希的只读 DEX（`chmod 444`），修复 Android 14+ 可写 DEX `SecurityException` 报错，
       且重连不再重复推送。
    2. 按 `(packageName, versionCode)` 增量缓存，并支持小米应用双开（user 999）。
    3. 优先通过常驻 `airlink-helper.dex` 守护进程流式拉取 `WEBP_LOSSY` 增量图标；
       若尚未编译新 DEX，则无缝回退至 `bin/app_manager`（经由直连 ADB TCP `sync:` 传输，零子进程开销）。
    4. 极简失败策略：未提取或无图标直接显示 Fluent 2 极简默认占位图标。
    """

    _icon_cache: Dict[str, QIcon] = {}
    _apps_meta: Dict[str, Dict[str, Any]] = {}
    _default_icon: Optional[QIcon] = None
    _meta_loaded: bool = False
    _bin_dex_hash: Optional[str] = None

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
    def _get_bin_dex_hash(cls) -> str:
        if cls._bin_dex_hash is None and os.path.isfile(BIN_DEX):
            h = hashlib.sha256()
            with open(BIN_DEX, "rb") as f:
                h.update(f.read())
            cls._bin_dex_hash = h.hexdigest()[:12]
        return cls._bin_dex_hash or "v1"

    @classmethod
    def _find_cached_icon_path(cls, pkg_name: str) -> Optional[str]:
        for ext in (".webp", ".png"):
            p = os.path.join(CACHE_DIR, f"{pkg_name}{ext}")
            if os.path.exists(p) and os.path.getsize(p) > 100:
                return p
        return None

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

        bg_path = QPainterPath()
        bg_path.addRoundedRect(4, 4, size - 8, size - 8, 28, 28)
        painter.fillPath(bg_path, QColor(42, 45, 52))
        painter.setPen(QColor(255, 255, 255, 30))
        painter.drawPath(bg_path)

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
        """ 获取应用图标：内存缓存 -> 磁盘本地 WebP/PNG -> 默认占位图标 """
        if pkg_name in cls._icon_cache:
            return cls._icon_cache[pkg_name]

        cached_icon_path = cls._find_cached_icon_path(pkg_name)
        if cached_icon_path:
            pix = QPixmap(cached_icon_path)
            if not pix.isNull():
                icon = QIcon(pix)
                cls._icon_cache[pkg_name] = icon
                return icon

        return cls.get_default_icon()

    @classmethod
    def get_app_name(cls, pkg_name: str) -> str:
        """ 获取应用的系统真实名称（如 微信、支付宝） """
        cls._load_meta()
        if pkg_name in cls._apps_meta:
            return cls._apps_meta[pkg_name].get("name", pkg_name.split(".")[-1].capitalize())
        return pkg_name.split(".")[-1].capitalize()

    @classmethod
    def _query_installed_packages_with_versions(cls, device_id: str) -> Dict[str, Optional[int]]:
        """
        查询已安装第三方应用及其 versionCode（兼容小米双开 user 999）。
        返回 `{pkg_name: version_code_or_none}`。
        """
        pkg_versions: Dict[str, Optional[int]] = {}
        user_ids = ["0"]
        try:
            users_out = default_adb.shell(device_id, "pm list users", timeout=4.0)
            for m in re.finditer(r"UserInfo\{(\d+):", users_out):
                uid = m.group(1)
                if uid == "999" and uid not in user_ids:
                    user_ids.append(uid)
        except Exception:
            pass

        for uid in user_ids:
            user_flag = f"--user {uid} " if uid != "0" else ""
            out = ""
            try:
                out = default_adb.shell(
                    device_id,
                    f"pm list packages -3 {user_flag}--show-versioncode",
                    timeout=6.0,
                )
            except Exception:
                out = ""

            if not out or "Unknown option" in out or "Error:" in out:
                try:
                    out = default_adb.shell(device_id, f"pm list packages -3 {user_flag}", timeout=5.0)
                except Exception:
                    out = ""

            for line in out.splitlines():
                line = line.strip()
                if not line.startswith("package:"):
                    continue
                body = line[len("package:"):].strip()
                if " versionCode:" in body:
                    pkg, vc_str = body.split(" versionCode:", 1)
                    pkg = pkg.strip()
                    try:
                        vc = int(vc_str.strip().split()[0])
                    except ValueError:
                        vc = None
                else:
                    pkg, vc = body.strip(), None
                if pkg and pkg not in pkg_versions:
                    pkg_versions[pkg] = vc

        return pkg_versions

    @classmethod
    def _sync_via_daemon(cls, device_id: str, force_refresh: bool) -> Optional[List[Dict]]:
        """ 优先路径：通过常驻 airlink-helper.dex 守护进程按需增量提取 WEBP_LOSSY 图标 """
        apps = default_daemon.list_apps(device_id)
        if not apps:
            return None

        missing_icons: List[str] = []
        result: List[Dict] = []

        for app in apps:
            if app.get("is_system"):
                continue
            pkg = app.get("pkg", "")
            if not pkg:
                continue
            name = app.get("name") or pkg.split(".")[-1].capitalize()
            vc = app.get("version_code")

            prev = cls._apps_meta.get(pkg, {})
            version_changed = vc is not None and prev.get("version_code") != vc
            cls._apps_meta[pkg] = {
                "name": name,
                "is_system": False,
                "version_code": vc,
            }

            if force_refresh or version_changed or not cls._find_cached_icon_path(pkg):
                missing_icons.append(pkg)

            result.append({"pkg": pkg, "name": name, "is_popular": False})

        cls._save_meta()

        if missing_icons:
            webp_map = default_daemon.extract_icons_webp(device_id, missing_icons, size_px=96)
            for pkg, img_bytes in webp_map.items():
                out_path = os.path.join(CACHE_DIR, f"{pkg}.webp")
                try:
                    with open(out_path, "wb") as f:
                        f.write(img_bytes)
                    cls._icon_cache.pop(pkg, None)
                except OSError:
                    pass

        result.sort(key=lambda x: x["name"])
        return result

    @classmethod
    def sync_device_apps(cls, device_id: str, force_refresh: bool = False) -> List[Dict]:
        """
        同步已安装应用元数据与真实原生图标：
        1. 若新守护进程 `bin/airlink-helper.dex` 可用，直接走流式增量路径。
        2. 否则使用 `(pkg, versionCode)` 增量比对 + 持久化只读 DEX (`chmod 444`) + 直连 ADB TCP `sync:`。
        """
        cls._load_meta()
        if not device_id:
            return []

        if default_daemon.is_available():
            daemon_result = cls._sync_via_daemon(device_id, force_refresh=force_refresh)
            if daemon_result is not None:
                return daemon_result

        pkg_versions = cls._query_installed_packages_with_versions(device_id)
        installed_pkgs = list(pkg_versions.keys())
        if not installed_pkgs:
            return []

        missing_meta = [
            p for p in installed_pkgs
            if p not in cls._apps_meta
            or (pkg_versions[p] is not None and cls._apps_meta[p].get("version_code") != pkg_versions[p])
        ]
        missing_icons = [
            p for p in installed_pkgs
            if not cls._find_cached_icon_path(p)
            or (pkg_versions[p] is not None and cls._apps_meta.get(p, {}).get("version_code") != pkg_versions[p])
        ]

        if not force_refresh and not missing_meta and not missing_icons:
            result = [
                {
                    "pkg": p,
                    "name": cls._apps_meta.get(p, {}).get("name") or p.split(".")[-1].capitalize(),
                    "is_popular": False,
                }
                for p in installed_pkgs
            ]
            result.sort(key=lambda x: x["name"])
            return result

        # 持久化带版本哈希的只读 DEX（修复 Android 14+ Writable DEX SecurityException）
        if os.path.exists(BIN_DEX):
            remote_dex = f"/data/local/tmp/airlink_app_manager_{cls._get_bin_dex_hash()}"
            remote_icon_dir = "/data/local/tmp/airlink_icons"
            remote_zip = "/data/local/tmp/airlink_icons.zip"
            try:
                local_size = os.path.getsize(BIN_DEX)
                stat = default_adb.sync_stat(device_id, remote_dex)
                if not stat or stat["size"] != local_size:
                    default_adb.sync_send(device_id, BIN_DEX, remote_dex, mode=0o444, timeout=10.0)
                    default_adb.shell(device_id, f"chmod 444 {remote_dex}", timeout=4.0)

                meta_out = default_adb.shell(
                    device_id,
                    f"CLASSPATH={remote_dex} app_process / Main",
                    timeout=14.0,
                )
                if meta_out:
                    for line in meta_out.splitlines():
                        parts = line.strip().split(":")
                        if len(parts) >= 6:
                            is_sys = parts[1].strip() == "SYSTEM"
                            pkg = parts[3].strip()
                            label = ":".join(parts[5:]).strip()
                            if pkg:
                                cls._apps_meta[pkg] = {
                                    "name": label or pkg.split(".")[-1].capitalize(),
                                    "is_system": is_sys,
                                    "version_code": pkg_versions.get(pkg),
                                }
                    cls._save_meta()

                if missing_icons or force_refresh:
                    default_adb.shell(
                        device_id,
                        f"CLASSPATH={remote_dex} app_process / Main -rm -icon {remote_icon_dir} -zip {remote_zip}",
                        timeout=28.0,
                    )
                    local_zip = os.path.join(CACHE_DIR, "_temp_sync_icons.zip")
                    try:
                        default_adb.sync_recv(device_id, remote_zip, local_zip, timeout=20.0)
                        if os.path.exists(local_zip):
                            with zipfile.ZipFile(local_zip, "r") as z:
                                z.extractall(CACHE_DIR)
                            for p in missing_icons:
                                cls._icon_cache.pop(p, None)
                    finally:
                        if os.path.exists(local_zip):
                            try:
                                os.remove(local_zip)
                            except OSError:
                                pass
            except Exception:
                pass
            finally:
                # 仅清理临时图标目录和压缩包，保留只读版本化 DEX 以便下次零推送复用
                try:
                    default_adb.shell(device_id, f"rm -rf {remote_icon_dir} {remote_zip}", timeout=5.0)
                except Exception:
                    pass

        result = [
            {
                "pkg": p,
                "name": cls._apps_meta.get(p, {}).get("name") or p.split(".")[-1].capitalize(),
                "is_popular": False,
            }
            for p in installed_pkgs
        ]
        result.sort(key=lambda x: x["name"])
        return result
