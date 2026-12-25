import React, { useEffect, useMemo, useState } from "react";
import {
  Home,
  LayoutGrid,
  Image as ImageIcon,
  FolderOpen,
  Camera,
  Settings,
  Search,
  Wifi,
  RefreshCw,
  MonitorPlay,
  Tablet,
  Scissors,
  RotateCw,
  Link2,
  Share2,
  Power,
  Send,
  PanelLeft,
  ArrowUpRight,
  Download,
  Upload,
  CheckCircle2,
  ShieldCheck,
} from "lucide-react";
import {
  AirLinkSettings,
  CameraLens,
  DEFAULT_SETTINGS,
  DEMO_APPS,
  DEMO_CAMERAS,
  DEMO_DEVICE,
  DeviceInfo,
  fetchBridgeHealth,
  fetchSettings,
  persistSettings,
  pushUrlToPhoneBridge,
  startWebcamBridge,
  stopWebcamBridge,
} from "./api/airlink";
import { CommandPalette } from "./components/CommandPalette";

type TabKey = "workspace" | "apps" | "gallery" | "files" | "webcam" | "settings";

interface ToastItem {
  id: number;
  title: string;
  desc: string;
  tone: "ok" | "info";
}

const PHOTO_SAMPLES = [
  { id: "IMG_20261224_1820.jpg", cat: "camera", date: "今天 18:20", grad: "from-slate-800 via-indigo-950 to-zinc-900" },
  { id: "IMG_20261224_1605.jpg", cat: "camera", date: "今天 16:05", grad: "from-zinc-800 via-sky-950 to-neutral-900" },
  { id: "Screenshot_20261224_1412.png", cat: "screenshot", date: "今天 14:12", grad: "from-neutral-800 via-emerald-950 to-zinc-900" },
  { id: "IMG_20261223_2140.jpg", cat: "camera", date: "昨天 21:40", grad: "from-stone-800 via-amber-950 to-zinc-900" },
  { id: "Screenshot_20261223_1108.png", cat: "screenshot", date: "昨天 11:08", grad: "from-zinc-800 via-violet-950 to-neutral-900" },
  { id: "IMG_20261222_1932.jpg", cat: "camera", date: "12月22日", grad: "from-slate-800 via-cyan-950 to-zinc-900" },
  { id: "IMG_20261221_0945.jpg", cat: "camera", date: "12月21日", grad: "from-zinc-800 via-rose-950 to-neutral-900" },
  { id: "WeChat_20261220_2215.jpg", cat: "other", date: "12月20日", grad: "from-neutral-800 via-teal-950 to-zinc-900" },
  { id: "IMG_20261219_1750.jpg", cat: "camera", date: "12月19日", grad: "from-slate-800 via-blue-950 to-zinc-900" },
  { id: "Screenshot_20261218_1022.png", cat: "screenshot", date: "12月18日", grad: "from-zinc-800 via-fuchsia-950 to-neutral-900" },
];

const FILE_SAMPLES = [
  { name: "DCIM", kind: "文件夹", size: "--", path: "/sdcard/DCIM" },
  { name: "Download", kind: "文件夹", size: "--", path: "/sdcard/Download" },
  { name: "Documents", kind: "文件夹", size: "--", path: "/sdcard/Documents" },
  { name: "AirLink_Architecture_V3.pdf", kind: "PDF 文档", size: "4.8 MB", path: "/sdcard/Download/AirLink_Architecture_V3.pdf" },
  { name: "Meeting_Recording_20261224.m4a", kind: "音频", size: "18.2 MB", path: "/sdcard/Download/Meeting_Recording_20261224.m4a" },
  { name: "Demo_4K_60fps_Sample.mp4", kind: "视频", size: "142.6 MB", path: "/sdcard/Download/Demo_4K_60fps_Sample.mp4" },
];

