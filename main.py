import sys
import os

# Safe PATH setup without overriding Qt multimedia DLLs
local_bin = os.path.join(os.path.dirname(__file__), 'bin')
if os.path.exists(local_bin) and local_bin not in os.environ.get('PATH', ''):
    os.environ['PATH'] = os.environ.get('PATH', '') + os.pathsep + local_bin

from PyQt6.QtWidgets import QApplication
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from qfluentwidgets import setTheme, Theme
from ui.fluent_main_window import FluentMainWindow

def main():
    app = QApplication(sys.argv)
    app.setApplicationName("AirLink Pro")
    app.setOrganizationName("AirLink")

    # 单实例互斥与前台唤醒守护
    server_name = "AirLink_Pro_Single_Instance_Server_V2"
    socket = QLocalSocket()
    socket.connectToServer(server_name)
    if socket.waitForConnected(200):
        # 向已有前台实例发送唤醒指令并退出当前重复进程
        socket.write(b"ACTIVATE\n")
        socket.flush()
        socket.waitForBytesWritten(200)
        socket.disconnectFromServer()
        sys.exit(0)

    server = QLocalServer()
    server.removeServer(server_name)
    server.listen(server_name)

    # Enable Fluent 2 Dark Theme
    setTheme(Theme.DARK)

    window = FluentMainWindow()
    window.show()

    def on_new_connection():
        conn = server.nextPendingConnection()
        if conn:
            window.showNormal()
            window.raise_()
            window.activateWindow()
            conn.close()

    server.newConnection.connect(on_new_connection)

    ret = app.exec()
    server.close()
    sys.exit(ret)

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        import ctypes
        err = traceback.format_exc()
        try:
            with open(os.path.join(os.path.dirname(__file__), "crash.log"), "w", encoding="utf-8") as f:
                f.write(err)
        except Exception:
            pass
        ctypes.windll.user32.MessageBoxW(0, f"AirLink Pro 启动异常:\n\n{err}", "AirLink Pro", 0x10)
