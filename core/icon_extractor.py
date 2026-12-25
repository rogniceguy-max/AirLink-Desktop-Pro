import hashlib
import json
import os
import threading
import re
import zipfile
from typing import Any, Dict, List, Optional, Tuple
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPixmap

from core.adb_protocol import default_adb
from core.daemon_client import default_daemon

PROJECT_ROOT = os.path.dirname(os.path.dirname(__file__))
from core.app_paths import get_icon_dir, get_cache_dir, atomic_write_json

CACHE_DIR = get_icon_dir()
META_PATH = os.path.join(get_cache_dir(), "apps_meta.json")
BIN_DEX = os.path.join(PROJECT_ROOT, "bin", "app_manager")

_SAFE_PKG_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class IconExtractor:
    """
    原生应用中文名称与高清图标提取引擎（性能与安全加固版）：
    - 分离 `version_code` 与 `icon_version_code`，仅在图标成功落盘后才提交版本，避免提取失败导致旧图标永久卡死。
    - 校验包名与 Zip 解压路径防止路径穿越；按 `(mtime, size)` 缓存 DEX 哈希。
    - 回退模式中若 `not missing_meta` 则跳过冗余的元数据 `app_process` 启动。
    """

    _icon_cache: Dict[str, QIcon] = {}
    _apps_meta: Dict[str, Dict[str, Any]] = {}
    _meta_lock = threading.Lock()
    _default_icon: Optional[QIcon] = None
    _meta_loaded: bool = False
    _bin_dex_hash: Optional[Tuple[float, int, str]] = None

    @classmethod
    def _load_meta(cls):
        with cls._meta_lock:
            if cls._meta_loaded:
                return
            if os.path.exists(META_PATH):
                try:
                    with open(META_PATH, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        cls._apps_meta = data if isinstance(data, dict) else {}
                except Exception:
                    cls._apps_meta = {}
            cls._meta_loaded = True

    @classmethod
    def _save_meta(cls):
        with cls._meta_lock:
            snapshot = {k: dict(v) if isinstance(v, dict) else v for k, v in cls._apps_meta.items()}
        try:
            atomic_write_json(META_PATH, snapshot)
        except Exception:
            pass

    @classmethod
    def _get_bin_dex_hash(cls) -> str:
        if not os.path.isfile(BIN_DEX):
            return "v1"
        st = os.stat(BIN_DEX)
        cached = cls._bin_dex_hash
        if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
            return cached[2]
        h = hashlib.sha256()
        with open(BIN_DEX, "rb") as f:
            h.update(f.read())
        digest = h.hexdigest()[:12]
        cls._bin_dex_hash = (st.st_mtime, st.st_size, digest)
        return digest

    @classmethod
    def _is_safe_pkg(cls, pkg_name: str) -> bool:
        return bool(pkg_name and _SAFE_PKG_RE.match(pkg_name) and ".." not in pkg_name)

    @classmethod
    def _find_cached_icon_path(cls, pkg_name: str) -> Optional[str]:
        if not cls._is_safe_pkg(pkg_name):
            return None
        for ext in (".webp", ".png"):
            p = os.path.join(CACHE_DIR, f"{pkg_name}{ext}")
            if os.path.exists(p) and os.path.getsize(p) > 100:
                return p
        return None

    @classmethod
    def get_default_icon(cls) -> QIcon:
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
    def get_app_icon_path(cls, pkg: str) -> str:
        """纯文件系统检查缓存图标路径（安全用于后台线程，绝不构造 QPixmap）。"""
        if not _SAFE_PKG_RE.match(pkg or ""):
            return ""
        for ext in ("webp", "png"):
            p = os.path.join(CACHE_DIR, f"{pkg}.{ext}")
            if os.path.exists(p) and os.path.getsize(p) > 0:
                return p
        return ""

    @classmethod
    def get_app_icon(cls, device_id: str, pkg_name: str) -> QIcon:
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
        cls._load_meta()
        with cls._meta_lock:
            entry = cls._apps_meta.get(pkg_name)
        if isinstance(entry, dict):
            return entry.get("name", pkg_name.split(".")[-1].capitalize())
        return pkg_name.split(".")[-1].capitalize()

    @classmethod
    def _query_installed_packages_with_versions(cls, device_id: str) -> Dict[str, Optional[int]]:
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
                if cls._is_safe_pkg(pkg) and pkg not in pkg_versions:
                    pkg_versions[pkg] = vc

        return pkg_versions

    @classmethod
    def _safe_extract_zip(cls, zip_path: str) -> None:
        real_cache = os.path.realpath(CACHE_DIR)
        with zipfile.ZipFile(zip_path, "r") as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                base = os.path.basename(info.filename)
                if not base or not base.lower().endswith((".png", ".webp")):
                    continue
                dest = os.path.realpath(os.path.join(real_cache, base))
                if not dest.startswith(real_cache + os.sep):
                    continue
                with z.open(info, "r") as src, open(dest, "wb") as dst:
                    dst.write(src.read())

    @classmethod
    def _sync_via_daemon(cls, device_id: str, force_refresh: bool) -> Optional[List[Dict]]:
        apps = default_daemon.list_apps(device_id)
        if not apps:
            return None

        missing_icons: List[str] = []
        target_vcs: Dict[str, Optional[int]] = {}
        result: List[Dict] = []

        for app in apps:
            if app.get("is_system"):
                continue
            pkg = app.get("pkg", "")
            if not cls._is_safe_pkg(pkg):
                continue
            name = app.get("name") or pkg.split(".")[-1].capitalize()
            vc = app.get("version_code")
            target_vcs[pkg] = vc

            with cls._meta_lock:
                prev = cls._apps_meta.get(pkg, {})
                prev_icon_vc = prev.get("icon_version_code")
                icon_stale = vc is not None and prev_icon_vc != vc

                cls._apps_meta[pkg] = {
                    "name": name,
                    "is_system": False,
                    "version_code": vc,
                    "icon_version_code": prev_icon_vc,
                }

            if force_refresh or icon_stale or not cls._find_cached_icon_path(pkg):
                missing_icons.append(pkg)

            result.append({"pkg": pkg, "name": name, "is_popular": False})

        if missing_icons:
            webp_map = default_daemon.extract_icons_webp(device_id, missing_icons, size_px=96)
            for pkg, img_bytes in webp_map.items():
                if not cls._is_safe_pkg(pkg):
                    continue
                out_path = os.path.join(CACHE_DIR, f"{pkg}.webp")
                tmp_path = out_path + ".tmp"
                try:
                    with open(tmp_path, "wb") as f:
                        f.write(img_bytes)
                    os.replace(tmp_path, out_path)
                    cls._icon_cache.pop(pkg, None)
                    # Commit icon_version_code ONLY after icon bytes are safely written
                    with cls._meta_lock:
                        if pkg in cls._apps_meta:
                            cls._apps_meta[pkg]["icon_version_code"] = target_vcs.get(pkg)
                except OSError:
                    pass

        cls._save_meta()
        result.sort(key=lambda x: x["name"])
        return result

    @classmethod
    def sync_device_apps(cls, device_id: str, force_refresh: bool = False) -> List[Dict]:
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
            or (pkg_versions[p] is not None and cls._apps_meta.get(p, {}).get("icon_version_code") != pkg_versions[p])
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

                if missing_meta or force_refresh:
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
                                if cls._is_safe_pkg(pkg):
                                    with cls._meta_lock:
                                        prev_icon_vc = cls._apps_meta.get(pkg, {}).get("icon_version_code")
                                        cls._apps_meta[pkg] = {
                                            "name": label or pkg.split(".")[-1].capitalize(),
                                            "is_system": is_sys,
                                            "version_code": pkg_versions.get(pkg),
                                            "icon_version_code": prev_icon_vc,
                                        }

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
                            cls._safe_extract_zip(local_zip)
                            for p in missing_icons:
                                cls._icon_cache.pop(p, None)
                                if cls._find_cached_icon_path(p):
                                    with cls._meta_lock:
                                        if p in cls._apps_meta:
                                            cls._apps_meta[p]["icon_version_code"] = pkg_versions.get(p)
                    finally:
                        if os.path.exists(local_zip):
                            try:
                                os.remove(local_zip)
                            except OSError:
                                pass

                cls._save_meta()
            except Exception:
                pass
            finally:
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
