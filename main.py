import ctypes
import os
import sys

# Safe PATH setup without overriding Qt multimedia DLLs
local_bin = os.path.join(os.path.dirname(__file__), "bin")
if os.path.exists(local_bin) and local_bin not in os.environ.get("PATH", ""):
    os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + local_bin

from core.app_paths import APP_AUMID, APP_DISPLAY_NAME, get_logs_dir, setup_logging, get_logger

_log = setup_logging()

# Windows 任务栏分组与原生 Toast 身份标识（必须在创建 QApplication 前调用）
if sys.platform == "win32":
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_AUMID)
    except Exception:
        pass

from PyQt6.QtCore import QtMsgType, qInstallMessageHandler
from PyQt6.QtWidgets import QApplication
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from qfluentwidgets import setTheme, Theme
from ui.fluent_main_window import FluentMainWindow

_qt_log = get_logger("qt")


def _qt_message_handler(msg_type, _context, message):
    if msg_type == QtMsgType.QtCriticalMsg or msg_type == QtMsgType.QtFatalMsg:
        _qt_log.error("%s", message)
    elif msg_type == QtMsgType.QtWarningMsg:
        _qt_log.warning("%s", message)
    else:
        _qt_log.debug("%s", message)


def _acquire_win32_mutex(name: str):
    """在 Windows 上用内核命名互斥体做权威单实例锁，防止 QLocalServer 竞态抢占。"""
    if sys.platform != "win32":
        return None, True
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.CreateMutexW(None, False, name)
        ERROR_ALREADY_EXISTS = 183
        if handle and ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return None, False
        return handle, True
    except Exception:
        return None, True


def main():
    qInstallMessageHandler(_qt_message_handler)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_DISPLAY_NAME)
    app.setOrganizationName("AirLink")

    server_name = "AirLink_Pro_Single_Instance_Server_V2"
    mutex_handle, is_primary = _acquire_win32_mutex("Local\\AirLinkPro_SingleInstance_V2")

    # 若已有实例运行（互斥体已存在或本地唤醒通道连通），唤醒前台实例并退出
    probe = QLocalSocket()
    probe.connectToServer(server_name)
    if not is_primary or probe.waitForConnected(200):
        if probe.state() == QLocalSocket.LocalSocketState.ConnectedState:
            probe.write(b"ACTIVATE\n")
            probe.flush()
            probe.waitForBytesWritten(200)
            probe.disconnectFromServer()
        sys.exit(0)

    server = QLocalServer()
    server.removeServer(server_name)
    server.listen(server_name)

    setTheme(Theme.DARK)

    window = FluentMainWindow()
    window.show()

    def on_new_connection():
        conn = server.nextPendingConnection()
        if conn:
            try:
                conn.waitForReadyRead(100)
                _ = conn.readAll()
            except Exception:
                pass
            window.restore_from_tray()
            conn.close()

    server.newConnection.connect(on_new_connection)

    ret = app.exec()
    server.close()
    if mutex_handle and sys.platform == "win32":
        try:
            ctypes.windll.kernel32.CloseHandle(mutex_handle)
        except Exception:
            pass
    sys.exit(ret)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        err = traceback.format_exc()
        _log.critical("Startup fatal exception:\n%s", err)
        try:
            crash_file = os.path.join(get_logs_dir(), "crash.log")
            with open(crash_file, "w", encoding="utf-8") as f:
                f.write(err)
        except Exception:
            pass
        if sys.platform == "win32":
            try:
                ctypes.windll.user32.MessageBoxW(0, f"AirLink Pro 启动异常:\n\n{err}", APP_DISPLAY_NAME, 0x10)
            except Exception:
                pass
