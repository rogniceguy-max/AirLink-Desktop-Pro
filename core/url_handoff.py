"""
URL 双向瞬移（网页接力）模块：
- 严格校验 http/https 协议与控制字符，杜绝 Shell 命令注入或 file:// 协议滥用。
- PC -> 手机：零常驻 APK，通过 ADB `am start --user 0 -a android.intent.action.VIEW -d <url>` 直达默认浏览器。
- 手机 -> PC：校验后通过系统默认浏览器打开。
"""

import re
import shlex
import webbrowser
from typing import Optional, Tuple
from urllib.parse import urlparse

from core.adb_protocol import default_adb


_MAX_URL_LEN = 2048
_URL_TOKEN_RE = re.compile(r"https?://[^\s<>\"'`\x00-\x1f\x7f]+", re.IGNORECASE)
_SAFE_PKG_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_TRAILING_PUNCT = ".,;:!?)]}>\"'。，；：！？）】》"


def extract_safe_url(text: str) -> Optional[str]:
    """
    从纯链接或简短文本中提取合法的 http/https URL。
    拒绝控制字符、过长字符串、非 http(s) 协议或缺少主机的 URL。
    """
    raw = (text or "").strip()
    if not raw or len(raw) > _MAX_URL_LEN * 2:
        return None
    if any(ord(ch) < 32 and ch not in ("\r", "\n", "\t") for ch in raw):
        return None

    m = _URL_TOKEN_RE.search(raw)
    if not m:
        return None
    candidate = m.group(0).rstrip(_TRAILING_PUNCT)
    if not candidate or len(candidate) > _MAX_URL_LEN:
        return None

    try:
        parsed = urlparse(candidate)
    except Exception:
        return None
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    if not parsed.netloc or "." not in parsed.netloc and parsed.hostname not in ("localhost",):
        return None
    return candidate


def is_pure_url(text: str) -> bool:
    """判断整段文本本身是否就是一个干净的单个 URL（用于剪贴板无感提示，避免长文章误弹）。"""
    raw = (text or "").strip()
    if not raw or "\n" in raw or "\r" in raw or " " in raw:
        return False
    extracted = extract_safe_url(raw)
    return extracted is not None and extracted == raw.rstrip(_TRAILING_PUNCT)


def push_url_to_phone(device_id: str, url: str, package: str = "") -> Tuple[bool, str]:
    """将安全校验后的链接直接推送至手机浏览器打开。"""
    if not device_id:
        return False, "未检测到已连接设备"
    safe_url = extract_safe_url(url)
    if not safe_url:
        return False, "请输入有效的 http 或 https 链接"

    cmd = f"am start --user 0 -a android.intent.action.VIEW -d {shlex.quote(safe_url)}"
    if package and _SAFE_PKG_RE.match(package):
        cmd += f" -p {shlex.quote(package)}"

    try:
        out = default_adb.shell(device_id, cmd, timeout=6.0)
        if "Error:" in out or "Exception" in out:
            return False, f"手机打开链接失败: {out.strip()[:120]}"
        return True, f"已在手机浏览器打开链接"
    except Exception as e:
        return False, f"推送链接失败: {e}"


def open_url_on_pc(url: str) -> bool:
    """校验安全后在电脑默认浏览器中打开链接。"""
    safe_url = extract_safe_url(url)
    if not safe_url:
        return False
    try:
        return bool(webbrowser.open(safe_url))
    except Exception:
        return False
