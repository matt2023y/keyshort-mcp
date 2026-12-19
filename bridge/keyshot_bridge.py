"""Run this file inside KeyShot Studio 2025's Scripting Console.

Only the thread running main() calls lux. HTTP threads only manage job records.
No third-party Python dependencies, eval, or arbitrary script execution.
"""
import hmac
import json
import math
import os
import re
import errno
import shutil
import secrets
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

OPERATIONS = {
    "get_scene", "open_scene", "import_model", "save_scene", "list_cameras",
    "set_camera", "list_materials", "apply_material", "set_visibility",
    "get_environment", "set_environment", "render_image",
}
TERMINAL = {"succeeded", "failed", "cancelled"}
DISPATCH_STALE_SECONDS = 5
BACKGROUND_REVISION = 6


def number(value, label, low, high, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(label + " must be a number")
    if not math.isfinite(value) or not low <= value <= high or (integer and not isinstance(value, int)):
        raise ValueError(label + " is out of range")
    return value


def boolean(value, label):
    if not isinstance(value, bool):
        raise ValueError(label + " must be a boolean")
    return value


def string(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 4096 or "\x00" in value:
        raise ValueError(label + " must be a non-empty string")
    return value


def vec(value, label, low=-1e15, high=1e15, integer=False):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(label + " must contain three numbers")
    return tuple(number(v, label, low, high, integer) for v in value)


class NativeOperationError(RuntimeError):
    """A native call reported failure or its result could not be verified."""


def require_success(result, operation):
    # Many lux methods return None on success. Only reject explicit False.
    if result is False:
        raise NativeOperationError("KeyShot reported failure: " + operation)


def verify_value(label, actual, expected, angle=False):
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        matches = math.isclose(actual, expected, rel_tol=1e-5, abs_tol=1e-5)
        if angle:
            matches = matches or math.isclose((actual - expected + 180) % 360 - 180, 0, abs_tol=1e-5)
    else:
        matches = actual == expected
    if not matches:
        raise NativeOperationError("KeyShot did not confirm %s: expected %r, observed %r" % (label, expected, actual))


class NativeDiagnostics:
    """Sample bounded, new error lines from documented KeyShot log locations."""

    error_pattern = re.compile(r"\b(?:error|fatal|failed|failure|exception|unsupported|warning|crash)\b|not supported|wglMakeCurrent|CUDA_ERROR_|OPTIX_ERROR_|DXGI_ERROR_|GL_OUT_OF_MEMORY|device (?:lost|removed|hung)|access violation|0xc0000005|segmentation fault", re.I)
    gpu_patterns = {
        "gpuMemory": re.compile(r"(?:CUDA_ERROR_OUT_OF_MEMORY|OPTIX_ERROR_MEMORY_ALLOCATION_FAILED|GL_OUT_OF_MEMORY|(?:gpu|vram|device).{0,60}(?:out of memory|memory allocation failed)|out of (?:gpu|device|video) memory)", re.I),
        "gpuDriverReset": re.compile(r"DXGI_ERROR_DEVICE_(?:REMOVED|HUNG|RESET)|(?:gpu|device|display driver).{0,60}(?:lost|removed|hung|reset|stopped responding)|CUDA_ERROR_LAUNCH_TIMEOUT|\bTDR\b", re.I),
        "graphicsContext": re.compile(r"wglMakeCurrent|glXMakeCurrent|CGLSetCurrentContext|(?:OpenGL|graphics|GL) context.{0,60}(?:failed|invalid|lost|error|failure)|(?:failed|unable) to (?:create|make current).{0,40}(?:OpenGL|graphics|GL) context", re.I),
        "gpuCompute": re.compile(r"CUDA_ERROR_|OPTIX_ERROR_|(?:CUDA|OptiX).{0,50}(?:error|failed|failure|exception|unsupported)|(?:error|failed).{0,50}(?:CUDA|OptiX)", re.I),
        "gpuDriverModule": re.compile(r"\b(?:nvoglv64|nvlddmkm|nvcuda|nvwgf2umx|igd12um64xeh|ig9icd64|igxelpicd64|atio6axx|amdkmdag|amdxx64)\b", re.I),
        "gpuUnsupportedGeometry": re.compile(r"NURBS.{0,100}(?:not supported|unsupported|GPU render|GPU mode|no triangle)|GPU.{0,100}NURBS", re.I),
        "nativeCrash": re.compile(r"access violation|0xc0000005|segmentation fault|fatal exception|stack overflow|0xc0000409", re.I),
    }

    def __init__(self, config):
        roots = []
        if sys.platform == "win32":
            for key in ("LOCALAPPDATA", "ALLUSERSPROFILE", "PROGRAMDATA"):
                if os.environ.get(key):
                    roots.append(Path(os.environ[key]) / "Luxion")
        elif sys.platform == "darwin":
            roots.append(Path.home() / "Library/Application Support/Luxion")
        self.paths = list(dict.fromkeys(root / name / location / "KeyShot.log"
                                       for root in roots for name in ("KeyShot", "KeyShot Studio")
                                       for location in (".", "logs")))
        self.secrets = [value for key in ("token", "mcpToken")
                        if isinstance(value := config.get(key), str) and value]

    def redact(self, text):
        for secret in self.secrets:
            text = text.replace(secret, "[redacted]")
        return text[:4096]

    def checkpoint(self):
        positions = {}
        for path in self.paths:
            try:
                stat = path.stat()
                positions[path] = (stat.st_dev, stat.st_ino, stat.st_size)
            except OSError:
                positions[path] = None
        return positions

    def log_errors(self, positions):
        lines = []
        for path, previous in positions.items():
            try:
                with path.open("rb") as source:
                    stat = os.fstat(source.fileno())
                    identity = (stat.st_dev, stat.st_ino)
                    offset = previous[2] if previous and previous[:2] == identity and previous[2] <= stat.st_size else 0
                    if stat.st_size <= offset:
                        continue
                    start = max(offset, stat.st_size - 65536)
                    source.seek(start)
                    data = source.read(65536).decode("utf-8", errors="replace")
                    if start > offset:
                        data = data.partition("\n")[2]
                    for line in data.splitlines():
                        if self.error_pattern.search(line) or any(pattern.search(line) for pattern in self.gpu_patterns.values()):
                            lines.append(self.redact(line.strip())[:512])
            except OSError:
                continue
        return list(dict.fromkeys(lines))[-12:]

    def dialogs(self):
        if sys.platform != "win32":
            return []
        try:
            return self._windows_dialogs()
        except (AttributeError, OSError, ValueError, TypeError):
            return []

    def _windows_dialogs(self):
        # Called from HTTP threads, never from the lux dispatch thread. Query
        # only visible, owned/modal windows of this process; never dismiss them.
        import ctypes
        from ctypes import wintypes as w
        user = ctypes.WinDLL("user32", use_last_error=True)
        callback = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        user.EnumWindows.argtypes = [callback, w.LPARAM]
        user.EnumWindows.restype = w.BOOL
        user.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        user.GetWindowThreadProcessId.restype = w.DWORD
        user.IsWindowVisible.argtypes = [w.HWND]
        user.IsWindowVisible.restype = w.BOOL
        user.GetWindow.argtypes = [w.HWND, w.UINT]
        user.GetWindow.restype = w.HWND
        user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        user.GetClassNameW.restype = ctypes.c_int
        user.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, ctypes.POINTER(ctypes.c_size_t)]
        user.SendMessageTimeoutW.restype = w.LPARAM
        user.EnumChildWindows.argtypes = [w.HWND, callback, w.LPARAM]
        user.EnumChildWindows.restype = w.BOOL
        windows = []
        deadline = time.monotonic() + 0.5

        def text(hwnd):
            buffer = ctypes.create_unicode_buffer(512)
            result = ctypes.c_size_t()
            if user.SendMessageTimeoutW(hwnd, 0x000D, len(buffer), ctypes.addressof(buffer), 0x0002, 50, ctypes.byref(result)):
                return self.redact(buffer.value)
            return ""

        @callback
        def visit(hwnd, _):
            if len(windows) >= 4 or time.monotonic() >= deadline:
                return False
            pid = w.DWORD()
            user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value != os.getpid() or not user.IsWindowVisible(hwnd):
                return True
            cls = ctypes.create_unicode_buffer(128)
            user.GetClassNameW(hwnd, cls, len(cls))
            if cls.value != "#32770" and not user.GetWindow(hwnd, 4):  # GW_OWNER
                return True
            title = text(hwnd)
            messages = []

            @callback
            def child(control, _):
                if len(messages) >= 8 or time.monotonic() >= deadline:
                    return False
                kind = ctypes.create_unicode_buffer(128)
                user.GetClassNameW(control, kind, len(kind))
                if kind.value == "Static" and user.IsWindowVisible(control):
                    value = text(control)
                    if value:
                        messages.append(value)
                return True

            user.EnumChildWindows(hwnd, child, 0)
            if title or messages or cls.value == "#32770":
                windows.append({"title": title, "class": cls.value, "text": messages})
            return True

        user.EnumWindows(visit, 0)
        return windows

    def collect(self, positions, inspect_dialogs=False):
        result = {}
        lines = self.log_errors(positions)
        if lines:
            result["nativeLogLines"] = lines
        if inspect_dialogs:
            dialogs = self.dialogs()
            if dialogs:
                result["possibleDialogs"] = dialogs
        return self.classify(result)

    def classify(self, diagnostics, error=""):
        evidence = [("nativeLog", line) for line in diagnostics.get("nativeLogLines", [])]
        evidence.extend(("dialog", text) for dialog in diagnostics.get("possibleDialogs", [])
                        for text in [dialog.get("title", ""), *dialog.get("text", [])])
        if error:
            evidence.append(("exception", error))
        findings = []
        for category, pattern in self.gpu_patterns.items():
            for source, line in evidence:
                if pattern.search(line):
                    findings.append({"category": category, "source": source, "evidence": self.redact(line)[:512]})
                    break
        if findings:
            diagnostics["nativeFindings"] = findings
        return diagnostics


class CrashJournal:
    """Persist a bounded job record before native calls can terminate KeyShot."""

    def __init__(self, config_path):
        self.path = config_path.with_suffix(".job.json")
        self.interrupted_path = config_path.with_suffix(".interrupted.json")
        self.session_id = str(uuid.uuid4())
        self.started_at = time.time()
        self.available = True
        self.previous = None

    @staticmethod
    def read(path):
        try:
            with path.open("rb") as source:
                data = json.loads(source.read(256 * 1024))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError, UnicodeError):
            return None

    @staticmethod
    def write(path, record):
        temporary = path.with_name(path.name + ".tmp")
        try:
            with temporary.open("w", encoding="utf-8") as output:
                json.dump(record, output, ensure_ascii=False, allow_nan=False)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def recover(self):
        previous = self.read(self.path)
        self.previous = self.read(self.interrupted_path)
        prior_job = previous.get("job") if previous else None
        if isinstance(prior_job, dict) and prior_job.get("status") == "running":
            self.previous = {"observedAt": time.time(), "reason": "Previous bridge session ended with an unconfirmed job outcome", **previous}
            try:
                self.write(self.interrupted_path, self.previous)
            except OSError:
                self.available = False

    def record(self, job):
        # Never persist arbitrary tool results or input arguments.
        fields = ("id", "operation", "status", "createdAt", "startedAt", "finishedAt", "context", "error", "errorType", "errorTrace", "diagnostics")
        payload = {"sessionId": self.session_id, "sessionStartedAt": self.started_at, "pid": os.getpid(),
                   "updatedAt": time.time(), "job": {key: job[key] for key in fields if key in job}}
        try:
            self.write(self.path, payload)
            self.available = True
        except (OSError, ValueError):
            self.available = False


