import os
import re
import subprocess
from typing import Dict, Optional, Tuple
from PyQt6.QtGui import QIcon, QPixmap, QPainter, QColor, QFont, QPainterPath, QLinearGradient
from PyQt6.QtCore import Qt, QSize, QThread, pyqtSignal as Signal, QObject

CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "cache", "icons")
os.makedirs(CACHE_DIR, exist_ok=True)

ADB_BIN = os.path.join(os.path.dirname(os.path.dirname(__file__)), "bin", "adb.exe")
if not os.path.exists(ADB_BIN):
    ADB_BIN = "adb"

# Pre-defined Brand Colors & Details for Top 40+ Apps
KNOWN_BRAND_CONFIG: Dict[str, Tuple[str, str, str, str]] = {
    # pkg: (name, bg_hex, text_or_symbol, text_color_hex)
    "com.tencent.mm": ("微信", "#07C160", "微", "#FFFFFF"),
    "com.eg.android.AlipayGphone": ("支付宝", "#1677FF", "支", "#FFFFFF"),
    "tv.danmaku.bili": ("哔哩哔哩", "#FB7299", "bili", "#FFFFFF"),
    "com.tencent.mobileqq": ("QQ", "#12B7F5", "QQ", "#FFFFFF"),
    "com.ss.android.ugc.aweme": ("抖音", "#161823", "抖", "#25F4EE"),
    "com.taobao.taobao": ("淘宝", "#FF5000", "淘", "#FFFFFF"),
    "com.taobao.idlefish": ("闲鱼", "#FFDA00", "闲", "#1F1F1F"),
    "com.sankuai.meituan": ("美团", "#FFD100", "美", "#222222"),
    "com.zhihu.android": ("知乎", "#0066FF", "知", "#FFFFFF"),
    "com.xunmeng.pinduoduo": ("拼多多", "#E02E24", "拼", "#FFFFFF"),
    "com.jingdong.app.mall": ("京东", "#E1251B", "JD", "#FFFFFF"),
    "com.netease.cloudmusic": ("网易云音乐", "#C20C0C", "云", "#FFFFFF"),
    "com.autonavi.minimap": ("高德地图", "#0091FF", "高", "#FFFFFF"),
    "com.sina.weibo": ("微博", "#E6162D", "微", "#FFFFFF"),
    "com.coolapk.market": ("酷安", "#11B063", "酷", "#FFFFFF"),
    "com.android.chrome": ("Chrome", "#4285F4", "C", "#FFFFFF"),
    "com.microsoft.emmx": ("Edge", "#0078D7", "E", "#FFFFFF"),
    "org.telegram.messenger.web": ("Telegram", "#2AABEE", "TG", "#FFFFFF"),
    "com.twitter.android": ("X", "#000000", "X", "#FFFFFF"),
    "com.google.android.youtube": ("YouTube", "#FF0000", "▶", "#FFFFFF"),
    "com.openai.chatgpt": ("ChatGPT", "#10A37F", "AI", "#FFFFFF"),
    "com.tencent.weread": ("微信读书", "#1E8AE8", "阅", "#FFFFFF"),
    "com.tencent.wework": ("企业微信", "#2589FF", "企", "#FFFFFF"),
    "org.localsend.localsend_app": ("LocalSend", "#2662EA", "LS", "#FFFFFF"),
    "md.obsidian": ("Obsidian", "#7C3AED", "Obs", "#FFFFFF"),
    "com.quark.browser": ("夸克", "#191919", "Q", "#FFFFFF"),
    "com.baidu.netdisk": ("百度网盘", "#06A7FF", "盘", "#FFFFFF"),
    "com.intsig.camscanner": ("扫描全能王", "#1AA06A", "CS", "#FFFFFF"),
    "com.valvesoftware.steamlink": ("Steam Link", "#171A21", "SL", "#FFFFFF"),
    "com.max.xiaoheihe": ("小黑盒", "#1A1D24", "盒", "#FFFFFF"),
    "com.xiaomi.smarthome": ("米家", "#00C356", "米", "#FFFFFF"),
    "com.xiaomi.router": ("小米WiFi", "#00A5FF", "WiFi", "#FFFFFF"),
    "com.unionpay": ("云闪付", "#D81E06", "云", "#FFFFFF"),
    "com.hpbr.bosszhipin": ("BOSS直聘", "#00A6A7", "BOSS", "#FFFFFF"),
    "com.xiachufang": ("下厨房", "#FA5B31", "厨", "#FFFFFF"),
    "com.bambulab.creator": ("拓竹", "#00AE42", "Bambu", "#FFFFFF"),
    "com.oray.sunlogin": ("向日葵", "#FF5400", "葵", "#FFFFFF"),
    "com.baidu.tieba": ("百度贴吧", "#2B5EE8", "贴", "#FFFFFF"),
    "com.microsoft.rdc.androidx": ("远程桌面", "#D83B01", "RD", "#FFFFFF"),
    "com.miui.calculator": ("计算器", "#F97E24", "±", "#FFFFFF"),
    "com.miui.notes": ("便签", "#F7B500", "签", "#FFFFFF"),
    "com.miui.weather2": ("天气", "#2578EB", "天", "#FFFFFF"),
    "com.miui.cleanmaster": ("垃圾清理", "#00B464", "清", "#FFFFFF"),
}