function Toggle({ checked, onChange }: { checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex h-[22px] w-[40px] shrink-0 items-center rounded-full transition-colors ${
        checked ? "bg-[#F2F2F5]" : "bg-[#2A2A31]"
      }`}
    >
      <span
        className={`inline-block h-[16px] w-[16px] rounded-full transition-transform ${
          checked ? "translate-x-[21px] bg-[#0B0B0D]" : "translate-x-[3px] bg-white/70"
        }`}
      />
    </button>
  );
}

export default function App() {
  const initialParams = useMemo(() => new URLSearchParams(window.location.search), []);
  const initialTab = (initialParams.get("tab") as TabKey) || "workspace";

  const [tab, setTab] = useState<TabKey>(initialTab);
  const [railExpanded, setRailExpanded] = useState(false);
  const [focusMode, setFocusMode] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(initialParams.get("palette") === "1");

  const [bridgeOnline, setBridgeOnline] = useState(false);
  const [device] = useState<DeviceInfo | null>(DEMO_DEVICE);
  const [settings, setSettings] = useState<AirLinkSettings>(DEFAULT_SETTINGS);
  const [screenOff, setScreenOff] = useState(true);
  const [quickText, setQuickText] = useState("");
  const [appQuery, setAppQuery] = useState("");
  const [galleryCat, setGalleryCat] = useState<"all" | "camera" | "screenshot" | "other">("all");
  const [fileChip, setFileChip] = useState("/sdcard/Download");

  // Webcam state
  const [webcamMode, setWebcamMode] = useState<"preview" | "virtual_cam">("preview");
  const [cameras] = useState<CameraLens[]>(DEMO_CAMERAS);
  const [selectedCam, setSelectedCam] = useState("0");
  const [camRes, setCamRes] = useState("1920x1080");
  const [camFps, setCamFps] = useState(30);
  const [camOri, setCamOri] = useState("0");
  const [camMic, setCamMic] = useState(false);
  const [camTop, setCamTop] = useState(true);
  const [webcamRunning, setWebcamRunning] = useState(false);
  const [webcamStatus, setWebcamStatus] = useState("未启动");

  const [activeTransfers, setActiveTransfers] = useState(0);
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const pushToast = (title: string, desc: string, tone: "ok" | "info" = "ok") => {
    const id = Date.now() + Math.floor(Math.random() * 1000);
    setToasts((prev) => [...prev.slice(-2), { id, title, desc, tone }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 3400);
  };

  useEffect(() => {
    fetchBridgeHealth().then(setBridgeOnline);
    fetchSettings().then(setSettings);
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        setFocusMode((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const updateSetting = <K extends keyof AirLinkSettings>(key: K, value: AirLinkSettings[K]) => {
    setSettings((prev) => {
      const next = { ...prev, [key]: value };
      persistSettings(next);
      return next;
    });
  };

  const handlePaletteAction = async (kind: "action" | "app" | "url", payload: string) => {
    if (kind === "url") {
      const res = await pushUrlToPhoneBridge(device?.id || "", payload);
      pushToast("链接已送达手机", res.message);
    } else if (kind === "app") {
      const [, name] = payload.split("|");
      pushToast("已独立开窗", `${name || payload} 正在无边框虚拟副屏启动`);
    } else if (payload === "open_webcam") {
      setTab("webcam");
    } else if (payload === "toggle_focus") {
      setFocusMode((v) => !v);
    } else if (payload === "launch_mirror") {
      pushToast("主屏协同已启动", "Direct3D 11 硬解 · 无边框窗口 · 音频回传已开启");
    } else if (payload === "launch_desktop") {
      pushToast("桌面协同已启动", "1920x1080 独立虚拟副屏已就绪");
    } else if (payload === "push_clipboard_url") {
      const res = await pushUrlToPhoneBridge(device?.id || "", "https://github.com/rogniceguy-max/AirLink-Desktop-Pro");
      pushToast("链接瞬移", res.message);
    } else if (payload === "open_pair") {
      pushToast("无线配对向导", "正在扫描局域网 Android 无线调试设备", "info");
    }
  };

  const handleWebcamToggle = async () => {
    if (webcamRunning) {
      await stopWebcamBridge();
      setWebcamRunning(false);
      setWebcamStatus("未启动");
      pushToast("手机摄像头已停止", "已释放手机镜头与转发端口", "info");
      return;
    }
    const res = await startWebcamBridge({
      mode: webcamMode,
      device_id: device?.id || "",
      camera_id: selectedCam,
      camera_size: camRes,
      camera_fps: camFps,
      orientation: camOri,
      mic_audio: camMic,
      borderless: settings.borderless_mirror,
      always_on_top: camTop,
    });
    if (res.ok) {
      setWebcamRunning(true);
      setWebcamStatus(webcamMode === "preview" ? `取景窗运行中 · ${camRes} @ ${camFps} FPS` : `虚拟摄像头运行中 · ${camRes}`);
      pushToast("手机摄像头已启动", res.message);
    } else {
      pushToast("无法启动摄像头", res.message, "info");
    }
  };

  const navItems: Array<{ key: TabKey; label: string; icon: React.ComponentType<{ className?: string }> }> = [
    { key: "workspace", label: "协同主页", icon: Home },
    { key: "apps", label: "应用中心", icon: LayoutGrid },
    { key: "gallery", label: "手机相册", icon: ImageIcon },
    { key: "files", label: "文件传输", icon: FolderOpen },
    { key: "webcam", label: "手机摄像头", icon: Camera },
  ];

  const filteredApps = DEMO_APPS.filter(
    (a) => !appQuery.trim() || a.name.toLowerCase().includes(appQuery.toLowerCase()) || a.pkg.toLowerCase().includes(appQuery.toLowerCase())
  );

  const filteredPhotos = PHOTO_SAMPLES.filter((p) => galleryCat === "all" || p.cat === galleryCat);

  return (
    <div className="h-screen w-screen flex ambient-glow text-white/95 select-none overflow-hidden">
      {/* Collapsible YouTube-style Borderless Left Rail */}
      {!focusMode && (
        <aside
          className={`h-full shrink-0 bg-[#0B0B0D]/90 border-r border-white/[0.06] flex flex-col justify-between py-4 transition-all duration-200 ${
            railExpanded ? "w-[196px] px-3" : "w-[64px] items-center"
          }`}
        >
          <div className={`flex flex-col gap-1.5 ${railExpanded ? "w-full" : "items-center"}`}>
            <button
              onClick={() => setRailExpanded((v) => !v)}
              title="展开或收起侧边导航"
              className={`h-10 rounded-xl flex items-center text-white/60 hover:text-white hover:bg-[#141417] transition-colors ${
                railExpanded ? "px-3 gap-3 w-full" : "w-10 justify-center"
              }`}
            >
              <PanelLeft className="w-[18px] h-[18px] shrink-0" />
              {railExpanded && <span className="text-[13px] font-semibold tracking-wide text-white/90">AirLink Pro</span>}
            </button>

            <div className="my-2 hairline w-full" />

            {navItems.map((item) => {
              const Icon = item.icon;
              const active = tab === item.key;
              return (
                <button
                  key={item.key}
                  onClick={() => setTab(item.key)}
                  title={item.label}
                  className={`h-10 rounded-xl flex items-center transition-colors ${
                    railExpanded ? "px-3 gap-3 w-full" : "w-10 justify-center"
                  } ${
                    active
                      ? "bg-[#1E1E23] text-white font-medium"
                      : "text-white/55 hover:text-white/90 hover:bg-[#141417]"
                  }`}
                >
                  <Icon className="w-[18px] h-[18px] shrink-0" />
                  {railExpanded && <span className="text-[13px] truncate">{item.label}</span>}
                </button>
              );
            })}
          </div>

          <div className={`flex flex-col gap-1.5 ${railExpanded ? "w-full" : "items-center"}`}>
            <button
              onClick={() => setTab("settings")}
              title="偏好设置"
              className={`h-10 rounded-xl flex items-center transition-colors ${
                railExpanded ? "px-3 gap-3 w-full" : "w-10 justify-center"
              } ${
                tab === "settings"
                  ? "bg-[#1E1E23] text-white font-medium"
                  : "text-white/55 hover:text-white/90 hover:bg-[#141417]"
              }`}
            >
              <Settings className="w-[18px] h-[18px] shrink-0" />
              {railExpanded && <span className="text-[13px]">偏好设置</span>}
            </button>
          </div>
        </aside>
      )}

      {/* Main Content Canvas */}
      <main className="flex-1 h-full overflow-y-auto px-9 py-6 relative">
        <div className="max-w-[1040px] mx-auto">
          {/* 1. Workspace */}
          {tab === "workspace" && (
            <div className="space-y-5">
              <header className="flex items-start justify-between gap-4">
                <div>
                  <h1 className="text-[22px] font-semibold tracking-tight text-white/95">协同主页</h1>
                  <p className="text-[12px] text-white/55 mt-1">
                    极简无边框跨屏协同 · 支持音频回传、全局命令面板、URL 双向瞬移与验证码 60 秒自动清除
                  </p>
                </div>
                <button
                  onClick={() => setPaletteOpen(true)}
                  className="h-9 px-4 rounded-full bg-[#141417] hover:bg-[#1E1E23] text-[12px] text-white/85 flex items-center gap-2 transition-colors"
                >
                  <Search className="w-3.5 h-3.5 text-white/50" />
                  <span>命令面板</span>
                  <span className="text-[10px] text-white/40 ml-1">Ctrl+K</span>
                </button>
              </header>

              {/* Device Status Strip */}
              <section className="flex flex-wrap items-center justify-between gap-4 py-1">
                <div className="flex items-center gap-3.5">
                  <span className="inline-flex items-center gap-2 h-7 px-3 rounded-full bg-[#141417] text-[12px] font-semibold">
                    <span className={`w-1.5 h-1.5 rounded-full ${device ? "bg-[#22C55E]" : "bg-[#EF4444]"}`} />
                    <span>{device ? "在线" : "离线"}</span>
                  </span>
                  <div>
                    <div className="text-[15px] font-semibold text-white/95">
                      {device ? `${device.brand} ${device.model}` : "未检测到在线设备"}
                    </div>
                    <div className="text-[12px] text-white/50">
                      {device
                        ? `设备号 ${device.id} · 5GHz Wi-Fi ${device.ip} · 电池 ${device.battery}% · 延迟 ${device.latency_ms}ms`
                        : "请使用 USB 数据线连接或通过无线配对向导接入"}
                    </div>
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  <span className="text-[11px] text-white/38 mr-1">
                    {bridgeOnline ? "本地桥接已连" : "UI 预览模式"}
                  </span>
                  <button
                    onClick={() => pushToast("无线配对向导", "正在等待扫描二维码或输入配对码", "info")}
                    className="h-8 px-3.5 rounded-full bg-[#141417] hover:bg-[#1E1E23] text-[12px] text-white/85 flex items-center gap-1.5 transition-colors"
                  >
                    <Wifi className="w-3.5 h-3.5" />
                    无线配对向导
                  </button>
                  <button
                    onClick={() => pushToast("刷新完成", "已检测到 1 台在线设备")}
                    className="h-8 px-3 rounded-full hover:bg-[#141417] text-[12px] text-white/60 hover:text-white flex items-center gap-1.5 transition-colors"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                    扫描刷新
                  </button>
                </div>
              </section>

              <div className="hairline" />

              {/* Hero Section */}
              <section className="space-y-4 py-1">
                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div>
                    <h2 className="text-[16px] font-semibold text-white/95">跨屏协同体验</h2>
                    <p className="text-[12px] text-white/52 mt-0.5">
                      Direct3D 11 硬件硬解 · 支持无边框投屏、息屏操控、音频回传与物理键盘直通
                    </p>
                  </div>
                  <div className="flex items-center gap-2.5">
                    <button
                      onClick={() => pushToast("平板与桌面模式", "正在以 1920x1080 独立虚拟副屏启动")}
                      className="h-10 px-4 rounded-full bg-[#141417] hover:bg-[#1E1E23] text-[13px] font-medium text-white/90 flex items-center gap-2 transition-colors"
                    >
                      <Tablet className="w-4 h-4 text-white/70" />
                      平板与桌面模式
                    </button>
                    <button
                      onClick={() => pushToast("主屏协同已启动", "无边框窗口已就绪 · 手机音频已实时回传")}
                      className="h-10 px-5 rounded-full bg-[#F2F2F5] hover:bg-white text-[#0B0B0D] text-[13px] font-semibold flex items-center gap-2 transition-colors"
                    >
                      <MonitorPlay className="w-4 h-4" />
                      启动主屏协同
                    </button>
                  </div>
                </div>

                <div className="flex items-center gap-3 text-[13px] text-white/70">
                  <span>息屏启动</span>
                  <Toggle checked={screenOff} onChange={setScreenOff} />
                  <span className="text-[11px] text-white/38 ml-2">
                    当前状态: 无边框窗口 {settings.borderless_mirror ? "开" : "关"} · 音频回传 {settings.audio ? "开" : "关"}
                  </span>
                </div>
              </section>

              <div className="hairline" />

              {/* Quick Actions */}
              <section className="space-y-3 py-1">
                <div>
                  <h2 className="text-[15px] font-semibold text-white/95">设备快捷操作</h2>
                  <p className="text-[12px] text-white/50 mt-0.5">
                    截屏直存、屏幕旋转、剪贴板链接瞬移至手机与零 APK 手机摄像头
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2.5">
                  <button
                    onClick={() => pushToast("截屏直存桌面", "已无损保存至桌面 AirLink_Screenshot.png")}
                    className="h-9 px-4 rounded-full bg-[#141417] hover:bg-[#1E1E23] text-[12px] text-white/88 flex items-center gap-1.5 transition-colors"
                  >
                    <Scissors className="w-3.5 h-3.5 text-white/60" />
                    截屏直存桌面
                  </button>
                  <button
                    onClick={() => pushToast("屏幕旋转", "已向手机发送横竖屏切换指令", "info")}
                    className="h-9 px-4 rounded-full bg-[#141417] hover:bg-[#1E1E23] text-[12px] text-white/88 flex items-center gap-1.5 transition-colors"
                  >
                    <RotateCw className="w-3.5 h-3.5 text-white/60" />
                    旋转屏幕
                  </button>
                  <button
                    onClick={() => handlePaletteAction("action", "push_clipboard_url")}
                    className="h-9 px-4 rounded-full bg-[#141417] hover:bg-[#1E1E23] text-[12px] text-white/88 flex items-center gap-1.5 transition-colors"
                  >
                    <Link2 className="w-3.5 h-3.5 text-white/60" />
                    手机打开链接
                  </button>
                  <button
                    onClick={() => setTab("webcam")}
                    className="h-9 px-4 rounded-full bg-[#141417] hover:bg-[#1E1E23] text-[12px] text-white/88 flex items-center gap-1.5 transition-colors"
                  >
                    <Camera className="w-3.5 h-3.5 text-white/60" />
                    手机变摄像头
                  </button>
                  <button
                    onClick={() => pushToast("无线模式", "当前已处于 5GHz Wi-Fi 高速无线连接", "info")}
                    className="h-9 px-4 rounded-full bg-[#141417] hover:bg-[#1E1E23] text-[12px] text-white/88 flex items-center gap-1.5 transition-colors"
                  >
                    <Share2 className="w-3.5 h-3.5 text-white/60" />
                    一键转无线
                  </button>
                  <button
                    onClick={() => pushToast("断开设备", "已安全断开无线连接", "info")}
                    className="h-9 px-3.5 rounded-full hover:bg-[#141417] text-[12px] text-white/55 hover:text-white flex items-center gap-1.5 transition-colors"
                  >
                    <Power className="w-3.5 h-3.5" />
                    断开连接
                  </button>
                </div>
              </section>

              <div className="hairline" />

              {/* Quick Text & URL Input */}
              <section className="space-y-3 py-1">
                <div>
                  <h2 className="text-[15px] font-semibold text-white/95">快捷文本与链接直投</h2>
                  <p className="text-[12px] text-white/50 mt-0.5">
                    电脑打字按回车毫秒级投递至手机当前光标处，或粘贴 http/https 网址直达手机浏览器
                  </p>
                </div>
                <div className="flex items-center gap-2.5">
                  <input
                    value={quickText}
                    onChange={(e) => setQuickText(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && quickText.trim()) {
                        pushToast("直投成功", `已发送至手机: ${quickText.slice(0, 28)}`);
                        setQuickText("");
                      }
                    }}
                    placeholder="在此输入中文文本或 http/https 网址，按回车立即直投手机..."
                    className="flex-1 h-10 px-4 rounded-full bg-[#141417] focus:bg-[#1E1E23] text-[13px] text-white/95 placeholder-white/35 outline-none transition-colors"
                  />
                  <button
                    onClick={() => {
                      if (!quickText.trim()) return;
                      pushToast("直投成功", `已发送至手机: ${quickText.slice(0, 28)}`);
                      setQuickText("");
                    }}
                    className="h-10 px-5 rounded-full bg-[#F2F2F5] hover:bg-white text-[#0B0B0D] text-[13px] font-semibold flex items-center gap-1.5 transition-colors"
                  >
                    <Send className="w-3.5 h-3.5" />
                    发送到手机
                  </button>
                </div>
              </section>

              {/* Continuity Status Strip */}
              <section className="rounded-2xl bg-[#141417] px-5 py-3.5 flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2.5 text-[12px] text-white/75">
                  <ShieldCheck className="w-4 h-4 text-[#22C55E] shrink-0" />
                  <span>验证码自动提取与 60 秒隐私清除已就绪 · 链接双向瞬移监听中</span>
                </div>
                <span className="text-[11px] text-white/40">Ctrl+S 切换专注模式</span>
              </section>
            </div>
          )}

          {/* 2. App Hub */}
          {tab === "apps" && (
            <div className="space-y-6">
              <header className="flex flex-wrap items-center justify-between gap-4">
                <div>
                  <h1 className="text-[22px] font-semibold text-white/95">应用中心</h1>
                  <p className="text-[12px] text-white/55 mt-1">
                    点击任意应用图标即可在桌面以独立无边框虚拟副屏窗口运行
                  </p>
                </div>
                <div className="flex items-center gap-2.5">
                  <div className="relative">
                    <Search className="w-3.5 h-3.5 text-white/40 absolute left-3.5 top-1/2 -translate-y-1/2" />
                    <input
                      value={appQuery}
                      onChange={(e) => setAppQuery(e.target.value)}
                      placeholder="搜索应用名称或包名..."
                      className="h-9 w-[230px] pl-9 pr-4 rounded-full bg-[#141417] focus:bg-[#1E1E23] text-[12px] text-white/90 placeholder-white/38 outline-none transition-colors"
                    />
                  </div>
                </div>
              </header>

              <div className="grid grid-cols-3 sm:grid-cols-4 md:grid-cols-6 gap-3">
                {filteredApps.map((app) => (
                  <button
                    key={app.pkg}
                    onClick={() => pushToast("已独立开窗", `${app.name} 正在独立虚拟屏中运行`)}
                    className="group flex flex-col items-center gap-2.5 p-3.5 rounded-2xl hover:bg-[#141417] transition-colors"
                  >
                    <div
                      className="w-14 h-14 rounded-2xl flex items-center justify-center text-[20px] font-bold text-[#0B0B0D] shadow-sm group-hover:scale-105 transition-transform"
                      style={{ backgroundColor: app.accent }}
                    >
                      {app.glyph}
                    </div>
                    <span className="text-[12px] font-medium text-white/88 truncate max-w-full">{app.name}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* 3. Photo Gallery */}
          {tab === "gallery" && (
            <div className="space-y-5">
              <header className="flex items-center justify-between">
                <div>
                  <h1 className="text-[22px] font-semibold text-white/95">手机相册</h1>
                  <p className="text-[12px] text-white/55 mt-1">满出血无边框流式网格 · 悬停浮现详情与一键导出</p>
                </div>
                <span className="text-[12px] text-white/45">共 {filteredPhotos.length} 张照片</span>
              </header>

              <div className="flex items-center gap-2">
                {(
                  [
                    ["all", "全部"],
                    ["camera", "相机"],
                    ["screenshot", "截屏"],
                    ["other", "其他"],
                  ] as const
                ).map(([k, label]) => (
                  <button
                    key={k}
                    onClick={() => setGalleryCat(k)}
                    className={`h-8 px-4 rounded-full text-[12px] font-medium transition-colors ${
                      galleryCat === k
                        ? "bg-[#F2F2F5] text-[#0B0B0D] font-semibold"
                        : "bg-[#141417] text-white/80 hover:bg-[#1E1E23]"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-2.5">
                {filteredPhotos.map((photo) => (
                  <div
                    key={photo.id}
                    onClick={() => pushToast("原图预览", `已打开 ${photo.id}`, "info")}
                    className={`group relative aspect-square rounded-xl overflow-hidden cursor-pointer bg-gradient-to-br ${photo.grad}`}
                  >
                    <div className="absolute inset-0 bg-gradient-to-t from-black/75 via-transparent to-transparent opacity-0 group-hover:opacity-100 transition-opacity flex flex-col justify-end p-2.5">
                      <div className="text-[11px] font-medium text-white truncate">{photo.id}</div>
                      <div className="text-[10px] text-white/60">{photo.date}</div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* 4. File Transfer */}
          {tab === "files" && (
            <div className="space-y-5">
              <header className="flex items-center justify-between">
                <div>
                  <h1 className="text-[22px] font-semibold text-white/95">文件传输</h1>
                  <p className="text-[12px] text-white/55 mt-1">无边框 3 列文件浏览 · 支持全窗口拖拽高速互传</p>
                </div>
                <button
                  onClick={() => {
                    setActiveTransfers(1);
                    pushToast("传输队列", "正在后台高速推送文件至手机");
                    setTimeout(() => setActiveTransfers(0), 3200);
                  }}
                  className="h-9 px-4 rounded-full bg-[#F2F2F5] hover:bg-white text-[#0B0B0D] text-[12px] font-semibold flex items-center gap-1.5 transition-colors"
                >
                  <Upload className="w-3.5 h-3.5" />
                  上传文件到手机
                </button>
              </header>

              <div className="flex flex-wrap items-center gap-2">
                {[
                  ["下载目录", "/sdcard/Download"],
                  ["相册 DCIM", "/sdcard/DCIM"],
                  ["截屏", "/sdcard/Pictures/Screenshots"],
                  ["文档", "/sdcard/Documents"],
                  ["内部根目录", "/sdcard"],
                ].map(([label, path]) => (
                  <button
                    key={path}
                    onClick={() => setFileChip(path)}
                    className={`h-8 px-3.5 rounded-full text-[12px] font-medium transition-colors ${
                      fileChip === path
                        ? "bg-[#F2F2F5] text-[#0B0B0D] font-semibold"
                        : "bg-[#141417] text-white/80 hover:bg-[#1E1E23]"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <div className="text-[12px] text-white/45 font-mono">{fileChip}</div>
              <div className="hairline" />

              <div className="divide-y divide-white/[0.05]">
                <div className="grid grid-cols-12 py-2.5 px-2 text-[11px] font-medium text-white/40">
                  <div className="col-span-7">名称</div>
                  <div className="col-span-3">类型</div>
                  <div className="col-span-2 text-right">大小</div>
                </div>
                {FILE_SAMPLES.map((f) => (
                  <div
                    key={f.name}
                    onClick={() => pushToast("下载文件", `正在拉取 ${f.name} 到桌面`, "info")}
                    className="grid grid-cols-12 items-center py-3 px-2 rounded-xl hover:bg-[#141417] cursor-pointer transition-colors group"
                  >
                    <div className="col-span-7 text-[13px] text-white/90 truncate flex items-center gap-2">
                      <span>{f.name}</span>
                      <Download className="w-3.5 h-3.5 text-white/45 opacity-0 group-hover:opacity-100 transition-opacity" />
                    </div>
                    <div className="col-span-3 text-[12px] text-white/50">{f.kind}</div>
                    <div className="col-span-2 text-right text-[12px] text-white/55 font-mono">{f.size}</div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* 5. Phone Webcam */}
          {tab === "webcam" && (
            <div className="space-y-6">
              <header className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <h1 className="text-[22px] font-semibold text-white/95">手机摄像头</h1>
                  <p className="text-[12px] text-white/55 mt-1">
                    零手机端常驻 APK · 将手机高清后置/前置镜头变成无边框取景窗或系统虚拟摄像头
                  </p>
                </div>
                <span
                  className={`inline-flex items-center gap-2 h-7 px-3.5 rounded-full text-[12px] font-semibold ${
                    webcamRunning ? "bg-[#22C55E]/15 text-[#22C55E]" : "bg-[#141417] text-white/55"
                  }`}
                >
                  <span className={`w-1.5 h-1.5 rounded-full ${webcamRunning ? "bg-[#22C55E]" : "bg-white/35"}`} />
                  {webcamStatus}
                </span>
              </header>

              {/* Mode ChipBar */}
              <div className="flex flex-wrap items-center gap-2">
                <button
                  onClick={() => setWebcamMode("preview")}
                  className={`h-8 px-4 rounded-full text-[12px] font-medium transition-colors ${
                    webcamMode === "preview"
                      ? "bg-[#F2F2F5] text-[#0B0B0D] font-semibold"
                      : "bg-[#141417] text-white/80 hover:bg-[#1E1E23]"
                  }`}
                >
                  无边框取景窗 (免驱动即用)
                </button>
                <button
                  onClick={() => setWebcamMode("virtual_cam")}
                  className={`h-8 px-4 rounded-full text-[12px] font-medium transition-colors ${
                    webcamMode === "virtual_cam"
                      ? "bg-[#F2F2F5] text-[#0B0B0D] font-semibold"
                      : "bg-[#141417] text-white/80 hover:bg-[#1E1E23]"
                  }`}
                >
                  系统虚拟摄像头 (会议/直播直连)
                </button>
              </div>

              <div className="hairline" />

              {/* Camera Controls */}
              <section className="space-y-4">
                <h2 className="text-[15px] font-semibold text-white/95">镜头与画面参数</h2>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-x-10 gap-y-4">
                  <div className="flex items-center justify-between gap-4">
                    <span className="text-[13px] text-white/75">选择手机镜头</span>
                    <select
                      value={selectedCam}
                      onChange={(e) => setSelectedCam(e.target.value)}
                      className="h-9 w-[230px] px-3 rounded-xl bg-[#141417] text-[12px] text-white/90 outline-none"
                    >
                      {cameras.map((c) => (
                        <option key={c.camera_id} value={c.camera_id} className="bg-[#141417]">
                          {c.display_name}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="flex items-center justify-between gap-4">
                    <span className="text-[13px] text-white/75">采集分辨率</span>
                    <select
                      value={camRes}
                      onChange={(e) => setCamRes(e.target.value)}
                      className="h-9 w-[230px] px-3 rounded-xl bg-[#141417] text-[12px] text-white/90 outline-none"
                    >
                      <option value="1920x1080" className="bg-[#141417]">1920x1080 全高清 1080p</option>
                      <option value="1280x720" className="bg-[#141417]">1280x720 流畅 720p</option>
                      <option value="3840x2160" className="bg-[#141417]">3840x2160 超清 4K</option>
                    </select>
                  </div>

                  <div className="flex items-center justify-between gap-4">
                    <span className="text-[13px] text-white/75">目标帧率</span>
                    <select
                      value={camFps}
                      onChange={(e) => setCamFps(Number(e.target.value))}
                      className="h-9 w-[230px] px-3 rounded-xl bg-[#141417] text-[12px] text-white/90 outline-none"
                    >
                      <option value={30} className="bg-[#141417]">30 FPS 稳定推荐</option>
                      <option value={60} className="bg-[#141417]">60 FPS 高帧率</option>
                    </select>
                  </div>

                  <div className="flex items-center justify-between gap-4">
                    <span className="text-[13px] text-white/75">画面方向与镜像</span>
                    <select
                      value={camOri}
                      onChange={(e) => setCamOri(e.target.value)}
                      className="h-9 w-[230px] px-3 rounded-xl bg-[#141417] text-[12px] text-white/90 outline-none"
                    >
                      <option value="0" className="bg-[#141417]">正常方向 0°</option>
                      <option value="90" className="bg-[#141417]">顺时针旋转 90°</option>
                      <option value="flip0" className="bg-[#141417]">水平镜像 (自拍视角)</option>
                    </select>
                  </div>

                  <div className="flex items-center justify-between gap-4">
                    <span className="text-[13px] text-white/75">同步手机麦克风声音</span>
                    <Toggle checked={camMic} onChange={setCamMic} />
                  </div>

                  <div className="flex items-center justify-between gap-4">
                    <span className="text-[13px] text-white/75">取景窗始终置顶</span>
                    <Toggle checked={camTop} onChange={setCamTop} />
                  </div>
                </div>
              </section>

              <div className="hairline" />

              <div className="flex items-center gap-4">
                <button
                  onClick={handleWebcamToggle}
                  className="h-10 px-6 rounded-full bg-[#F2F2F5] hover:bg-white text-[#0B0B0D] text-[13px] font-semibold flex items-center gap-2 transition-colors"
                >
                  <Camera className="w-4 h-4" />
                  {webcamRunning
                    ? "停止手机摄像头"
                    : webcamMode === "preview"
                    ? "启动无边框取景窗"
                    : "启动系统虚拟摄像头"}
                </button>
                <span className="text-[12px] text-white/50">
                  自动匹配内置 scrcpy-server v4.1 协议，无需在手机端安装任何 App
                </span>
              </div>

              <div className="rounded-2xl bg-[#141417] px-5 py-4 space-y-1.5 text-[12px]">
                <div className="text-white/78">
                  系统虚拟摄像头后端：支持 OBS Virtual Camera / Unity Capture（可选安装 av + pyvirtualcam）
                </div>
                <div className="text-white/45">
                  Android 14+ 原生 USB UVC 检测：内核已开启 CONFIG_USB_CONFIGFS_F_UVC，有线连接亦可免驱切换网络摄像头
                </div>
              </div>
            </div>
          )}

          {/* 6. Settings */}
          {tab === "settings" && (
            <div className="space-y-6">
              <header>
                <h1 className="text-[22px] font-semibold text-white/95">偏好设置</h1>
                <p className="text-[12px] text-white/55 mt-1">
                  画质、音视频与系统级协同特性实时持久化保存
                </p>
              </header>

              <section className="space-y-4">
                <h2 className="text-[15px] font-semibold text-white/95">画质与性能预设</h2>
                <div className="space-y-3.5 max-w-[680px]">
                  <div className="flex items-center justify-between">
                    <span className="text-[13px] text-white/78">副屏与多窗口分辨率</span>
                    <select
                      value={settings.new_display}
                      onChange={(e) => updateSetting("new_display", e.target.value)}
                      className="h-9 w-[230px] px-3 rounded-xl bg-[#141417] text-[12px] text-white/90 outline-none"
                    >
                      <option value="720x1600" className="bg-[#141417]">720x1600 推荐竖屏</option>
                      <option value="1080x2400" className="bg-[#141417]">1080x2400 超清竖屏</option>
                      <option value="1920x1080" className="bg-[#141417]">1920x1080 平板横屏</option>
                    </select>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-[13px] text-white/78">最大帧率与码率</span>
                    <div className="flex items-center gap-2">
                      <select
                        value={settings.max_fps}
                        onChange={(e) => updateSetting("max_fps", Number(e.target.value))}
                        className="h-9 w-[110px] px-3 rounded-xl bg-[#141417] text-[12px] text-white/90 outline-none"
                      >
                        <option value={120} className="bg-[#141417]">120 FPS</option>
                        <option value={60} className="bg-[#141417]">60 FPS</option>
                        <option value={30} className="bg-[#141417]">30 FPS</option>
                      </select>
                      <select
                        value={settings.bitrate}
                        onChange={(e) => updateSetting("bitrate", e.target.value)}
                        className="h-9 w-[112px] px-3 rounded-xl bg-[#141417] text-[12px] text-white/90 outline-none"
                      >
                        <option value="24M" className="bg-[#141417]">24M 原画</option>
                        <option value="16M" className="bg-[#141417]">16M 超清</option>
                        <option value="8M" className="bg-[#141417]">8M 省流</option>
                      </select>
                    </div>
                  </div>
                </div>
              </section>

              <div className="hairline" />

              <section className="space-y-4 max-w-[680px]">
                <h2 className="text-[15px] font-semibold text-white/95">系统级协同特性</h2>
                {(
                  [
                    ["borderless_mirror", "无边框投屏窗口", "隐藏系统标题栏与边框，仅保留纯粹手机画面"],
                    ["audio", "音频实时回传", "手机播放声音低延迟直出电脑扬声器"],
                    ["otp_auto_copy", "验证码自动提取与 60 秒清除", "静默复制短信验证码，到期校验未变更后自动焚毁"],
                    ["url_handoff", "链接双向瞬移", "手机复制网址时在电脑弹出轻提示一键打开"],
                    ["always_on_top", "协同窗口始终置顶", "方便边看文档边回消息"],
                    ["stay_awake", "系统防休眠", "保持后台无线调试连接不中断"],
                  ] as const
                ).map(([key, label, desc]) => (
                  <div key={key} className="flex items-center justify-between gap-4 py-0.5">
                    <div>
                      <div className="text-[13px] text-white/88">{label}</div>
                      <div className="text-[11px] text-white/45">{desc}</div>
                    </div>
                    <Toggle checked={Boolean(settings[key])} onChange={(v) => updateSetting(key, v)} />
                  </div>
                ))}
              </section>
            </div>
          )}
        </div>
      </main>

      {/* Auto-hiding Floating Transfer Pill (only visible when activeTransfers > 0) */}
      {activeTransfers > 0 && (
        <div className="fixed bottom-5 right-6 z-40 h-9 px-4 rounded-full bg-[#141417]/95 border border-white/10 shadow-xl flex items-center gap-2.5 text-[12px] text-white/90 backdrop-blur-md">
          <span className="w-2 h-2 rounded-full bg-[#22C55E] animate-pulse" />
          <span>正在传输 {activeTransfers} 个文件 · 42.6 MB/s</span>
          <ArrowUpRight className="w-3.5 h-3.5 text-white/55" />
        </div>
      )}

      {/* Lightweight Top-Right Toasts */}
      <div className="fixed top-5 right-6 z-40 flex flex-col gap-2 pointer-events-none">
        {toasts.map((t) => (
          <div
            key={t.id}
            className="pointer-events-auto min-w-[260px] max-w-[360px] rounded-xl bg-[#141417]/95 border border-white/10 px-4 py-3 shadow-2xl backdrop-blur-md flex items-start gap-2.5"
          >
            <CheckCircle2 className="w-4 h-4 text-[#22C55E] shrink-0 mt-0.5" />
            <div>
              <div className="text-[12px] font-semibold text-white/95">{t.title}</div>
              <div className="text-[11px] text-white/55 mt-0.5">{t.desc}</div>
            </div>
          </div>
        ))}
      </div>

      {/* Global Command Palette (Ctrl+K) */}
      <CommandPalette
        open={paletteOpen}
        apps={DEMO_APPS}
        onClose={() => setPaletteOpen(false)}
        onAction={handlePaletteAction}
      />
    </div>
  );
}