class FilePolicy:
    def __init__(self, roots):
        if not isinstance(roots, list) or not roots:
            raise ValueError("Configure at least one allowedRoots directory")
        self.roots = []
        for root in roots:
            path = Path(string(root, "allowedRoots entry")).expanduser()
            if not path.is_absolute() or not path.is_dir():
                raise ValueError("allowedRoots must be existing absolute directories")
            self.roots.append(path.resolve())

    def path(self, raw, output=False, overwrite=False, suffixes=None):
        path = Path(string(raw, "path"))
        if not path.is_absolute():
            raise ValueError("Use an absolute path on the KeyShot machine")
        path = path.resolve()  # Resolves symlinks, including symlinked parent folders.
        if not any(path != root and path.is_relative_to(root) for root in self.roots):
            raise ValueError("Path is outside allowedRoots")
        if suffixes and path.suffix.lower() not in suffixes:
            raise ValueError("Unsupported extension: " + path.suffix)
        if output:
            boolean(overwrite, "overwrite")
            if path.exists() and not overwrite:
                raise ValueError("Output exists; set overwrite=true to replace it")
            if path.exists() and not path.is_file():
                raise ValueError("Output is not a regular file")
            if not path.parent.is_dir():
                raise ValueError("Output parent directory does not exist")
        elif not path.is_file():
            raise ValueError("Input file does not exist")
        return path


