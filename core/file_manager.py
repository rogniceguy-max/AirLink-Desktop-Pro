import os
import posixpath
import re
import shlex
import time
from typing import Dict, List, Tuple

from core.adb_protocol import default_adb
from core.app_paths import safe_unique_path, get_logger

_log = get_logger("file_manager")


def _is_safe_entry_name(name: str) -> bool:
    return bool(name) and name not in (".", "..") and "/" not in name and "\\" not in name and "\x00" not in name


class FileManager:
    """
    Android 内部存储文件系统管理引擎：
    - 目录浏览优先走二进制 `sync: LIST`，过滤非法条目名，失败时回退 `ls -la`。
    - 上传/下载走直连 ADB TCP `sync: SEND` / `sync: RECV`（支持 Windows 文件名净化与防静默覆盖）。
    - 删除前强制 `posixpath.normpath` 规范化并禁止 `..` 穿越与受保护根目录删除。
    """

    @classmethod
    def list_dir(cls, device_id: str, remote_path: str = "/sdcard") -> Tuple[bool, List[Dict], str]:
        norm_dir = posixpath.normpath(remote_path or "/sdcard")
        if not norm_dir.startswith("/"):
            norm_dir = "/sdcard"
        prefix = norm_dir if norm_dir == "/" else norm_dir + "/"

        # 1. 优先使用二进制 ADB `sync: LIST`
        try:
            raw_entries = default_adb.sync_list(device_id, prefix, timeout=8.0)
            entries: List[Dict] = []
            for item in raw_entries:
                name = item.get("name", "")
                if not _is_safe_entry_name(name):
                    continue
                mtime = item.get("mtime", 0)
                date_str = time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)) if mtime else ""
                entries.append({
                    "name": name,
                    "is_dir": bool(item["is_dir"]),
                    "size": int(item["size"]),
                    "date": date_str,
                    "full_path": prefix + name,
                })
            entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
            return True, entries, ""
        except Exception as e:
            _log.debug("sync_list fallback to ls for %s: %s", prefix, e)

        # 2. 兼容回退：`ls -la`（安全转义路径）
        try:
            stdout = default_adb.shell(device_id, f"ls -la {shlex.quote(prefix)}", timeout=6.0)
            entries = []
            for line in stdout.splitlines():
                line = line.strip()
                if not line or line.startswith("total"):
                    continue

                parts = re.split(r"\s+", line, maxsplit=8)
                if len(parts) < 8:
                    continue

                perms = parts[0]
                is_dir = perms.startswith("d") or (perms.startswith("l") and "->" in line)
                try:
                    size_bytes = int(parts[4])
                except ValueError:
                    size_bytes = 0

                date_str = f"{parts[5]} {parts[6]}"
                name = parts[-1].strip()
                if " -> " in name:
                    name = name.split(" -> ")[0].strip()
                if not _is_safe_entry_name(name):
                    continue

                entries.append({
                    "name": name,
                    "is_dir": is_dir,
                    "size": size_bytes,
                    "date": date_str,
                    "full_path": prefix + name,
                })

            entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
            return True, entries, ""
        except Exception as e:
            _log.warning("list_dir failed for %s: %s", prefix, e)
            return False, [], str(e)

    @classmethod
    def push_file(cls, device_id: str, local_path: str, remote_dir: str) -> Tuple[bool, str]:
        """将电脑本地文件上传至手机指定目录，并触发媒体库刷新广播"""
        if not os.path.exists(local_path):
            return False, "本地文件不存在"

        norm_dir = posixpath.normpath(remote_dir or "/sdcard/Download")
        prefix = norm_dir if norm_dir == "/" else norm_dir + "/"
        filename = os.path.basename(local_path)
        remote_path = prefix + filename

        try:
            default_adb.sync_send(device_id, local_path, remote_path, timeout=60.0)
            try:
                uri = shlex.quote(f"file://{remote_path}")
                default_adb.shell(
                    device_id,
                    f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d {uri}",
                    timeout=3.0,
                )
            except Exception:
                pass
            return True, f"已上传: {filename}"
        except Exception as e:
            _log.warning("push_file failed (%s -> %s): %s", local_path, remote_path, e)
            return False, f"传输异常: {str(e)}"

    @classmethod
    def pull_file(
        cls,
        device_id: str,
        remote_path: str,
        local_dest_dir: str,
        overwrite: bool = False,
    ) -> Tuple[bool, str]:
        """将手机文件安全下载至电脑本地文件夹（自动净化 Windows 文件名并防静默覆盖）"""
        os.makedirs(local_dest_dir, exist_ok=True)
        raw_name = posixpath.basename((remote_path or "").rstrip("/"))
        local_path = safe_unique_path(local_dest_dir, raw_name, overwrite=overwrite)
        saved_name = os.path.basename(local_path)
        try:
            default_adb.sync_recv(device_id, remote_path, local_path, timeout=60.0)
            return True, f"已下载至电脑: {saved_name}"
        except Exception as e:
            _log.warning("pull_file failed (%s -> %s): %s", remote_path, local_path, e)
            return False, f"传输异常: {str(e)}"

    _PROTECTED_DELETE_PATHS = frozenset({
        "", "/", "/sdcard", "/storage", "/storage/emulated", "/storage/emulated/0",
        "/system", "/data", "/vendor", "/product", "/proc", "/dev", "/sys",
    })

    @classmethod
    def delete_remote(cls, device_id: str, remote_path: str) -> Tuple[bool, str]:
        """删除手机端指定文件或文件夹（严格防路径穿越与根目录误删）"""
        if not remote_path or not remote_path.startswith("/") or "\x00" in remote_path:
            return False, "非法远程路径"
        segments = [seg for seg in remote_path.split("/") if seg]
        if ".." in segments:
            return False, "禁止在删除路径中使用相对父目录 .."
        normalized = posixpath.normpath(remote_path).rstrip("/") or "/"
        if normalized in cls._PROTECTED_DELETE_PATHS:
            return False, "禁止删除根目录或系统存储挂载点"

        try:
            default_adb.shell(device_id, f"rm -rf -- {shlex.quote(normalized)}", timeout=6.0)
            return True, "已删除"
        except Exception as e:
            _log.warning("delete_remote failed (%s): %s", normalized, e)
            return False, str(e)
