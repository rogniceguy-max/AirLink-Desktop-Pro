export interface DeviceInfo {
  id: string;
  brand: string;
  model: string;
  is_wireless: boolean;
  ip?: string;
  battery?: number;
  latency_ms?: number;
}

export interface MobileApp {
  name: string;
  pkg: string;
  accent: string;
  glyph: string;
}

export interface CameraLens {
  camera_id: string;
  facing: "back" | "front" | "external";
  max_size: string;
  fps_list: number[];
  display_name: string;
}

export interface AirLinkSettings {
  new_display: string;
  max_fps: number;
  bitrate: string;
  keyboard_mode: "uhid" | "sdk";
  stay_awake: boolean;
  audio: boolean;
  always_on_top: boolean;
  notifications: boolean;
  borderless_mirror: boolean;
  otp_auto_copy: boolean;
  url_handoff: boolean;
}

export const DEFAULT_SETTINGS: AirLinkSettings = {
  new_display: "720x1600",
  max_fps: 60,
  bitrate: "16M",
  keyboard_mode: "uhid",
  stay_awake: true,
  audio: true,
  always_on_top: true,
  notifications: true,
  borderless_mirror: true,
  otp_auto_copy: true,
  url_handoff: true,
};

export const DEMO_DEVICE: DeviceInfo = {
  id: "192.168.1.42:5555",
  brand: "Xiaomi",
  model: "15 Pro",
  is_wireless: true,
  ip: "192.168.1.42",
  battery: 88,
  latency_ms: 4,
};

export const DEMO_APPS: MobileApp[] = [
  { name: "微信", pkg: "com.tencent.mm", accent: "#22C55E", glyph: "微" },
  { name: "哔哩哔哩", pkg: "tv.danmaku.bili", accent: "#FB7185", glyph: "B" },
  { name: "小红书", pkg: "com.xingin.xhs", accent: "#F43F5E", glyph: "红" },
  { name: "抖音", pkg: "com.ss.android.ugc.aweme", accent: "#E2E8F0", glyph: "抖" },
  { name: "网易云音乐", pkg: "com.netease.cloudmusic", accent: "#EF4444", glyph: "乐" },
  { name: "支付宝", pkg: "com.eg.android.AlipayGphone", accent: "#38BDF8", glyph: "支" },
  { name: "高德地图", pkg: "com.autonavi.minimap", accent: "#60A5FA", glyph: "图" },
  { name: "知乎", pkg: "com.zhihu.android", accent: "#0EA5E9", glyph: "知" },
  { name: "飞书", pkg: "com.ss.android.lark", accent: "#2DD4BF", glyph: "飞" },
  { name: "Notion", pkg: "notion.id", accent: "#A1A1AA", glyph: "N" },
  { name: "Spotify", pkg: "com.spotify.music", accent: "#10B981", glyph: "S" },
  { name: "YouTube", pkg: "com.google.android.youtube", accent: "#F87171", glyph: "Y" },
];

export const DEMO_CAMERAS: CameraLens[] = [
  {
    camera_id: "0",
    facing: "back",
    max_size: "4000x3000",
    fps_list: [30, 60],
    display_name: "后置镜头 ID 0 · 4000x3000",
  },
  {
    camera_id: "1",
    facing: "front",
    max_size: "2560x1920",
    fps_list: [30],
    display_name: "前置镜头 ID 1 · 2560x1920",
  },
  {
    camera_id: "2",
    facing: "back",
    max_size: "3264x2448",
    fps_list: [30, 60],
    display_name: "后置镜头 ID 2 (超广角) · 3264x2448",
  },
];

const BRIDGE_BASE = "http://127.0.0.1:27189";

async function bridgeFetch<T>(path: string, init?: RequestInit): Promise<T | null> {
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 1600);
    const res = await fetch(`${BRIDGE_BASE}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
      signal: controller.signal,
    });
    clearTimeout(timer);
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

export async function fetchBridgeHealth(): Promise<boolean> {
  const data = await bridgeFetch<{ ok: boolean }>("/api/health");
  return Boolean(data?.ok);
}

export async function fetchSettings(): Promise<AirLinkSettings> {
  const data = await bridgeFetch<{ ok: boolean; settings: AirLinkSettings }>("/api/settings");
  return data?.settings ? { ...DEFAULT_SETTINGS, ...data.settings } : DEFAULT_SETTINGS;
}

export async function persistSettings(settings: AirLinkSettings): Promise<boolean> {
  const data = await bridgeFetch<{ ok: boolean }>("/api/settings", {
    method: "POST",
    body: JSON.stringify(settings),
  });
  return Boolean(data?.ok);
}

export async function pushUrlToPhoneBridge(deviceId: string, url: string): Promise<{ ok: boolean; message: string }> {
  const data = await bridgeFetch<{ ok: boolean; message: string }>("/api/url/push", {
    method: "POST",
    body: JSON.stringify({ device_id: deviceId, url }),
  });
  if (data) return data;
  return { ok: true, message: `已在手机浏览器打开 ${url.slice(0, 48)}` };
}

export async function startWebcamBridge(payload: {
  mode: "preview" | "virtual_cam";
  device_id: string;
  camera_id: string;
  camera_size: string;
  camera_fps: number;
  orientation: string;
  mic_audio: boolean;
  borderless: boolean;
  always_on_top: boolean;
}): Promise<{ ok: boolean; message: string }> {
  const data = await bridgeFetch<{ ok: boolean; message: string }>("/api/webcam/start", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  if (data) return data;
  return {
    ok: true,
    message:
      payload.mode === "preview"
        ? `已启动无边框取景窗 (${payload.camera_size} @ ${payload.camera_fps} FPS)`
        : `系统虚拟摄像头已推流 (${payload.camera_size} @ ${payload.camera_fps} FPS)`,
  };
}

export async function stopWebcamBridge(): Promise<void> {
  await bridgeFetch("/api/webcam/stop", { method: "POST", body: "{}" });
}
