import concurrent.futures
import errno
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from fake_keyshot import Dispatcher, FakeLux, FilePolicy, JobStore


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.policy = FilePolicy([str(self.root)])
        self.lux = FakeLux()
        self.dispatcher = Dispatcher(self.lux, self.policy)

    def test_paths_symlinks_and_overwrite(self):
        model = self.root / "model.bip"
        model.write_text("model")
        self.assertEqual(self.policy.path(str(model)), model)
        for path in ["model.bip", str(self.root / "../outside.bip"), str(self.root)]:
            with self.assertRaises(ValueError): self.policy.path(path)
        with tempfile.TemporaryDirectory() as other:
            (self.root / "escape").symlink_to(other, target_is_directory=True)
            with self.assertRaises(ValueError): self.policy.path(str(self.root / "escape/a.png"), output=True)
        with self.assertRaises(ValueError): self.policy.path(str(model), output=True)
        self.assertEqual(self.policy.path(str(model), output=True, overwrite=True), model)

    def test_unsaved_scene_guard_and_add_only_import(self):
        model = self.root / "model.bip"
        model.write_text("model")
        self.lux.changed = True
        with self.assertRaises(ValueError): self.dispatcher.execute("open_scene", {"path": str(model)})
        self.assertTrue(self.lux.changed)
        self.dispatcher.execute("open_scene", {"path": str(model), "discardUnsaved": True})
        self.dispatcher.execute("import_model", {"path": str(model)})
        self.assertEqual(self.lux.import_opts, {"import_type": 0})

    def test_api_thread_guard(self):
        with concurrent.futures.ThreadPoolExecutor() as pool:
            result = pool.submit(self.dispatcher.execute, "get_scene", {})
            with self.assertRaisesRegex(RuntimeError, "script thread"): result.result()

    def test_validation_before_mutation(self):
        with self.assertRaises(ValueError):
            self.dispatcher.execute("set_camera", {"name": "Camera 2", "focalLength": 300})
        self.assertEqual(self.lux.active, "Camera 1")
        with self.assertRaises(ValueError):
            self.dispatcher.execute("set_visibility", {"nodeIds": [1, 999], "visible": False})
        self.assertFalse(self.lux.root.children[0].hidden)
        with self.assertRaises(ValueError):
            self.dispatcher.execute("set_environment", {"brightness": 2, "rotation": float("nan")})
        self.assertEqual(self.lux.environment.brightness, 1)

    def test_scene_camera_material_environment(self):
        scene = self.dispatcher.execute("get_scene", {"limit": 2})
        self.assertTrue(scene["truncated"])
        self.assertEqual(scene["nodes"][1]["parentId"], 0)
        camera = self.dispatcher.execute("set_camera", {"azimuth": 45, "lookAt": [1, 2, 3]})
        self.assertEqual(camera["spherical"], (45, 10, 0))
        self.assertEqual(camera["lookAt"], (1, 2, 3))
        self.dispatcher.execute("apply_material", {"nodeIds": [1], "material": "Glass"})
        self.assertEqual(self.lux.root.children[0].material, "Glass")
        env = self.dispatcher.execute("set_environment", {"rotation": 180, "background": [10, 20, 30]})
        self.assertEqual(env["rotation"], 180)

    def test_job_cancellation_capacity_and_history(self):
        store = JobStore(max_pending=1, history=2)
        job = store.submit("get_scene", {})
        with self.assertRaises(OverflowError): store.submit("get_scene", {})
        self.assertEqual(store.cancel(job["id"])["status"], "cancelled")
        store.run_one(self.dispatcher)
        self.assertEqual(store.get(job["id"])["status"], "cancelled")
        for _ in range(5):
            current = store.submit("get_scene", {})
            store.run_one(self.dispatcher)
            self.assertEqual(store.get(current["id"])["status"], "succeeded")
        self.assertLessEqual(len(store.jobs), 2)
        with self.assertRaises(KeyError): store.get(job["id"])

    def test_job_failure_is_visible(self):
        store = JobStore()
        job = store.submit("save_scene", {"path": str(self.root / "missing/file.bip")})
        store.run_one(self.dispatcher)
        self.assertEqual(store.get(job["id"])["status"], "failed")
        self.assertIn("directory", store.get(job["id"])["error"])

    def test_cancel_immediately_releases_queue_capacity(self):
        store = JobStore(max_pending=2)
        first = store.submit("get_scene", {})
        second = store.submit("get_scene", {})
        with self.assertRaises(OverflowError): store.submit("get_scene", {})
        store.cancel(first["id"])
        replacement = store.submit("get_scene", {})
        store.run_one(self.dispatcher)
        self.assertEqual(store.get(second["id"])["status"], "succeeded")
        self.assertEqual(store.get(replacement["id"])["status"], "queued")
        self.assertEqual(store.get(first["id"])["status"], "cancelled")

    def test_fifo_order_after_cancelling_middle_job(self):
        store = JobStore(max_pending=3)
        jobs = [store.submit("set_camera", {"azimuth": angle}) for angle in (10, 20, 30)]
        store.cancel(jobs[1]["id"])
        last = store.submit("set_camera", {"azimuth": 40})
        for expected in (10, 30, 40):
            store.run_one(self.dispatcher, timeout=0)
            self.assertEqual(self.lux.spherical[0], expected)
        self.assertEqual(store.get(jobs[1]["id"])["status"], "cancelled")
        self.assertEqual(store.get(last["id"])["status"], "succeeded")
        self.assertEqual(store.counts()["queued"], 0)

    def test_render_and_cancelled_render(self):
        path = self.root / "产品 test.png"
        result = self.dispatcher.execute("render_image", {"path": str(path), "width": 64, "height": 64})
        self.assertGreater(result["bytes"], 0)
        with self.assertRaises(ValueError): self.dispatcher.execute("render_image", {"path": str(path)})
        self.lux.cancel_render = True
        with self.assertRaises(RuntimeError):
            self.dispatcher.execute("render_image", {"path": str(self.root / "cancelled.png")})
        old_bytes = path.read_bytes()
        with self.assertRaises(RuntimeError):
            self.dispatcher.execute("render_image", {"path": str(path), "overwrite": True})
        self.assertEqual(path.read_bytes(), old_bytes)
        self.assertEqual(list(self.root.glob(".keyshot-mcp-*")), [])

    def test_render_does_not_overwrite_a_file_created_while_rendering(self):
        path = self.root / "concurrent.png"
        original = self.lux.renderImage
        def render(*args, **kwargs):
            original(*args, **kwargs)
            path.write_bytes(b"USER FILE")
        self.lux.renderImage = render
        with self.assertRaises(ValueError):
            self.dispatcher.execute("render_image", {"path": str(path)})
        self.assertEqual(path.read_bytes(), b"USER FILE")
        self.assertEqual(list(self.root.glob(".keyshot-mcp-*")), [])

    def test_save_does_not_treat_existing_unchanged_file_as_success(self):
        path = self.root / "existing.bip"
        path.write_bytes(b"EXISTING")
        self.lux.saveFile = lambda _path: None
        with self.assertRaises(RuntimeError):
            self.dispatcher.execute("save_scene", {"path": str(path), "overwrite": True})
        self.assertEqual(path.read_bytes(), b"EXISTING")

    def test_render_on_filesystem_without_hardlink_support(self):
        path = self.root / "portable.png"
        with patch("keyshot_bridge.os.link", side_effect=OSError(errno.ENOTSUP, "No hardlinks")):
            result = self.dispatcher.execute("render_image", {"path": str(path)})
        self.assertGreater(result["bytes"], 0)
        self.assertTrue(path.is_file())
        self.assertEqual(list(self.root.glob(".keyshot-mcp-*")), [])


if __name__ == "__main__":
    unittest.main()
