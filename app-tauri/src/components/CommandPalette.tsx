import React, { useEffect, useMemo, useRef, useState } from "react";
import { Search, Link2, MonitorPlay, Camera, LayoutGrid, PanelLeftClose, Wifi } from "lucide-react";
import { MobileApp } from "../api/airlink";

interface CommandPaletteProps {
  open: boolean;
  apps: MobileApp[];
  onClose: () => void;
  onAction: (kind: "action" | "app" | "url", payload: string) => void;
}

const BUILTIN_ACTIONS = [
  { id: "launch_mirror", title: "启动主屏无边框协同", desc: "Direct3D 11 硬解 + 音频回传 + 物理息屏", icon: MonitorPlay },
  { id: "launch_desktop", title: "平板与桌面模式", desc: "开启 1080P 独立虚拟副屏窗口", icon: LayoutGrid },
  { id: "open_webcam", title: "手机变电脑摄像头", desc: "零 APK 无边框取景窗与系统虚拟摄像头", icon: Camera },
  { id: "push_clipboard_url", title: "发送剪贴板链接到手机", desc: "在手机默认浏览器瞬间打开当前链接", icon: Link2 },
  { id: "toggle_focus", title: "切换极简专注模式", desc: "收起或恢复左侧极窄导航栏 (Ctrl+S)", icon: PanelLeftClose },
  { id: "open_pair", title: "无线配对新设备", desc: "连接局域网 Android 无线调试设备", icon: Wifi },
];

function extractHttpUrl(raw: string): string | null {
  const s = raw.trim();
  if (/^https?:\/\/[^\s]+$/i.test(s)) return s;
  return null;
}

export const CommandPalette: React.FC<CommandPaletteProps> = ({ open, apps, onClose, onAction }) => {
  const [query, setQuery] = useState("");
  const [activeIdx, setActiveIdx] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActiveIdx(0);
      setTimeout(() => inputRef.current?.focus(), 20);
    }
  }, [open]);

  const items = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list: Array<{ key: string; kind: "url" | "action" | "app"; payload: string; title: string; subtitle: string; badge: string }> = [];

    const safeUrl = extractHttpUrl(query);
    if (safeUrl) {
      list.push({
        key: `url:${safeUrl}`,
        kind: "url",
        payload: safeUrl,
        title: `在手机浏览器打开: ${safeUrl.slice(0, 52)}`,
        subtitle: "URL 瞬移 · 直达手机默认浏览器",
        badge: "URL",
      });
    }

    const matchedActions = BUILTIN_ACTIONS.filter(
      (a) => !q || a.title.toLowerCase().includes(q) || a.desc.toLowerCase().includes(q)
    ).map((a) => ({
      key: `act:${a.id}`,
      kind: "action" as const,
      payload: a.id,
      title: a.title,
      subtitle: a.desc,
      badge: "指令",
    }));

    const matchedApps = apps
      .filter((a) => !q || a.name.toLowerCase().includes(q) || a.pkg.toLowerCase().includes(q))
      .slice(0, q ? 10 : 6)
      .map((a) => ({
        key: `app:${a.pkg}`,
        kind: "app" as const,
        payload: `${a.pkg}|${a.name}`,
        title: a.name,
        subtitle: a.pkg,
        badge: "应用",
      }));

    return q ? [...list, ...matchedApps, ...matchedActions] : [...list, ...matchedActions, ...matchedApps];
  }, [query, apps]);

  useEffect(() => {
    setActiveIdx(0);
  }, [query]);

  if (!open) return null;

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") {
      onClose();
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIdx((prev) => Math.min(items.length - 1, prev + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIdx((prev) => Math.max(0, prev - 1));
    } else if (e.key === "Enter" && items[activeIdx]) {
      e.preventDefault();
      const target = items[activeIdx];
      onClose();
      onAction(target.kind, target.payload);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center pt-[13vh] bg-black/55 backdrop-blur-md"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="w-[580px] max-w-[92vw] rounded-2xl bg-[#141417]/95 border border-white/10 shadow-[0_24px_70px_rgba(0,0,0,0.72)] overflow-hidden"
        onKeyDown={handleKeyDown}
      >
        <div className="flex items-center gap-3 px-4 py-3.5">
          <Search className="w-4 h-4 text-white/45 shrink-0" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索手机应用、执行快捷操作，或直接粘贴 http/https 链接..."
            className="w-full bg-transparent text-[14px] text-white/95 placeholder-white/38 outline-none"
          />
          <kbd className="px-2 py-0.5 text-[10px] font-semibold tracking-wider text-white/45 bg-[#1E1E23] rounded-md">
            ESC
          </kbd>
        </div>

        <div className="hairline" />

        <div className="max-h-[340px] overflow-y-auto p-2 space-y-0.5">
          {items.map((item, idx) => {
            const active = idx === activeIdx;
            return (
              <button
                key={item.key}
                onMouseEnter={() => setActiveIdx(idx)}
                onClick={() => {
                  onClose();
                  onAction(item.kind, item.payload);
                }}
                className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-left transition-colors ${
                  active ? "bg-[#1E1E23] text-white" : "text-white/80 hover:bg-white/[0.04]"
                }`}
              >
                <div className="min-w-0 pr-3">
                  <div className="text-[13px] font-medium truncate">{item.title}</div>
                  <div className="text-[11px] text-white/45 truncate">{item.subtitle}</div>
                </div>
                <span className="shrink-0 text-[10px] font-medium px-2 py-0.5 rounded-full bg-white/[0.06] text-white/55">
                  {item.badge}
                </span>
              </button>
            );
          })}
          {items.length === 0 && (
            <div className="py-8 text-center text-[12px] text-white/40">未找到匹配的指令或应用</div>
          )}
        </div>

        <div className="hairline" />
        <div className="px-4 py-2 flex items-center justify-between text-[11px] text-white/38">
          <span>回车执行 · 上下键切换 · 支持直粘网址推送手机</span>
          <span>Ctrl+K / Alt+Space</span>
        </div>
      </div>
    </div>
  );
};