class Dispatcher:
    def __init__(self, lux_api, policy):
        self.lux = lux_api
        self.policy = policy
        self.owner = threading.get_ident()
        self.report_context = lambda _context: None

    def execute(self, operation, args):
        if threading.get_ident() != self.owner:
            raise RuntimeError("lux calls must run on the KeyShot script thread")
        if operation not in OPERATIONS or not isinstance(args, dict):
            raise ValueError("Unsupported operation or invalid arguments")
        return getattr(self, operation)(args)

    def nodes(self):
        root = self.lux.getSceneTree()
        stack = [(root, None)]
        while stack:
            node, parent = stack.pop()
            yield node, parent
            if node.isGroup() or node.isModel() or node.isModelSet():
                stack.extend((child, node.getID()) for child in reversed(node.getChildren()))

    def select_nodes(self, ids):
        if not isinstance(ids, list) or not 1 <= len(ids) <= 100:
            raise ValueError("nodeIds must contain 1..100 IDs")
        ids = list(dict.fromkeys(number(i, "node ID", 0, 2**53 - 1, True) for i in ids))
        found = {node.getID(): node for node, _ in self.nodes() if node.getID() in ids}
        if any(i not in found for i in ids):
            raise ValueError("Unknown node ID; refresh keyshot_get_scene")
        return [found[i] for i in ids]

    def get_scene(self, args):
        limit = number(args.get("limit", 500), "limit", 1, 5000, True)
        nodes = []
        truncated = False
        for node, parent in self.nodes():
            if len(nodes) >= limit:
                truncated = True
                break
            nodes.append({"id": node.getID(), "parentId": parent, "name": node.getName(),
                          "kind": node.getKind(), "hidden": node.isHidden(),
                          "material": node.getMaterial() if node.isObject() else None})
        return {"info": self.lux.getSceneInfo(), "changed": self.lux.isSceneChanged(),
                "nodes": nodes, "truncated": truncated, "renderEngine": self.render_engine()}

    def render_engine(self):
        getter = getattr(self.lux, "getRenderEngine", None)
        if not callable(getter):
            return {"mode": "unknown", "reason": "getRenderEngine unavailable"}
        try:
            code = getter()
        except Exception as error:
            return {"mode": "unknown", "reason": type(error).__name__}
        for name, mode in (("RENDER_ENGINE_PRODUCT", "cpu"), ("RENDER_ENGINE_INTERIOR", "cpu"),
                           ("RENDER_ENGINE_PRODUCT_GPU", "gpu"), ("RENDER_ENGINE_INTERIOR_GPU", "gpu")):
            if hasattr(self.lux, name) and code == getattr(self.lux, name):
                return {"mode": mode, "name": name, "code": code}
        return {"mode": "unknown", "code": code if isinstance(code, (int, str)) else str(code)}

    def open_scene(self, args):
        path = self.policy.path(args.get("path"), suffixes={".bip", ".ksp"})
        discard = boolean(args.get("discardUnsaved", False), "discardUnsaved")
        if self.lux.isSceneChanged() and not discard:
            raise ValueError("Scene has unsaved changes; save it first or set discardUnsaved=true")
        require_success(self.lux.openFile(str(path), dontAsk=True), "openFile")
        return self.lux.getSceneInfo()

    def import_model(self, args):
        path = self.policy.path(args.get("path"))
        count_keys = ("objects", "triangles", "nurbs", "curves")
        before = self.lux.getSceneInfo()
        before_nodes = {(node.getID(), parent) for node, parent in self.nodes()}
        require_success(self.lux.importFile(str(path), showOpts=False, dontAsk=True, opts={"import_type": 0}), "importFile")
        after = self.lux.getSceneInfo()
        if all(before.get(key) == after.get(key) for key in count_keys):
            after_nodes = {(node.getID(), parent) for node, parent in self.nodes()}
            if before_nodes == after_nodes:
                raise NativeOperationError("KeyShot importFile returned without adding observable model geometry or scene nodes; check the file format and KeyShot importer")
        return after

    def save_scene(self, args):
        path = self.policy.path(args.get("path"), output=True,
                                overwrite=args.get("overwrite", False), suffixes={".bip"})
        before = path.stat() if path.exists() else None
        result = self.lux.saveFile(str(path))
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError("KeyShot did not write the scene file")
        after = path.stat()
        if result is False or (before is not None and
                              (before.st_mtime_ns, before.st_ctime_ns, before.st_size) ==
                              (after.st_mtime_ns, after.st_ctime_ns, after.st_size)):
            raise RuntimeError("KeyShot did not confirm a new save; existing file was unchanged")
        return {"path": str(path), "bytes": after.st_size}

    def list_cameras(self, args):
        return {"names": self.lux.getCameras(), "active": self.lux.getCamera(),
                "spherical": self.lux.getSphericalCamera(), "distance": self.lux.getCameraDistance(),
                "lookAt": self.lux.getCameraLookAt(), "focalLength": self.lux.getCameraFocalLength()}

    def set_camera(self, args):
        # Validate all supplied arguments before applying the first change.
        camera = args.get("name")
        if camera is not None and string(camera, "name") not in self.lux.getCameras():
            raise ValueError("Unknown camera name")
        for key, low, high in [("azimuth", -180, 180), ("inclination", -90, 90), ("twist", -180, 180),
                               ("distance", 1e-12, 1e15), ("focalLength", 5, 200)]:
            if key in args:
                number(args[key], key, low, high)
        look_at = vec(args["lookAt"], "lookAt") if "lookAt" in args else None
        save = boolean(args.get("save", False), "save")
        if camera is not None:
            require_success(self.lux.setCamera(camera), "setCamera")
        if any(k in args for k in ("azimuth", "inclination", "twist")):
            old = self.lux.getSphericalCamera()
            require_success(self.lux.setSphericalCamera(args.get("azimuth", old[0]), args.get("inclination", old[1]), args.get("twist", old[2])), "setSphericalCamera")
        if look_at is not None:
            require_success(self.lux.setCameraLookAt(pt=look_at), "setCameraLookAt")
        if "distance" in args:
            require_success(self.lux.setCameraDistance(args["distance"]), "setCameraDistance")
        if "focalLength" in args:
            require_success(self.lux.setCameraFocalLength(args["focalLength"]), "setCameraFocalLength")
        if save:
            require_success(self.lux.saveCamera(), "saveCamera")
        actual = self.list_cameras({})
        if camera is not None:
            verify_value("active camera", actual["active"], camera)
        for index, key in enumerate(("azimuth", "inclination", "twist")):
            if key in args:
                verify_value(key, actual["spherical"][index], args[key], angle=True)
        for key in ("distance", "focalLength"):
            if key in args:
                verify_value(key, actual[key], args[key])
        if look_at is not None:
            for observed, expected in zip(actual["lookAt"], look_at):
                verify_value("lookAt", observed, expected)
        return actual

    def list_materials(self, args):
        source = args.get("source", "scene")
        if source not in ("scene", "library"):
            raise ValueError("source must be scene or library")
        if source == "scene":
            return {"source": source, "materials": self.lux.getSceneMaterials()}
        kwargs = {"filter": string(args["filter"], "filter")} if args.get("filter") else {}
        return {"source": source, "materials": self.lux.getLibraryMaterials(**kwargs)}

    def apply_material(self, args):
        material = string(args.get("material"), "material")
        link = boolean(args.get("link", False), "link")
        nodes = self.select_nodes(args.get("nodeIds"))
        for node in nodes:
            objects = []
            pending = [node]
            while pending:
                item = pending.pop()
                if item.isObject():
                    objects.append((item, item.getMaterial()))
                elif item.isGroup() or item.isModel() or item.isModelSet():
                    pending.extend(item.getChildren())
            require_success(node.setMaterial(material, link=link), "setMaterial (node %s)" % node.getID())
            for item, before in objects:
                actual = item.getMaterial()
                # KeyShot may give a duplicated material a new scene name.
                if link or (actual == before and before != material):
                    verify_value("material on node %s" % item.getID(), actual, material)
        return {"nodeIds": [n.getID() for n in nodes], "material": material}

    def set_visibility(self, args):
        visible = boolean(args.get("visible"), "visible")
        nodes = self.select_nodes(args.get("nodeIds"))
        for node in nodes:
            require_success(node.show() if visible else node.hide(), "visibility (node %s)" % node.getID())
            verify_value("visibility on node %s" % node.getID(), not node.isHidden(), visible)
        return {"nodeIds": [n.getID() for n in nodes], "visible": visible}

    def get_environment(self, args):
        env = self.lux.getActiveEnvironment()
        return {"names": self.lux.getEnvironments(), "active": env.getName(),
                "brightness": env.getBrightness(), "rotation": env.getRotation(),
                "background": env.getBackgroundColor()}

    def set_environment(self, args):
        name = args.get("name")
        if name is not None and string(name, "name") not in self.lux.getEnvironments():
            raise ValueError("Unknown environment name")
        hdri = self.policy.path(args["hdriPath"], suffixes={".hdr", ".hdz", ".exr"}) if "hdriPath" in args else None
        if "brightness" in args:
            number(args["brightness"], "brightness", 0, 1000)
        if "rotation" in args:
            number(args["rotation"], "rotation", 0, 360)
            if args["rotation"] >= 360:
                raise ValueError("rotation must be less than 360")
        background = vec(args["background"], "background", 0, 255, True) if "background" in args else None
        if name is not None:
            require_success(self.lux.setActiveEnvironment(name), "setActiveEnvironment")
        env = self.lux.getActiveEnvironment()
        if hdri is not None:
            require_success(env.setLightingEnvironment(str(hdri)), "setLightingEnvironment")
        if "brightness" in args:
            require_success(env.setBrightness(args["brightness"]), "setBrightness")
        if "rotation" in args:
            require_success(env.setRotation(args["rotation"]), "setRotation")
        if background is not None:
            require_success(env.setBackgroundColor(background), "setBackgroundColor")
        actual = self.get_environment({})
        if name is not None:
            verify_value("active environment", actual["active"], name)
        for key in ("brightness", "rotation"):
            if key in args:
                verify_value(key, actual[key], args[key], angle=key == "rotation")
        if background is not None:
            verify_value("background", tuple(actual["background"]), background)
        return actual

    def render_image(self, args):
        path = self.policy.path(args.get("path"), output=True, overwrite=args.get("overwrite", False),
                                suffixes={".png", ".jpg", ".jpeg", ".exr", ".tif", ".tiff", ".psd"})
        width = number(args.get("width", 1920), "width", 16, 8192, True)
        height = number(args.get("height", 1080), "height", 16, 8192, True)
        samples = number(args.get("samples", 64), "samples", 1, 4096, True)
        alpha = boolean(args.get("alpha", False), "alpha")
        engine = self.render_engine()
        info = self.lux.getSceneInfo()
        geometry = {key: info.get(key) for key in ("objects", "triangles", "nurbs", "curves")}
        context = {"renderEngine": engine, "geometry": geometry, "width": width, "height": height,
                   "samples": samples, "outputPath": str(path)}
        self.report_context(context)
        if engine["mode"] == "gpu" and geometry["triangles"] == 0 and isinstance(geometry["nurbs"], (int, float)) and geometry["nurbs"] > 0:
            raise NativeOperationError("GPU render: NURBS geometry has no triangle mesh; tessellate the model before GPU rendering")
        opts = self.lux.getRenderOptions(defaults=True)
        require_success(opts.setMaxSamplesRendering(samples), "setMaxSamplesRendering")
        require_success(opts.setOutputAlphaChannel(alpha), "setOutputAlphaChannel")
        require_success(opts.setAddToQueue(False), "setAddToQueue")
        require_success(opts.setBackgroundRendering(False), "setBackgroundRendering")
        # Rendering to a fresh sibling prevents an old output from being mistaken
        # for success if the user cancels in KeyShot. Preserve the requested suffix.
        temporary = path.with_name(".keyshot-mcp-" + uuid.uuid4().hex + path.suffix)
        try:
            require_success(self.lux.renderImage(str(temporary), width=width, height=height, opts=opts), "renderImage")
            if not temporary.is_file() or temporary.stat().st_size == 0:
                raise RuntimeError("Render returned without a new output image (possibly cancelled in KeyShot)")
            # Recheck before publishing: do not clobber a file created during render.
            self.policy.path(str(path), output=True, overwrite=args.get("overwrite", False))
            if args.get("overwrite", False):
                os.replace(temporary, path)
            else:
                try:
                    os.link(temporary, path)
                except OSError as error:
                    if error.errno not in {errno.EPERM, errno.ENOTSUP, errno.ENOSYS, errno.EXDEV}:
                        raise
                    # exFAT and some network filesystems do not support hardlinks.
                    # Exclusive creation still protects a concurrently created file.
                    with temporary.open("rb") as source, path.open("xb") as output:
                        try:
                            shutil.copyfileobj(source, output)
                        except Exception:
                            output.close()
                            path.unlink(missing_ok=True)
                            raise
        finally:
            temporary.unlink(missing_ok=True)
        return {"path": str(path), "bytes": path.stat().st_size, "width": width, "height": height}


