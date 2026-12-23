import base64, hashlib, json, os, socket, struct, sys, threading, time
sys.path.insert(0, sys.argv[1])
from obsClient import ObsClient

PASSWORD = "testpass123"
SALT, CHALLENGE = "saltyy", "chall"
results = {}

def recv_frame(c):
    h = c.recv(2); b2 = h[1]; n = b2 & 0x7F
    if n == 126: n = struct.unpack("!H", c.recv(2))[0]
    elif n == 127: n = struct.unpack("!Q", c.recv(8))[0]
    mask = c.recv(4); data = b""
    while len(data) < n: data += c.recv(n - len(data))
    return json.loads(bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

def send_frame(c, obj, split=False):
    p = json.dumps(obj).encode()
    hdr = bytes([0x81, 126]) + struct.pack("!H", len(p)) if len(p) >= 126 else bytes([0x81, len(p)])
    data = hdr + p
    if split:
        for i in range(0, len(data), 3): c.sendall(data[i:i+3]); time.sleep(0.01)
    else:
        c.sendall(data)

def server(srv):
    c, _ = srv.accept()
    req = b""
    while b"\r\n\r\n" not in req: req += c.recv(1024)
    key = [l.split(b": ")[1] for l in req.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
    acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
    c.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + acc + b"\r\n\r\n")
    send_frame(c, {"op": 0, "d": {"rpcVersion": 1, "authentication": {"salt": SALT, "challenge": CHALLENGE}}})
    ident = recv_frame(c)
    secret = base64.b64encode(hashlib.sha256((PASSWORD + SALT).encode()).digest()).decode()
    good = base64.b64encode(hashlib.sha256((secret + CHALLENGE).encode()).digest()).decode()
    results["auth_ok"] = ident["d"].get("authentication") == good
    results["subs"] = ident["d"].get("eventSubscriptions")
    send_frame(c, {"op": 2, "d": {"negotiatedRpcVersion": 1}})
    r = recv_frame(c)
    send_frame(c, {"op": 7, "d": {"requestType": r["d"]["requestType"], "requestId": r["d"]["requestId"],
        "requestStatus": {"result": True, "code": 100}, "responseData": {"outputActive": True, "outputTimecode": "00:05:03.120", "pad": "x" * 300}}}, split=True)
    send_frame(c, {"op": 5, "d": {"eventType": "RecordStateChanged", "eventIntent": 64, "eventData": {"outputState": "OBS_WEBSOCKET_OUTPUT_STARTED"}}})
    # Turning mic levels on must not look like a new connection.
    cl.setMeters(True)
    r = recv_frame(c)
    results["meters"] = (r["op"], r["d"]["eventSubscriptions"])
    send_frame(c, {"op": 2, "d": {"negotiatedRpcVersion": 1}})
    time.sleep(0.5)
    c.sendall(bytes([0x88, 2]) + struct.pack("!H", 1000))
    time.sleep(0.5); c.close()

srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
port = srv.getsockname()[1]
threading.Thread(target=server, args=(srv,), daemon=True).start()
events = []
cl = ObsClient(lambda: ("127.0.0.1", port, PASSWORD),
    onEvent=lambda t, d: events.append((t, d)),
    onConnect=lambda: (events.append(("CONNECT", None)), cl.request("GetRecordStatus", None, lambda ok, d, c: events.append(("RESP", ok, d.get("outputTimecode"))))),
    onDisconnect=lambda: events.append(("DISCONNECT", None)),
    onAuthFailed=lambda: events.append(("AUTHFAIL", None)))
cl.start(); time.sleep(3); cl.stop()
print("results:", results)
for e in events: print(e)

kinds = [e[0] for e in events]
ok = (results.get("auth_ok") and results.get("meters") == (3, 77 | 65536)
    and kinds == ["CONNECT", "RESP", "RecordStateChanged", "DISCONNECT"])
print("PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
