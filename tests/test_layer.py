"""Fake just enough of NVDA to drive the OBS add-on's key layer.

Run: python tests/test_layer.py addon/globalPlugins/obsAccess
"""
import sys, types

spoken, beeps = [], []
mods = {}
def mod(name, **kw):
    m = types.ModuleType(name); m.__dict__.update(kw); sys.modules[name] = m; mods[name] = m; return m

class Conf(dict):
    def __init__(self): super().__init__(); self.spec = {}
conf = Conf(); conf["obsAccess"] = {"stickyLayer": False, "useObsConfig": True, "port": 4455,
    "password": "", "micName": "", "desktopName": ""}
class ExtPoint:
    def __init__(self): self.handlers = []
    def register(self, h): self.handlers.append(h)
    def unregister(self, h): self.handlers.remove(h)
mod("config", conf=conf, post_configProfileSwitch=ExtPoint())

def initTranslation():
    g = sys._getframe(1).f_globals
    g["_"] = lambda s: s
    g["ngettext"] = lambda s, pl, n: s if n == 1 else pl
mod("addonHandler", initTranslation=initTranslation)

class FakeTimer:
    def __init__(self, ms, fn): self.fn = fn; self.stopped = False; timers.append(self)
    def Stop(self): self.stopped = True
timers = []
mod("core", callLater=lambda ms, fn: FakeTimer(ms, fn))

class ScriptableObject:
    def __init__(self):
        self._gestureMap = {}
        for cls in type(self).__mro__:
            for g, name in getattr(cls, "_%s__gestures" % cls.__name__, {}).items():
                self._gestureMap[g.lower()] = name
    def getScript(self, gesture):
        for i in gesture.normalizedIdentifiers:
            name = self._gestureMap.get(i)
            if name: return getattr(self, "script_" + name)
        return None
    def terminate(self): pass

def script(description=None, gesture=None, **kw):
    def deco(fn):
        fn.__doc__ = description; fn._gesture = gesture; return fn
    return deco

class Meta(type):
    def __new__(mcs, name, bases, ns):
        cls = super().__new__(mcs, name, bases, ns)
        g = {}
        for k, v in ns.items():
            if k.startswith("script_") and getattr(v, "_gesture", None):
                g[v._gesture] = k[len("script_"):]
        setattr(cls, "_%s__gestures" % name, g)
        return cls
class GlobalPlugin(ScriptableObject, metaclass=Meta): pass

mod("globalPluginHandler", GlobalPlugin=GlobalPlugin)
mod("inputCore", normalizeGestureIdentifier=lambda s: s.lower())
mod("queueHandler", eventQueue=None, queueFunction=lambda q, fn, *a: fn(*a))
mod("tones", beep=lambda hz, ms: beeps.append(hz))
mod("ui", message=lambda t: spoken.append(t))
mod("wx", CheckBox=object)
class SettingsPanel: pass
class NVDASettingsDialog: categoryClasses = []
mod("gui"); mod("gui.guiHelper"); mod("gui.settingsDialogs", SettingsPanel=SettingsPanel, NVDASettingsDialog=NVDASettingsDialog)
sys.modules["gui"].guiHelper = sys.modules["gui.guiHelper"]
mod("scriptHandler", script=script)
mod("logHandler", log=types.SimpleNamespace(error=lambda *a, **k: print("LOG ERROR", a), debugWarning=lambda *a, **k: None))

# Fake OBS client
requests = []
class FakeClient:
    identified = True
    def __init__(self, **kw): pass
    def start(self): pass
    def stop(self): pass
    def request(self, t, d=None, cb=None):
        requests.append(t)
        if cb:
            cb(True, {"outputActive": False, "mic1": "Mic"} if t == "GetSpecialInputs" else {"outputActive": False}, "")
        return True
oc = mod("obsAccess.obsClient", ObsClient=FakeClient)

import importlib.util
spec = importlib.util.spec_from_file_location("obsAccess", sys.argv[1] + "/__init__.py", submodule_search_locations=[sys.argv[1]])
pkg = importlib.util.module_from_spec(spec); sys.modules["obsAccess"] = pkg; spec.loader.exec_module(pkg)

