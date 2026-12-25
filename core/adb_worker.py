import os
import re
import subprocess
import threading
import time
from typing import Dict, List, Optional, Set, Tuple
from PyQt6.QtCore import QThread, pyqtSignal as Signal

from core.adb_protocol import ADB_BIN, default_adb

_CREATION_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_RE_INET = re.compile(r"inet\s+(\d+\.\d+\.\d+\.\d+)")
_RE_SRC = re.compile(r"src\s+(\d+\.\d+\.\d+\.\d+)")
_RE_LEVEL = re.compile(r"level:\s*(\d+)", re.I)
_RE_STATUS = re.compile(r"status:\s*(\d+)", re.I)


class AdbEngine:
    """
    ADB 引擎（性能加固版）：
    - `_static_prop_cache` 加锁保护，仅在 `getprop` 成功时写入，断线自动失效。
    - 显式断开无线设备时同步通知看门狗停止自动重连。
    """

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
                creationflags=_CREATION_FLAGS,
            )
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(args, 1, "", "执行超时")
        except Exception as e:
            return subprocess.CompletedProcess(args, 1, "", str(e))

    _cache_lock = threading.Lock()
    _static_prop_cache: Dict[str, Dict] = {}
    _manually_disconnected_ips: Set[str] = set()

    @classmethod
    def _parse_devices_output(cls, raw: str, active_id: str = "") -> List[Dict]:
        devices: List[Dict] = []
        seen_online: Set[str] = set()

        for line in raw.strip().splitlines():
            line = line.strip()
            if not line or line.startswith("List of devices"):
                continue

            parts = line.split()
            if len(parts) < 2:
                continue

            device_id = parts[0]
            state = parts[1]

            is_wireless = ":" in device_id or "._adb" in device_id or "tcp" in device_id
            ip = device_id.split(":")[0] if (":" in device_id and "._" not in device_id) else None
            model = "Android Device"
            brand = ""
            android_ver = ""
            battery = None
            latency_ms = None

            if state == "device":
                seen_online.add(device_id)
                with cls._cache_lock:
                    cached = dict(cls._static_prop_cache.get(device_id, {}))

                if cached.get("props_ok"):
                    brand = cached.get("brand", "")
                    model = cached.get("model", "")
                    android_ver = cached.get("android_ver", "")
                    if not ip:
                        ip = cached.get("ip")
                else:
                    props_ok = False
                    t0 = time.monotonic()
                    try:
                        prop_out = default_adb.shell(
                            device_id,
                            "getprop ro.product.brand; getprop ro.product.model; getprop ro.build.version.release",
                            timeout=3.5,
                        )
                        latency_ms = max(4, int((time.monotonic() - t0) * 1000))
                        props = [p.strip() for p in prop_out.splitlines() if p.strip()]
                        if props:
                            props_ok = True
                            brand = props[0]
                            if len(props) >= 2:
                                model = props[1]
                            if len(props) >= 3:
                                android_ver = props[2]
                    except Exception:
                        pass

                    if not ip:
                        try:
                            ip_out = default_adb.shell(
                                device_id,
                                "ip -f inet addr show wlan0 || ip route",
                                timeout=2.5,
                            )
                            m = _RE_INET.search(ip_out) or _RE_SRC.search(ip_out)
                            if m:
                                ip = m.group(1)
                        except Exception:
                            pass

                    if props_ok:
                        with cls._cache_lock:
                            cls._static_prop_cache[device_id] = {
                                "props_ok": True,
                                "brand": brand,
                                "model": model,
                                "android_ver": android_ver,
                                "ip": ip,
                            }

                should_probe = not active_id or device_id == active_id
                if should_probe:
                    t_ping0 = time.monotonic()
                    try:
                        b_out = default_adb.shell(device_id, "dumpsys battery", timeout=2.5)
                        measured_lat = int((time.monotonic() - t_ping0) * 1000)
                        if measured_lat > 0:
                            latency_ms = max(2, measured_lat)
                        l_m = _RE_LEVEL.search(b_out)
                        s_m = _RE_STATUS.search(b_out)
                        level = int(l_m.group(1)) if l_m else 100
                        is_charging = int(s_m.group(1)) in (2, 5) if s_m else False
                        battery = {"level": level, "charging": is_charging}
                        with cls._cache_lock:
                            cls._static_prop_cache.setdefault(device_id, {})["battery"] = battery
                            cls._static_prop_cache[device_id]["latency_ms"] = latency_ms
                    except Exception:
                        battery = cached.get("battery", {"level": 100, "charging": False})
                        latency_ms = cached.get("latency_ms", 20)
                else:
                    battery = cached.get("battery", {"level": 100, "charging": False})
                    latency_ms = cached.get("latency_ms", 20)

            devices.append({
                "id": device_id,
                "state": state,
                "brand": brand or "Android",
                "model": model or device_id,
                "android_ver": android_ver,
                "is_wireless": is_wireless,
                "ip": ip,
                "battery": battery,
                "latency_ms": latency_ms or 20,
            })

        # Clear static prop cache for devices no longer online so IP/device changes stay fresh
        with cls._cache_lock:
            for stale_id in [k for k in cls._static_prop_cache if k not in seen_online]:
                cls._static_prop_cache.pop(stale_id, None)

        return devices

    @classmethod
    def get_devices(cls, active_id: str = "") -> List[Dict]:
        try:
            raw = default_adb.devices_raw(long_format=True, timeout=4.0)
            return cls._parse_devices_output(raw, active_id=active_id)
        except Exception:
            res = cls.run_cmd(["devices", "-l"])
            if res.returncode != 0:
                return []
            return cls._parse_devices_output(res.stdout, active_id=active_id)

    @classmethod
    def pair_and_connect(
        cls,
        ip: str,
        pair_port: str,
        code: str,
        connect_port: Optional[str] = None,
    ) -> Tuple[bool, str]:
        if not ip or not pair_port or not code:
            return False, "请提供完整的 IP 地址、配对端口和 6 位配对码"

        pair_target = f"{ip}:{pair_port}"
        p_res = cls.run_cmd(["pair", pair_target, code], timeout=10)

        pair_success = "Successfully paired" in p_res.stdout or "paired to" in p_res.stdout
        if not pair_success:
            err_msg = p_res.stderr or p_res.stdout or "配对失败，请检查 IP、配对端口与配对码"
            return False, f"配对失败: {err_msg}"

        conn_target = f"{ip}:{connect_port}" if connect_port else f"{ip}:{pair_port}"
        ok, _ = cls.connect_tcp(ip, connect_port or pair_port)
        if ok:
            return True, f"配对成功并已连接至 {conn_target}"

        return True, "配对成功。请查看手机无线调试主界面的服务端口，并在快速连接中输入连接。"

    @classmethod
    def connect_tcp(cls, ip: str, port: str = "5555") -> Tuple[bool, str]:
        bare_ip = ip.split(":")[0]
        with cls._cache_lock:
            cls._manually_disconnected_ips.discard(bare_ip)

        target = f"{ip}:{port}" if ":" not in ip else ip
        try:
            out = default_adb.connect(target, timeout=4.0)
            if "connected to" in out or "already connected" in out:
                return True, f"已成功无线连接至 {target}"
            return False, out or "连接失败，请确认手机已开启无线调试且端口正确"
        except Exception:
            res = cls.run_cmd(["connect", target], timeout=5)
            if "connected to" in res.stdout or "already connected" in res.stdout:
                return True, f"已成功无线连接至 {target}"
            return False, res.stderr or res.stdout or "连接失败，请确认手机已开启无线调试且端口正确"

    @classmethod
    def connect_mdns_service(cls, service_name_or_addr: str) -> bool:
        try:
            out = default_adb.connect(service_name_or_addr, timeout=2.5)
            return "connected to" in out or "already connected" in out
        except Exception:
            return False

    @classmethod
    def disconnect_tcp(cls, target: str) -> Tuple[bool, str]:
        bare_ip = target.split(":")[0]
        with cls._cache_lock:
            cls._manually_disconnected_ips.add(bare_ip)
            cls._static_prop_cache.pop(target, None)
        try:
            out = default_adb.disconnect(target, timeout=4.0)
            return True, out
        except Exception:
            res = cls.run_cmd(["disconnect", target], timeout=4)
            return res.returncode == 0, res.stdout or res.stderr

    @classmethod
    def switch_to_tcpip(cls, device_id: str) -> Tuple[bool, str]:
        try:
            out = default_adb.tcpip(device_id, port=5555, timeout=6.0)
            if "restarting in TCP mode" in out or out == "":
                return True, "已成功开启 5555 无线端口，现在可以拔掉 USB 数据线"
            return False, out
        except Exception:
            res = cls.run_cmd(["-s", device_id, "tcpip", "5555"], timeout=6)
            if res.returncode == 0 or "restarting in TCP mode" in res.stdout:
                return True, "已成功开启 5555 无线端口，现在可以拔掉 USB 数据线"
            return False, res.stderr or res.stdout or "切换 TCP 模式失败"

    @classmethod
    def get_installed_apps(cls, device_id: str, force_refresh: bool = False) -> List[Dict]:
        from core.icon_extractor import IconExtractor
        return IconExtractor.sync_device_apps(device_id, force_refresh=force_refresh)

    @classmethod
    def get_app_name(cls, pkg: str) -> str:
        from core.icon_extractor import IconExtractor
        return IconExtractor.get_app_name(pkg)

    @classmethod
    def scan_mdns_devices(cls) -> List[Dict]:
        raw = ""
        try:
            raw = default_adb.mdns_services_raw(timeout=2.5)
        except Exception:
            res = cls.run_cmd(["mdns", "services"], timeout=3)
            if res.returncode == 0:
                raw = res.stdout

        discovered: List[Dict] = []
        for line in raw.splitlines():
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
                        "port": port,
                    })
        return discovered

    @classmethod
    def push_file(cls, device_id: str, local_path: str, remote_dir: str = "/sdcard/Download/") -> Tuple[bool, str]:
        if not os.path.isfile(local_path):
            return False, "本地文件不存在"
        if not remote_dir.endswith("/"):
            remote_dir += "/"
        remote_path = remote_dir + os.path.basename(local_path)
        try:
            default_adb.sync_send(device_id, local_path, remote_path, timeout=30.0)
            return True, f"已上传: {os.path.basename(local_path)}"
        except Exception:
            res = cls.run_cmd(["-s", device_id, "push", local_path, remote_dir], timeout=60)
            return res.returncode == 0, res.stdout or res.stderr

    @classmethod
    def install_apk(cls, device_id: str, apk_path: str) -> Tuple[bool, str]:
        res = cls.run_cmd(["-s", device_id, "install", "-r", apk_path], timeout=60)
        return res.returncode == 0, res.stdout or res.stderr


