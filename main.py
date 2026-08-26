import sys
import os

# Safe PATH setup without overriding Qt multimedia DLLs
local_bin = os.path.join(os.path.dirname(__file__), 'bin')
if os.path.exists(local_bin) and local_bin not in os.environ.get('PATH', ''):
    os.environ['PATH'] = os.environ.get('PATH', '') + os.pathsep + local_bin


from PyQt6.QtWidgets import QApplication
from qfluentwidgets import setTheme, Theme
from ui.fluent_main_window import FluentMainWindow

def main():
    app = QApplication(sys.argv)
    app.setApplicationName("AirLink Pro")
    app.setOrganizationName("AirLink")
    
    # Enable Fluent 2 Dark Theme
    setTheme(Theme.DARK)

    window = FluentMainWindow()
    window.show()

    sys.exit(app.exec())

if __name__ == "__main__":
    main()
