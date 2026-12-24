import os
import re
import shlex
import subprocess
from typing import List, Dict, Tuple, Optional

PROJECT_DIR = os.path.dirname(os.path.dirname(__file__))
ADB_BIN = os.path.join(PROJECT_DIR, "bin", "adb.exe")
if not os.path.exists(ADB_BIN):
    ADB_BIN = "adb"

class FileManager:
    """ Android 内部存储文件系统管理引擎：目录浏览、文件上传下载、删除与属性解析 """

    @classmethod
    def list_dir(cls, device_id: str, remote_path: str = "/sdcard") -> Tuple[bool, List[Dict], str]:
        """ 列出手机指定目录下的所有文件与子文件夹 """
        if not remote_path.endswith("/"):
            remote_path += "/"

        target_flag = ["-s", device_id] if device_id else []
        cmd = [ADB_BIN] + target_flag + ["shell", f"ls -la {shlex.quote(remote_path)}"]

        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=6,
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            if res.returncode != 0:
                return False, [], res.stderr or "读取目录失败"

            entries = []
            for line in res.stdout.splitlines():
                line = line.strip()
                if not line or line.startswith("total"):
                    continue

                # Parse ls -la output:
                # drwxrws--- 18 u0_a174 media_rw 8192 2026-08-26 17:15 Download
                # -rw-rw---- 1 u0_a174 media_rw 422 2026-07-18 09:24 file.txt
                parts = re.split(r"\s+", line, maxsplit=8)
                if len(parts) < 8:
                    continue

                perms = parts[0]
                is_dir = perms.startswith("d")
                
                # Check for symlink
                if perms.startswith("l") and "->" in line:
                    is_dir = True

                # Size
                size_str = parts[4]
                try:
                    size_bytes = int(size_str)
                except ValueError:
                    size_bytes = 0

                # Date & time
                date_str = f"{parts[5]} {parts[6]}"

                # Name
                name = parts[-1].strip()
                if name in [".", ".."]:
                    continue

                # Clean symlink name if any
                if " -> " in name:
                    name = name.split(" -> ")[0].strip()

                entries.append({
                    "name": name,
                    "is_dir": is_dir,
                    "size": size_bytes,
                    "date": date_str,
                    "full_path": remote_path + name
                })

            # Sort: Directories first, then files alphabetically
            entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
            return True, entries, ""
        except Exception as e:
            return False, [], str(e)

    @classmethod
    def push_file(cls, device_id: str, local_path: str, remote_dir: str) -> Tuple[bool, str]:
        """ 将电脑本地文件上传至手机指定目录 """
        if not os.path.exists(local_path):
            return False, "本地文件不存在"

        if not remote_dir.endswith("/"):
            remote_dir += "/"

        target_flag = ["-s", device_id] if device_id else []
        cmd = [ADB_BIN] + target_flag + ["push", local_path, remote_dir]

        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            if res.returncode == 0:
                filename = os.path.basename(local_path)
                return True, f"已上传: {filename}"
            return False, res.stderr or "上传失败"
        except Exception as e:
            return False, f"传输异常: {str(e)}"

    @classmethod
    def pull_file(cls, device_id: str, remote_path: str, local_dest_dir: str) -> Tuple[bool, str]:
        """ 将手机文件下载至电脑本地文件夹 """
        if not os.path.exists(local_dest_dir):
            os.makedirs(local_dest_dir, exist_ok=True)

        target_flag = ["-s", device_id] if device_id else []
        cmd = [ADB_BIN] + target_flag + ["pull", remote_path, local_dest_dir]

        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            if res.returncode == 0:
                filename = os.path.basename(remote_path)
                return True, f"已下载至电脑: {filename}"
            return False, res.stderr or "下载失败"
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

        target_flag = ["-s", device_id] if device_id else []
        cmd = [ADB_BIN] + target_flag + ["shell", f"rm -rf -- {shlex.quote(remote_path)}"]

        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
            if res.returncode == 0:
                return True, "已删除"
            return False, res.stderr or "删除失败"
        except Exception as e:
            return False, str(e)
