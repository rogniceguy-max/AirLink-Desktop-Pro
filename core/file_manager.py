import os
import re
import shlex
import time
from typing import Dict, List, Tuple

from core.adb_protocol import default_adb


class FileManager:
    """
    Android 内部存储文件系统管理引擎（Phase 1 升级版）：
    - 目录浏览优先走二进制 `sync: LIST`（彻底免疫空格/特殊字符解析问题），失败时回退 `ls -la`。
    - 上传/下载走直连 ADB TCP `sync: SEND` / `sync: RECV`（64 KiB 分块流式传输，零子进程开销）。
    - 上传完成后自动广播 `MEDIA_SCANNER_SCAN_FILE`，手机相册立即可见。
    """

    @classmethod
    def list_dir(cls, device_id: str, remote_path: str = "/sdcard") -> Tuple[bool, List[Dict], str]:
        if not remote_path.endswith("/"):
            remote_path += "/"

        # 1. 优先使用二进制 ADB `sync: LIST`
        try:
            raw_entries = default_adb.sync_list(device_id, remote_path, timeout=8.0)
            entries: List[Dict] = []
            for item in raw_entries:
                mtime = item.get("mtime", 0)
                date_str = time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)) if mtime else ""
                entries.append({
                    "name": item["name"],
                    "is_dir": item["is_dir"],
                    "size": item["size"],
                    "date": date_str,
                    "full_path": remote_path + item["name"],
                })
            entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
            return True, entries, ""
        except Exception:
            pass

        # 2. 兼容回退：`ls -la`（安全转义路径）
        try:
            stdout = default_adb.shell(device_id, f"ls -la {shlex.quote(remote_path)}", timeout=6.0)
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
                if name in (".", ".."):
                    continue
                if " -> " in name:
                    name = name.split(" -> ")[0].strip()

                entries.append({
                    "name": name,
                    "is_dir": is_dir,
                    "size": size_bytes,
                    "date": date_str,
                    "full_path": remote_path + name,
                })

            entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
            return True, entries, ""
        except Exception as e:
            return False, [], str(e)

    @classmethod
    def push_file(cls, device_id: str, local_path: str, remote_dir: str) -> Tuple[bool, str]:
        """ 将电脑本地文件上传至手机指定目录，并触发媒体库刷新广播 """
        if not os.path.exists(local_path):
            return False, "本地文件不存在"

        if not remote_dir.endswith("/"):
            remote_dir += "/"

        filename = os.path.basename(local_path)
        remote_path = remote_dir + filename

        try:
            default_adb.sync_send(device_id, local_path, remote_path, timeout=60.0)
            # 通知 Android MediaStore 扫描新文件，确保相册立即可见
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
            return False, f"传输异常: {str(e)}"

    @classmethod
    def pull_file(cls, device_id: str, remote_path: str, local_dest_dir: str) -> Tuple[bool, str]:
        """ 将手机文件下载至电脑本地文件夹 """
        if not os.path.exists(local_dest_dir):
            os.makedirs(local_dest_dir, exist_ok=True)

        filename = os.path.basename(remote_path.rstrip("/"))
        local_path = os.path.join(local_dest_dir, filename)
        try:
            default_adb.sync_recv(device_id, remote_path, local_path, timeout=60.0)
            return True, f"已下载至电脑: {filename}"
        except Exception as e:
            return False, f"传输异常: {str(e)}"

    _PROTECTED_DELETE_PATHS = {
        "", "/", "/sdcard", "/storage", "/storage/emulated", "/storage/emulated/0",
    }

    @classmethod
    def delete_remote(cls, device_id: str, remote_path: str) -> Tuple[bool, str]:
        """ 删除手机端指定文件或文件夹 """
        normalized = remote_path.rstrip("/")
        if normalized in cls._PROTECTED_DELETE_PATHS:
            return False, "禁止删除根目录或系统存储挂载点"

        try:
            default_adb.shell(device_id, f"rm -rf -- {shlex.quote(remote_path)}", timeout=6.0)
            return True, "已删除"
        except Exception as e:
            return False, str(e)
