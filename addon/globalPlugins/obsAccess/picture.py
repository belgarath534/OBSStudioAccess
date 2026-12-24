# Decides when to warn that the video is black. No NVDA code in here, so it is easy to test.
# Copyright (C) 2026 Leo
# This file is covered by the GNU General Public License, version 2.
# See the file COPYING.txt for more details.

import base64
import struct

# Brightest color value, from 0 to 255, that still counts as black.
BLACK_LEVEL = 8

# What we ask OBS for. BMP is not compressed, so it can be read without any extra library.
SCREENSHOT = {"imageFormat": "bmp", "imageWidth": 128}

# Sources that show a screen, a window, a game or a camera.
CAPTURE_KINDS = ("monitor_capture", "window_capture", "game_capture", "dshow_input")


def isBlack(screenshot):
	"""True or False for a GetSourceScreenshot answer, or None if it cannot be read."""
	try:
		data = base64.b64decode(screenshot["imageData"].partition(",")[2])
		if data[:2] != b"BM":
			return None
		start = struct.unpack_from("<I", data, 10)[0]
		bits = struct.unpack_from("<H", data, 28)[0]
		pixels = data[start:]
		if not pixels or bits not in (24, 32):
			return None
		if bits == 32:
			# Every fourth byte is see-through or not, which is not a color.
			brightest = max(max(pixels[c::4]) for c in range(3))
		else:
			brightest = max(pixels)
		return brightest <= BLACK_LEVEL
	except (AttributeError, KeyError, TypeError, ValueError, struct.error):
		return None


def judgeItems(items):
	"""(is anything with a picture showing, name of a hidden capture source or None)"""
	showing, hidden = False, None
	for item in items or []:
		kind = item.get("inputKind") or ""
		if kind.startswith("wasapi_"):
			continue  # Only sound.
		if item.get("sceneItemEnabled"):
			showing = True
		elif hidden is None and kind.startswith(CAPTURE_KINDS):
			hidden = item.get("sourceName")
	return showing, hidden


class PictureMonitor:
	"""Feed it what isBlack says; it returns "black", "back" or None."""

	# A game that is loading is black for a moment, so wait longer once there was a picture.
	START_SECONDS = 4
	LATER_SECONDS = 30

	def __init__(self):
		self.reset()

	def reset(self):
		self._seen = False
		self._since = None
		self._warned = False

	def nextCheck(self):
		"""Seconds until the next look."""
		if self._warned:
			return 5
		return 10 if self._seen else 2

	def update(self, now, black, certain=False):
		"""certain: nothing in the scene can make a picture, so there is no need to wait."""
		if black is None:
			return None
		if not black:
			self._seen = True
			self._since = None
			if self._warned:
				self._warned = False
				return "back"
			return None
		if self._warned:
			return None
		if self._since is None:
			self._since = now
		if certain or now - self._since >= (self.LATER_SECONDS if self._seen else self.START_SECONDS):
			self._warned = True
			return "black"
		return None
