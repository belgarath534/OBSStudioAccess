"""A fake NVDA, just big enough to load the add-on in tests."""
import sys, types

spoken, beeps = [], []
mods = {}
def mod(name, **kw):
    m = types.ModuleType(name); m.__dict__.update(kw); sys.modules[name] = m; mods[name] = m; return m

class Conf(dict):
    def __init__(self): super().__init__(); self.spec = {}
conf = Conf(); conf["obsAccess"] = {"stickyLayer": False, "useObsConfig": True, "port": 4455,
    "password": "", "micName": "", "desktopName": "", "micCheck": True, "silentSeconds": 30,
    "streamAlerts": True, "pictureCheck": True, "privacyScene": "", "privacyDesktop": False,
    "chatKey": "", "chatChannel": "", "chatAuto": True, "chatImportant": False}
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

import importlib.util
def loadAddon(path, clientClass):
    mod("obsAccess.obsClient", ObsClient=clientClass)
    spec = importlib.util.spec_from_file_location("obsAccess", path + "/__init__.py", submodule_search_locations=[path])
    pkg = importlib.util.module_from_spec(spec); sys.modules["obsAccess"] = pkg; spec.loader.exec_module(pkg)
    return pkg

class G:
    def __init__(self, key): self.normalizedIdentifiers = [key.lower()]; self.mainKeyName = key.split(":")[-1].split("+")[-1]
def press(p, key):
    s = p.getScript(G(key))
    if s: s(G(key))
    return s