class DeviceScanWorker(QThread):
    """
    事件驱动设备监听线程（性能加固版）：
    - 后台长连 `host:track-devices` 毫秒级触发。
    - mDNS 自动重连按 IP 键退避（抵抗 Android 11+ 随机 TLS 端口轮换），带最大重试次数上限，
      且尊重用户主动断开操作，不再阻塞主设备扫描循环。
    """

    devices_updated = Signal(list)
    mdns_updated = Signal(list)

    def __init__(self, parent=None):
        super().__init__(None)
        self.running = True
        self.active_id = ""
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._tracker_thread: Optional[threading.Thread] = None
        self._known_wireless_ips: Set[str] = set()
        # ip -> (next_try_ts, delay_s, retry_count)
        self._reconnect_backoff: Dict[str, Tuple[float, float, int]] = {}

    def set_active_device(self, dev_id: str):
        self.active_id = dev_id

    def _on_track_push(self, _raw: str):
        self._wake_event.set()

    def _try_mdns_auto_reconnect(self, current_devices: List[Dict], mdns_devs: List[Dict]):
        online_ids = {d["id"] for d in current_devices if d.get("state") == "device"}
        online_ips = {d.get("ip") for d in current_devices if d.get("state") == "device" and d.get("ip")}

        with AdbEngine._cache_lock:
            manual_off = set(AdbEngine._manually_disconnected_ips)

        self._known_wireless_ips.difference_update(manual_off)

        for d in current_devices:
            if d.get("state") == "device" and d.get("is_wireless") and d.get("ip"):
                ip = d["ip"]
                if ip not in manual_off:
                    self._known_wireless_ips.add(ip)
                    self._reconnect_backoff.pop(ip, None)

        if not self._known_wireless_ips:
            return

        now = time.monotonic()
        for svc in mdns_devs:
            if self._stop_event.is_set():
                return
            if "_adb-tls-connect._tcp" not in svc.get("service", ""):
                continue
            ip = svc.get("ip", "")
            addr = svc.get("addr", "")
            if not ip or ip not in self._known_wireless_ips or ip in manual_off:
                continue
            if ip in online_ips or addr in online_ids:
                continue

            next_ts, delay, attempts = self._reconnect_backoff.get(ip, (0.0, 2.0, 0))
            if attempts >= 6 or now < next_ts:
                continue

            # Single bounded 2.5s connect attempt (prefer exact ip:port from current mDNS record)
            if AdbEngine.connect_mdns_service(addr):
                self._reconnect_backoff.pop(ip, None)
                self._wake_event.set()
            else:
                self._reconnect_backoff[ip] = (now + delay, min(delay * 2.0, 30.0), attempts + 1)

    def run(self):
        self._stop_event.clear()
        self._tracker_thread = threading.Thread(
            target=default_adb.track_devices,
            args=(self._stop_event, self._on_track_push),
            daemon=True,
            name="adb-track-devices",
        )
        self._tracker_thread.start()

        last_mdns_ts = 0.0
        while self.running and not self._stop_event.is_set():
            self._wake_event.clear()
            devices = AdbEngine.get_devices(active_id=self.active_id)
            if self._stop_event.is_set():
                break
            self.devices_updated.emit(devices)

            now = time.monotonic()
            has_online = any(d.get("state") == "device" for d in devices)
            mdns_interval = 6.0 if not has_online else 16.0
            if now - last_mdns_ts >= mdns_interval:
                last_mdns_ts = now
                mdns_devs = AdbEngine.scan_mdns_devices()
                if not self._stop_event.is_set():
                    self.mdns_updated.emit(mdns_devs)
                    self._try_mdns_auto_reconnect(devices, mdns_devs)

            self._wake_event.wait(timeout=8.0)

    def stop(self):
        self.running = False
        self._stop_event.set()
        self._wake_event.set()
        if self._tracker_thread and self._tracker_thread.is_alive():
            self._tracker_thread.join(timeout=1.5)
        self.wait(4000)
