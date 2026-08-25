from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout
from PyQt6.QtCore import Qt
from qfluentwidgets import (
    MessageBoxBase, SubtitleLabel, BodyLabel, CaptionLabel,
    ComboBox, SwitchButton, FluentIcon as FIF
)

class FluentSettingsDialog(MessageBoxBase):
    """ 偏好设置弹窗 (Fluent 风格) """
    def __init__(self, current_config: dict, parent=None):
        super().__init__(parent)
        self.config = current_config

        self.titleLabel = SubtitleLabel("协同偏好设置", self)
        self.viewLayout.addWidget(self.titleLabel)

        desc = CaptionLabel("根据您的网络环境与设备性能，微调画质、帧率与高级协同特性：", self)
        desc.setTextColor("#94a3b8", "#94a3b8")
        self.viewLayout.addWidget(desc)

        # Resolution
        self.viewLayout.addWidget(BodyLabel("副屏分辨率预设:", self))
        self.combo_res = ComboBox(self)
        self.combo_res.addItems(["720x1600/320 (推荐竖屏)", "1080x2400/400 (超清竖屏)", "1920x1080/400 (横屏平板)"])
        # Set current index
        for i in range(self.combo_res.count()):
            if current_config.get("new_display", "720x1600/320") in self.combo_res.itemText(i):
                self.combo_res.setCurrentIndex(i)
                break
        self.viewLayout.addWidget(self.combo_res)

        # Max FPS & Bitrate Row
        row = QHBoxLayout()
        row.setSpacing(12)

        f_box = QVBoxLayout()
        f_box.addWidget(BodyLabel("最大帧率:", self))
        self.combo_fps = ComboBox(self)
        self.combo_fps.addItems(["120 FPS (极速高刷)", "60 FPS (流畅推荐)", "30 FPS (省电模式)"])
        fps_val = str(current_config.get("max_fps", 60))
        for i in range(self.combo_fps.count()):
            if fps_val in self.combo_fps.itemText(i):
                self.combo_fps.setCurrentIndex(i)
                break
        f_box.addWidget(self.combo_fps)
        row.addLayout(f_box)

        b_box = QVBoxLayout()
        b_box.addWidget(BodyLabel("传输码率:", self))
        self.combo_bitrate = ComboBox(self)
        self.combo_bitrate.addItems(["24M (原画极客)", "16M (超清推荐)", "8M (低带宽)"])
        b_val = current_config.get("bitrate", "16M")
        for i in range(self.combo_bitrate.count()):
            if b_val in self.combo_bitrate.itemText(i):
                self.combo_bitrate.setCurrentIndex(i)
                break
        b_box.addWidget(self.combo_bitrate)
        row.addLayout(b_box)

        self.viewLayout.addLayout(row)

        # Switches Row
        sw_row = QHBoxLayout()
        sw_row.setSpacing(16)

        sw1_box = QHBoxLayout()
        sw1_box.addWidget(BodyLabel("保持常亮:", self))
        self.sw_stay_awake = SwitchButton(self)
        self.sw_stay_awake.setChecked(current_config.get("stay_awake", True))
        self.sw_stay_awake.setOnText("")
        self.sw_stay_awake.setOffText("")
        sw1_box.addWidget(self.sw_stay_awake)
        sw_row.addLayout(sw1_box)

        sw2_box = QHBoxLayout()
        sw2_box.addWidget(BodyLabel("声音回传:", self))
        self.sw_audio = SwitchButton(self)
        self.sw_audio.setChecked(current_config.get("audio", True))
        self.sw_audio.setOnText("")
        self.sw_audio.setOffText("")
        sw2_box.addWidget(self.sw_audio)
        sw_row.addLayout(sw2_box)

        sw3_box = QHBoxLayout()
        sw3_box.addWidget(BodyLabel("窗口置顶:", self))
        self.sw_top = SwitchButton(self)
        self.sw_top.setChecked(current_config.get("always_on_top", True))
        self.sw_top.setOnText("")
        self.sw_top.setOffText("")
        sw3_box.addWidget(self.sw_top)
        sw_row.addLayout(sw3_box)

        self.viewLayout.addLayout(sw_row)

        self.yesButton.setText("保存设置")
        self.cancelButton.setText("取消")
        self.widget.setMinimumWidth(460)

    def get_updated_config(self) -> dict:
        res_str = self.combo_res.currentText().split(" ")[0]
        fps = int(self.combo_fps.currentText().split(" ")[0])
        bitrate = self.combo_bitrate.currentText().split(" ")[0]

        return {
            "new_display": res_str,
            "max_fps": fps,
            "bitrate": bitrate,
            "stay_awake": self.sw_stay_awake.isChecked(),
            "audio": self.sw_audio.isChecked(),
            "always_on_top": self.sw_top.isChecked()
        }
