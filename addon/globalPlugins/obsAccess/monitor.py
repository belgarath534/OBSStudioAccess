# Decides when to warn about the mic and about lost frames. No NVDA code in here, so it is easy to test.
# Copyright (C) 2026 Leo
# This file is covered by the GNU General Public License, version 2.
# See the file COPYING.txt for more details.

import math
from collections import deque

SILENT_DB = -60.0
QUIET_DB = -30.0
LOUD_DB = -0.5

QUIET_SECONDS = 60
LOUD_WINDOW = 5
LOUD_HITS = 3
LOUD_REPEAT_SECONDS = 60


def mulToDb(mul):
	return 20 * math.log10(mul) if mul and mul > 0 else -math.inf


def peakFromMeters(data, name):
	"""Peak in dB of one input in an InputVolumeMeters event. Silence if OBS does not list it."""
	for item in data.get("inputs") or []:
		if item.get("inputName") == name:
			# Each channel is [average, peak, peak before the volume slider].
			peaks = [ch[1] for ch in item.get("inputLevelsMul") or [] if len(ch) > 1]
			return mulToDb(max(peaks, default=0))
	return -math.inf


def judgeLevel(db):
	"""silent, quiet, loud or good, for the loudest moment of someone talking."""
	if db < SILENT_DB:
		return "silent"
	if db < QUIET_DB:
		return "quiet"
	if db >= LOUD_DB:
		return "loud"
	return "good"


class MicMonitor:
	"""Feed it peaks; it returns "silent", "quiet", "loud", "back" or None."""

	def __init__(self, now, silentSeconds=30):
		self.silentSeconds = silentSeconds
		self._heardGood = False
		self._quietWarned = False
		self._quietSince = None
		self._loud = deque()
		self._loudWarnedAt = None
		self._muted = False
		self.restart(now)

	def restart(self, now):
		self._lastSound = now
		self._silentWarned = False
		self._quietSince = None
		self._loud.clear()

	def setMuted(self, muted, now):
		self._muted = muted
		self.restart(now)

	def update(self, now, db):
		if self._muted:
			return None
		if db < SILENT_DB:
			return self.tick(now)
		self._lastSound = now
		if self._silentWarned:
			self._silentWarned = False
			return "back"
		if db >= QUIET_DB:
			self._heardGood = True
		elif not self._heardGood and not self._quietWarned:
			# Only until the voice was heard properly once, so pauses in talking never warn.
			if self._quietSince is None:
				self._quietSince = now
			elif now - self._quietSince >= QUIET_SECONDS:
				self._quietWarned = True
				return "quiet"
		if db >= LOUD_DB:
			self._loud.append(now)
			while now - self._loud[0] > LOUD_WINDOW:
				self._loud.popleft()
			recently = self._loudWarnedAt is not None and now - self._loudWarnedAt < LOUD_REPEAT_SECONDS
			if len(self._loud) >= LOUD_HITS and not recently:
				self._loudWarnedAt = now
				self._loud.clear()
				return "loud"
		return None

	def tick(self, now):
		"""Also call this once a second, in case levels stop coming."""
		if self._muted or self._silentWarned or now - self._lastSound < self.silentSeconds:
			return None
		self._silentWarned = True
		return "silent"


class DropMonitor:
	"""Feed it OBS's running totals; it returns ("bad", percent), ("good", 0) or None."""

	WINDOW = 10
	MIN_FRAMES = 100
	BAD_PERCENT = 5
	GOOD_PERCENT = 1
	GOOD_SECONDS = 20
	REPEAT_SECONDS = 60

	def __init__(self):
		self.reset()

	def reset(self):
		self._samples = deque()
		self._warnedAt = None
		self._goodSince = None

	def update(self, now, lost, total):
		if not isinstance(lost, (int, float)) or not isinstance(total, (int, float)):
			return None
		samples = self._samples
		if samples and (total < samples[-1][2] or lost < samples[-1][1]):
			# OBS started counting from zero again.
			samples.clear()
		samples.append((now, lost, total))
		while len(samples) > 2 and now - samples[1][0] >= self.WINDOW:
			samples.popleft()
		frames = total - samples[0][2]
		if frames < self.MIN_FRAMES:
			return None
		percent = 100 * (lost - samples[0][1]) / frames
		if percent >= self.BAD_PERCENT:
			self._goodSince = None
			if self._warnedAt is None or now - self._warnedAt >= self.REPEAT_SECONDS:
				self._warnedAt = now
				return ("bad", round(percent))
		elif percent >= self.GOOD_PERCENT:
			self._goodSince = None
		elif self._warnedAt is not None:
			if self._goodSince is None:
				self._goodSince = now
			elif now - self._goodSince >= self.GOOD_SECONDS:
				self._warnedAt = self._goodSince = None
				return ("good", 0)
		return None
