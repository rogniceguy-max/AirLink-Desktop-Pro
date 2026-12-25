"""
2FA / 短信验证码自动识别与 60 秒安全自动焚毁剪贴板守护模块。
- 零手机端常驻 APK，直接复用 NotificationWorker 的通知正文流。
- 识别 Android 15+ 敏感通知脱敏文案，提示用户原因而非静默失效。
- 写入 Windows 剪贴板时附加隐私排除标记，避免进入系统剪贴板历史或回环同步至手机，并在 60 秒后校验摘要自动清除。
"""

import hashlib
import re
import threading
from typing import Callable, Optional


# 触发验证码提取的上下文关键词（中英文常见短信/验证器/银行/登录提示）
_OTP_CONTEXT_RE = re.compile(
    r"(?:"
    r"验证码|校验码|动态码|安全码|口令|认证码|登录码|确认码|短信码|一次性密码|"
    r"verification\s*code|security\s*code|login\s*code|auth(?:entication)?\s*code|"
    r"passcode|one[-\s]?time\s*(?:password|code|pin)|\botp\b|\b2fa\b|\bpin\b|"
    r"confirm(?:ation)?\s*code|sign[-\s]?in\s*code"
    r")",
    re.IGNORECASE,
)

# 紧跟关键词的验证码（支持 4-8 位纯数字，或带连接符的 3-3 格式如 123-456）
_OTP_AFTER_KEYWORD_RE = re.compile(
    r"(?:"
    r"验证码|校验码|动态码|安全码|认证码|登录码|确认码|口令|"
    r"verification\s*code|security\s*code|login\s*code|auth(?:entication)?\s*code|"
    r"passcode|one[-\s]?time\s*(?:password|code|pin)|\botp\b|\bpin\b|code"
    r")"
    r"[\s:：为是\-\(（【\[]*"
    r"(?:is[\s:]+)?"
    r"(\d{4,8}|\d{3}[-\s]\d{3})"
    r"(?!\d)",
    re.IGNORECASE,
)

# 验证码出现在关键词之前（例如 "849201 是您的登录验证码"）
_OTP_BEFORE_KEYWORD_RE = re.compile(
    r"(?<!\d)(\d{4,8})(?!\d)\s*(?:是|为|is)\s*(?:您的|你的|your)?\s*"
    r"(?:登录|注册|安全|动态|短信|一次性)?(?:验证码|校验码|动态码|安全码|verification\s*code|code|otp)",
    re.IGNORECASE,
)

# 兜底独立 4-8 位数字（仅在整段文本已确认包含验证码上下文时使用）
_OTP_STANDALONE_RE = re.compile(r"(?<!\d)(\d{4,8})(?!\d)")

# 明显不是验证码的干扰模式（年份、金额、日期、手机号片段）
_DATE_OR_MONEY_RE = re.compile(
    r"(?:20[2-3]\d[-/年]\d{1,2}|[¥￥$€]\s*\d+|\d+\.\d+|\d+\s*(?:元|美元|分钟|秒|小时|天))"
)

# Android 15+ 敏感通知自动隐藏/脱敏文案
_REDACTED_OTP_PATTERNS = (
    "sensitive notification content hidden",
    "notification content hidden",
    "敏感通知内容已隐藏",
    "已隐藏敏感通知内容",
    "敏感内容已隐藏",
    "内容已隐藏",
)


def is_redacted_otp_notification(title: str, text: str) -> bool:
    """判断通知是否被 Android 15+ 系统敏感通知保护机制脱敏隐藏。"""
    combined = f"{title or ''} {text or ''}".strip().lower()
    if not combined:
        return False
    return any(p in combined for p in _REDACTED_OTP_PATTERNS)


def _normalize_code(raw: str) -> str:
    return re.sub(r"[-\s]+", "", raw or "").strip()


