"""Test YouTube chat with a fake YouTube and a fake NVDA.

Run: python tests/test_chat.py addon/globalPlugins/obsAccess
"""
from fake_nvda import *
import time

class Client:
    identified = True
    def __init__(self, **kw): pass
    def start(self): pass
    def stop(self): pass
    def setMeters(self, on): pass
    def request(self, t, d=None, cb=None):
        if cb: cb(True, {}, "")
        return True

pkg = loadAddon(sys.argv[1], Client); chat = sys.modules["obsAccess.chat"]
fails = 0
def check(name, cond):
    global fails
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: fails += 1; print("   said:", spoken)

# What people type in the settings
V, C = "dQw4w9WgXcQ", "UC" + "a" * 22
for text, want in {
    "@Leo": ("handle", "@Leo"), "Leo": ("handle", "@Leo"), "https://www.youtube.com/@Leo/live": ("handle", "@Leo"),
    f"https://youtu.be/{V}?si=x": ("video", V), f"https://www.youtube.com/watch?app=x&v={V}": ("video", V),
    f"https://studio.youtube.com/video/{V}/livestreaming": ("video", V), f"https://youtube.com/live/{V}": ("video", V),
    f"https://youtube.com/channel/{C}": ("channel", C), C: ("channel", C), "": None, "my channel": None,
}.items(): check(f"target {text!r}", chat.parseTarget(text) == want)

check("error: quota", chat.errorCode('{"error":{"errors":[{"reason":"quotaExceeded"}]}}') == "quota")
check("error: bad key", chat.errorCode('{"error":{"errors":[{"reason":"badRequest"}],"details":[{"reason":"API_KEY_INVALID"}]}}') == "badKey")
check("error: not json", chat.errorCode("<html>") == "network")

def msg(name, text, kind="textMessageEvent", **author):
    s = {"type": kind, "displayMessage": text, "textMessageDetails": {"messageText": text},
        "superChatDetails": {"userComment": text, "amountDisplayString": "$5.00"}}
    return {"snippet": s, "authorDetails": {"displayName": name, **author}}

class YouTube:
    """pages: answers for the chat, one for each look. An exception is raised."""
    def __init__(self, pages, live=True): self.pages, self.live, self.calls = list(pages), live, []
    def __call__(self, path, params, key):
        self.calls.append((path, params))
        if path == "channels": return {"items": [{"id": C, "contentDetails": {"relatedPlaylists": {"uploads": "UU"}}}]} if params.get("forHandle") == "@Leo" else {}
        if path == "playlistItems": return {"items": [{"contentDetails": {"videoId": v}} for v in ("old", "new")]}
        if path == "search": return {"items": []}
        if path == "videos": return {"items": [{"snippet": {"liveBroadcastContent": "none"}},
            {"snippet": {"liveBroadcastContent": "live" if self.live else "upcoming"}, "liveStreamingDetails": {"activeLiveChatId": "CHAT"}}]}
        page = self.pages.pop(0)
        if isinstance(page, Exception): raise page
        return {"items": page, "nextPageToken": f"t{len(self.pages)}", "pollingIntervalMillis": 0}

chat.BUSY_SECONDS = chat.QUIET_SECONDS = 0.01
Reader = chat.ChatReader
def go(youtube, start):
    pkg.ChatReader = lambda *a, **k: Reader(*a, fetch=youtube, **k)
    spoken.clear(); beeps.clear(); start(); r = p._chatReader
    if r: r.join(5)
end = chat.ChatError("ended")
p = pkg.GlobalPlugin(); Y = "kb:NVDA+alt+shift+y"; c = conf["obsAccess"]
press(p, Y); check("tells you to set it up", "not set up" in spoken[-1])
c.update(chatKey="k", chatChannel="@Leo"); pkg.refreshSettings()

yt = YouTube([[msg("@Old", "before")], [msg("@Sam", "hi  there https://x.y/z"), msg("Me", "mine", isChatOwner=True), msg("Mo", "rules", isChatModerator=True)],
    [msg("Ann", "nice", "superChatEvent"), msg("x", "", "tombstone")], end])
go(yt, lambda: press(p, Y))
check("reads chat", spoken == ["Looking for your YouTube chat", "YouTube chat on", "Sam: hi there link", "Mo, moderator: rules", "Super Chat, $5.00 from Ann: nice", "YouTube chat ended"])
check("super chat beeps", beeps == [1200])
looks = [q for path, q in yt.calls if path == "liveChat/messages"]
check("goes on where it was", "pageToken" not in looks[0] and looks[1]["pageToken"] == "t3")
check("no search when not needed", not any(path == "search" for path, q in yt.calls))
check("reader is gone after the end", p._chatReader is None)

spoken.clear(); press(p, "kb:NVDA+alt+shift+t"); press(p, "kb:NVDA+shift+o")
for k in "jjj": press(p, "kb:" + k)
check("older messages", spoken[0].startswith("Super Chat") and spoken[-3:] == ["Mo, moderator: rules", "Sam: hi there link", "Old: before"] and p._layer)
press(p, "kb:j"); check("oldest", spoken[-2] == "Oldest message"); press(p, "kb:k"); check("newer", spoken[-1].startswith("Sam"))
press(p, "kb:f"); check("filter on", c["chatImportant"])

go(YouTube([[], [msg("A", "lol"), msg("B", "which game?")], end]), lambda: press(p, Y))
check("only important", "B: which game?" in spoken and "A: lol" not in spoken)
c["chatImportant"] = False; pkg.refreshSettings()

go(YouTube([[], [msg("S", "wow", "superChatEvent")] + [msg("n", str(i)) for i in range(20)], end]), lambda: press(p, Y))
check("fast chat", spoken[2:-1] == ["Super Chat, $5.00 from S: wow", "n: 16", "n: 17", "n: 18", "n: 19", "16 more messages"])

go(YouTube([], live=False), lambda: press(p, Y)); check("not live", "Could not find" in spoken[-1])
go(YouTube([chat.ChatError("quota")]), lambda: press(p, Y)); check("limit used up", "limit for today" in spoken[-1])
c["chatChannel"] = "@Nobody"; pkg.refreshSettings(); go(YouTube([]), lambda: press(p, Y)); check("wrong channel", "does not know that channel" in spoken[-1])
c["chatChannel"] = "https://youtu.be/" + V; pkg.refreshSettings(); go(YouTube([[], end], live=False), lambda: press(p, Y)); check("link works", "YouTube chat on" in spoken)

# Goes on and off with the stream
state = lambda s: p._onEvent("StreamStateChanged", {"outputState": "OBS_WEBSOCKET_OUTPUT_" + s})
chat.BUSY_SECONDS = 30
yt = YouTube([[], []]); pkg.ChatReader = lambda *a, **k: Reader(*a, fetch=yt, **k)
spoken.clear(); state("STARTED"); time.sleep(.3); r = p._chatReader
check("on when live", "YouTube chat on" in spoken)
state("STOPPED"); r.join(2); check("off when stream ends", p._chatReader is None and not r.is_alive())
c["chatAuto"] = False; pkg.refreshSettings(); state("STARTED"); check("auto can be turned off", p._chatReader is None)
p.terminate()
print("FAILURES:", fails)
sys.exit(1 if fails else 0)
