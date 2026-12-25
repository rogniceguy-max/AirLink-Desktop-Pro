"""
AirLink Pro V3 — 手机变电脑摄像头（无边框极简界面）。
- 采用与协同主页一致的 YouTube 式无边框布局（AmbientBackdropWidget + HairlineDivider + ChipBar）。
- 支持双模式切换：无边框取景窗（零额外依赖即用）与系统虚拟摄像头推流（直供会议/直播/浏览器）。
- 所有后台线程回调均经 Qt 信号安全切换回 GUI 主线程更新状态。
"""

from typing import List, Optional
from PyQt6.QtCore import Qt, pyqtSignal as Signal
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    InfoBar,
    InfoBarPosition,
    ScrollArea,
    SubtitleLabel,
    SwitchButton,
    TitleLabel,
)

from core.webcam_bridge import (
    CameraInfo,
    WebcamBridgeController,
    check_android_uvc_support,
    default_camera_presets,
    list_device_cameras,
    probe_virtual_cam_environment,
)
from ui.theme_tokens import AmbientBackdropWidget, ChipBar, HairlineDivider, TOKENS


class WebcamInterface(ScrollArea):
    """零手机端常驻 APK 的手机摄像头协同面板。"""

    _sig_state = Signal(bool, str)
    _sig_stats = Signal(str)
    _sig_error = Signal(str)

    _RESOLUTIONS = [
        ("1920x1080 全高清 1080p", "1920x1080"),
        ("1280x720 流畅 720p", "1280x720"),
        ("3840x2160 超清 4K", "3840x2160"),
        ("相机原生默认分辨率", "auto"),
    ]
    _ORIENTATIONS = [
        ("正常方向 0°", "0"),
        ("顺时针旋转 90°", "90"),
        ("旋转 180°", "180"),
        ("逆时针旋转 270°", "270"),
        ("水平镜像 (自拍视角)", "flip0"),
        ("水平镜像 + 旋转 90°", "flip90"),
    ]

    def __init__(self, main_win, parent=None):
        super().__init__(parent)
        self.main_win = main_win
        self.setObjectName("webcamInterface")
        self._device_id: str = ""
        self._mode: str = "preview"
        self._cameras: List[CameraInfo] = default_camera_presets()

        self.view = AmbientBackdropWidget(self)
        self.view.setObjectName("borderlessCanvas")
        self.setWidget(self.view)
        self.setWidgetResizable(True)
        self.enableTransparentBackground()

        self._sig_state.connect(self._on_bridge_state)
        self._sig_stats.connect(self._on_bridge_stats)
        self._sig_error.connect(self._on_bridge_error)

        self.bridge = WebcamBridgeController(
            on_state_changed=self._sig_state.emit,
            on_stats=self._sig_stats.emit,
            on_error=self._sig_error.emit,
        )

        self._build_ui()
        self._refresh_env_status()

    def _build_ui(self) -> None:
        self.layout = QVBoxLayout(self.view)
        self.layout.setContentsMargins(32, 24, 32, 24)
        self.layout.setSpacing(18)

        # Header
        header_box = QVBoxLayout()
        header_box.setSpacing(2)
        title = TitleLabel("手机摄像头", self.view)
        title.setStyleSheet(f"font-size: 22px; font-weight: 600; color: {TOKENS['text_primary']};")
        sub = CaptionLabel("零手机端常驻 APK · 将手机高清后置/前置镜头变成电脑无边框取景器或系统虚拟摄像头", self.view)
        sub.setStyleSheet(f"font-size: 12px; color: {TOKENS['text_secondary']};")
        header_box.addWidget(title)
        header_box.addWidget(sub)
        self.layout.addLayout(header_box)

        # Mode ChipBar
        mode_row = QHBoxLayout()
        mode_row.setSpacing(12)
        self.mode_chips = ChipBar(
            [
                ("无边框取景窗 (免驱动即用)", "preview"),
                ("系统虚拟摄像头 (会议/直播直连)", "virtual_cam"),
            ],
            self.view,
        )
        self.mode_chips.selection_changed.connect(self._on_mode_changed)
        mode_row.addWidget(self.mode_chips)
        mode_row.addStretch()

        self.lbl_live_badge = QLabel("未启动", self.view)
        self.lbl_live_badge.setStyleSheet(
            f"background-color: {TOKENS['bg_elevated_1']}; color: {TOKENS['text_secondary']};"
            "border-radius: 13px; padding: 4px 12px; font-size: 12px; font-weight: 600;"
        )
        mode_row.addWidget(self.lbl_live_badge)
        self.layout.addLayout(mode_row)

        self.layout.addWidget(HairlineDivider(self.view))

        # Camera Parameters Section (无边框表单区)
        form = QWidget(self.view)
        fl = QVBoxLayout(form)
        fl.setContentsMargins(0, 4, 0, 4)
        fl.setSpacing(14)
        fl.addWidget(SubtitleLabel("镜头与画面参数", form))

        # Camera Selector Row
        cam_row = QHBoxLayout()
        cam_row.addWidget(BodyLabel("选择手机镜头:", form))
        cam_row.addStretch()
        self.combo_camera = ComboBox(form)
        self.combo_camera.setFixedWidth(260)
        cam_row.addWidget(self.combo_camera)

        self.btn_probe_cams = QPushButton("重新检测镜头", form)
        self.btn_probe_cams.setProperty("airlinkCta", "ghost")
        self.btn_probe_cams.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_probe_cams.clicked.connect(self.refresh_cameras)
        cam_row.addWidget(self.btn_probe_cams)
        fl.addLayout(cam_row)

        # Resolution Row
        res_row = QHBoxLayout()
        res_row.addWidget(BodyLabel("采集分辨率:", form))
        res_row.addStretch()
        self.combo_res = ComboBox(form)
        for label, _val in self._RESOLUTIONS:
            self.combo_res.addItem(label)
        self.combo_res.setFixedWidth(260)
        res_row.addWidget(self.combo_res)
        fl.addLayout(res_row)

        # FPS Row
        fps_row = QHBoxLayout()
        fps_row.addWidget(BodyLabel("目标帧率:", form))
        fps_row.addStretch()
        self.combo_fps = ComboBox(form)
        self.combo_fps.addItems(["30 FPS 稳定推荐", "60 FPS 高帧率"])
        self.combo_fps.setFixedWidth(260)
        fps_row.addWidget(self.combo_fps)
        fl.addLayout(fps_row)

        # Orientation / Mirror Row
        ori_row = QHBoxLayout()
        ori_row.addWidget(BodyLabel("画面方向与镜像:", form))
        ori_row.addStretch()
        self.combo_ori = ComboBox(form)
        for label, _val in self._ORIENTATIONS:
            self.combo_ori.addItem(label)
        self.combo_ori.setFixedWidth(260)
        ori_row.addWidget(self.combo_ori)
        fl.addLayout(ori_row)

        # Mic Audio Row
        mic_row = QHBoxLayout()
        mic_row.addWidget(BodyLabel("同步手机麦克风声音 (仅取景窗模式):", form))
        mic_row.addStretch()
        self.sw_mic = SwitchButton(form)
        self.sw_mic.setChecked(False)
        self.sw_mic.setOnText("")
        self.sw_mic.setOffText("")
        mic_row.addWidget(self.sw_mic)
        fl.addLayout(mic_row)

        # Always on Top Row
        top_row = QHBoxLayout()
        top_row.addWidget(BodyLabel("取景窗始终置顶:", form))
        top_row.addStretch()
        self.sw_top = SwitchButton(form)
        self.sw_top.setChecked(True)
        self.sw_top.setOnText("")
        self.sw_top.setOffText("")
        top_row.addWidget(self.sw_top)
        fl.addLayout(top_row)

        self.layout.addWidget(form)
        self.layout.addWidget(HairlineDivider(self.view))

        # Action Bar
        act_row = QHBoxLayout()
        act_row.setSpacing(12)

        self.btn_toggle = QPushButton("启动手机摄像头", self.view)
        self.btn_toggle.setProperty("airlinkCta", "primary")
        self.btn_toggle.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.btn_toggle.setFixedHeight(38)
        self.btn_toggle.clicked.connect(self.toggle_webcam)
        act_row.addWidget(self.btn_toggle)

        self.lbl_stats = CaptionLabel("连接 Android 12+ 设备后可直接调用后置高清主摄", self.view)
        self.lbl_stats.setStyleSheet(f"color: {TOKENS['text_secondary']}; font-size: 12px;")
        act_row.addWidget(self.lbl_stats, 1)
        self.layout.addLayout(act_row)

        # Subtle Diagnostics Strip (无边框轻量状态条)
        diag = QWidget(self.view)
        diag.setObjectName("webcamDiagStrip")
        diag.setStyleSheet(
            f"QWidget#webcamDiagStrip {{ background-color: {TOKENS['bg_elevated_1']}; border: none; border-radius: 12px; }}"
        )
        dl = QVBoxLayout(diag)
        dl.setContentsMargins(16, 12, 16, 12)
        dl.setSpacing(6)

        self.lbl_vcam_env = CaptionLabel("", diag)
        self.lbl_vcam_env.setStyleSheet(f"color: {TOKENS['text_secondary']}; font-size: 12px; background: transparent;")
        self.lbl_vcam_env.setWordWrap(True)
        dl.addWidget(self.lbl_vcam_env)

        self.lbl_uvc_info = CaptionLabel("Android 14+ 原生 USB UVC 检测: 等待设备连接", diag)
        self.lbl_uvc_info.setStyleSheet(f"color: {TOKENS['text_muted']}; font-size: 12px; background: transparent;")
        self.lbl_uvc_info.setWordWrap(True)
        dl.addWidget(self.lbl_uvc_info)

        self.layout.addWidget(diag)
        self.layout.addStretch()

        self._populate_camera_combo(self._cameras)

    def _populate_camera_combo(self, cameras: List[CameraInfo]) -> None:
        self._cameras = cameras or default_camera_presets()
        self.combo_camera.clear()
        for cam in self._cameras:
            self.combo_camera.addItem(cam.display_name)

    def _refresh_env_status(self) -> None:
        env = probe_virtual_cam_environment()
        self.lbl_vcam_env.setText(f"系统虚拟摄像头环境: {env['summary']}")

    def _on_mode_changed(self, key: str) -> None:
        self._mode = key
        is_preview = key == "preview"
        self.sw_mic.setEnabled(is_preview)
        self.sw_top.setEnabled(is_preview)
        if not self.bridge.is_running:
            self.btn_toggle.setText("启动无边框取景窗" if is_preview else "启动系统虚拟摄像头")

    def update_device(self, device_id: str) -> None:
        if device_id == self._device_id:
            return
        self._device_id = device_id or ""
        if not self._device_id:
            self.stop_webcam()
            self._populate_camera_combo(default_camera_presets())
            self.lbl_uvc_info.setText("Android 14+ 原生 USB UVC 检测: 未连接设备")
            self.btn_toggle.setEnabled(False)
            return

        self.btn_toggle.setEnabled(True)
        self.refresh_cameras()
        self._check_uvc_async()

    def refresh_cameras(self) -> None:
        if not self._device_id:
            return
        dev_id = self._device_id
        self.lbl_stats.setText("正在枚举手机摄像头列表...")

        def _done(ok: bool, res):
            if ok and isinstance(res, tuple):
                cams, msg = res
                self._populate_camera_combo(cams)
                self.lbl_stats.setText(msg)
            else:
                self.lbl_stats.setText("镜头检测完成，已加载默认前后置镜头")

        self.main_win._run_async(lambda: list_device_cameras(dev_id), _done)

    def _check_uvc_async(self) -> None:
        if not self._device_id:
            return
        dev_id = self._device_id

        def _done(ok: bool, res):
            if ok and isinstance(res, dict):
                self.lbl_uvc_info.setText(f"Android 14+ 原生 USB UVC 检测: {res.get('summary', '')}")

        self.main_win._run_async(lambda: check_android_uvc_support(dev_id), _done)

    def _selected_camera_id(self) -> str:
        idx = self.combo_camera.currentIndex()
        if 0 <= idx < len(self._cameras):
            return self._cameras[idx].camera_id
        return "back"

    def _selected_resolution(self) -> str:
        idx = self.combo_res.currentIndex()
        if 0 <= idx < len(self._RESOLUTIONS):
            return self._RESOLUTIONS[idx][1]
        return "1920x1080"

    def _selected_fps(self) -> int:
        return 60 if "60" in self.combo_fps.currentText() else 30

    def _selected_orientation(self) -> str:
        idx = self.combo_ori.currentIndex()
        if 0 <= idx < len(self._ORIENTATIONS):
            return self._ORIENTATIONS[idx][1]
        return "0"

    def toggle_webcam(self) -> None:
        if self.bridge.is_running:
            self.stop_webcam()
            return
        if not self._device_id:
            InfoBar.warning("提示", "请先连接一台 Android 设备", parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=2500)
            return

        cam_id = self._selected_camera_id()
        res = self._selected_resolution()
        fps = self._selected_fps()
        ori = self._selected_orientation()
        cfg = self.main_win.settings_interface.get_config()

        if self._mode == "preview":
            ok, msg = self.bridge.start_preview(
                device_id=self._device_id,
                camera_id=cam_id,
                camera_size=res,
                camera_fps=fps,
                orientation=ori,
                mic_audio=self.sw_mic.isChecked(),
                borderless=cfg.get("borderless_mirror", True),
                always_on_top=self.sw_top.isChecked(),
            )
        else:
            ok, msg = self.bridge.start_virtual_camera(
                device_id=self._device_id,
                camera_id=cam_id,
                camera_size=res,
                camera_fps=fps,
                orientation=ori,
            )

        if ok:
            InfoBar.success("手机摄像头", msg, parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=3000)
        else:
            InfoBar.warning("无法启动", msg, parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=4500)

    def stop_webcam(self) -> None:
        self.bridge.stop()

    def _on_bridge_state(self, running: bool, label: str) -> None:
        self.lbl_live_badge.setText(label)
        if running:
            self.lbl_live_badge.setStyleSheet(
                f"background-color: rgba(34, 197, 94, 0.18); color: {TOKENS['dot_online']};"
                "border-radius: 13px; padding: 4px 12px; font-size: 12px; font-weight: 600;"
            )
            self.btn_toggle.setText("停止手机摄像头")
        else:
            self.lbl_live_badge.setStyleSheet(
                f"background-color: {TOKENS['bg_elevated_1']}; color: {TOKENS['text_secondary']};"
                "border-radius: 13px; padding: 4px 12px; font-size: 12px; font-weight: 600;"
            )
            self.btn_toggle.setText("启动无边框取景窗" if self._mode == "preview" else "启动系统虚拟摄像头")

    def _on_bridge_stats(self, text: str) -> None:
        self.lbl_stats.setText(text)

    def _on_bridge_error(self, msg: str) -> None:
        self.lbl_stats.setText(f"状态异常: {msg}")
        InfoBar.error("摄像头推流中断", msg, parent=self.main_win, position=InfoBarPosition.TOP_RIGHT, duration=4500)
