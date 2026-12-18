"""Run this file inside KeyShot Studio 2025's Scripting Console.

Only the thread running main() calls lux. HTTP threads only manage job records.
No third-party Python dependencies, eval, or arbitrary script execution.
"""
import hmac
import json
import math
import os
import errno
import shutil
import secrets
import sys
import threading
import time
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
BACKGROUND_REVISION = 3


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
                "nodes": nodes, "truncated": truncated}

    def open_scene(self, args):
        path = self.policy.path(args.get("path"), suffixes={".bip", ".ksp"})
        discard = boolean(args.get("discardUnsaved", False), "discardUnsaved")
        if self.lux.isSceneChanged() and not discard:
            raise ValueError("Scene has unsaved changes; save it first or set discardUnsaved=true")
        self.lux.openFile(str(path), dontAsk=True)
        return self.lux.getSceneInfo()

    def import_model(self, args):
        path = self.policy.path(args.get("path"))
        self.lux.importFile(str(path), showOpts=False, dontAsk=True, opts={"import_type": 0})
        return self.lux.getSceneInfo()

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
            self.lux.setCamera(camera)
        if any(k in args for k in ("azimuth", "inclination", "twist")):
            old = self.lux.getSphericalCamera()
            self.lux.setSphericalCamera(args.get("azimuth", old[0]), args.get("inclination", old[1]), args.get("twist", old[2]))
        if look_at is not None:
            self.lux.setCameraLookAt(pt=look_at)
        if "distance" in args:
            self.lux.setCameraDistance(args["distance"])
        if "focalLength" in args:
            self.lux.setCameraFocalLength(args["focalLength"])
        if save:
            self.lux.saveCamera()
        return self.list_cameras({})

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
            node.setMaterial(material, link=link)
        return {"nodeIds": [n.getID() for n in nodes], "material": material}

    def set_visibility(self, args):
        visible = boolean(args.get("visible"), "visible")
        nodes = self.select_nodes(args.get("nodeIds"))
        for node in nodes:
            node.show() if visible else node.hide()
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
            self.lux.setActiveEnvironment(name)
        env = self.lux.getActiveEnvironment()
        if hdri is not None:
            env.setLightingEnvironment(str(hdri))
        if "brightness" in args:
            env.setBrightness(args["brightness"])
        if "rotation" in args:
            env.setRotation(args["rotation"])
        if background is not None:
            env.setBackgroundColor(background)
        return self.get_environment({})

    def render_image(self, args):
        path = self.policy.path(args.get("path"), output=True, overwrite=args.get("overwrite", False),
                                suffixes={".png", ".jpg", ".jpeg", ".exr", ".tif", ".tiff", ".psd"})
        width = number(args.get("width", 1920), "width", 16, 8192, True)
        height = number(args.get("height", 1080), "height", 16, 8192, True)
        samples = number(args.get("samples", 64), "samples", 1, 4096, True)
        alpha = boolean(args.get("alpha", False), "alpha")
        opts = self.lux.getRenderOptions(defaults=True)
        opts.setMaxSamplesRendering(samples)
        opts.setOutputAlphaChannel(alpha)
        opts.setAddToQueue(False)
        opts.setBackgroundRendering(False)
        # Rendering to a fresh sibling prevents an old output from being mistaken
        # for success if the user cancels in KeyShot. Preserve the requested suffix.
        temporary = path.with_name(".keyshot-mcp-" + uuid.uuid4().hex + path.suffix)
        try:
            result = self.lux.renderImage(str(temporary), width=width, height=height, opts=opts)
            if result is False or not temporary.is_file() or temporary.stat().st_size == 0:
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
    def __init__(self, max_pending=16, history=128):
        # A small bounded list is sufficient for FIFO scheduling (16 by default).
        # All accesses, including cancellation, are protected by self.lock.
        self.pending = []
        self.closing = False
        self.max_pending = max_pending
        self.jobs = {}
        self.lock = threading.Lock()
        self.ready = threading.Condition(self.lock)
        self.history = history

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

    def get(self, job_id):
        with self.lock:
            if job_id not in self.jobs:
                raise KeyError("Unknown job (bridge restarted or history expired)")
            return dict(self.jobs[job_id])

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
        try:
            result = dispatcher.execute(operation, args)
            # Validate serialization before marking native work successful.
            json.dumps(result, allow_nan=False)
            update = {"status": "succeeded", "result": result}
        except Exception as error:
            update = {"status": "failed", "error": str(error)}
        with self.lock:
            self.jobs[job_id].update(**update, finishedAt=time.time())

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
                    return {key: job[key] for key in ("id", "operation", "startedAt")}
        return None


def dispatch_status(server, store, stop):
    age = max(0, time.monotonic() - server.last_dispatch)
    active = store.active_job()
    state = ("stopping" if stop.is_set() else "busy" if active else
             "stalled" if age >= DISPATCH_STALE_SECONDS else "ready")
    return {"dispatchMode": server.dispatch_mode, "timerTicks": server.timer_ticks,
            "dispatchAgeSeconds": round(age, 2), "dispatchState": state,
            "activeJob": active, "stopping": stop.is_set(),
            "stopReason": server.stop_reason}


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
                self.respond(200, {"bridgeVersion": "0.2.0", "targetVersion": "KeyShot Studio 2025",
                                   "operations": sorted(OPERATIONS), "allowedRoots": [str(p) for p in policy.roots],
                                   **dispatch_status(self.server, store, stop),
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
                self.respond(200, store.cancel(self.path.removeprefix("/jobs/")))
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
    store = JobStore()
    stop = threading.Event()
    idle = config.get("idleSeconds", 0)
    marker = config_path.with_suffix(".stop")
    try:
        server = make_http_server(config, store, policy, stop)
    except OSError as error:
        raise RuntimeError("Cannot bind bridge. Check the local IP and whether another bridge owns the port. "
                           + str(error)) from error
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
