import concurrent.futures
import errno
import tempfile
import subprocess
import sys
import json
import unittest
from unittest.mock import patch
from pathlib import Path
from fake_keyshot import Dispatcher, FakeLux, FilePolicy, JobStore
from keyshot_bridge import NativeDiagnostics, CrashJournal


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
        self.dispatcher.execute("apply_material", {"nodeIds": [0], "material": "Plastic"})
        self.assertEqual(self.lux.root.children[1].material, "Plastic")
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

    def test_native_failure_and_noop_are_detected(self):
        model = self.root / "model.bip"
        model.write_text("model")
        self.lux.importFile = lambda *args, **kwargs: False
        store = JobStore()
        job = store.submit("import_model", {"path": str(model)})
        store.run_one(self.dispatcher)
        failure = store.get(job["id"])
        self.assertEqual(failure["status"], "failed")
        self.assertEqual(failure["errorType"], "NativeOperationError")
        self.assertIn("importFile", failure["error"])
        self.assertTrue(failure["errorTrace"])
        self.lux.importFile = lambda *args, **kwargs: None
        with self.assertRaisesRegex(RuntimeError, "without adding observable model geometry or scene nodes"):
            self.dispatcher.execute("import_model", {"path": str(model)})
        self.lux.root.children[0].hide = lambda: None
        with self.assertRaisesRegex(RuntimeError, "did not confirm visibility"):
            self.dispatcher.execute("set_visibility", {"nodeIds": [1], "visible": False})
        self.lux.setCameraDistance = lambda distance: None
        with self.assertRaisesRegex(RuntimeError, "did not confirm distance"):
            self.dispatcher.execute("set_camera", {"distance": 100})

    def test_native_log_evidence_is_new_bounded_and_redacted(self):
        log = self.root / "KeyShot.log"
        log.write_text("Old error from another operation\n")
        diagnostics = NativeDiagnostics({"token": "private-token"})
        diagnostics.paths = [log]
        store = JobStore(diagnostics=diagnostics)
        original = self.lux.getSceneInfo

        def failure():
            with log.open("a") as output:
                output.write("Informational message\nGPU error wglMakeCurrent failed private-token\n")
            raise RuntimeError("Native failure")

        self.lux.getSceneInfo = failure
        job = store.submit("get_scene", {})
        store.run_one(self.dispatcher)
        failed = store.get(job["id"])
        self.assertEqual(failed["diagnostics"]["nativeLogLines"], ["GPU error wglMakeCurrent failed [redacted]"])
        self.assertEqual(failed["errorType"], "RuntimeError")
        self.lux.getSceneInfo = original
        next_job = store.submit("get_scene", {})
        store.run_one(self.dispatcher)
        self.assertNotIn("diagnostics", store.get(next_job["id"]))

    def test_gpu_preflight_and_native_error_classification(self):
        self.lux.RENDER_ENGINE_PRODUCT_GPU = 3
        self.lux.getRenderEngine = lambda: 3
        self.lux.getSceneInfo = lambda: {"objects": 2, "triangles": 0, "nurbs": 27, "curves": 0}
        journal = CrashJournal(self.root / "config.json")
        store = JobStore(journal=journal)
        self.dispatcher.report_context = store.report_context
        path = self.root / "gpu.png"
        self.lux.renderImage = lambda *_args, **_kwargs: self.fail("GPU render invoked despite pure NURBS")
        job = store.submit("render_image", {"path": str(path), "width": 32, "height": 32})
        store.run_one(self.dispatcher)
        failed = store.get(job["id"])
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["context"]["renderEngine"]["mode"], "gpu")
        self.assertIn("gpuUnsupportedGeometry", [item["category"] for item in failed["diagnostics"]["nativeFindings"]])
        self.assertEqual(journal.read(journal.path)["job"]["status"], "failed")
        self.assertFalse(path.exists())
        diagnostics = NativeDiagnostics({}).classify({"nativeLogLines": ["CUDA_ERROR_OUT_OF_MEMORY", "wglMakeCurrent() failed", "DXGI_ERROR_DEVICE_REMOVED", "Access violation 0xc0000005"]})
        categories = {item["category"] for item in diagnostics["nativeFindings"]}
        self.assertTrue({"gpuMemory", "graphicsContext", "gpuDriverReset", "gpuCompute", "nativeCrash"}.issubset(categories))

    def test_crash_journal_survives_abrupt_process_exit(self):
        # The child dies inside a fake native renderer; the real KeyShot is untouched.
        child = """
import os, sys
from pathlib import Path
from fake_keyshot import FakeLux, Dispatcher, FilePolicy, JobStore
from keyshot_bridge import CrashJournal
root = Path(sys.argv[1])
lux = FakeLux()
lux.RENDER_ENGINE_PRODUCT_GPU = 3
lux.getRenderEngine = lambda: 3
lux.getSceneInfo = lambda: {'objects': 1, 'triangles': 12, 'nurbs': 0, 'curves': 0}
lux.renderImage = lambda *args, **kwargs: os._exit(77)
journal = CrashJournal(root / 'config.json')
store = JobStore(journal=journal)
dispatcher = Dispatcher(lux, FilePolicy([str(root)]))
dispatcher.report_context = store.report_context
store.submit('render_image', {'path': str(root / 'interrupted.png'), 'width': 32, 'height': 32})
store.run_one(dispatcher)
"""
        result = subprocess.run([sys.executable, "-S", "-c", child, str(self.root)], cwd=Path(__file__).parent, timeout=10)
        self.assertEqual(result.returncode, 77)
        journal = CrashJournal(self.root / "config.json")
        record = json.loads(journal.path.read_text())
        self.assertEqual(record["job"]["status"], "running")
        self.assertEqual(record["job"]["context"]["renderEngine"]["mode"], "gpu")
        self.assertEqual(record["job"]["context"]["geometry"]["triangles"], 12)
        self.assertFalse((self.root / "interrupted.png").exists())
        journal.recover()
        self.assertEqual(journal.previous["job"]["id"], record["job"]["id"])
        self.assertEqual(journal.read(journal.interrupted_path)["job"]["status"], "running")
        store = JobStore(journal=journal)
        job = store.submit("get_scene", {})
        store.run_one(self.dispatcher)
        self.assertEqual(journal.read(journal.path)["job"]["id"], job["id"])
        self.assertEqual(journal.read(journal.interrupted_path)["job"]["id"], record["job"]["id"])

    def test_running_diagnostics_capture_possible_dialog_without_failing_job(self):
        diagnostics = NativeDiagnostics({})
        diagnostics.paths = []
        store = JobStore(diagnostics=diagnostics)
        job = store.submit("get_scene", {})
        original = self.lux.getSceneInfo
        observed = {"title": "Geometry error", "class": "#32770", "text": ["NURBS not supported"]}

        def read_scene():
            with store.lock:
                store.jobs[job["id"]]["startedAt"] -= 10
            with patch.object(diagnostics, "dialogs", return_value=[observed]):
                live = store.get(job["id"])
                self.assertEqual(live["status"], "running")
                self.assertEqual(live["diagnostics"]["possibleDialogs"], [observed])
            return original()

        self.lux.getSceneInfo = read_scene
        store.run_one(self.dispatcher)
        self.assertEqual(store.get(job["id"])["status"], "succeeded")
        self.assertEqual(store.get(job["id"])["diagnostics"]["possibleDialogs"], [observed])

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
