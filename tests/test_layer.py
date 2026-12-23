"""Drive the add-on's key layer with a fake NVDA and a fake OBS.

Run: python tests/test_layer.py addon/globalPlugins/obsAccess
"""
from fake_nvda import *

# Fake OBS client
requests = []
class FakeClient:
    identified = True
    def __init__(self, **kw): pass
    def start(self): pass
    def stop(self): pass
    def setMeters(self, on): pass
    def request(self, t, d=None, cb=None):
        requests.append(t)
        if cb:
            cb(True, {"outputActive": False, "mic1": "Mic"} if t == "GetSpecialInputs" else {"outputActive": False}, "")
        return True

pkg = loadAddon(sys.argv[1], FakeClient)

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
sys.exit(1 if fails else 0)
