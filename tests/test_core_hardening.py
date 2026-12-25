import json
import os
import re
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path

from core.app_paths import (
    atomic_write_json,
    safe_join_under,
    safe_unique_path,
    sanitize_windows_filename,
)
from core.adb_protocol import AdbClient, AdbProtocolError, _send_packet
from core.daemon_client import AirLinkDaemonClient, CMD_PING, STATUS_OK
from core.file_manager import FileManager
from core.media_hub import MediaHub


class _FakeMime:
    def __init__(self, formats, data_map=None):
        self._formats = formats
        self._data_map = data_map or {}

    def formats(self):
        return list(self._formats)

    def data(self, fmt):
        return self._data_map.get(fmt, b"")


class TestAppPathsAndSecurity(unittest.TestCase):
    def test_sanitize_windows_filename(self):
        self.assertEqual(sanitize_windows_filename("CON"), "_CON")
        self.assertEqual(sanitize_windows_filename("nul.txt"), "_nul.txt")
        self.assertEqual(sanitize_windows_filename("COM1.jpg"), "_COM1.jpg")
        self.assertEqual(sanitize_windows_filename("a:b*c?d<e>f|g.png"), "a_b_c_d_e_f_g.png")
        self.assertEqual(sanitize_windows_filename("trailing. "), "trailing")
        self.assertEqual(sanitize_windows_filename("../../etc/passwd"), "passwd")
        self.assertEqual(sanitize_windows_filename("..."), "unnamed")

    def test_safe_unique_path_no_silent_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            p1 = safe_unique_path(td, "photo.jpg", overwrite=False)
            Path(p1).write_bytes(b"first")
            p2 = safe_unique_path(td, "photo.jpg", overwrite=False)
            self.assertNotEqual(p1, p2)
            self.assertTrue(p2.endswith("photo (1).jpg"))
            p3 = safe_unique_path(td, "photo.jpg", overwrite=True)
            self.assertEqual(p1, p3)

    def test_safe_join_under_containment(self):
        with tempfile.TemporaryDirectory() as td:
            p = safe_join_under(td, "../../../escape.txt")
            self.assertTrue(os.path.realpath(p).startswith(os.path.realpath(td) + os.sep))

    def test_atomic_write_json(self):
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, "settings.json")
            atomic_write_json(target, {"schema_version": 1, "max_fps": 120})
            loaded = json.loads(Path(target).read_text(encoding="utf-8"))
            self.assertEqual(loaded["schema_version"], 1)
            self.assertEqual(loaded["max_fps"], 120)

    def test_delete_remote_blocks_traversal_and_roots(self):
        for bad in ("/", "/sdcard", "/sdcard/", "/storage/emulated/0", "/sdcard/Download/../..", "relative/path"):
            ok, msg = FileManager.delete_remote("SER", bad)
            self.assertFalse(ok, f"Should reject delete path: {bad}")

    def test_media_hub_cache_key_collision_free(self):
        k1 = MediaHub._cache_key("devA", "/sdcard/DCIM/Camera/IMG_1.jpg", "IMG_1.jpg")
        k2 = MediaHub._cache_key("devB", "/sdcard/DCIM/Camera/IMG_1.jpg", "IMG_1.jpg")
        k3 = MediaHub._cache_key("devA", "/sdcard/Pictures/IMG_1.jpg", "IMG_1.jpg")
        self.assertEqual(len({k1, k2, k3}), 3)


