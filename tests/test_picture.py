"""Test the black video warning with a fake NVDA and a fake OBS.

Run: python tests/test_picture.py addon/globalPlugins/obsAccess
"""
import base64, struct
from fake_nvda import *

def bmp(color, bits=24, w=6, h=4):
    row = bytes(color) + (b"\xff" if bits == 32 else b"")
    row = row * w; row += b"\0" * (-len(row) % 4)
    head = b"BM" + struct.pack("<IHHI", 54 + len(row) * h, 0, 0, 54) + struct.pack("<IiiHHIIiiII", 40, w, h, 1, bits, 0, 0, 0, 0, 0, 0)
    return "data:image/bmp;base64," + base64.b64encode(head + row * h).decode()
BLACK, PICTURE = bmp((0, 0, 0)), bmp((40, 90, 200))
def item(name, kind, on=True): return {"sourceName": name, "inputKind": kind, "sceneItemEnabled": on}
SOUND = item("Audio Input Capture", "wasapi_input_capture")

class Obs:
    identified = True
    def __init__(self, **kw): self.cb = kw; self.shots = 0
    def start(self): pass
    def stop(self): pass
    def setMeters(self, on): pass
    def request(self, t, d=None, cb=None):
        ok, r = True, {}
        if t == "GetCurrentProgramScene": r = {"currentProgramSceneName": "Scene"}
        elif t == "GetSceneItemList": r = {"sceneItems": obs["items"]}
        elif t == "GetSourceScreenshot":
            self.shots += 1; assert d["sourceName"] == "Scene"; ok = obs["image"] is not None; r = {"imageData": obs["image"]}
        elif t == "GetSpecialInputs": r = {"mic1": "Mic"}
        elif t == "GetInputMute": r = {"inputMuted": False}
        elif t == "GetStats": r = {"availableDiskSpace": 100 * 1024}
        elif t in ("GetStreamStatus", "GetRecordStatus"): r = {"outputActive": False}
        if cb: cb(ok, r, "")
        return True

conf["obsAccess"].update(micCheck=False, streamAlerts=False)
pkg = loadAddon(sys.argv[1], Obs)
clock = [1000.0]; obs = {}
pkg.time = types.SimpleNamespace(monotonic=lambda: clock[0])
fails = 0
def check(name, cond):
    global fails
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: fails += 1; print("   said:", spoken)
def said(text): return any(text in s for s in spoken)
def run(seconds):
    for _ in range(seconds): clock[0] += 1; p._onTick()
def rec(state): p._onEvent("RecordStateChanged", {"outputState": "OBS_WEBSOCKET_OUTPUT_" + state})
def start(items, image):
    if p._recording: rec("STOPPED")
    obs.update(items=items, image=image); rec("STARTED"); spoken.clear()
def ready():
    spoken.clear(); press(p, "kb:NVDA+alt+shift+g")
    for _ in range(6):
        clock[0] += 1; p._onEvent("InputVolumeMeters", {"inputs": [{"inputName": "Mic", "inputLevelsMul": [[.3, .3, .3]]}]}); p._onTick()

black = pkg.isBlack
check("black, 24 and 32 bit", black({"imageData": BLACK}) is True and black({"imageData": bmp((0, 0, 0), 32)}) is True)
check("picture, 24 and 32 bit", black({"imageData": PICTURE}) is False and black({"imageData": bmp((0, 60, 0), 32)}) is False)
check("unreadable pictures are unknown", all(black(x) is None for x in (None, {}, {"imageData": None}, {"imageData": "data:x;base64,QUJD"}, {"imageData": "%%%"})))

p = pkg.GlobalPlugin()
run(20); check("no looking when not recording", p.client.shots == 0)
screen, hidden = item("Display Capture", "monitor_capture"), item("Display Capture", "monitor_capture", False)
start([hidden, SOUND], BLACK); run(1); check("hidden screen warns at once, by name", spoken == ["Warning. The video is black. Display Capture is hidden"])
run(120); check("warns only once", len(spoken) == 1)
obs.update(items=[screen, SOUND], image=PICTURE); run(6); check("says the picture is back", spoken[-1] == "The picture is back")
start([hidden, SOUND], None); run(1); check("hidden screen warns even without a snapshot", said("Display Capture is hidden"))
start([SOUND], BLACK); run(1); check("only sound in the scene", said("Nothing with a picture is showing in scene Scene"))
start([screen], PICTURE); run(120); check("a good picture says nothing", not spoken)
obs["image"] = BLACK; run(25); check("a short loading screen says nothing", not spoken)
run(25); check("a long black picture warns", spoken == ["Warning. The video is black"])
start([screen], BLACK); run(3); check("waits a moment at the start", not spoken); run(4); check("black from the start warns", said("The video is black"))
start([screen, item("Camera", "dshow_input", False)], PICTURE); run(60); check("a hidden camera is fine when there is a picture", not spoken)
start([screen], None); run(60); check("no snapshot, no guess", not spoken)
start([hidden], BLACK); p._privacy = {"x": 1}; run(60); check("quiet while privacy is on", not spoken); p._privacy = None
pkg._settings["pictureCheck"] = False; start([hidden], BLACK); run(60); check("can be turned off", not spoken); pkg._settings["pictureCheck"] = True
rec("STOPPED"); n = p.client.shots; run(30); check("stops looking after recording", p.client.shots == n)

obs.update(items=[hidden, SOUND], image=BLACK); ready(); check("ready check finds the hidden screen", said("1 problem. The video is black. Display Capture is hidden"))
obs.update(items=[screen, SOUND], image=PICTURE); ready(); check("ready check sees a picture", said("Good to go") and said("The picture is not black"))
p.terminate()
print("FAILURES:", fails)
sys.exit(1 if fails else 0)
