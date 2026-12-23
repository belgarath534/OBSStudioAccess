"""Test the 1.3 features with a fake NVDA and a fake OBS that remembers its state.

Run: python tests/test_features.py addon/globalPlugins/obsAccess
"""
from fake_nvda import *

class Obs:
    identified = True
    def __init__(self, **kw): self.meters = False; self.cb = kw; self.refuse = set(); self.sent = []
    def start(self): pass
    def stop(self): pass
    def setMeters(self, on): self.meters = on
    def request(self, t, d=None, cb=None):
        d = d or {}; self.sent.append(t); name = d.get("inputName"); ok, r, events = t not in self.refuse, {}, []
        if ok:
            if t == "GetSpecialInputs": r = {"mic1": "Mic", "mic2": None, "desktop1": "Desktop"}
            elif t == "GetInputList": r = {"inputs": [{"inputName": n} for n in (["Mic", "Mic 2"] if d.get("inputKind") else ["Mic", "Mic 2", "Desktop", "Image"])]}
            elif t in ("GetInputMute", "GetInputVolume", "SetInputMute") and name not in muted: ok = False
            elif t == "GetInputMute": r = {"inputMuted": muted[name]}
            elif t == "GetInputVolume": r = {"inputVolumeDb": volume[name]}
            elif t == "SetInputVolume": volume[name] = d["inputVolumeDb"]
            elif t in ("SetInputMute", "ToggleInputMute"):
                new = d.get("inputMuted", not muted[name])
                if new != muted[name]: muted[name] = new; events.append(("InputMuteStateChanged", {"inputName": name, "inputMuted": new}))
            elif t == "GetCurrentProgramScene": r = {"currentProgramSceneName": scene[0]}
            elif t == "SetCurrentProgramScene": scene[0] = d["sceneName"]; events.append(("CurrentProgramSceneChanged", d))
            elif t == "GetSceneItemList": r = {"sceneItems": [{"sceneItemEnabled": True}]}
            elif t == "GetStats": r = {"availableDiskSpace": disk[0]}
            elif t in ("GetStreamStatus", "GetRecordStatus"): r = {"outputActive": False}
        for e in events: self.cb["onEvent"](*e)
        if cb: cb(ok, r, "")
        return True

muted = {"Mic": False, "Mic 2": True, "Desktop": False}
volume = {"Mic": 0.0, "Mic 2": -10.4, "Desktop": -58.0}
scene, disk, clock = ["Game"], [100 * 1024], [1000.0]
pkg = loadAddon(sys.argv[1], Obs)
pkg.time = types.SimpleNamespace(monotonic=lambda: clock[0])
fails = 0
def check(name, cond):
    global fails
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: fails += 1; print("   said:", spoken)
def said(text): return any(text in s for s in spoken)
def meters(mul): p._onEvent("InputVolumeMeters", {"inputs": [{"inputName": "Mic", "inputLevelsMul": [[mul, mul, mul]]}]})
def run(seconds, mul=None):
    for _ in range(seconds):
        clock[0] += 1
        if mul is not None: meters(mul)
        p._onTick()
def rec(state): p._onEvent("RecordStateChanged", {"outputState": "OBS_WEBSOCKET_OUTPUT_" + state})

p = pkg.GlobalPlugin()
X, L = "kb:NVDA+alt+shift+x", "kb:NVDA+shift+o"

# Mic check
rec("STARTED"); check("recording turns levels on", p.client.meters)
spoken.clear(); run(29, 0); check("no warning before 30 seconds", not spoken)
run(2, 0); check("silent warning", said("no sound from your mic"))
spoken.clear(); run(100, 0); check("silent warning only once", not spoken)
run(1, 0.3); check("mic back", said("Mic is back"))
spoken.clear(); run(29, 0.01); check("pauses in talking do not warn", not spoken)
for _ in range(3): meters(1.0)
check("too loud", said("too loud"))
spoken.clear(); press(p, "kb:NVDA+alt+shift+m"); spoken.clear(); run(100, 0); check("no silent warning while muted on purpose", not spoken)
press(p, "kb:NVDA+alt+shift+m"); rec("STOPPED"); check("levels off after recording", not p.client.meters)
rec("STARTED"); spoken.clear(); run(62, 0.01); check("quiet warning", said("very quiet"))
rec("STOPPED"); muted["Mic"] = True; spoken.clear(); rec("STARTED"); check("warns when starting muted", said("your mic is muted"))
rec("STOPPED"); muted["Mic"] = False

