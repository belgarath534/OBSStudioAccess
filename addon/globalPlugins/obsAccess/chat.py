# Reads YouTube live chat with the official YouTube Data API. No NVDA code in here, so it is easy to test.
# Copyright (C) 2026 Leo
# This file is covered by the GNU General Public License, version 2.
# See the file COPYING.txt for more details.

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://youtube.googleapis.com/youtube/v3/"

# YouTube gives 10000 points a day and one look at the chat costs 5.
BUSY_SECONDS = 8
QUIET_SECONDS = 12
QUIET_AFTER = 60
FIND_AGAIN_SECONDS = 15
LONGEST_TEXT = 300

FATAL = {
	"quotaExceeded": "quota",
	"dailyLimitExceeded": "quota",
	"API_KEY_INVALID": "badKey",
	"keyInvalid": "badKey",
	"accessNotConfigured": "apiOff",
	"SERVICE_DISABLED": "apiOff",
	"API_KEY_SERVICE_BLOCKED": "apiOff",
	"liveChatEnded": "ended",
	"liveChatDisabled": "disabled",
	"liveChatNotFound": "ended",
}


class ChatError(Exception):
	"""code is one of the values in FATAL, "notFound", "noChannel" or "network"."""

	def __init__(self, code):
		super().__init__(code)
		self.code = code


def errorCode(body):
	"""Turn an error answer from YouTube into one of our codes."""
	try:
		error = json.loads(body)["error"]
		reasons = [e.get("reason") for e in (error.get("errors") or []) + (error.get("details") or [])]
	except (ValueError, KeyError, TypeError, AttributeError):
		return "network"
	return next((FATAL[r] for r in reasons if r in FATAL), "network")


def fetch(path, params, key):
	# The key goes in a header, not the address, so it cannot end up in a log.
	request = urllib.request.Request(
		API + path + "?" + urllib.parse.urlencode(params), headers={"X-Goog-Api-Key": key}
	)
	try:
		with urllib.request.urlopen(request, timeout=15) as answer:
			return json.loads(answer.read().decode("utf-8"))
	except urllib.error.HTTPError as e:
		raise ChatError(errorCode(e.read())) from None
	except (OSError, ValueError):
		raise ChatError("network") from None


def parseTarget(text):
	"""("video", id), ("channel", id), ("handle", "@name") or None, from whatever was typed."""
	text = text.strip()
	m = re.search(r"(?:[?&]v=|youtu\.be/|/live/|/video/|/shorts/)([\w-]{11})(?![\w-])", text)
	if m:
		return ("video", m.group(1))
	m = re.search(r"(?:^|/)(UC[\w-]{22})(?![\w-])", text)
	if m:
		return ("channel", m.group(1))
	m = re.search(r"@([^\s/?#]+)", text) or re.fullmatch(r"([^\s/?#:]+)", text)
	if m:
		return ("handle", "@" + m.group(1))
	return None


def cleanText(text):
	text = re.sub(r"https?://\S+", "link", text or "")
	text = " ".join(text.split())
	return text if len(text) <= LONGEST_TEXT else text[:LONGEST_TEXT] + "..."


def readMessage(item):
	"""A chat item as a small dict, or None for things nobody needs to hear."""
	snippet, author = item.get("snippet") or {}, item.get("authorDetails") or {}
	kind = snippet.get("type")
	message = {
		"kind": "text",
		"name": cleanText(author.get("displayName")).lstrip("@"),
		"mod": bool(author.get("isChatModerator")),
		"owner": bool(author.get("isChatOwner")),
		"text": "",
		"amount": "",
	}
	if kind == "textMessageEvent":
		details = snippet.get("textMessageDetails") or {}
		message["text"] = cleanText(details.get("messageText") or snippet.get("displayMessage"))
		return message if message["text"] else None
	if kind == "superChatEvent":
		details = snippet.get("superChatDetails") or {}
		message.update(
			kind="superChat", text=cleanText(details.get("userComment")), amount=details.get("amountDisplayString") or ""
		)
		return message
	if kind == "superStickerEvent":
		details = snippet.get("superStickerDetails") or {}
		message.update(
			kind="superSticker",
			text=cleanText((details.get("superStickerMetadata") or {}).get("altText")),
			amount=details.get("amountDisplayString") or "",
		)
		return message
	if kind in ("newSponsorEvent", "memberMilestoneChatEvent", "membershipGiftingEvent", "giftEvent"):
		message.update(kind="event", text=cleanText(snippet.get("displayMessage")))
		return message if message["text"] else None
	return None


