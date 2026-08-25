import sys
import os

# Dynamic Path setup for bundled / standalone deployment
if getattr(sys, 'frozen', False):
    base_dir = os.path.dirname(sys.executable)
    bin_dir = os.path.join(base_dir, 'bin')
    if os.path.exists(bin_dir):
        os.environ['PATH'] = bin_dir + os.pathsep + os.environ.get('PATH', '')
else:
    # Also check local bin directory if exists
    local_bin = os.path.join(os.path.dirname(__file__), 'bin')
    if os.path.exists(local_bin):
        os.environ['PATH'] = local_bin + os.pathsep + os.environ.get('PATH', '')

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
