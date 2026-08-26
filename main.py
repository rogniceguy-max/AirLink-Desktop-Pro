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

    # 单实例互斥守护 彻底防止后台重复启动多个僵尸进程与通知轰炸
    server_name = "AirLink_Pro_Single_Instance_Server_V2"
    socket = QLocalSocket()
    socket.connectToServer(server_name)
    if socket.waitForConnected(400):
        print("AirLink Pro 已在运行中，静默退出重复实例。")
        sys.exit(0)

    server = QLocalServer()
    server.removeServer(server_name)
    server.listen(server_name)

    # Enable Fluent 2 Dark Theme
    setTheme(Theme.DARK)

    window = FluentMainWindow()
    window.show()

    ret = app.exec()
    server.close()
    sys.exit(ret)

if __name__ == "__main__":
    main()