class JobStore:
    def __init__(self, max_pending=16, history=128, diagnostics=None, journal=None):
        # A small bounded list is sufficient for FIFO scheduling (16 by default).
        # All accesses, including cancellation, are protected by self.lock.
        self.pending = []
        self.closing = False
        self.max_pending = max_pending
        self.jobs = {}
        self.lock = threading.Lock()
        self.ready = threading.Condition(self.lock)
        self.history = history
        self.diagnostics = diagnostics or NativeDiagnostics({})
        self.journal = journal
        self.log_positions = {}
        self.diagnostic_samples = {}

    def submit(self, operation, args):
        if not isinstance(operation, str) or operation not in OPERATIONS or not isinstance(args, dict):
            raise ValueError("Unsupported operation or invalid args")
        with self.lock:
            if self.closing:
                raise RuntimeError("Bridge is stopping")
            if len(self.pending) >= self.max_pending:
                raise OverflowError("KeyShot job queue is full; wait for existing jobs")
            terminal = [key for key, job in self.jobs.items() if job["status"] in TERMINAL]
            # Retain a bounded amount of completed work, without evicting active jobs.
            for key in terminal[:max(0, len(terminal) - self.history + 1)]:
                del self.jobs[key]
            job = {"id": str(uuid.uuid4()), "operation": operation, "status": "queued", "createdAt": time.time()}
            self.jobs[job["id"]] = job
            self.pending.append((job["id"], operation, args))
            self.ready.notify()
            return dict(job)

    def report_context(self, context):
        with self.lock:
            active = next((job for job in self.jobs.values() if job["status"] == "running"), None)
            if active is not None:
                active["context"] = context
                active = dict(active)
        if active is not None and self.journal:
            self.journal.record(active)

    def get(self, job_id):
        with self.lock:
            if job_id not in self.jobs:
                raise KeyError("Unknown job (bridge restarted or history expired)")
            job = dict(self.jobs[job_id])
            positions = self.log_positions.get(job_id)
            if positions is None or job["status"] != "running" or time.time() - job["startedAt"] < DISPATCH_STALE_SECONDS:
                return job
            now = time.monotonic()
            sampled_at, diagnostics = self.diagnostic_samples.get(job_id, (0, {}))
            if now - sampled_at < 2:
                if diagnostics:
                    job["diagnostics"] = diagnostics
                return job
            self.diagnostic_samples[job_id] = (now, diagnostics)
        fresh = self.diagnostics.collect(positions, inspect_dialogs=True)
        lines = list(dict.fromkeys(diagnostics.get("nativeLogLines", []) + fresh.get("nativeLogLines", [])))[-12:]
        dialogs = []
        for dialog in diagnostics.get("possibleDialogs", []) + fresh.get("possibleDialogs", []):
            if dialog not in dialogs:
                dialogs.append(dialog)
        diagnostics = {}
        if lines:
            diagnostics["nativeLogLines"] = lines
        if dialogs:
            diagnostics["possibleDialogs"] = dialogs[-4:]
        diagnostics = self.diagnostics.classify(diagnostics)
        with self.lock:
            # Native execution may have finished while the diagnostic probe ran.
            current = self.jobs.get(job_id)
            if current is None:
                return job
            job = dict(current)
            if job["status"] == "running":
                self.diagnostic_samples[job_id] = (now, diagnostics)
                if diagnostics:
                    job["diagnostics"] = diagnostics
        return job

    def cancel(self, job_id):
        with self.lock:
            if job_id not in self.jobs:
                raise KeyError("Unknown job")
            job = self.jobs[job_id]
            if job["status"] == "queued":
                job.update(status="cancelled", finishedAt=time.time())
                self.pending = [item for item in self.pending if item[0] != job_id]
            return dict(job)

    def run_one(self, dispatcher, timeout=0.2):
        with self.ready:
            if timeout and not self.pending and not self.closing:
                self.ready.wait(timeout=timeout)
            if not self.pending:
                return
            job_id, operation, args = self.pending.pop(0)
            self.jobs[job_id].update(status="running", startedAt=time.time())
            running = dict(self.jobs[job_id])
        if self.journal:
            self.journal.record(running)
        positions = self.diagnostics.checkpoint()
        with self.lock:
            self.log_positions[job_id] = positions
        try:
            result = dispatcher.execute(operation, args)
            # Validate serialization before marking native work successful.
            json.dumps(result, allow_nan=False)
            update = {"status": "succeeded", "result": result}
        except Exception as error:
            update = {"status": "failed", "error": self.diagnostics.redact(str(error) or type(error).__name__),
                      "errorType": type(error).__name__,
                      "errorTrace": [{"function": frame.name, "line": frame.lineno}
                                     for frame in traceback.extract_tb(error.__traceback__)[-8:]]}
        diagnostics = self.diagnostics.collect(positions)
        if diagnostics:
            update["diagnostics"] = diagnostics
        with self.lock:
            self.log_positions.pop(job_id, None)
            _, sampled = self.diagnostic_samples.pop(job_id, (0, {}))
            if sampled.get("possibleDialogs"):
                update.setdefault("diagnostics", {})["possibleDialogs"] = sampled["possibleDialogs"]
            if sampled.get("nativeLogLines"):
                current_lines = update.setdefault("diagnostics", {}).get("nativeLogLines", [])
                update["diagnostics"]["nativeLogLines"] = list(dict.fromkeys(sampled["nativeLogLines"] + current_lines))[-12:]
            classified = self.diagnostics.classify(update.get("diagnostics", {}), update.get("error", ""))
            if classified:
                update["diagnostics"] = classified
            self.jobs[job_id].update(**update, finishedAt=time.time())
            finished = dict(self.jobs[job_id])
        if self.journal:
            self.journal.record(finished)
        return True

    def close(self):
        with self.ready:
            self.closing = True
            for job_id, _, _ in self.pending:
                self.jobs[job_id].update(status="cancelled", finishedAt=time.time())
            self.pending.clear()
            self.ready.notify_all()

    def close_if_idle(self):
        # Serialize idle shutdown with admission so an accepted job cannot be lost.
        with self.lock:
            if self.pending:
                return False
            self.closing = True
            return True

    def counts(self):
        with self.lock:
            return {status: sum(job["status"] == status for job in self.jobs.values())
                    for status in ("queued", "running", "succeeded", "failed", "cancelled")}

    def active_job(self):
        with self.lock:
            for job in self.jobs.values():
                if job["status"] == "running":
                    return {key: job[key] for key in ("id", "operation", "startedAt", "context") if key in job}
        return None


