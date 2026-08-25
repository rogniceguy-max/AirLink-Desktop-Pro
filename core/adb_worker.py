import subprocess
import re
import time
from typing import List, Dict, Optional, Tuple
from PyQt6.QtCore import QThread, pyqtSignal as Signal, QObject

class AdbEngine:
    @staticmethod
    def run_cmd(args: List[str], timeout: int = 6) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                ["adb"] + args,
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

    @classmethod
    def get_devices(cls) -> List[Dict]:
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
                    # Get device brand, model, Android version
                    t0 = time.time()
                    p_res = cls.run_cmd(["-s", device_id, "shell", "getprop ro.product.brand; getprop ro.product.model; getprop ro.build.version.release"], timeout=4)
                    latency_ms = int((time.time() - t0) * 1000)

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

                    # Get Battery
                    b_res = cls.run_cmd(["-s", device_id, "shell", "dumpsys battery"], timeout=3)
                    if b_res.returncode == 0:
                        l_m = re.search(r"level:\s*(\d+)", b_res.stdout, re.I)
                        s_m = re.search(r"status:\s*(\d+)", b_res.stdout, re.I)
                        level = int(l_m.group(1)) if l_m else 100
                        is_charging = int(s_m.group(1)) in (2, 5) if s_m else False
                        battery = {"level": level, "charging": is_charging}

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
            "com.tencent.mobileqq": "QQ",
            "com.ss.android.ugc.aweme": "抖音",
            "tv.danmaku.bili": "哔哩哔哩",
            "com.autonavi.minimap": "高德地图",
            "com.sina.weibo": "微博",
            "com.zhihu.android": "知乎",
            "com.xunmeng.pinduoduo": "拼多多",
            "com.taobao.taobao": "淘宝",
            "com.jingdong.app.mall": "京东",
            "com.netease.cloudmusic": "网易云音乐",
            "com.tencent.qqmusic": "QQ音乐",
            "com.coolapk.market": "酷安",
            "com.android.chrome": "Chrome",
            "org.mozilla.firefox": "Firefox",
            "com.microsoft.emmx": "Edge",
            "com.bilibili.comic": "哔哩漫画",
            "com.android.settings": "系统设置"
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
    def push_file(cls, device_id: str, local_path: str, remote_dir: str = "/sdcard/Download/") -> Tuple[bool, str]:
        res = cls.run_cmd(["-s", device_id, "push", local_path, remote_dir], timeout=60)
        return res.returncode == 0, res.stdout or res.stderr

    @classmethod
    def install_apk(cls, device_id: str, apk_path: str) -> Tuple[bool, str]:
        res = cls.run_cmd(["-s", device_id, "install", "-r", apk_path], timeout=60)
        return res.returncode == 0, res.stdout or res.stderr


class DeviceScanWorker(QThread):
    devices_updated = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.running = True

    def run(self):
        while self.running:
            devices = AdbEngine.get_devices()
            self.devices_updated.emit(devices)
            self.msleep(2500)

    def stop(self):
        self.running = False
        self.wait()