def extract_otp(title: str, text: str, pkg: str = "") -> Optional[str]:
    """
    从通知标题与正文中提取 4-8 位数字验证码。
    无验证码上下文时返回 None，避免把订单号/手机号/金额误判为验证码。
    """
    combined = f"{title or ''} {text or ''}".strip()
    if not combined or is_redacted_otp_notification(title, text):
        return None

    if not _OTP_CONTEXT_RE.search(combined):
        return None

    m = _OTP_AFTER_KEYWORD_RE.search(combined)
    if m:
        code = _normalize_code(m.group(1))
        if 4 <= len(code) <= 8:
            return code

    m = _OTP_BEFORE_KEYWORD_RE.search(combined)
    if m:
        code = _normalize_code(m.group(1))
        if 4 <= len(code) <= 8:
            return code

    # 清洗明显日期/金额后再找首个独立 4-8 位数字
    cleaned = _DATE_OR_MONEY_RE.sub(" ", combined)
    for cand in _OTP_STANDALONE_RE.findall(cleaned):
        # 过滤纯年份（如 2025/2026）
        if len(cand) == 4 and cand.startswith(("19", "20")):
            continue
        return cand
    return None


def _hash_secret(text: str) -> str:
    return hashlib.blake2b(text.encode("utf-8", errors="ignore"), digest_size=16).hexdigest()


class OtpClipboardGuard:
    """
    验证码剪贴板安全写入与定时焚毁控制器。
    - 仅当到期时剪贴板内容仍与本次验证码一致才执行清空，绝不误删用户期间复制的其他内容。
    - 支持传入自定义 read/write/clear 回调，便于 GUI 主线程调用与无头单元测试。
    """

    def __init__(
        self,
        ttl_seconds: float = 60.0,
        read_fn: Optional[Callable[[], str]] = None,
        write_fn: Optional[Callable[[str], None]] = None,
        clear_fn: Optional[Callable[[], None]] = None,
        on_wiped: Optional[Callable[[], None]] = None,
        dispatch_fn: Optional[Callable[[Callable[[], None]], None]] = None,
    ):
        self.ttl_seconds = max(0.05, float(ttl_seconds))
        self._read_fn = read_fn
        self._write_fn = write_fn
        self._clear_fn = clear_fn
        self._on_wiped = on_wiped
        self._dispatch_fn = dispatch_fn
        self._lock = threading.Lock()
        self._active_hash: str = ""
        self._timer: Optional[threading.Timer] = None

    def copy_otp(self, code: str) -> bool:
        """写入验证码并启动倒计时自动清除。"""
        clean = (code or "").strip()
        if not clean:
            return False
        digest = _hash_secret(clean)
        try:
            if self._write_fn is not None:
                self._write_fn(clean)
            else:
                self._qt_write_private(clean)
        except Exception:
            return False

        with self._lock:
            self._active_hash = digest
            if self._timer is not None:
                self._timer.cancel()
            timer = threading.Timer(self.ttl_seconds, self._wipe_if_unchanged, args=(digest,))
            timer.daemon = True
            self._timer = timer
            timer.start()
        return True

    def cancel(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._active_hash = ""

    def _wipe_if_unchanged(self, expected_hash: str) -> None:
        with self._lock:
            if self._active_hash != expected_hash:
                return
            self._active_hash = ""
            self._timer = None

        def _do_wipe():
            try:
                current = self._read_fn() if self._read_fn is not None else self._qt_read_text()
                if current and _hash_secret(current.strip()) == expected_hash:
                    if self._clear_fn is not None:
                        self._clear_fn()
                    else:
                        self._qt_clear()
                    if self._on_wiped is not None:
                        self._on_wiped()
            except Exception:
                pass

        if self._dispatch_fn is not None:
            try:
                self._dispatch_fn(_do_wipe)
                return
            except Exception:
                pass
        _do_wipe()

    @staticmethod
    def _qt_write_private(text: str) -> None:
        """写入 Qt 剪贴板并标记 Windows 隐私排除格式，防止进入剪贴板历史或回环同步。"""
        from PyQt6.QtCore import QByteArray, QMimeData
        from PyQt6.QtWidgets import QApplication

        clip = QApplication.clipboard()
        if not clip:
            return
        mime = QMimeData()
        mime.setText(text)
        zero_dword = QByteArray(b"\x00\x00\x00\x00")
        mime.setData("ExcludeClipboardContentFromMonitorProcessing", zero_dword)
        mime.setData("CanIncludeInClipboardHistory", zero_dword)
        mime.setData("CanUploadToCloudClipboard", zero_dword)
        clip.setMimeData(mime)

    @staticmethod
    def _qt_read_text() -> str:
        from PyQt6.QtWidgets import QApplication

        clip = QApplication.clipboard()
        return clip.text() if clip else ""

    @staticmethod
    def _qt_clear() -> None:
        from PyQt6.QtWidgets import QApplication

        clip = QApplication.clipboard()
        if clip:
            clip.clear()
