"""Strict fake lux for tests; never used by production launchers."""
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
from keyshot_bridge import Dispatcher, FilePolicy, JobStore, make_http_server


class FakeNode:
    def __init__(self, node_id, name, children=None):
        self.node_id, self.name = node_id, name
        self.children = children
        self.hidden = False
        self.material = "Metal"

    def getID(self): return self.node_id
    def getName(self): return self.name
    def getKind(self): return 0 if self.isGroup() else 1
    def isGroup(self): return self.children is not None
    def isModel(self): return False
    def isModelSet(self): return False
    def isObject(self): return not self.isGroup()
    def getChildren(self): return self.children
    def isHidden(self): return self.hidden
    def getMaterial(self): return self.material
    def show(self): self.hidden = False
    def hide(self): self.hidden = True
    def setMaterial(self, mat, link=False):
        self.material = mat
        if self.children is not None:
            for child in self.children:
                child.setMaterial(mat, link=link)


class FakeOptions:
    def setMaxSamplesRendering(self, value): self.samples = value
    def setOutputAlphaChannel(self, value): self.alpha = value
    def setAddToQueue(self, value): assert value is False
    def setBackgroundRendering(self, value): assert value is False


class FakeEnvironment:
    def __init__(self):
        self.brightness, self.rotation, self.background = 1, 0, (255, 255, 255)
    def getName(self): return "Studio"
    def getBrightness(self): return self.brightness
    def getRotation(self): return self.rotation
    def getBackgroundColor(self): return self.background
    def setBrightness(self, value): self.brightness = value
    def setRotation(self, value): self.rotation = value
    def setBackgroundColor(self, value): self.background = value
    def setLightingEnvironment(self, value): self.hdri = value


class FakeLux:
    def __init__(self):
        self.root = FakeNode(0, "Scene", [FakeNode(1, "Cube"), FakeNode(2, "Sphere")])
        self.changed = False
        self.active = "Camera 1"
        self.spherical = (0, 10, 0)
        self.distance = 10
        self.look_at = (0, 0, 0)
        self.focal = 50
        self.environment = FakeEnvironment()
        self.import_opts = None
        self.cancel_render = False
    def getSceneTree(self): return self.root
    def getSceneInfo(self): return {"name": "Fake test scene", "objects": len(self.root.children)}
    def isSceneChanged(self): return self.changed
    def openFile(self, path, dontAsk): self.changed = False
    def importFile(self, path, showOpts, dontAsk, opts):
        self.import_opts = opts
        self.root.children.append(FakeNode(len(self.root.children) + 1, Path(path).stem))
        self.changed = True
    def saveFile(self, path): Path(path).write_bytes(b"TEST BIP"); self.changed = False
    def getCameras(self): return ["Camera 1", "Camera 2"]
    def getCamera(self): return self.active
    def getSphericalCamera(self): return self.spherical
    def getCameraDistance(self): return self.distance
    def getCameraLookAt(self): return self.look_at
    def getCameraFocalLength(self): return self.focal
    def setCamera(self, camera): self.active = camera
    def setSphericalCamera(self, azimuth, incl, twist): self.spherical = (azimuth, incl, twist)
    def setCameraDistance(self, dist): self.distance = dist
    def setCameraLookAt(self, *, pt): self.look_at = pt
    def setCameraFocalLength(self, length): self.focal = length
    def saveCamera(self): pass
    def getSceneMaterials(self): return ["Metal", "Glass"]
    def getLibraryMaterials(self, **kwargs): return ["Metal", "Glass", "Plastic"]
    def getEnvironments(self): return ["Studio"]
    def getActiveEnvironment(self): return self.environment
    def setActiveEnvironment(self, name): assert name == "Studio"
    def getRenderOptions(self, defaults): assert defaults is True; return FakeOptions()
    def renderImage(self, path, width, height, opts):
        time.sleep(0.35)
        if not self.cancel_render:
            Path(path).write_bytes(b"FAKE RENDER: NOT A REAL IMAGE")


if __name__ == "__main__":
    policy = FilePolicy([sys.argv[1]])
    store = JobStore()
    stop = threading.Event()
    server = make_http_server({"token": sys.argv[2], "bridgePort": 0}, store, policy, stop)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(json.dumps({"port": server.server_port}), flush=True)
    dispatcher = Dispatcher(FakeLux(), policy)
    try:
        while not stop.is_set():
            store.run_one(dispatcher)
    finally:
        server.shutdown()
        server.server_close()