# Lost frames
d = pkg.DropMonitor(); t = lost = total = 0; out = []
def feed(seconds, rate):
    global t, lost, total
    for _ in range(seconds // 5):
        t += 5; total += 300; lost += 300 * rate; r = d.update(t, lost, total)
        if r: out.append((t, r))
feed(60, 0); check("good stream says nothing", not out)
feed(30, .2); check("lost frames warn once", len(out) == 1 and out[0][1][0] == "bad")
feed(60, 0); check("good again", out[-1][1][0] == "good" and len(out) == 2)
t += 5; check("counter restart is fine", d.update(t, 0, 10) is None)
p._live = True; spoken.clear()
for i in range(4):
    clock[0] += 5; p._gotFrameCounts([{"outputActive": True, "outputSkippedFrames": i * 30, "outputTotalFrames": i * 300}, {"outputTotalFrames": i * 300}])
check("stream trouble spoken", said("losing 10 percent") and not said("falling behind")); p._live = False

# Good to go check
def ready(mul):
    spoken.clear(); press(p, "kb:NVDA+alt+shift+g"); run(6, mul)
ready(0.3); check("good to go", said("Good to go. Mic sounds good")); check("levels off after check", not p.client.meters)
disk[0] = 1024; ready(0); check("problems listed", said("2 problems. No sound from your mic. Only 1.0 gigabytes")); disk[0] = 100 * 1024

# Privacy
conf["obsAccess"]["privacyScene"] = "BRB"; pkg.refreshSettings()
spoken.clear(); press(p, X)
check("privacy on", scene[0] == "BRB" and muted["Mic"] and not muted["Desktop"] and spoken == ["Privacy on. Mic muted. Scene BRB"])
press(p, X); check("one press does not come back", muted["Mic"] and scene[0] == "BRB")
clock[0] += 6; press(p, X); check("late second press does not come back", muted["Mic"])
press(p, X); check("two presses come back", scene[0] == "Game" and not muted["Mic"] and muted["Mic 2"])
p.client.refuse = {"SetInputMute"}; spoken.clear(); press(p, X); check("failed mute is a warning", said("Warning, privacy did not fully work. Could not mute Mic"))
p.client.refuse = set(); press(p, X); press(p, X); scene[0] = "Game"
p.client.refuse = {"SetInputMute", "SetCurrentProgramScene"}; press(p, X); check("total failure can be tried again", p._privacy is None); p.client.refuse = set()

# Audio sources
press(p, L); spoken.clear()
press(p, "kb:tab"); check("first audio source", said("Mic, on, 0 decibels, 1 of 3"))
press(p, "kb:shift+tab"); check("shift tab wraps, skips sources without audio", said("Desktop, on, minus 58 decibels, 3 of 3"))
press(p, "kb:shift+pageDown"); check("bottom", volume["Desktop"] == -100 and said("all the way down"))
press(p, "kb:pageUp"); check("up from bottom", volume["Desktop"] == -60)
press(p, "kb:u"); check("u mutes it", muted["Desktop"]); check("keys stay on", p._layer)
g = G("kb:shift"); g.isModifier = True; check("shift alone is ignored", p.getScript(g) is None and p._layer)

# Holding a volume key while OBS is slow: only one change at a time, and the last one wins.
slow, orig = [], p.client.request
p.client.request = lambda t, d=None, cb=None: (slow.append((t, d, cb)), True)[1] if t == "SetInputVolume" else orig(t, d, cb)
for _ in range(4): press(p, "kb:pageUp")
check("one change in flight", len(slow) == 1)
while slow: orig(*slow.pop(0))
check("ends on the last volume", volume["Desktop"] == -56 and spoken[-1] == "Desktop, minus 56 decibels")
p.client.request = orig
p.terminate()
print("FAILURES:", fails)
sys.exit(1 if fails else 0)
