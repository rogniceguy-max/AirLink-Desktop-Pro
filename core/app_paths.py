import json
import logging
import logging.handlers
import os
import re
import sys
import tempfile
import threading
from typing import Any, Dict, Optional

APP_AUMID = "AirLink.DesktopPro.1"
APP_DISPLAY_NAME = "AirLink Pro"

_WIN_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})
_INVALID_WIN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

_logging_initialized = False
_logging_lock = threading.Lock()


def get_data_dir() -> str:
    """
    返回可写用户应用数据目录（独立于程序安装目录，兼容 Program Files UAC 只读限制）。
    优先级: AIRLINK_DATA_DIR 环境变量 -> Windows %LOCALAPPDATA%\\AirLinkPro -> ~/.local/share/AirLinkPro
    """
    override = os.environ.get("AIRLINK_DATA_DIR")
    if override:
        base = override
    elif sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        base = os.path.join(local_app_data, "AirLinkPro")
    else:
        xdg = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        base = os.path.join(xdg, "AirLinkPro")
    os.makedirs(base, exist_ok=True)
    return base


def get_cache_dir() -> str:
    d = os.path.join(get_data_dir(), "cache")
    os.makedirs(d, exist_ok=True)
    return d


def get_thumb_dir() -> str:
    d = os.path.join(get_cache_dir(), "thumbs")
    os.makedirs(d, exist_ok=True)
    return d


def get_preview_dir() -> str:
    d = os.path.join(get_cache_dir(), "preview")
    os.makedirs(d, exist_ok=True)
    return d


def get_icon_dir() -> str:
    d = os.path.join(get_cache_dir(), "icons")
    os.makedirs(d, exist_ok=True)
    return d


def get_logs_dir() -> str:
    d = os.path.join(get_data_dir(), "logs")
    os.makedirs(d, exist_ok=True)
    return d


def get_settings_path() -> str:
    return os.path.join(get_data_dir(), "settings.json")


def sanitize_windows_filename(name: str, fallback: str = "unnamed", max_len: int = 180) -> str:
    """
    净化来自 Android 端的文件名，兼容 Windows 10/11 文件系统规则：
    - 剥离目录分隔符与非法字符 <>:"/\\|?* 及控制字符
    - 去除末尾点号与空格
    - 避开 CON/PRN/AUX/NUL/COM1-9/LPT1-9 等 Windows 保留设备名
    - 截断超长文件名以防触及 MAX_PATH (260 字符)
    """
    raw = (name or "").replace("\\", "/").split("/")[-1]
    cleaned = _INVALID_WIN_CHARS_RE.sub("_", raw).strip(" .")
    if not cleaned or cleaned in (".", ".."):
        cleaned = fallback

    stem, ext = os.path.splitext(cleaned)
    stem_clean = stem.rstrip(" .")
    if not stem_clean:
        stem_clean = fallback
    if stem_clean.upper() in _WIN_RESERVED_NAMES:
        stem_clean = f"_{stem_clean}"

    # 限制扩展名长度与总长度
    if len(ext) > 24:
        ext = ext[:24]
    max_stem = max(16, max_len - len(ext))
    if len(stem_clean) > max_stem:
        stem_clean = stem_clean[:max_stem].rstrip(" .") or fallback

    return f"{stem_clean}{ext}"


def safe_join_under(base_dir: str, filename: str, fallback: str = "unnamed") -> str:
    """将净化后的文件名安全拼接到 base_dir 下，并强制 realpath 包含校验以杜绝路径穿越。"""
    os.makedirs(base_dir, exist_ok=True)
    safe_name = sanitize_windows_filename(filename, fallback=fallback)
    base_real = os.path.realpath(base_dir)
    candidate = os.path.realpath(os.path.join(base_real, safe_name))
    if candidate != base_real and not candidate.startswith(base_real + os.sep):
        raise ValueError(f"Unsafe target path outside base directory: {filename!r}")
    return candidate


def safe_unique_path(base_dir: str, filename: str, overwrite: bool = False) -> str:
    """生成安全落盘路径；默认不静默覆盖已有文件，自动追加 ' (1)' 等序号。"""
    target = safe_join_under(base_dir, filename)
    if overwrite or not os.path.exists(target):
        return target
    stem, ext = os.path.splitext(os.path.basename(target))
    for i in range(1, 10000):
        candidate = safe_join_under(base_dir, f"{stem} ({i}){ext}")
        if not os.path.exists(candidate):
            return candidate
    return target


def atomic_write_json(path: str, data: Dict[str, Any]) -> None:
    """原子写入 JSON 配置（同目录临时文件 -> flush + fsync -> os.replace），防止崩溃截断。"""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp_path, path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """初始化结构化轮转日志（5 MB × 3 份）与全局主线程/后台线程异常捕获钩子。"""
    global _logging_initialized
    logger = logging.getLogger("airlink")
    with _logging_lock:
        if _logging_initialized:
            return logger
        logger.setLevel(level)
        log_file = os.path.join(get_logs_dir(), "airlink.log")
        try:
            handler = logging.handlers.RotatingFileHandler(
                log_file,
                maxBytes=5 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            handler.setFormatter(logging.Formatter(
                "%(asctime)s [%(levelname)s] [%(threadName)s] %(name)s: %(message)s"
            ))
            logger.addHandler(handler)
        except OSError:
            pass

        def _sys_excepthook(exc_type, exc_value, exc_tb):
            if issubclass(exc_type, KeyboardInterrupt):
                sys.__excepthook__(exc_type, exc_value, exc_tb)
                return
            logger.critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_tb))
            sys.__excepthook__(exc_type, exc_value, exc_tb)

        def _thread_excepthook(args):
            logger.error(
                "Unhandled thread exception in %s",
                getattr(args.thread, "name", "unknown"),
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )

        sys.excepthook = _sys_excepthook
        if hasattr(threading, "excepthook"):
            threading.excepthook = _thread_excepthook

        _logging_initialized = True
    return logger


def get_logger(name: Optional[str] = None) -> logging.Logger:
    return logging.getLogger(f"airlink.{name}" if name else "airlink")
