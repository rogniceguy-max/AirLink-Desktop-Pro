import os
import subprocess
import re
import time
from typing import List, Dict, Optional, Tuple
from PyQt6.QtCore import QThread, pyqtSignal as Signal, QObject

ADB_BIN = os.path.join(os.path.dirname(os.path.dirname(__file__)), "bin", "adb.exe")
if not os.path.exists(ADB_BIN):
    ADB_BIN = "adb"

class AdbEngine:
    @staticmethod
    def run_cmd(args: List[str], timeout: int = 6) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                [ADB_BIN] + args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=subprocess.CREATE_NO_WINDOW
            )

        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(args, 1, "", "执行超时")
        except Exception as e:
            return subprocess.CompletedProcess(args, 1, "", str(e))

    _static_prop_cache: Dict[str, Dict] = {}

    @classmethod
    def get_devices(cls, active_id: str = "") -> List[Dict]:
        res = cls.run_cmd(["devices", "-l"])
        if res.returncode != 0:
            return []

        devices = []
        lines = res.stdout.strip().splitlines()
        for line in lines:
            line = line.strip()
            if not line or line.startswith("List of devices"):
                continue

            parts = re.split(r"\s+", line)
            if len(parts) >= 2:
                device_id = parts[0]
                state = parts[1]

                is_wireless = ":" in device_id or "._adb" in device_id or "tcp" in device_id
                ip = device_id.split(":")[0] if (":" in device_id and not "._" in device_id) else None
                model = "Android Device"
                brand = ""
                android_ver = ""
                battery = None
                latency_ms = None

                if state == "device":
                    # Use cache for static properties to eliminate subprocess churn
                    if device_id in cls._static_prop_cache:
                        cached = cls._static_prop_cache[device_id]
                        brand = cached.get("brand", "")
                        model = cached.get("model", "")
                        android_ver = cached.get("android_ver", "")
                        if not ip: ip = cached.get("ip")
                    else:
                        t0 = time.time()
                        p_res = cls.run_cmd(["-s", device_id, "shell", "getprop ro.product.brand; getprop ro.product.model; getprop ro.build.version.release"], timeout=4)
                        latency_ms = max(5, int((time.time() - t0) * 1000))

                        if p_res.returncode == 0:
                            props = [p.strip() for p in p_res.stdout.splitlines() if p.strip()]
                            if len(props) >= 1: brand = props[0]
                            if len(props) >= 2: model = props[1]
                            if len(props) >= 3: android_ver = props[2]

                        # Get IP if not wireless
                        if not ip:
                            ip_res = cls.run_cmd(["-s", device_id, "shell", "ip -f inet addr show wlan0 || ip route"], timeout=3)
                            if ip_res.returncode == 0:
                                m = re.search(r"inet\s+(\d+\.\d+\.\d+\.\d+)", ip_res.stdout) or re.search(r"src\s+(\d+\.\d+\.\d+\.\d+)", ip_res.stdout)
                                if m: ip = m.group(1)

                        cls._static_prop_cache[device_id] = {
                            "brand": brand,
                            "model": model,
                            "android_ver": android_ver,
                            "ip": ip
                        }

                    # 仅为当前活跃设备探测动态电池与实时延迟 避免多设备时子进程并发雪崩
                    should_probe = (not active_id or device_id == active_id)
                    if should_probe:
                        t_ping0 = time.time()
                        b_res = cls.run_cmd(["-s", device_id, "shell", "dumpsys battery"], timeout=3)
                        measured_lat = int((time.time() - t_ping0) * 1000)
                        if measured_lat > 0:
                            latency_ms = max(4, measured_lat)

                        if b_res.returncode == 0:
                            l_m = re.search(r"level:\s*(\d+)", b_res.stdout, re.I)
                            s_m = re.search(r"status:\s*(\d+)", b_res.stdout, re.I)
                            level = int(l_m.group(1)) if l_m else 100
                            is_charging = int(s_m.group(1)) in (2, 5) if s_m else False
                            battery = {"level": level, "charging": is_charging}
                            cls._static_prop_cache[device_id]["battery"] = battery
                            cls._static_prop_cache[device_id]["latency_ms"] = latency_ms
                    else:
                        cached_bat = cls._static_prop_cache.get(device_id, {})
                        battery = cached_bat.get("battery", {"level": 100, "charging": False})
                        latency_ms = cached_bat.get("latency_ms", 20)



                devices.append({
                    "id": device_id,
                    "state": state,
                    "brand": brand or "Android",
                    "model": model or device_id,
                    "android_ver": android_ver,
                    "is_wireless": is_wireless,
                    "ip": ip,
                    "battery": battery,
                    "latency_ms": latency_ms or 20
                })

        return devices

    @classmethod
    def pair_and_connect(cls, ip: str, pair_port: str, code: str, connect_port: Optional[str] = None) -> Tuple[bool, str]:
        if not ip or not pair_port or not code:
            return False, "请提供完整的 IP 地址、配对端口和 6 位配对码"

        pair_target = f"{ip}:{pair_port}"
        p_res = cls.run_cmd(["pair", pair_target, code], timeout=10)
        
        pair_success = ("Successfully paired" in p_res.stdout or "paired to" in p_res.stdout)
        if not pair_success:
            err_msg = p_res.stderr or p_res.stdout or "配对失败，请检查 IP、配对端口与配对码"
            return False, f"配对失败: {err_msg}"

        conn_target = f"{ip}:{connect_port}" if connect_port else f"{ip}:{pair_port}"
        c_res = cls.run_cmd(["connect", conn_target], timeout=6)
        if "connected to" in c_res.stdout or "already connected" in c_res.stdout:
            return True, f"配对成功并已连接至 {conn_target}"

        return True, "配对成功。请查看手机无线调试主界面的服务端口，并在快速连接中输入连接。"

    @classmethod
    def connect_tcp(cls, ip: str, port: str = "5555") -> Tuple[bool, str]:
        target = f"{ip}:{port}"
        res = cls.run_cmd(["connect", target], timeout=6)
        if "connected to" in res.stdout or "already connected" in res.stdout:
            return True, f"已成功无线连接至 {target}"
        return False, res.stderr or res.stdout or "连接失败，请确认手机已开启无线调试且端口正确"

    @classmethod
    def disconnect_tcp(cls, target: str) -> Tuple[bool, str]:
        res = cls.run_cmd(["disconnect", target], timeout=4)
        return res.returncode == 0, res.stdout or res.stderr

    @classmethod
    def switch_to_tcpip(cls, device_id: str) -> Tuple[bool, str]:
        res = cls.run_cmd(["-s", device_id, "tcpip", "5555"], timeout=6)
        if res.returncode == 0 or "restarting in TCP mode" in res.stdout:
            return True, "已成功开启 5555 无线端口，现在可以拔掉 USB 数据线"
        return False, res.stderr or res.stdout or "切换 TCP 模式失败"

    @classmethod
    def get_installed_apps(cls, device_id: str) -> List[Dict]:
        res = cls.run_cmd(["-s", device_id, "shell", "pm list packages -3"], timeout=6)
        packages = []
        if res.returncode == 0:
            for l in res.stdout.splitlines():
                pkg = l.replace("package:", "").strip()
                if pkg: packages.append(pkg)

        known_apps = {
            "com.tencent.mm": "微信",
            "com.eg.android.AlipayGphone": "支付宝",
            "tv.danmaku.bili": "哔哩哔哩",
            "com.tencent.mobileqq": "QQ",
            "com.ss.android.ugc.aweme": "抖音",
            "com.ss.android.ugc.livelite": "抖音极速版",
            "com.taobao.taobao": "淘宝",
            "com.taobao.idlefish": "闲鱼",
            "com.sankuai.meituan": "美团",
            "com.zhihu.android": "知乎",
            "com.xunmeng.pinduoduo": "拼多多",
            "com.jingdong.app.mall": "京东",
            "com.netease.cloudmusic": "网易云音乐",
            "com.tencent.qqmusic": "QQ音乐",
            "com.autonavi.minimap": "高德地图",
            "com.baidu.netdisk": "百度网盘",
            "com.baidu.tieba": "百度贴吧",
            "com.sina.weibo": "微博",
            "com.coolapk.market": "酷安",
            "com.android.chrome": "Chrome",
            "org.mozilla.firefox": "Firefox",
            "com.microsoft.emmx": "Edge",
            "com.bilibili.comic": "哔哩漫画",
            "com.android.settings": "系统设置",
            "org.telegram.messenger.web": "Telegram",
            "com.twitter.android": "X",
            "com.google.android.youtube": "YouTube",
            "com.openai.chatgpt": "ChatGPT",
            "com.tencent.weread": "微信读书",
            "com.tencent.wework": "企业微信",
            "org.localsend.localsend_app": "LocalSend",
            "md.obsidian": "Obsidian",
            "com.quark.browser": "夸克",
            "com.intsig.camscanner": "扫描全能王",
            "com.valvesoftware.steamlink": "Steam",
            "com.max.xiaoheihe": "小黑盒",
            "com.xiaomi.smarthome": "米家",
            "com.xiaomi.router": "小米路由器",
            "com.unionpay": "云闪付",
            "com.hpbr.bosszhipin": "BOSS直聘",
            "com.xiachufang": "下厨房",
            "com.bambulab.creator": "拓竹 Handy",
            "com.oray.sunlogin": "向日葵",
            "com.microsoft.rdc.androidx": "远程桌面",
            "com.miui.calculator": "计算器",
            "com.miui.notes": "便签",
            "com.miui.weather2": "天气",
            "com.miui.cleanmaster": "垃圾清理",
            "com.sf.activity": "顺丰速运",
            "com.ct.client": "中国电信",
            "com.v2ray.ang": "v2rayNG",
            "com.google.android.gm": "Gmail",
            "com.google.android.apps.authenticator2": "身份验证器",
            "com.google.android.apps.bard": "Gemini",
            "com.instagram.android": "Instagram",
            "cn.wps.moffice_eng.xiaomi.lite": "WPS Office",
            "cn.xiaochuankeji.tieba": "最右",
            "cmb.pb": "招商银行",
            "com.cmbchina.ccd.pluto.cmbActivity": "掌上生活",
            "com.spdbccc.app": "浦发信用卡",
            "cn.com.spdb.mobilebank.per": "浦发银行",
            "com.icbc": "中国工商银行",
            "com.whrcbank.mbank": "武汉农商行",
            "cn.gov.tax.its": "个人所得税",
            "com.edifier.edifierconnect": "漫步者 Connect",
            "com.xjs.ehviewer": "EhViewer",
            "com.duokan.reader": "多看阅读",
            "com.android.deskclock": "时钟",
            "com.android.email": "电子邮件",
            "com.android.calendar": "日历",
            "com.android.soundrecorder": "录音机",
            "com.miui.compass": "指南针",
            "com.miui.gallery": "相册",
            "com.miui.player": "小米音乐",
            "com.miui.video": "小米视频",
            "com.pccw.clubsim": "Club Sim",
            "com.wakdev.nfctools.pro": "NFC Tools",
            "com.ugreen.pro": "绿联",
            "com.rookiestudio.perfectviewer": "Perfect Viewer",
            "com.pixelballoon.tapknight": "点杀泰坦",
            "com.alibaba.wireless": "阿里巴巴"
        }

        app_list = []
        for pkg in packages:
            name = known_apps.get(pkg, pkg.split(".")[-1].capitalize())
            app_list.append({
                "pkg": pkg,
                "name": name,
                "is_popular": pkg in known_apps
            })

        app_list.sort(key=lambda x: (not x["is_popular"], x["name"]))
        return app_list

    @classmethod
    def get_app_name(cls, pkg: str) -> str:
        name_map = {
            "com.tencent.mm": "微信",
            "com.eg.android.AlipayGphone": "支付宝",
            "tv.danmaku.bili": "哔哩哔哩",
            "com.tencent.mobileqq": "QQ",
            "com.ss.android.ugc.aweme": "抖音",
            "com.ss.android.ugc.livelite": "抖音极速版",
            "com.taobao.taobao": "淘宝",
            "com.taobao.idlefish": "闲鱼",
            "com.sankuai.meituan": "美团",
            "com.zhihu.android": "知乎",
            "com.xunmeng.pinduoduo": "拼多多",
            "com.jingdong.app.mall": "京东",
            "com.netease.cloudmusic": "网易云音乐",
            "com.tencent.qqmusic": "QQ音乐",
            "com.autonavi.minimap": "高德地图",
            "com.baidu.netdisk": "百度网盘",
            "com.baidu.tieba": "百度贴吧",
            "com.sina.weibo": "微博",
            "com.coolapk.market": "酷安",
            "com.android.chrome": "Chrome",
            "org.mozilla.firefox": "Firefox",
            "com.microsoft.emmx": "Edge",
            "com.bilibili.comic": "哔哩漫画",
            "com.android.settings": "系统设置",
            "org.telegram.messenger.web": "Telegram",
            "com.twitter.android": "X",
            "com.google.android.youtube": "YouTube",
            "com.openai.chatgpt": "ChatGPT",
            "com.tencent.weread": "微信读书",
            "com.tencent.wework": "企业微信",
            "org.localsend.localsend_app": "LocalSend",
            "md.obsidian": "Obsidian",
            "com.quark.browser": "夸克",
            "com.intsig.camscanner": "扫描全能王",
            "com.valvesoftware.steamlink": "Steam",
            "com.max.xiaoheihe": "小黑盒",
            "com.xiaomi.smarthome": "米家",
            "com.xiaomi.router": "小米路由器",
            "com.unionpay": "云闪付",
            "com.hpbr.bosszhipin": "BOSS直聘",
            "com.xiachufang": "下厨房",
            "com.bambulab.creator": "拓竹 Handy",
            "com.oray.sunlogin": "向日葵",
            "com.microsoft.rdc.androidx": "远程桌面",
            "com.miui.calculator": "计算器",
            "com.miui.notes": "便签",
            "com.miui.weather2": "天气",
            "com.miui.cleanmaster": "垃圾清理",
            "com.sf.activity": "顺丰速运",
            "com.ct.client": "中国电信",
            "com.v2ray.ang": "v2rayNG",
            "com.google.android.gm": "Gmail",
            "com.google.android.apps.authenticator2": "身份验证器",
            "com.google.android.apps.bard": "Gemini",
            "com.instagram.android": "Instagram",
            "cn.wps.moffice_eng.xiaomi.lite": "WPS Office",
            "cn.xiaochuankeji.tieba": "最右",
            "cmb.pb": "招商银行",
            "com.cmbchina.ccd.pluto.cmbActivity": "掌上生活",
            "com.spdbccc.app": "浦发信用卡",
            "cn.com.spdb.mobilebank.per": "浦发银行",
            "com.icbc": "中国工商银行",
            "com.whrcbank.mbank": "武汉农商行",
            "cn.gov.tax.its": "个人所得税",
            "com.edifier.edifierconnect": "漫步者 Connect",
            "com.xjs.ehviewer": "EhViewer",
            "com.duokan.reader": "多看阅读",
            "com.android.deskclock": "时钟",
            "com.android.email": "电子邮件",
            "com.android.calendar": "日历",
            "com.android.soundrecorder": "录音机",
            "com.miui.compass": "指南针",
            "com.miui.gallery": "相册",
            "com.miui.player": "小米音乐",
            "com.miui.video": "小米视频",
            "com.pccw.clubsim": "Club Sim",
            "com.wakdev.nfctools.pro": "NFC Tools",
            "com.ugreen.pro": "绿联",
            "com.rookiestudio.perfectviewer": "Perfect Viewer",
            "com.pixelballoon.tapknight": "点杀泰坦",
            "com.alibaba.wireless": "阿里巴巴"
        }
        return name_map.get(pkg, pkg.split(".")[-1].capitalize())


    @classmethod
    def scan_mdns_devices(cls) -> List[Dict]:
        """ 扫描局域网内广播的 ADB 无线调试设备 (Android 11+ mDNS 零配置发现) """
        res = cls.run_cmd(["mdns", "services"], timeout=3)
        if res.returncode != 0:
            return []

        discovered = []
        for line in res.stdout.splitlines():
            line = line.strip()
            if not line or "List of discovered" in line or "mdns daemon" in line:
                continue
            parts = line.split()
            if len(parts) >= 3:
                name = parts[0]
                svc_type = parts[1]
                addr = parts[2]
                if ":" in addr:
                    ip, port = addr.split(":", 1)
                    discovered.append({
                        "name": name,
                        "service": svc_type,
                        "addr": addr,
                        "ip": ip,
                        "port": port
                    })
        return discovered

    @classmethod
    def push_file(cls, device_id: str, local_path: str, remote_dir: str = "/sdcard/Download/") -> Tuple[bool, str]:
        res = cls.run_cmd(["-s", device_id, "push", local_path, remote_dir], timeout=60)
        return res.returncode == 0, res.stdout or res.stderr

    @classmethod
    def install_apk(cls, device_id: str, apk_path: str) -> Tuple[bool, str]:
        res = cls.run_cmd(["-s", device_id, "install", "-r", apk_path], timeout=60)
        return res.returncode == 0, res.stdout or res.stderr


class DeviceScanWorker(QThread):
    devices_updated = Signal(list)
    mdns_updated = Signal(list)

    def __init__(self, parent=None):
        super().__init__(None)
        self.running = True
        self.active_id = ""
        self._loop_count = 0

    def set_active_device(self, dev_id: str):
        self.active_id = dev_id

    def run(self):
        while self.running:
            devices = AdbEngine.get_devices(active_id=self.active_id)
            self.devices_updated.emit(devices)

            self._loop_count += 1
            if self._loop_count % 3 == 0:
                mdns_devs = AdbEngine.scan_mdns_devices()
                self.mdns_updated.emit(mdns_devs)

            self.msleep(4000)

    def stop(self):
        self.running = False
        self.wait()


