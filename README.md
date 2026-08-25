# AirLink Desktop Pro

<div align="center">

**企业级跨设备无线息屏协同与独立多窗口系统**

[![Windows](https://img.shields.io/badge/Platform-Windows%2010%20%7C%2011-0078d4?logo=windows&logoColor=white)](https://github.com/rogniceguy-max/AirLink-Desktop-Pro)
[![Python](https://img.shields.io/badge/Python-3.10%2B-blue?logo=python&logoColor=white)](https://www.python.org/)
[![PyQt6](https://img.shields.io/badge/GUI-PyQt6%20%2B%20Fluent%202-41cd52?logo=qt&logoColor=white)](https://qfluentwidgets.com/)
[![Scrcpy](https://img.shields.io/badge/Core-Scrcpy%20v4.1%20Direct3D11-orange)](https://github.com/Genymobile/scrcpy)
[![License](https://img.shields.io/badge/License-MIT-purple)](LICENSE)

*专为 Windows 打造的下一代跨屏协同旗舰体验，物理息屏、120FPS 超低延迟、独立多窗口应用多开、Windows 输入法汉字直通。*

</div>

---

## 🌟 核心特性与亮点

### 1. 🖥️ 主屏物理息屏协同 (GPU Direct3D 11 硬件硬解)
* **手机物理屏幕彻底熄灭**：协同过程中手机屏幕断电黑屏，防窥、不发热、极度省电。
* **120 FPS 极速高刷**：Direct3D 11 GPU 硬件硬解渲染，端到端延迟低至 **20~40ms**。
* **系统级 Windows 输入法汉字直通**：在协同窗口中点击输入框，**直接使用电脑键盘上的 Windows 微软拼音/搜狗输入法打字，候选框正常显示，空格/回车汉字直接上屏**，体验与 Windows 原生软件 100% 一致！

### 2. 📱 独立多窗口应用多开 (Multi-App Multi-Window)
* **在 Windows 桌面上独立运行手机 App**：点击任意 App 卡片，即刻在桌面以独立专属竖屏窗口形式启动（如单独开微信聊天、小红书、哔哩哔哩）。
* **自动提取官方真实高清图标**：内置图标提取引擎，自动从 APK 提取并缓存各应用高清图标。

### 3. ⚡ 小米级跨端流转与快捷控制
* **截屏秒存桌面**：点击一键截屏，直接在 Windows 桌面生成高清截图文件。
* **手机相册最近照片即时流转**：自动展示手机最近拍摄的照片与截图，点击任意一张直接秒速拉取保存至 Windows 桌面。
* **双向无感剪贴板**：电脑复制文字，手机直接可贴；手机复制，电脑即刻可用。
* **全局全窗口拖拽互传**：电脑上的任意文件或 APK 安装包，随手甩进客户端窗口即可极速推送到手机 `/sdcard/Download/`。

### 4. 🎨 100% 纯正微软 Fluent 2 Mica 视觉
* 沉浸式 Mica 亚克力磨砂质感窗口，与 Windows 11 系统完美融合。
* 严谨统一的 Design Tokens（22px 主标题、15px 卡片标题、12px 柔和副标题、30px 状态胶囊）。
* 严禁并彻底剔除任何 Emoji 表情，全量采用微软矢量图标（FluentIcon）。

---

## 📂 项目结构

```
AirLink-Desktop-Pro/
├── main.py                     # 程序启动入口与打包环境 PATH 自动寻址
├── requirements.txt            # Python 依赖清单
├── installer.iss               # Inno Setup 独立安装包生成脚本
├── AirLinkPro.spec             # PyInstaller 编译配置文件
├── AGENTS.md                   # 开发者与 AI 协作规范指引
├── app_icon.ico                # 应用程序高清图标
├── bin/                        # 内置 Scrcpy 4.1、ADB 1.0.41 及 Direct3D DLL 依赖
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

## 🚀 快速上手与运行

### 方式一：直接运行源码

1. **克隆本仓库**：
   ```bash
   git clone https://github.com/rogniceguy-max/AirLink-Desktop-Pro.git
   cd AirLink-Desktop-Pro
   ```

2. **安装依赖**：
   ```bash
   pip install -r requirements.txt
   ```

3. **启动应用程序**：
   ```bash
   python main.py
   ```

### 方式二：编译为独立 Windows 安装包 (`.exe`)

1. **使用 PyInstaller 编译为可执行目录**：
   ```bash
   pyinstaller --noconfirm AirLinkPro.spec
   ```

2. **使用 Inno Setup 编译安装向导**：
   ```bash
   ISCC.exe installer.iss
   ```
   *编译产物将输出在 `dist/installer/AirLink_Pro_Setup_v1.0.0.exe`，安装包大小仅约 44MB，内置完整 Scrcpy 与运行时，在任何全新 Windows 电脑上均可一键安装使用。*

---

## 📱 安卓设备连接指南

### 1. 开启手机开发者权限
* 进入手机【设置】->【关于手机】-> 连续点击【版本号】7 次开启开发者模式。
* 进入【开发者选项】：
  * 开启 **【USB 调试】**
  * （小米/红米 MIUI/HyperOS 必开）：开启 **【USB 调试 (安全设置)】**（允许通过 USB 模拟点击）

### 2. 无线连接（推荐）
1. 确保手机与电脑处于**同一 Wi-Fi 局域网**。
2. 手机进入【开发者选项】->【无线调试】->【使用配对码配对设备】。
3. 点击客户端右上角 **【无线配对向导】**，填入 IP、配对端口及 6 位配对码，点击配对即可秒连。

---

## 📄 许可证 (License)

本项目采用 [MIT License](LICENSE) 授权。
核心流转与投屏技术基于 [Genymobile/scrcpy](https://github.com/Genymobile/scrcpy) 协议构建。
UI 组件库基于 [PyQt-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets) 构建。
