from core.qt_compat import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QMessageBox, QFrame, Qt
)
from core.adb_worker import AdbEngine

class PairDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Android 11+ 无线调试配对与连接向导")
        self.setFixedSize(500, 440)
        self.setStyleSheet("""
            QDialog {
                background-color: #141624;
                color: #e2e8f0;
            }
            QLabel {
                color: #cbd5e1;
                font-size: 12px;
            }
            QLineEdit {
                background-color: #1c2035;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 8px 12px;
                color: #ffffff;
                font-size: 12px;
            }
            QLineEdit:focus {
                border-color: #6366f1;
            }
            QPushButton {
                border-radius: 8px;
                padding: 8px 16px;
                font-size: 13px;
                font-weight: bold;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(12)

        title = QLabel("📶 Android 11+ 无线配对与连接")
        title.setStyleSheet("font-size: 15px; font-weight: bold; color: #ffffff;")
        layout.addWidget(title)

        guide = QLabel(
            "📌 <strong>手机端查看路径：</strong><br>"
            "1. 手机连接到与电脑<strong>同一个 Wi-Fi</strong>。<br>"
            "2. 打开【开发者选项】->【无线调试】（确保已开启）。<br>"
            "3. 点击<strong>【使用配对码配对设备】</strong>，将弹出的信息填入下方："
        )
        guide.setTextFormat(Qt.TextFormat.RichText)
        guide.setStyleSheet("color: #94a3b8; font-size: 11px; line-height: 1.4; background: #1b1f33; padding: 10px; border-radius: 8px; border: 1px solid #282f4d;")
        layout.addWidget(guide)

        # IP
        layout.addWidget(QLabel("1. 手机 Wi-Fi IP 地址:"))
        self.ip_edit = QLineEdit()
        self.ip_edit.setPlaceholderText("例如: 192.168.31.204")
        layout.addWidget(self.ip_edit)

        # Pairing Port & Code
        row = QHBoxLayout()
        row.setSpacing(12)

        p_box = QVBoxLayout()
        p_box.addWidget(QLabel("2. 弹窗配对端口 (Pair Port):"))
        self.port_edit = QLineEdit()
        self.port_edit.setPlaceholderText("例如: 38475")
        p_box.addWidget(self.port_edit)
        row.addLayout(p_box)

        c_box = QVBoxLayout()
        c_box.addWidget(QLabel("3. 6 位配对码 (Code):"))
        self.code_edit = QLineEdit()
        self.code_edit.setPlaceholderText("例如: 849302")
        c_box.addWidget(self.code_edit)
        row.addLayout(c_box)

        layout.addLayout(row)

        # Connection Port (From main Wireless Debugging page)
        layout.addWidget(QLabel("4. 【无线调试】主界面的服务端口 (选填，用于配对后秒连):"))
        self.connect_port_edit = QLineEdit()
        self.connect_port_edit.setPlaceholderText("例如: 41235 (在手机无线调试主界面 IP 地址冒号后面的 5 位数字)")
        layout.addWidget(self.connect_port_edit)

        layout.addStretch()

        # Buttons
        btn_layout = QHBoxLayout()
        btn_cancel = QPushButton("取消")
        btn_cancel.setStyleSheet("background-color: #334155; color: #cbd5e1;")
        btn_cancel.clicked.connect(self.reject)

        self.btn_pair = QPushButton("一键配对并连接")
        self.btn_pair.setStyleSheet("background-color: #6366f1; color: #ffffff;")
        self.btn_pair.clicked.connect(self.do_pair)

        btn_layout.addStretch()
        btn_layout.addWidget(btn_cancel)
        btn_layout.addWidget(self.btn_pair)
        layout.addLayout(btn_layout)

    def do_pair(self):
        ip = self.ip_edit.text().strip()
        pair_port = self.port_edit.text().strip()
        code = self.code_edit.text().strip()
        connect_port = self.connect_port_edit.text().strip() or None

        if not ip or not pair_port or not code:
            QMessageBox.warning(self, "提示", "请完整填写 IP 地址、配对端口和 6 位配对码")
            return

        self.btn_pair.setEnabled(False)
        self.btn_pair.setText("正在配对与连接...")

        success, msg = AdbEngine.pair_and_connect(ip, pair_port, code, connect_port)
        self.btn_pair.setEnabled(True)
        self.btn_pair.setText("一键配对并连接")

        if success:
            QMessageBox.information(self, "结果", msg)
            self.accept()
        else:
            QMessageBox.critical(self, "配对失败", msg)
