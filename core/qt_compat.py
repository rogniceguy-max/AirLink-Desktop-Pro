try:
    from PyQt6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
        QPushButton, QListWidget, QListWidgetItem, QLineEdit, QComboBox,
        QCheckBox, QScrollArea, QGridLayout, QFrame, QMessageBox, QTextEdit,
        QSplitter, QDialog
    )
    from PyQt6.QtCore import Qt, QSize, QThread, pyqtSignal as Signal, QObject
    from PyQt6.QtGui import QFont, QIcon, QColor, QDragEnterEvent, QDropEvent
    QT_LIB = "PyQt6"
except ImportError:
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
        QPushButton, QListWidget, QListWidgetItem, QLineEdit, QComboBox,
        QCheckBox, QScrollArea, QGridLayout, QFrame, QMessageBox, QTextEdit,
        QSplitter, QDialog
    )
    from PySide6.QtCore import Qt, QSize, QThread, Signal, QObject
    from PySide6.QtGui import QFont, QIcon, QColor, QDragEnterEvent, QDropEvent
    QT_LIB = "PySide6"
