# AGENTS.md - AirLink Desktop Pro 开发者与 AI 协作规范

本文件专门为接手本工程的 **AI 编程助手（如 Claude Code, Cursor, Copilot, ChatGPT, Windsurf 等）** 与核心开发团队提供架构规范、设计准则与技术约束。

---

## 1. 项目核心设计规范与约束 (Strict Rules)

1. **严禁使用任何 Emoji**：
   - 全工程所有 UI 组件、按钮文本、对话框、提示信息、窗口标题与日志中**严禁出现 Emoji 表情**。
   - 所有图标必须使用 `qfluentwidgets` 内置的微软 Fluent 矢量图标体系（`FluentIcon` / `FIF`）或通过 `IconExtractor` 获取的 App 官方图标。
2. **UI 视觉规范 (Fluent 2 Mica)**：
   - 必须严格遵循微软 Windows 11 Fluent 2 设计规范。
   - 主窗体继承自 `FluentWindow`，利用 Windows 11 系统级 Mica 亚克力磨砂材质。
   - 所有卡片统一使用 `CardWidget`，严禁在主界面手写赛博朋克渐变、亮紫色或高光阴影。
   - 标题层级统一：主标题 `TitleLabel (22px)`，卡片标题 `SubtitleLabel (15px)`，全局副标题 `CaptionLabel (12px, rgba(255,255,255,0.6))`。
   - Switch 开关必须调用 `.setOnText("")` 和 `.setOffText("")`，保持纯粹胶囊样式。
3. **键盘输入与文本直投双模架构 (UHID Kernel Keyboard + Text Injection)**：
   - 默认采用 Scrcpy 官方首推的 `--keyboard=uhid` 物理内核键盘模拟模式，提供零延迟硬件级输入，配合手机端输入法（微信输入法、搜狗、Gboard 等）获得最稳定打字体验；偏好设置中保留 SDK 兼容模式可选。
   - 协同主页内置【快捷文本直投】卡片，使用电脑微软拼音/搜狗输入法打字，按回车直接通过 `ImeInjector` 毫秒级灌入手机当前聚焦的应用输入框。

---

## 2. 核心架构与目录职责

```
airlink-desktop/
├── main.py                     # 程序启动入口与打包 PATH 自动寻址
├── requirements.txt            # 核心 Python 依赖清单
├── installer.iss               # Inno Setup 独立安装包编译脚本
├── AirLinkPro.spec             # PyInstaller 编译配置文件 (已优化排除无关科学计算库)
├── core/
│   ├── adb_worker.py           # ADB 引擎、设备属性解析、网络延迟测算、双端口无线配对
│   ├── window_manager.py       # Scrcpy 会话生命周期管理、物理息屏与多窗口多开调度
│   ├── icon_extractor.py       # APK 高清官方图标自动提取与内存缓存池
│   ├── media_hub.py            # 截屏直存桌面、相册最近照片流转、屏幕旋转与电源控制
│   └── clipboard_sync.py       # 双向无感剪贴板同步后台服务 (QThread)
└── ui/
    ├── fluent_main_window.py   # Fluent 2 四栏式主窗口 (协同主页, 应用中心, 相册文件, 偏好设置)
    ├── fluent_pair_dialog.py   # Android 11+ 无线配对向导弹窗
    └── fluent_settings_dialog.py # 协同画质与高级特性偏好设置弹窗
```

---

## 3. 关键业务逻辑备忘

1. **Android 11+ 无线调试双端口机制**：
   - 手机在【使用配对码配对设备】弹窗显示的端口是**配对端口 (Pair Port)**。
   - 手机在【无线调试】主界面显示的端口是**服务连接端口 (Connect Port)**。
   - `AdbEngine.pair_and_connect` 在配对成功后会自动执行 `adb connect <IP>:<ConnectPort>`。
2. **小米 / 红米 MIUI / HyperOS 权限**：
   - 小米设备必须开启开发者选项中的【USB 调试 (安全设置)】（允许通过 USB 模拟点击），否则画面可流转但触控注入会被 MIUI 内核拦截。
3. **独立多窗口竖屏比例**：
   - 启动独立应用时，采用 `--new-display=720x1600/320 --start-app=+<pkg>`，保证应用以完美竖屏比例呈现。
