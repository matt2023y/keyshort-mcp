"""Exercise the real launcher, callback and HTTP bridge without a KeyShot install."""
import ctypes
import gc
import http.client
import json
import os
import runpy
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fake_keyshot import FakeLux
import keyshot_bridge as bridge


ROOT = Path(__file__).resolve().parents[1]


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.base = self.home / ".config/keyshot-mcp"
        self.base.mkdir(parents=True)
        self.config = self.base / "lan.json"
        self.token = "test" * 12
        self.lux = FakeLux()
        self.user = Mock()
        self.user.EnumThreadWindows.return_value = 1
        self.user.SetTimer.side_effect = [2**33 + 1, 2**33 + 2]
        self.timer = None
        self.addCleanup(self.stop)

    def stop(self):
        if self.timer and self.timer.session:
            server = self.timer.session.server
            self.timer.close()
            self.wait_closed(server)

    def wait_closed(self, server):
        deadline = time.monotonic() + 2
        while server.fileno() != -1 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(server.fileno(), -1)

    def start(self, port=0):
        settings = dict(token=self.token, allowedRoots=[str(self.home)], bridgePort=port)
        with patch.object(bridge, "load_settings", return_value=settings), \
                patch.object(bridge, "windows_timer", return_value=self.timer), \
                patch.dict(sys.modules, lux=self.lux):
            bridge.main(self.config)
        self.port = self.timer.session.server.server_port

    def request(self, path, data=None):
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            client.request("GET" if data is None else "POST", path,
                           None if data is None else json.dumps(data), {"Authorization": "Bearer " + self.token})
            response = client.getresponse()
            self.assertIn(response.status, (200, 202))
            return json.loads(response.read())
        finally:
            client.close()

    def tick(self):
        self.timer.callback(None, 0x113, self.timer.timer_id, 0)

    def mock_windows(self):
        # Stand in for just the native API. Pass callbacks through real ctypes.
        for name, value in (("WinDLL", Mock(return_value=self.user)),
                            ("WINFUNCTYPE", ctypes.CFUNCTYPE)):
            swap = patch.object(ctypes, name, value, create=True)
            swap.start()
            self.addCleanup(swap.stop)
        self.timer = bridge.WindowsTimer()

    def test_background_dispatch_stop_and_restart(self):
        self.mock_windows()
        self.start()
        self.start(self.port)
        self.user.SetTimer.assert_called_once_with(None, 0, 50, self.timer.callback)
        server = self.timer.session.server
        old_id = self.timer.timer_id
        first = self.request("/jobs", {"operation": "get_scene"})
        second = self.request("/jobs", {"operation": "get_scene"})
        self.assertEqual(first["status"], "queued")
        owner = threading.get_ident()
        calls = []

        def read_scene():
            calls.append(threading.get_ident())
            self.tick()  # A modal window pumps another message during a lux call.
            return {"name": "Scene"}

        self.lux.getSceneInfo = read_scene
        self.tick()
        self.assertEqual(calls, [owner])
        self.assertEqual(self.request("/jobs/" + first["id"])["status"], "succeeded")
        self.assertEqual(self.request("/jobs/" + second["id"])["status"], "queued")
        self.assertEqual(self.request("/health")["timerTicks"], 1)
        self.assertEqual(self.request("/health")["dispatchMode"], "windows-timer")
        session = self.timer.session
        self.assertTrue(self.request("/shutdown", {})["stopping"])
        self.assertEqual(session.store.get(second["id"])["status"], "cancelled")
        self.tick()
        self.wait_closed(server)
        self.user.KillTimer.assert_called_once_with(None, old_id)
        self.assertIsNone(self.timer.session)
        self.start(self.port)
        self.timer.callback(None, 0x113, old_id, 0)
        self.assertEqual(self.request("/health")["timerTicks"], 0)
        marker = self.base / "lan.stop"
        marker.touch()
        self.tick()
        self.assertFalse(marker.exists())
        self.assertIsNone(self.timer.session)

    def test_failed_registration_releases_socket(self):
        self.mock_windows()
        self.user.EnumThreadWindows.return_value = 0
        server = bridge.make_http_server(dict(token=self.token, bridgePort=0), None, None, None)
        self.addCleanup(server.server_close)
        with patch.object(bridge, "make_http_server", return_value=server):
            with self.assertRaisesRegex(RuntimeError, "GUI scripting thread"):
                self.start()
        self.user.SetTimer.assert_not_called()
        self.assertIsNone(self.timer.session)
        self.assertEqual(server.fileno(), -1)

    def test_stalled_timer_recovery_preserves_queue(self):
        self.mock_windows()
        self.start()
        session = self.timer.session
        old_id = self.timer.timer_id
        job = self.request("/jobs", {"operation": "get_scene"})
        session.server.last_dispatch = time.monotonic() - 10
        self.assertEqual(self.request("/health")["dispatchState"], "stalled")
        self.start(self.port)
        self.assertIs(self.timer.session, session)
        self.assertNotEqual(self.timer.timer_id, old_id)
        self.timer.callback(None, 0x113, old_id, 0)
        self.assertEqual(session.store.get(job["id"])["status"], "queued")
        self.tick()
        self.assertEqual(self.request("/jobs/" + job["id"])["status"], "succeeded")
        self.assertEqual(self.request("/health")["dispatchState"], "ready")
        self.stop()
        session.worker.join(timeout=2)
        record = json.loads(self.config.with_suffix(".status.json").read_text())
        self.assertTrue(record["stopping"])

    def test_upgrade_replaces_previous_idle_callback(self):
        self.mock_windows()
        self.start()
        old = self.timer
        old.revision = 0
        server = old.session.server
        settings = dict(token=self.token, allowedRoots=[str(self.home)], bridgePort=self.port)
        with patch.object(sys, "_keyshot_mcp_timer", old, create=True), \
                patch.object(bridge, "load_settings", return_value=settings), \
                patch.object(bridge, "windows_timer", return_value=old), \
                patch.dict(sys.modules, lux=self.lux):
            bridge.main(self.config)
            self.timer = sys._keyshot_mcp_timer
            self.assertIsNot(self.timer, old)
        self.assertIsNone(old.session)
        self.wait_closed(server)
        self.assertEqual(self.request("/health")["dispatchState"], "ready")
        job = self.request("/jobs", {"operation": "get_scene"})
        self.tick()
        self.assertEqual(self.request("/jobs/" + job["id"])["status"], "succeeded")

    def test_stop_inside_native_call(self):
        self.mock_windows()
        self.start()
        session = self.timer.session
        running = session.store.submit("get_scene", {})
        queued = session.store.submit("get_scene", {})

        def read_scene():
            self.assertEqual(self.request("/health")["dispatchState"], "busy")
            self.request("/shutdown", {})
            self.tick()
            return {}

        self.lux.getSceneInfo = read_scene
        self.tick()
        self.tick()
        self.assertIsNone(self.timer.session)
        self.assertEqual(session.store.get(running["id"])["status"], "succeeded")
        self.assertEqual(session.store.get(queued["id"])["status"], "cancelled")
        self.wait_closed(session.server)

    def test_single_script_survives_discarded_console_in_both_modes(self):
        self.mock_windows()
        script = self.home / "keyshot_bridge.py"
        runpy.run_path(str(ROOT / "scripts/lan-http.py"))["background_script"](script)
        for lan in (False, True):
            with self.subTest(lan=lan):
                entry = script
                config_path = self.config if lan else self.base / "config.json"
                # Run the real lan.json loader with a private IP, but bind the
                # test socket only to an ephemeral loopback port.
                settings = dict(token=self.token, allowedRoots=[str(self.home)])
                if lan:
                    settings.update(bridgeHost="10.0.1.20", allowedClient="10.0.1.21")
                raw = json.dumps(settings)
                config_path.write_text(raw)
                self.assertNotIn(self.token, entry.read_text(encoding="utf-8"))
                with patch.object(Path, "home", return_value=self.home), \
                        patch.dict(os.environ, {}, clear=True), \
                        patch.dict(sys.modules, lux=self.lux), \
                        patch.object(sys, "platform", "win32"), \
                        patch.object(sys, "_keyshot_mcp_timer", self.timer, create=True), \
                        patch.object(bridge.ThreadingHTTPServer, "server_bind", self.loopback_bind):
                    console = {"__name__": "__main__"}
                    exec(compile(entry.read_bytes(), str(entry), "exec"), console)
                    console.clear()
                    gc.collect()
                self.port = self.timer.session.server.server_port
                self.assertEqual(config_path.read_text(), raw)
                self.assertEqual(self.timer.session.marker, config_path.with_suffix(".stop"))
                self.assertEqual(self.request("/health")["idleSeconds"], 0)
                job = self.request("/jobs", {"operation": "get_scene"})
                self.tick()
                result = self.request("/jobs/" + job["id"])
                self.assertEqual(result["result"]["info"]["name"], "Fake test scene")
                self.stop()

    @staticmethod
    def loopback_bind(server):
        server.server_address = ("127.0.0.1", 0)
        server.verify_request = lambda *_: True
        super(bridge.ThreadingHTTPServer, server).server_bind()

    @unittest.skipUnless(os.name == "nt", "requires a Windows message loop")
    def test_windows_timer_survives_destroyed_window(self):
        from ctypes import wintypes as w

        user = ctypes.WinDLL("user32", use_last_error=True)
        user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                                         ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                         w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
        user.CreateWindowExW.restype = w.HWND
        user.DestroyWindow.argtypes = [w.HWND]
        user.PeekMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT]
        user.DispatchMessageW.argtypes = [ctypes.POINTER(w.MSG)]
        user.DispatchMessageW.restype = ctypes.c_ssize_t
        window = user.CreateWindowExW(0, "STATIC", "Console", 0, 0, 0, 1, 1, None, None, None, None)
        self.assertTrue(window)
        try:
            self.timer = bridge.WindowsTimer()
            self.start()
        finally:
            self.assertTrue(user.DestroyWindow(window))
        job = self.request("/jobs", {"operation": "get_scene"})
        message = w.MSG()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            # Process only WM_TIMER, removing each message once.
            if user.PeekMessageW(ctypes.byref(message), None, 0x113, 0x113, 1):
                user.DispatchMessageW(ctypes.byref(message))
                if self.timer.session.server.timer_ticks:
                    break
            time.sleep(0.01)
        self.assertEqual(self.request("/jobs/" + job["id"])["status"], "succeeded")