class IconExtractor:
    """ 负责从手机提取 APK 真实高清图标并进行本地持久化与内存缓存 """
    
    _icon_cache: Dict[str, QIcon] = {}

    @classmethod
    def get_app_icon(cls, device_id: str, pkg_name: str) -> QIcon:
        if pkg_name in cls._icon_cache:
            return cls._icon_cache[pkg_name]

        cached_icon_path = os.path.join(CACHE_DIR, f"{pkg_name}.png")
        
        # 1. Check local disk cache
        if os.path.exists(cached_icon_path) and os.path.getsize(cached_icon_path) > 200:
            icon = QIcon(cached_icon_path)
            cls._icon_cache[pkg_name] = icon
            return icon

        # 2. Dynamic APK stream extraction from real connected phone
        if device_id:
            extracted_icon = cls._try_extract_from_apk(device_id, pkg_name)
            if extracted_icon:
                cls._icon_cache[pkg_name] = extracted_icon
                return extracted_icon

        # 3. Check if we can fetch/render official brand vector icon
        official_icon = cls._try_fetch_or_render_official(pkg_name)
        if official_icon:
            cls._icon_cache[pkg_name] = official_icon
            return official_icon

        # 4. Fluent 2 / iOS Squircle fallback
        fallback_icon = cls._get_fallback_icon(pkg_name)
        cls._icon_cache[pkg_name] = fallback_icon
        return fallback_icon


    @classmethod
    def _generate_brand_icon(cls, pkg_name: str) -> QIcon:
        """ 绘制高饱和度高保真现代化品牌 Squircle 图标 """
        name, bg_hex, symbol, text_color_hex = KNOWN_BRAND_CONFIG[pkg_name]
        
        size = 128
        pix = QPixmap(size, size)
        pix.fill(QColor(0, 0, 0, 0))

        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        # Smooth iOS / Fluent Squircle
        path = QPainterPath()
        radius = 28
        path.addRoundedRect(4, 4, size - 8, size - 8, radius, radius)

        # Background Gradient
        base_color = QColor(bg_hex)
        grad = QLinearGradient(0, 0, 0, size)
        grad.setColorAt(0.0, base_color.lighter(108))
        grad.setColorAt(1.0, base_color.darker(108))
        painter.fillPath(path, grad)

        # Subtle inner border
        painter.setPen(QColor(255, 255, 255, 45))
        painter.drawPath(path)

        # Draw symbol/text
        painter.setPen(QColor(text_color_hex))
        
        font_size = 46 if len(symbol) == 1 else (32 if len(symbol) <= 2 else 24)
        font = QFont("Microsoft YaHei", font_size, QFont.Weight.Bold)
        painter.setFont(font)
        painter.drawText(0, 0, size, size, Qt.AlignmentFlag.AlignCenter, symbol)
        painter.end()

        # Save to disk cache
        cached_path = os.path.join(CACHE_DIR, f"{pkg_name}.png")
        try:
            pix.save(cached_path, "PNG")
        except Exception:
            pass

        return QIcon(pix)

    @classmethod
    def _try_fetch_or_render_official(cls, pkg_name: str) -> Optional[QIcon]:
        """ 从 Simple-Icons / Dashboard-Icons 动态拉取并渲染官方高精度矢量 Logo """
        slug_map = {
            "com.tencent.mm": ("wechat", "#07C160"),
            "com.eg.android.AlipayGphone": ("alipay", "#1677FF"),
            "tv.danmaku.bili": ("bilibili", "#00AEEC"),
            "com.tencent.mobileqq": ("qq", "#12B7F5"),
            "com.ss.android.ugc.aweme": ("tiktok", "#000000"),
            "com.ss.android.ugc.livelite": ("tiktok", "#000000"),
            "com.taobao.taobao": ("taobao", "#FF5000"),
            "com.taobao.idlefish": ("taobao", "#FFDA00"),
            "com.sankuai.meituan": ("meituan", "#FFC300"),
            "com.sina.weibo": ("sinaweibo", "#E6162D"),
            "com.zhihu.android": ("zhihu", "#0066FF"),
            "com.netease.cloudmusic": ("neteasecloudmusic", "#C20C0C"),
            "com.xiaomi.smarthome": ("xiaomi", "#FF6900"),
            "com.xiaomi.router": ("xiaomi", "#00A5FF"),
            "org.telegram.messenger.web": ("telegram", "#26A5E4"),
            "com.twitter.android": ("x", "#000000"),
            "com.google.android.youtube": ("youtube", "#FF0000"),
            "com.openai.chatgpt": ("openai", "#10A37F"),
            "md.obsidian": ("obsidian", "#7C3AED"),
            "com.valvesoftware.steamlink": ("steam", "#171A21"),
            "com.google.android.gm": ("gmail", "#EA4335"),
            "com.instagram.android": ("instagram", "#E4405F"),
            "com.android.chrome": ("googlechrome", "#4285F4"),
            "com.baidu.netdisk": ("baidu", "#06A7FF"),
            "com.baidu.tieba": ("baidu", "#2B5EE8"),
            "com.tencent.wework": ("wechat", "#2589FF"),
            "com.tencent.weread": ("wechat", "#1E8AE8"),
        }

        if pkg_name not in slug_map:
            return None

        slug, bg_hex = slug_map[pkg_name]
        svg_url = f"https://cdn.jsdelivr.net/npm/simple-icons@v14/icons/{slug}.svg"
        cached_path = os.path.join(CACHE_DIR, f"{pkg_name}.png")

        try:
            import urllib.request
            from PyQt6.QtSvg import QSvgRenderer
            req = urllib.request.Request(svg_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=3) as resp:
                svg_data = resp.read()

            renderer = QSvgRenderer(svg_data)
            pix = QPixmap(128, 128)
            pix.fill(QColor(0, 0, 0, 0))
            painter = QPainter(pix)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)

            path = QPainterPath()
            path.addRoundedRect(4, 4, 120, 120, 26, 26)
            painter.fillPath(path, QColor(bg_hex))
            renderer.render(painter, QRectF(24, 24, 80, 80))
            painter.end()

            pix.save(cached_path, "PNG")
            return QIcon(pix)
        except Exception:
            return None

    @classmethod
    def _try_extract_from_apk(cls, device_id: str, pkg_name: str) -> Optional[QIcon]:
        """ 通过 adb exec-out unzip -p 直接流式抽取目标 APK 内的最高清 icon.png/webp """
        try:
            # 1. Get APK remote path
            pm_res = subprocess.run(
                [ADB_BIN, "-s", device_id, "shell", f"pm path {pkg_name}"],
                capture_output=True, text=True, timeout=3, creationflags=subprocess.CREATE_NO_WINDOW
            )
            if pm_res.returncode != 0 or not pm_res.stdout:
                return None

            apk_paths = []
            for line in pm_res.stdout.splitlines():
                line = line.strip()
                if line.startswith("package:"):
                    apk_paths.append(line.replace("package:", "").strip())

            if not apk_paths:
                return None

            # Prefer xxxhdpi or base.apk
            target_apk = next((p for p in apk_paths if "xxxhdpi" in p or "xxhdpi" in p), apk_paths[0])

            # 2. List icon files inside target APK
            unzip_res = subprocess.run(
                [ADB_BIN, "-s", device_id, "shell", f"unzip -l {target_apk}"],
                capture_output=True, text=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW
            )
            if unzip_res.returncode != 0:
                return None

            # Filter icon entries
            candidates = []
            for line in unzip_res.stdout.splitlines():
                parts = line.strip().split()
                if len(parts) >= 4:
                    fname = parts[-1]
                    lower_f = fname.lower()
                    if (lower_f.endswith(".png") or lower_f.endswith(".webp")) and not lower_f.endswith(".9.png"):
                        if "bgmask" in lower_f or "mask" in lower_f or "background" in lower_f:
                            continue
                        if any(k in lower_f for k in ["ic_launcher", "app_icon", "launcher_icon", "appicon", "logo", "icon"]):
                            candidates.append(fname)

            if not candidates:
                return None

            # Sort by name priority and density preference
            def icon_priority_score(name: str) -> int:
                n = name.lower()
                score = 0
                if "ic_launcher" in n: score += 100
                elif "app_icon" in n or "launcher_icon" in n or "appicon" in n: score += 80
                elif "icon" in n: score += 40
                elif "logo" in n: score += 20

                if "xxxhdpi" in n: score += 15
                elif "xxhdpi" in n: score += 10
                elif "xhdpi" in n: score += 5
                return score

            candidates.sort(key=icon_priority_score, reverse=True)
            chosen_icon_path = candidates[0]

            # 3. Stream extracted bytes directly
            out_res = subprocess.run(
                [ADB_BIN, "-s", device_id, "exec-out", f"unzip -p {target_apk} {chosen_icon_path}"],
                capture_output=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW
            )

            if out_res.returncode == 0 and len(out_res.stdout) > 200:
                pix = QPixmap()
                if pix.loadFromData(out_res.stdout):
                    cached_path = os.path.join(CACHE_DIR, f"{pkg_name}.png")
                    pix.save(cached_path, "PNG")
                    return QIcon(pix)


        except Exception:
            pass


        return None

    @classmethod
    def _get_fallback_icon(cls, pkg_name: str) -> QIcon:
        """ 优雅的 Fluent 2 Squircle 渐变回退图标 """
        size = 128
        pix = QPixmap(size, size)
        pix.fill(QColor(0, 0, 0, 0))

        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        # Consistent pleasant hue per package name
        h = abs(hash(pkg_name)) % 360
        c1 = QColor.fromHsl(h, 150, 110)
        c2 = QColor.fromHsl((h + 25) % 360, 160, 80)

        path = QPainterPath()
        path.addRoundedRect(4, 4, size - 8, size - 8, 28, 28)

        grad = QLinearGradient(0, 0, size, size)
        grad.setColorAt(0.0, c1)
        grad.setColorAt(1.0, c2)
        painter.fillPath(path, grad)

        # Inner highlight border
        painter.setPen(QColor(255, 255, 255, 50))
        painter.drawPath(path)

        # Initial letter
        painter.setPen(QColor(255, 255, 255))
        font = QFont("Segoe UI", 48, QFont.Weight.Bold)
        painter.setFont(font)
        letter = pkg_name.split(".")[-1][0].upper() if pkg_name else "A"
        painter.drawText(0, 0, size, size, Qt.AlignmentFlag.AlignCenter, letter)
        painter.end()

        # Save to disk
        cached_path = os.path.join(CACHE_DIR, f"{pkg_name}.png")
        try:
            pix.save(cached_path, "PNG")
        except Exception:
            pass

        return QIcon(pix)
