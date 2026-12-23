# OBS WebSocket 5 client using only the Python standard library.
# Copyright (C) 2026 Leo
# This file is covered by the GNU General Public License, version 2.
# See the file COPYING.txt for more details.
# Runs in a background thread and reconnects by itself when OBS starts or stops.

import base64
import hashlib
import json
import os
import socket
import struct
import threading
import time
import uuid

# Event subscription bits from the obs-websocket 5 protocol.
SUB_GENERAL = 1
SUB_SCENES = 4
SUB_INPUTS = 8
SUB_OUTPUTS = 64
SUBSCRIPTIONS = SUB_GENERAL | SUB_SCENES | SUB_INPUTS | SUB_OUTPUTS

# Mic and desktop levels, sent about 20 times a second, so only asked for when needed.
SUB_VOLUME_METERS = 1 << 16

CLOSE_AUTH_FAILED = 4009


class AuthError(Exception):
	pass


class ObsClient(threading.Thread):
	"""Keeps a connection to OBS.

	getSettings() returns (host, port, password) or None when the OBS WebSocket server is off.
	Callbacks are called from this background thread.
	"""

	def __init__(self, getSettings, onEvent, onConnect, onDisconnect, onAuthFailed, onDisabled=None, onTick=None):
		super().__init__(name="obsAccessClient", daemon=True)
		self._getSettings = getSettings
		self._onEvent = onEvent
		self._onConnect = onConnect
		self._onDisconnect = onDisconnect
		self._onAuthFailed = onAuthFailed
		self._onDisabled = onDisabled
		self._onTick = onTick
		self._meters = False
		self._stopEvent = threading.Event()
		self._wake = threading.Event()
		self._sock = None
		self._sendLock = threading.Lock()
		self._pending = {}
		self._pendingLock = threading.Lock()
		self._buf = bytearray()
		self._frag = bytearray()
		self._password = ""
		self.identified = False

	# ----- public -----

	def stop(self):
		self._stopEvent.set()
		self._wake.set()
		self._closeSocket()

	def reconnect(self):
		"""Drop the connection and connect again soon with fresh settings."""
		self._wake.set()
		self._closeSocket()

	def setMeters(self, on):
		"""Turn InputVolumeMeters events on or off."""
		if on == self._meters:
			return
		self._meters = on
		if self.identified:
			try:
				self._sendText(json.dumps({"op": 3, "d": {"eventSubscriptions": self._subscriptions()}}))
			except Exception:
				pass

	def _subscriptions(self):
		return SUBSCRIPTIONS | (SUB_VOLUME_METERS if self._meters else 0)

	def _sleep(self, seconds):
		self._wake.wait(seconds)
		self._wake.clear()

	def request(self, requestType, data=None, callback=None):
		"""Send a request. callback(ok, responseData, comment) runs on the client thread.
		Returns False if OBS is not connected."""
		if not self.identified:
			return False
		requestId = uuid.uuid4().hex
		if callback:
			with self._pendingLock:
				self._pending[requestId] = callback
		msg = {"op": 6, "d": {"requestType": requestType, "requestId": requestId}}
		if data:
			msg["d"]["requestData"] = data
		try:
			self._sendText(json.dumps(msg))
		except Exception:
			with self._pendingLock:
				self._pending.pop(requestId, None)
			return False
		return True

	# ----- thread -----

	def run(self):
		authWarned = False
		disabledWarned = False
		while not self._stopEvent.is_set():
			settings = None
			try:
				settings = self._getSettings()
			except Exception:
				settings = None
			if not settings:
				if not disabledWarned and self._onDisabled:
					disabledWarned = True
					self._safe(self._onDisabled)
				self._sleep(10)
				continue
			disabledWarned = False
			host, port, password = settings
			self._password = password or ""
			wasIdentified = False
			try:
				self._connect(host, port)
				self._loop()
			except AuthError:
				if not authWarned:
					authWarned = True
					self._safe(self._onAuthFailed)
				self._sleep(20)
			except Exception:
				pass
			finally:
				wasIdentified = self.identified
				self.identified = False
				self._closeSocket()
				self._failPending()
			if wasIdentified:
				authWarned = False
				self._safe(self._onDisconnect)
			self._sleep(3)

	# ----- internals -----

	def _safe(self, fn, *args):
		try:
			fn(*args)
		except Exception:
			pass

	def _closeSocket(self):
		s = self._sock
		self._sock = None
		if s is not None:
			try:
				s.close()
			except Exception:
				pass

	def _failPending(self):
		with self._pendingLock:
			callbacks = list(self._pending.values())
			self._pending.clear()
		for cb in callbacks:
			self._safe(cb, False, {}, "OBS disconnected")

	def _connect(self, host, port):
		self._buf = bytearray()
		self._frag = bytearray()
		sock = socket.create_connection((host, port), timeout=3)
		self._sock = sock
		key = base64.b64encode(os.urandom(16)).decode("ascii")
		handshake = (
			"GET / HTTP/1.1\r\n"
			f"Host: {host}:{port}\r\n"
			"Upgrade: websocket\r\n"
			"Connection: Upgrade\r\n"
			f"Sec-WebSocket-Key: {key}\r\n"
			"Sec-WebSocket-Version: 13\r\n"
			"Sec-WebSocket-Protocol: obswebsocket.json\r\n"
			"\r\n"
		)
		sock.sendall(handshake.encode("ascii"))
		data = bytearray()
		while b"\r\n\r\n" not in data:
			chunk = sock.recv(4096)
			if not chunk:
				raise ConnectionError("closed during handshake")
			data += chunk
			if len(data) > 65536:
				raise ConnectionError("handshake too long")
		head, _, rest = bytes(data).partition(b"\r\n\r\n")
		statusLine = head.split(b"\r\n", 1)[0]
		if b" 101" not in statusLine:
			raise ConnectionError("handshake refused")
		expected = base64.b64encode(
			hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
		)
		if expected not in head:
			raise ConnectionError("bad handshake accept key")
		self._buf += rest
		sock.settimeout(0.5)

	def _loop(self):
		nextTick = time.monotonic() + 1
		while not self._stopEvent.is_set():
			while True:
				frame = self._readFrame()
				if frame is None:
					break
				self._handleFrame(*frame)
			if self._onTick and self.identified and time.monotonic() >= nextTick:
				nextTick = time.monotonic() + 1
				self._safe(self._onTick)
			sock = self._sock
			if sock is None:
				raise ConnectionError("socket closed")
			try:
				chunk = sock.recv(65536)
			except socket.timeout:
				continue
			if not chunk:
				raise ConnectionError("connection closed")
			self._buf += chunk

	def _readFrame(self):
		buf = self._buf
		if len(buf) < 2:
			return None
		b1, b2 = buf[0], buf[1]
		fin = bool(b1 & 0x80)
		opcode = b1 & 0x0F
		masked = bool(b2 & 0x80)
		length = b2 & 0x7F
		idx = 2
		if length == 126:
			if len(buf) < 4:
				return None
			length = struct.unpack("!H", bytes(buf[2:4]))[0]
			idx = 4
		elif length == 127:
			if len(buf) < 10:
				return None
			length = struct.unpack("!Q", bytes(buf[2:10]))[0]
			idx = 10
		maskKey = None
		if masked:
			if len(buf) < idx + 4:
				return None
			maskKey = bytes(buf[idx:idx + 4])
			idx += 4
		if len(buf) < idx + length:
			return None
		payload = bytes(buf[idx:idx + length])
		del buf[:idx + length]
		if maskKey:
			payload = bytes(b ^ maskKey[i % 4] for i, b in enumerate(payload))
		return fin, opcode, payload

	def _handleFrame(self, fin, opcode, payload):
		if opcode == 0x9:  # ping
			self._sendFrame(payload, 0xA)
			return
		if opcode == 0xA:  # pong
			return
		if opcode == 0x8:  # close
			code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else 0
			if code == CLOSE_AUTH_FAILED:
				raise AuthError()
			raise ConnectionError(f"closed by OBS ({code})")
		if opcode in (0x1, 0x2):
			self._frag = bytearray()
		self._frag += payload
		if fin:
			text = bytes(self._frag).decode("utf-8", "replace")
			self._frag = bytearray()
			try:
				msg = json.loads(text)
			except ValueError:
				return
			self._handleMessage(msg)

	def _handleMessage(self, msg):
		op = msg.get("op")
		d = msg.get("d") or {}
		if op == 0:  # Hello
			identify = {"rpcVersion": 1, "eventSubscriptions": self._subscriptions()}
			auth = d.get("authentication")
			if auth:
				secret = base64.b64encode(
					hashlib.sha256((self._password + auth["salt"]).encode("utf-8")).digest()
				).decode("ascii")
				identify["authentication"] = base64.b64encode(
					hashlib.sha256((secret + auth["challenge"]).encode("utf-8")).digest()
				).decode("ascii")
			self._sendText(json.dumps({"op": 1, "d": identify}))
		elif op == 2:  # Identified
			# OBS also sends this after setMeters, when we were already connected.
			if not self.identified:
				self.identified = True
				self._safe(self._onConnect)
		elif op == 5:  # Event
			self._safe(self._onEvent, d.get("eventType", ""), d.get("eventData") or {})
		elif op == 7:  # RequestResponse
			with self._pendingLock:
				cb = self._pending.pop(d.get("requestId"), None)
			if cb:
				status = d.get("requestStatus") or {}
				self._safe(cb, bool(status.get("result")), d.get("responseData") or {}, status.get("comment", ""))

	def _sendText(self, text):
		self._sendFrame(text.encode("utf-8"), 0x1)

	def _sendFrame(self, payload, opcode):
		header = bytearray([0x80 | opcode])
		n = len(payload)
		if n < 126:
			header.append(0x80 | n)
		elif n < 65536:
			header.append(0x80 | 126)
			header += struct.pack("!H", n)
		else:
			header.append(0x80 | 127)
			header += struct.pack("!Q", n)
		mask = os.urandom(4)
		header += mask
		masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
		with self._sendLock:
			sock = self._sock
			if sock is None:
				raise ConnectionError("not connected")
			sock.sendall(bytes(header) + masked)
