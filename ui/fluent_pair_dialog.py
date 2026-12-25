from typing import Optional, Tuple
from PyQt6.QtWidgets import QVBoxLayout, QHBoxLayout
from qfluentwidgets import (
    MessageBoxBase, SubtitleLabel, BodyLabel, CaptionLabel, LineEdit
)
from core.adb_worker import AdbEngine


class FluentPairDialog(MessageBoxBase):
    """Android 11+ 无线配对向导 (Fluent 风格)"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel("无线调试配对向导", self)
        self.viewLayout.addWidget(self.titleLabel)

        guide_text = (
            "1. 确保手机与电脑连接同一 Wi-Fi 局域网\n"
            "2. 手机打开【开发者选项】->【无线调试】->【使用配对码配对设备】\n"
            "3. 将手机弹窗信息及无线调试主界面端口填入下方："
        )
        self.guideLabel = CaptionLabel(guide_text, self)
        self.guideLabel.setTextColor("#94a3b8", "#94a3b8")
        self.viewLayout.addWidget(self.guideLabel)

        # IP Address
        self.viewLayout.addWidget(BodyLabel("手机 Wi-Fi IP 地址:", self))
        self.ipEdit = LineEdit(self)
        self.ipEdit.setPlaceholderText("例如: 192.168.31.204")
        self.ipEdit.setClearButtonEnabled(True)
        self.viewLayout.addWidget(self.ipEdit)

        # Ports Row
        port_row = QHBoxLayout()
        port_row.setSpacing(12)

        p_layout = QVBoxLayout()
        p_layout.addWidget(BodyLabel("配对弹窗端口:", self))
        self.pairPortEdit = LineEdit(self)
        self.pairPortEdit.setPlaceholderText("例如: 38475")
        p_layout.addWidget(self.pairPortEdit)
        port_row.addLayout(p_layout)

        c_layout = QVBoxLayout()
        c_layout.addWidget(BodyLabel("6 位配对码:", self))
        self.codeEdit = LineEdit(self)
        self.codeEdit.setPlaceholderText("例如: 849302")
        c_layout.addWidget(self.codeEdit)
        port_row.addLayout(c_layout)

        self.viewLayout.addLayout(port_row)

        # Connection Port
        self.viewLayout.addWidget(BodyLabel("无线调试主界面服务端口 (选填，留空将自动按局域网发现):", self))
        self.connectPortEdit = LineEdit(self)
        self.connectPortEdit.setPlaceholderText("例如: 41235")
        self.viewLayout.addWidget(self.connectPortEdit)

        self.yesButton.setText("一键配对并连接")
        self.cancelButton.setText("取消")

        self.widget.setMinimumWidth(440)

    def get_pair_params(self) -> Tuple[bool, Optional[Tuple[str, str, str, Optional[str]]], str]:
        """仅做输入校验，便于主窗口在后台线程异步执行无线配对，杜绝主线程阻塞"""
        ip = self.ipEdit.text().strip()
        pair_port = self.pairPortEdit.text().strip()
        code = self.codeEdit.text().strip()
        connect_port = self.connectPortEdit.text().strip() or None

        if not ip or not pair_port or not code:
            return False, None, "请完整填写 IP 地址、配对端口和 6 位配对码"
        return True, (ip, pair_port, code, connect_port), ""

    def validate_and_pair(self) -> Tuple[bool, str]:
        ok, params, err = self.get_pair_params()
        if not ok or params is None:
            return False, err
        return AdbEngine.pair_and_connect(*params)