def dispatch_status(server, store, stop):
    age = max(0, time.monotonic() - server.last_dispatch)
    active = store.active_job()
    state = ("stopping" if stop.is_set() else "busy" if active else
             "stalled" if age >= DISPATCH_STALE_SECONDS else "ready")
    status = {"dispatchMode": server.dispatch_mode, "timerTicks": server.timer_ticks,
              "dispatchAgeSeconds": round(age, 2), "dispatchState": state,
              "activeJob": active, "stopping": stop.is_set(), "stopReason": server.stop_reason}
    if store.journal:
        status.update(sessionId=store.journal.session_id, sessionStartedAt=store.journal.started_at,
                      journalAvailable=store.journal.available)
        if store.journal.previous:
            status["previousInterruptedJob"] = store.journal.previous
    return status


def make_http_server(config, store, policy, stop):
    token = config.get("token", "")
    if not isinstance(token, str) or len(token) < 32:
        raise ValueError("Bridge token must be at least 32 characters")

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def log_message(self, *_args):
            pass  # Never log Authorization headers or scene paths.

        def respond(self, status, value):
            body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def authenticated(self):
            if self.headers.get("Origin"):
                self.respond(403, {"error": "Browser origins are not supported"})
                return False
            supplied = self.headers.get("Authorization", "").encode("utf-8")
            if not hmac.compare_digest(supplied, ("Bearer " + token).encode("utf-8")):
                self.respond(401, {"error": "Unauthorized"})
                return False
            return True

        def do_GET(self):
            if not self.authenticated():
                return
            if self.path == "/health":
                status = dispatch_status(self.server, store, stop)
                if status["activeJob"] is not None:
                    try:
                        job = store.get(status["activeJob"]["id"])
                        if job.get("diagnostics"):
                            status["activeJob"]["diagnostics"] = job["diagnostics"]
                    except KeyError:
                        pass
                elif status["dispatchState"] == "stalled":
                    dialogs = store.diagnostics.dialogs()
                    if dialogs:
                        status["possibleDialogs"] = dialogs
                self.respond(200, {"bridgeVersion": "0.2.0", "targetVersion": "KeyShot Studio 2025",
                                   "operations": sorted(OPERATIONS), "allowedRoots": [str(p) for p in policy.roots],
                                   **status,
                                   "idleSeconds": config.get("idleSeconds", 0),
                                   "jobs": store.counts(), "stopping": stop.is_set()})
            elif self.path.startswith("/jobs/"):
                try:
                    self.respond(200, store.get(self.path.removeprefix("/jobs/")))
                except KeyError as error:
                    self.respond(404, {"error": str(error)})
            else:
                self.respond(404, {"error": "Not found"})

        def do_POST(self):
            if not self.authenticated():
                return
            if self.path == "/shutdown":
                self.server.stop_reason = "shutdown request"
                store.close()
                stop.set()
                self.respond(200, {"stopping": True, "note": "Running native work will finish before shutdown"})
                return
            if self.path != "/jobs":
                self.respond(404, {"error": "Not found"})
                return
            if stop.is_set():
                self.respond(503, {"error": "Bridge is stopping"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 64 * 1024:
                    self.respond(413, {"error": "Body must be 1..65536 bytes"})
                    return
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("Expected a JSON object")
                self.respond(202, store.submit(body.get("operation"), body.get("args", {})))
            except RuntimeError as error:
                self.respond(503, {"error": str(error)})
            except OverflowError as error:
                self.respond(429, {"error": str(error)})
            except (ValueError, TypeError) as error:
                self.respond(400, {"error": str(error)})

        def do_DELETE(self):
            if not self.authenticated():
                return
            if not self.path.startswith("/jobs/"):
                self.respond(404, {"error": "Not found"})
                return
            try:
                job_id = self.path.removeprefix("/jobs/")
                store.cancel(job_id)
                self.respond(200, store.get(job_id))
            except KeyError as error:
                self.respond(404, {"error": str(error)})

    host = config.get("bridgeHost", "127.0.0.1")
    address = (host, int(config.get("bridgePort", 47831)))
    if host == "127.0.0.1":
        server = ThreadingHTTPServer(address, Handler)
    else:
        import ipaddress

        client = config.get("allowedClient")
        for ip in (host, client):
            if not isinstance(ip, str) or not any(
                ipaddress.IPv4Address(ip) in ipaddress.IPv4Network(net)
                for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
            ):
                raise ValueError("LAN requires private IPv4 bridgeHost and allowedClient")
        if host == client:
            raise ValueError("Use loopback when both programs are on the same machine")

        class LanServer(ThreadingHTTPServer):
            def verify_request(self, request, client_address):
                return client_address[0] == client

        server = LanServer(address, Handler)
    server.daemon_threads = True
    server.dispatch_mode = "foreground"
    server.timer_ticks = 0
    server.last_dispatch = time.monotonic()
    server.stop_reason = None
    return server


def load_settings(path):
    if not path.exists():
        if path.name == "lan.json":
            raise FileNotFoundError("Missing LAN pairing. Run keyshot.ps1 install from the private package first.")
        root = Path.home() / "KeyShot-MCP"
        root.mkdir(mode=0o700, exist_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        data = {"token": secrets.token_hex(32), "mcpToken": secrets.token_hex(32),
                "allowedRoots": [str(root)], "bridgeUrl": "http://127.0.0.1:47831",
                "bridgePort": 47831, "idleSeconds": 0, "requestTimeoutMs": 30000}
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                       "w", encoding="utf-8") as output:
            json.dump(data, output, indent=2)
        print("Created local configuration at", path)
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise ValueError("Invalid JSON in %s. Existing configuration preserved." % path) from exc
    if not isinstance(config, dict):
        raise ValueError("Expected a configuration object")
    idle = config.get("idleSeconds", 0)
    if type(idle) is not int or idle < 0:
        raise ValueError("idleSeconds must be a non-negative integer (0 keeps running)")
    port = config.get("bridgePort", 47831)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("bridgePort must be between 1 and 65535")
    if path.name == "lan.json" and config.get("bridgeHost", "127.0.0.1") == "127.0.0.1":
        raise ValueError("Missing LAN host. Check the paired lan.json.")
    return config


class Session:
    """One step per Windows message, or a blocking loop on other hosts."""

    def __init__(self, store, dispatcher, stop, idle_seconds, marker, server=None):
        self.store = store
        self.dispatcher = dispatcher
        self.stop = stop
        self.idle = idle_seconds
        self.marker = marker
        self.server = server
        self.deadline = time.monotonic() + self.idle

    def step(self, foreground=False):
        if self.server is not None:
            self.server.last_dispatch = time.monotonic()
        if self.stop.is_set():
            return "shutdown request"
        if self.marker.is_file():
            self.marker.unlink(missing_ok=True)
            return "stop file"
        if self.idle and time.monotonic() >= self.deadline and self.store.close_if_idle():
            return "idle timeout"
        if foreground:
            self.dispatcher.lux.sync()
        if not self.stop.is_set() and self.store.run_one(self.dispatcher, timeout=0.05 if foreground else 0):
            self.deadline = time.monotonic() + self.idle

    def run(self):
        while True:
            reason = self.step(foreground=True)
            if reason:
                return reason

    def close(self, reason=None):
        if reason and self.server is not None:
            self.server.stop_reason = reason
        self.store.close()
        self.stop.set()


class WindowsTimer:
    """Keep the native callback alive even for late messages after KillTimer."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        user = ctypes.WinDLL("user32", use_last_error=True)
        timer_proc = ctypes.WINFUNCTYPE(None, wintypes.HWND, wintypes.UINT, ctypes.c_size_t, wintypes.DWORD)
        self.set_timer = user.SetTimer
        self.set_timer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, timer_proc]
        self.set_timer.restype = ctypes.c_size_t
        self.kill_timer = user.KillTimer
        self.kill_timer.argtypes = [wintypes.HWND, ctypes.c_size_t]
        self.kill_timer.restype = wintypes.BOOL
        self.callback = timer_proc(self._on_timer)
        self.session = None
        self.timer_id = 0
        self.busy = False
        self.revision = BACKGROUND_REVISION

    def start(self, session):
        import ctypes
        from ctypes import wintypes

        # A thread timer needs a GUI message loop on the lux owner thread.
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        enum_windows = ctypes.WinDLL("user32").EnumThreadWindows
        enum_windows.argtypes = [wintypes.DWORD, enum_proc, wintypes.LPARAM]
        enum_windows.restype = wintypes.BOOL
        if self.session is not None:
            raise RuntimeError("A KeyShot MCP background session is already active")
        if not enum_windows(threading.get_native_id(), enum_proc(lambda *_: True), 0):
            raise RuntimeError("Run from the KeyShot GUI scripting thread. No thread window found.")
        # No HWND: closing the Scripting Console must not remove this timer.
        self.arm()
        self.session = session

    def arm(self):
        import ctypes

        new_id = self.set_timer(None, 0, 50, self.callback)
        if not new_id:
            raise OSError("SetTimer failed (Windows error %d)" % ctypes.get_last_error())
        previous = self.timer_id
        self.timer_id = new_id
        if previous and previous != new_id:
            self.kill_timer(None, previous)

    def recover(self):
        session = self.session
        if self.busy or threading.get_ident() != session.dispatcher.owner:
            return False
        if session.stop.is_set():
            self.close()
            return False
        if time.monotonic() - session.server.last_dispatch < DISPATCH_STALE_SECONDS:
            return False
        # Re-register from the original GUI thread, preserving the task queue.
        self.arm()
        session.server.last_dispatch = time.monotonic()
        return True

    def _on_timer(self, hwnd, message, timer_id, tick):
        # Native import/render dialogs may themselves pump Windows messages.
        if self.busy or timer_id != self.timer_id or self.session is None:
            return
        self.busy = True
        try:
            self.session.server.timer_ticks += 1
            reason = self.session.step()
            if reason:
                self.close(reason)
        except BaseException as error:
            # Never let a Python exception cross the native callback boundary.
            self.close("timer callback failed: " + type(error).__name__)
            try:
                print("KeyShot MCP timer stopped:", error)
            except Exception:
                pass  # The scripting console may already have closed.
        finally:
            self.busy = False

    def close(self, reason=None):
        if self.timer_id:
            timer_id, self.timer_id = self.timer_id, 0
            self.kill_timer(None, timer_id)
        if self.session is not None:
            self.session.close(reason)
            self.session = None


def windows_timer():
    if sys.platform != "win32":
        return None
    # Script globals can be discarded or replaced on the next Run. Pin the
    # callback for the interpreter's lifetime, including between sessions.
    if not hasattr(sys, "_keyshot_mcp_timer"):
        import atexit
        try:
            timer = WindowsTimer()
        except (ImportError, OSError, AttributeError) as exc:
            raise RuntimeError("Windows background mode needs the embedded ctypes and user32. "
                               "Set windowsBackground to false to run in the foreground.") from exc
        atexit.register(timer.close)
        sys._keyshot_mcp_timer = timer
    return sys._keyshot_mcp_timer


def upgrade_windows_timer(timer):
    """Retire an idle older callback before starting the updated bridge."""
    import atexit

    session = timer.session
    if session is not None:
        if timer.busy or threading.get_ident() != session.dispatcher.owner:
            return None
        # Prevent new HTTP submissions racing with the upgrade.
        if not session.store.close_if_idle():
            return None
        timer.close()
        worker = getattr(session, "worker", None)
        if worker is not None:
            worker.join(timeout=0.5)
        else:
            # Older releases do not retain the listener thread object.
            deadline = time.monotonic() + 0.5
            while session.server.fileno() != -1 and time.monotonic() < deadline:
                time.sleep(0.01)
        if session.server.fileno() != -1:
            print("Previous HTTP listener is still stopping. Run the updated script again.")
            return None
    replacement = WindowsTimer()
    # The old atexit registration retains its callback for late messages.
    atexit.register(replacement.close)
    sys._keyshot_mcp_timer = replacement
    return replacement


def write_status(path, server, store, stop):
    """Leave a local heartbeat even when the client cannot reach HTTP."""
    try:
        record = {"pid": os.getpid(), "updatedAt": time.time(),
                  **dispatch_status(server, store, stop), "jobs": store.counts()}
        if record["activeJob"] is not None:
            try:
                current = store.get(record["activeJob"]["id"])
                if current.get("diagnostics"):
                    record["activeJob"]["diagnostics"] = current["diagnostics"]
            except KeyError:
                pass
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(record, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        pass  # Diagnostic file errors must not interrupt the HTTP listener.


def serve(server, stop, store, status_path):
    # The HTTP worker owns the socket. Closing the bridge never waits inside
    # the GUI callback and /shutdown also works if the GUI is busy.
    try:
        with server:
            server.timeout = 0.1
            next_status = 0
            while not stop.is_set():
                now = time.monotonic()
                if now >= next_status:
                    write_status(status_path, server, store, stop)
                    next_status = now + 2
                server.handle_request()
    except Exception as error:
        server.stop_reason = "HTTP worker failed: " + type(error).__name__
    finally:
        store.close()
        stop.set()
        write_status(status_path, server, store, stop)


def default_config_path():
    explicit = os.environ.get("KEYSHOT_MCP_CONFIG")
    if explicit:
        return Path(explicit).expanduser()
    base = Path.home() / ".config" / "keyshot-mcp"
    lan = base / "lan.json"
    return lan if sys.platform == "win32" and lan.exists() else base / "config.json"


def main(config_path=None):
    try:
        import lux
    except ImportError as error:
        raise RuntimeError("Run in KeyShot Studio > Window > Scripting Console > Scripts. "
                           "System Python and pip do not provide KeyShot lux.") from error
    if config_path is None:
        config_path = default_config_path()
    config = load_settings(config_path)
    background = boolean(config.get("windowsBackground", True), "windowsBackground")
    timer = windows_timer() if background else None
    if timer is not None and getattr(timer, "revision", 0) != BACKGROUND_REVISION:
        timer = upgrade_windows_timer(timer)
        if timer is None:
            print("Previous bridge is busy or stopping. Run the updated script when idle.")
            return
        print("Previous bridge replaced. Starting updated background listener.")
    if timer is not None and timer.session is not None:
        if timer.session.stop.is_set() and not timer.busy and threading.get_ident() == timer.session.dispatcher.owner:
            old_worker = getattr(timer.session, "worker", None)
            if old_worker is not None:
                old_worker.join(timeout=0.5)
                if old_worker.is_alive():
                    print("KeyShot MCP is still stopping. Run again when the listener has closed.")
                    return
            timer.close()
        else:
            if hasattr(timer, "recover") and timer.recover():
                print("KeyShot MCP GUI timer re-registered. Existing jobs preserved.")
            else:
                print("KeyShot MCP is already running. Check its status before restarting.")
            return
    if timer is None and not callable(getattr(lux, "sync", None)):
        raise RuntimeError("Foreground mode requires KeyShot lux.sync() for event handling.")
    policy = FilePolicy(config.get("allowedRoots"))
    dispatcher = Dispatcher(lux, policy)
    journal = CrashJournal(config_path)
    store = JobStore(diagnostics=NativeDiagnostics(config), journal=journal)
    dispatcher.report_context = store.report_context
    stop = threading.Event()
    idle = config.get("idleSeconds", 0)
    marker = config_path.with_suffix(".stop")
    try:
        server = make_http_server(config, store, policy, stop)
    except OSError as error:
        raise RuntimeError("Cannot bind bridge. Check the local IP and whether another bridge owns the port. "
                           + str(error)) from error
    journal.recover()
    session = Session(store, dispatcher, stop, idle, marker, server)
    worker = threading.Thread(target=serve, args=(server, stop, store, config_path.with_suffix(".status.json")), daemon=True)
    session.worker = worker
    try:
        marker.unlink(missing_ok=True)
        if timer is not None:
            server.dispatch_mode = "windows-timer"
            timer.start(session)
        worker.start()
    except BaseException:
        if timer is not None:
            timer.close()
        server.server_close()
        raise
    print("KeyShot MCP bridge ready on %s:%s" % server.server_address)
    print("Configuration:", config_path)
    print("Idle timeout (seconds, 0 = off):", idle, "Stop file:", marker)
    if timer is not None:
        print("Background mode. You can close the Scripting Console. Keep KeyShot open.")
        return
    reason = "foreground error"
    try:
        reason = session.run()
    except KeyboardInterrupt:
        reason = "interrupted"
    finally:
        session.close(reason)
        worker.join(timeout=2)
    print("KeyShot MCP bridge stopped:", reason)


if __name__ == "__main__":
    main()