def isImportant(message):
	return message["kind"] != "text" or message["mod"] or "?" in message["text"]


class ChatReader(threading.Thread):
	"""Finds the live stream and follows its chat until it ends or stop() is called.

	onMessages(messages, old) gets new messages; old is True for the ones from before we joined.
	onState(code) gets "on", "lost", "back", or a ChatError code, after which the thread ends.
	Both are called from this thread, and never after stop().
	"""

	def __init__(self, key, target, findSeconds, onMessages, onState, fetch=fetch):
		super().__init__(name="obsAccessChat", daemon=True)
		self._key = key
		self._target = target
		self._findSeconds = findSeconds
		self._onMessages = onMessages
		self._onState = onState
		self._fetch = fetch
		self._stopEvent = threading.Event()
		self._uploads = None

	def stop(self):
		self._stopEvent.set()

	def _get(self, path, **params):
		return self._fetch(path, params, self._key)

	def _tell(self, fn, *args):
		if not self._stopEvent.is_set():
			fn(*args)

	def run(self):
		try:
			chatId = self._findChat()
			if chatId:
				self._follow(chatId)
		except ChatError as e:
			self._tell(self._onState, e.code)
		except Exception:
			self._tell(self._onState, "network")

	# ----- finding the stream -----

	def _findChat(self):
		giveUp = time.monotonic() + self._findSeconds
		tries = 0
		while not self._stopEvent.is_set():
			try:
				# YouTube allows only 100 searches a day, so most tries go without.
				chatId = self._lookForChat(search=tries % 4 == 0)
				if chatId:
					return chatId
				problem = "notFound"
			except ChatError as e:
				if e.code != "network":
					raise
				problem = "network"
			tries += 1
			if time.monotonic() + FIND_AGAIN_SECONDS > giveUp:
				raise ChatError(problem)
			self._stopEvent.wait(FIND_AGAIN_SECONDS)
		return None

	def _lookForChat(self, search):
		kind, value = self._target
		if kind == "video":
			return self._chatOf([value], onlyLive=False)
		if self._uploads is None:
			which = {"id": value} if kind == "channel" else {"forHandle": value}
			items = self._get("channels", part="contentDetails", **which).get("items")
			if not items:
				raise ChatError("noChannel")
			self._channelId = items[0]["id"]
			self._uploads = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
		try:
			found = self._get("playlistItems", part="contentDetails", playlistId=self._uploads, maxResults=10)
		except ChatError as e:
			if e.code != "network":
				raise
			found = {}  # A channel with no videos yet has no uploads list.
		ids = [i["contentDetails"]["videoId"] for i in found.get("items") or []]
		chatId = self._chatOf(ids) if ids else None
		if chatId or not search:
			return chatId
		found = self._get("search", part="id", channelId=self._channelId, eventType="live", type="video")
		ids = [i["id"]["videoId"] for i in found.get("items") or []]
		return self._chatOf(ids) if ids else None

	def _chatOf(self, ids, onlyLive=True):
		found = self._get("videos", part="snippet,liveStreamingDetails", id=",".join(ids))
		for item in found.get("items") or []:
			chatId = (item.get("liveStreamingDetails") or {}).get("activeLiveChatId")
			if chatId and (not onlyLive or (item.get("snippet") or {}).get("liveBroadcastContent") == "live"):
				return chatId
		return None

	# ----- following the chat -----

	def _follow(self, chatId):
		page, failures, first = None, 0, True
		lastMessage = time.monotonic()
		while not self._stopEvent.is_set():
			params = {"liveChatId": chatId, "part": "snippet,authorDetails"}
			if page:
				params["pageToken"] = page
			try:
				answer = self._get("liveChat/messages", **params)
			except ChatError as e:
				if e.code != "network":
					raise
				failures += 1
				if failures == 3:
					self._tell(self._onState, "lost")
				self._stopEvent.wait(min(60, 10 * failures))
				continue
			if failures >= 3:
				self._tell(self._onState, "back")
			failures = 0
			page = answer.get("nextPageToken") or page
			messages = [m for m in map(readMessage, answer.get("items") or []) if m]
			if first:
				self._tell(self._onState, "on")
			if messages:
				lastMessage = time.monotonic()
				self._tell(self._onMessages, messages, first)
			first = False
			if answer.get("offlineAt"):
				raise ChatError("ended")
			quiet = time.monotonic() - lastMessage > QUIET_AFTER
			asked = (answer.get("pollingIntervalMillis") or 0) / 1000
			self._stopEvent.wait(max(asked, QUIET_SECONDS if quiet else BUSY_SECONDS))