class G:
    def __init__(self, key): self.normalizedIdentifiers = [key.lower()]; self.mainKeyName = key.split(":")[-1].split("+")[-1]
def press(p, key):
    s = p.getScript(G(key))
    if s: s(G(key))
    return s

def refreshSettingsGone():
    return pkg.refreshSettings not in sys.modules["config"].post_configProfileSwitch.handlers

fails = 0
def check(name, cond):
    global fails
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: fails += 1

p = pkg.GlobalPlugin()
check("settings panel registered", pkg.ObsAccessSettingsPanel in NVDASettingsDialog.categoryClasses)
check("not in layer, plain r passes through", press(p, "kb:r") is None)
press(p, "kb:NVDA+shift+o"); check("layer on", p._layer)
requests.clear(); press(p, "kb:r")
check("r records", requests == ["ToggleRecord"]); check("non-sticky: layer off after r", not p._layer)
check("typing works after", press(p, "kb:w") is None)

press(p, "kb:NVDA+shift+o"); press(p, "kb:escape"); check("escape turns off", not p._layer)
press(p, "kb:NVDA+shift+o"); press(p, "kb:NVDA+shift+o"); check("toggle key turns off", not p._layer)
press(p, "kb:NVDA+shift+o"); press(p, "kb:q"); check("unknown key turns off", not p._layer)
press(p, "kb:NVDA+shift+o"); timers[-1].fn(); check("timeout turns off", not p._layer)

conf["obsAccess"]["stickyLayer"] = True; pkg.refreshSettings()
press(p, "kb:NVDA+shift+o"); requests.clear()
press(p, "kb:r"); press(p, "kb:m"); press(p, "kb:i")
check("sticky: stays on after r, m, i", p._layer)
check("sticky: all three ran", "ToggleRecord" in requests and "ToggleInputMute" in requests and "GetRecordStatus" in requests)
press(p, "kb:escape"); check("sticky: escape turns off", not p._layer)
conf["obsAccess"]["stickyLayer"] = False; pkg.refreshSettings()

requests.clear(); press(p, "kb:NVDA+alt+shift+r"); check("direct shortcut records", requests == ["ToggleRecord"])
check("direct shortcut does not turn on layer", not p._layer)
requests.clear(); press(p, "kb:NVDA+alt+shift+s"); check("stream first press only asks", "ToggleStream" not in requests)
press(p, "kb:NVDA+alt+shift+s"); check("stream second press toggles", "ToggleStream" in requests)
requests.clear(); press(p, "kb:NVDA+alt+shift+s"); check("stream confirm resets", "ToggleStream" not in requests)
p._streamConfirmUntil = 0

# Chosen mic in settings is used instead of OBS's automatic pick
conf["obsAccess"]["micName"] = "USB Mic"; pkg.refreshSettings()
sent = []
orig = p.client.request
p.client.request = lambda t, d=None, cb=None: (sent.append((t, d)), orig(t, d, cb))[1]
press(p, "kb:NVDA+alt+shift+m")
check("chosen mic is muted", ("ToggleInputMute", {"inputName": "USB Mic"}) in sent and not any(t == "GetSpecialInputs" for t, d in sent))
conf["obsAccess"]["micName"] = ""; pkg.refreshSettings()
sent.clear(); press(p, "kb:NVDA+alt+shift+m")
check("automatic mic uses OBS pick", ("ToggleInputMute", {"inputName": "Mic"}) in sent)

# Manual connection settings
conf["obsAccess"].update(useObsConfig=False, port=4466, password="pw"); pkg.refreshSettings()
check("manual connection settings used", pkg.connectionSettings() == ("127.0.0.1", 4466, "pw"))
conf["obsAccess"]["useObsConfig"] = True; pkg.refreshSettings()

# Spoken time and plurals
check("spoken time", pkg.spokenTime("01:01:05.300") == "1 hour 1 minute 5 seconds")
check("spoken time zero", pkg.spokenTime("00:00:00.000") == "0 seconds")

p.terminate(); check("settings panel removed", pkg.ObsAccessSettingsPanel not in NVDASettingsDialog.categoryClasses)
check("profile switch hook removed", refreshSettingsGone())
print("spoken sample:", spoken[-6:])
print("FAILURES:", fails)