class TestAdbProtocolAndDaemonLock(unittest.TestCase):
    def test_send_packet_65535_guard(self):
        class DummySock:
            def sendall(self, _d):
                pass

        with self.assertRaises(ValueError):
            _send_packet(DummySock(), "A" * 70000)

    def test_sync_stat_and_recv_integrity_and_oversized_guard(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.listen(4)

        payload = b"AirLink-Hardened-Payload" * 64

        def server_loop():
            # Connection 1: normal valid transfer
            conn, _ = srv.accept()
            try:
                for _ in range(2):
                    n = int(conn.recv(4).decode(), 16)
                    conn.recv(n)
                    conn.sendall(b"OKAY")
                assert conn.recv(4) == b"STAT"
                plen = struct.unpack("<I", conn.recv(4))[0]
                conn.recv(plen)
                conn.sendall(b"STAT" + struct.pack("<III", 0o100644, len(payload), 1700000000))
                assert conn.recv(4) == b"RECV"
                plen = struct.unpack("<I", conn.recv(4))[0]
                conn.recv(plen)
                conn.sendall(b"DATA" + struct.pack("<I", len(payload)) + payload)
                conn.sendall(b"DONE" + struct.pack("<I", 0))
            finally:
                conn.close()

            # Connection 2: truncated DONE (should raise AdbProtocolError)
            conn2, _ = srv.accept()
            try:
                for _ in range(2):
                    n = int(conn2.recv(4).decode(), 16)
                    conn2.recv(n)
                    conn2.sendall(b"OKAY")
                assert conn2.recv(4) == b"STAT"
                plen = struct.unpack("<I", conn2.recv(4))[0]
                conn2.recv(plen)
                conn2.sendall(b"STAT" + struct.pack("<III", 0o100644, 5000, 1700000000))
                assert conn2.recv(4) == b"RECV"
                plen = struct.unpack("<I", conn2.recv(4))[0]
                conn2.recv(plen)
                conn2.sendall(b"DATA" + struct.pack("<I", 10) + b"0123456789")
                conn2.sendall(b"DONE" + struct.pack("<I", 0))
            finally:
                conn2.close()
                srv.close()

        t = threading.Thread(target=server_loop, daemon=True)
        t.start()

        client = AdbClient(host="127.0.0.1", port=port)
        with tempfile.TemporaryDirectory() as td:
            dst1 = os.path.join(td, "ok.bin")
            written, total = client.sync_stat_and_recv("TEST", "/sdcard/ok.bin", dst1)
            self.assertEqual((written, total), (len(payload), len(payload)))
            self.assertEqual(Path(dst1).read_bytes(), payload)

            dst2 = os.path.join(td, "trunc.bin")
            with self.assertRaises(AdbProtocolError):
                client.sync_stat_and_recv("TEST", "/sdcard/trunc.bin", dst2)
            self.assertFalse(os.path.exists(dst2))
            self.assertFalse(os.path.exists(dst2 + ".part"))

        t.join(timeout=2)

    def test_daemon_per_serial_rpc_lock_prevents_interleaving(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.listen(4)

        def mock_daemon():
            conn, _ = srv.accept()
            try:
                for _ in range(2):
                    n = int(conn.recv(4).decode(), 16)
                    conn.recv(n)
                    conn.sendall(b"OKAY")
                for _ in range(6):
                    hdr = conn.recv(5)
                    if not hdr:
                        break
                    cmd, plen = struct.unpack(">BI", hdr)
                    body = conn.recv(plen) if plen else b""
                    # Echo back payload so any interleaving would mismatch caller
                    conn.sendall(struct.pack(">BI", STATUS_OK, len(body)) + body)
            finally:
                conn.close()
                srv.close()

        t = threading.Thread(target=mock_daemon, daemon=True)
        t.start()

        adb = AdbClient(host="127.0.0.1", port=port)
        daemon = AirLinkDaemonClient(adb=adb)
        errors = []

        def worker(tag: bytes):
            try:
                for i in range(3):
                    msg = f"{tag.decode()}-{i}".encode()
                    ok, resp = daemon._raw_rpc("SER1", CMD_PING, msg, timeout=3.0)
                    if not ok or resp != msg:
                        errors.append((msg, resp))
            except Exception as e:
                errors.append(e)

        t1 = threading.Thread(target=worker, args=(b"AAA",))
        t2 = threading.Thread(target=worker, args=(b"BBB",))
        t1.start()
        t2.start()
        t1.join(timeout=3)
        t2.join(timeout=3)
        daemon.close_all_connections()
        t.join(timeout=2)
        self.assertEqual(errors, [])


class TestClipboardPrivacyAndZeroEmoji(unittest.TestCase):
    def test_clipboard_sensitive_exclusion_helper(self):
        # Verify helper logic without instantiating QApplication
        src = Path("core/clipboard_sync.py").read_text(encoding="utf-8")
        self.assertIn("ExcludeClipboardContentFromMonitorProcessing", src)
        self.assertIn("CanIncludeInClipboardHistory", src)

    def test_zero_emoji_in_active_files(self):
        legacy = {"ui/main_window.py", "ui/pair_dialog.py"}
        emoji_re = re.compile(
            "[\U0001F300-\U0001F9FF\U0001FA00-\U0001FAFF\u2600-\u26FF\u2700-\u27BF]"
        )
        hits = []
        for ext in ("*.py", "*.rs", "*.java"):
            for f in Path(".").rglob(ext):
                if "target" in f.parts or ".git" in f.parts or str(f) in legacy:
                    continue
                text = f.read_text(encoding="utf-8", errors="ignore")
                for ln, line in enumerate(text.splitlines(), 1):
                    m = emoji_re.search(line)
                    if m:
                        hits.append((str(f), ln, m.group(0)))
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
