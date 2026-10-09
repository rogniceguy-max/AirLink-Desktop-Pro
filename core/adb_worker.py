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
    def get_installed_apps(cls, device_id: str, force_refresh: bool = False) -> List[Dict]:
        """ 通过 IconExtractor 原生同步手机已安装应用及真实系统名称与图标 """
        from core.icon_extractor import IconExtractor
        return IconExtractor.sync_device_apps(device_id, force_refresh=force_refresh)

    @classmethod
    def get_app_name(cls, pkg: str) -> str:
        """ 获取应用的系统真实名称 """
        from core.icon_extractor import IconExtractor
        return IconExtractor.get_app_name(pkg)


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


