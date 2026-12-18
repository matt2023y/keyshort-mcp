import json
import os
import runpy
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from fake_keyshot import Dispatcher, JobStore
import keyshot_bridge as bridge

ROOT = Path(__file__).resolve().parents[1]


class SessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.path = self.home / "config.json"

    def test_first_start_and_preservation(self):
        with patch.object(Path, "home", return_value=self.home):
            first = bridge.load_settings(self.path)
            self.assertGreaterEqual(len(first["token"]), 32)
            self.assertTrue(Path(first["allowedRoots"][0]).is_dir())
            self.assertEqual(first, bridge.load_settings(self.path))
            with self.assertRaises(FileNotFoundError):
                bridge.load_settings(self.home / "lan.json")
            for value in (-1, "0", True):
                data = json.dumps({"idleSeconds": value})
                self.path.write_text(data)
                with self.assertRaises(ValueError):
                    bridge.load_settings(self.path)
                self.assertEqual(self.path.read_text(), data)

    def test_persistent_marker_and_sync(self):
        store = JobStore()
        marker = self.home / "lan.stop"
        api = Mock()
        api.sync.side_effect = marker.touch
        reason = bridge.Session(store, Dispatcher(api, None), threading.Event(), 0, marker).run()
        self.assertEqual(reason, "stop file")
        api.sync.assert_called_once()
        self.assertFalse(marker.exists())

    def test_timeout_preserves_accepted_jobs(self):
        store = JobStore()
        job = store.submit("get_scene", {})
        dispatcher = Mock()
        dispatcher.execute.return_value = {}
        with patch.object(bridge.time, "monotonic", side_effect=[0, 3, 4, 8]):
            self.assertEqual(bridge.Session(store, dispatcher, threading.Event(), 2, self.path).run(), "idle timeout")
        self.assertEqual(store.get(job["id"])["status"], "succeeded")
        with self.assertRaises(RuntimeError):
            store.submit("get_scene", {})

    def test_lan_fails_closed(self):
        for host, client in [("0.0.0.0","10.0.0.1"), ("10.1.1.2",None), ("10.1.1.2","10.1.1.2")]:
            with self.assertRaises(ValueError):
                bridge.make_http_server(dict(bridgeHost=host, allowedClient=client, token="x"*32),
                                        JobStore(), None, threading.Event())

    def test_default_config_path(self):
        base = self.home / ".config/keyshot-mcp"
        base.mkdir(parents=True)
        with patch.object(Path, "home", return_value=self.home), patch.dict(os.environ, {}, clear=True), patch.object(sys, "platform", "win32"):
            self.assertEqual(bridge.default_config_path(), base / "config.json")
            (base / "lan.json").touch()
            self.assertEqual(bridge.default_config_path(), base / "lan.json")
            with patch.dict(os.environ, KEYSHOT_MCP_CONFIG=str(base / "config.json")):
                self.assertEqual(bridge.default_config_path(), base / "config.json")

    def test_private_pack(self):
        token = "a"*64
        raw = json.dumps(dict(token=token, mcpToken="b"*64))
        self.path.write_text(raw)
        out = self.home / "pair.zip"
        args = [sys.executable, str(ROOT/"scripts/lan-http.py"), "pack", "--host", "10.0.1.25",
                "--client", "10.0.1.26", "--output", str(out), "--idle", "45", "--port", "51450"]
        env = dict(os.environ, KEYSHOT_MCP_CONFIG=str(self.path))
        result = subprocess.run(args, env=env, check=True, capture_output=True, text=True)
        self.assertNotIn(token, result.stdout+result.stderr)
        self.assertEqual(self.path.read_text(), raw)
        with zipfile.ZipFile(out) as z:
            self.assertEqual(set(z.namelist()), {"keyshot_bridge.py", "keyshot.ps1", "pair.json"})
            self.assertEqual(z.read("keyshot_bridge.py"), runpy.run_path(str(ROOT/"scripts/lan-http.py"))["bridge_script"]())
            self.assertNotIn("keyshot_lan.py", z.namelist())
            self.assertEqual(json.loads(z.read("pair.json")), dict(token=token, bridgeHost="10.0.1.25",
                              allowedClient="10.0.1.26", idleSeconds=45, bridgePort=51450))
            self.assertIn("keyshot.ps1", z.namelist())
            self.assertFalse(any(name.endswith(".cmd") for name in z.namelist()))
        self.assertEqual(list(self.home.glob("pair*")), [out])
        self.assertNotEqual(subprocess.run(args, env=env, capture_output=True).returncode, 0)
