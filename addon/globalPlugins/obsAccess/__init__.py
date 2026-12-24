# OBS Studio Access: speaks what OBS Studio is doing and controls it from any app.
# Copyright (C) 2026 Leo
# This file is covered by the GNU General Public License, version 2.
# See the file COPYING.txt for more details.
#
# Press NVDA+Shift+O to turn on OBS keys, then H to hear them.

import json
import math
import os
import threading
import time

import addonHandler
import config
import core
import globalPluginHandler
import inputCore
import queueHandler
import tones
import ui
import wx
from gui import guiHelper
from gui.settingsDialogs import NVDASettingsDialog, SettingsPanel
from logHandler import log
from scriptHandler import script

from .chat import ChatReader, isImportant, parseTarget
from .monitor import DropMonitor, MicMonitor, judgeLevel, peakFromMeters
from .obsClient import ObsClient
from .picture import SCREENSHOT, PictureMonitor, isBlack, judgeItems

addonHandler.initTranslation()
if "ngettext" not in globals():
	def ngettext(singular, plural, n):
		return singular if n == 1 else plural

LAYER_TIMEOUT_MS = 10000
STREAM_CONFIRM_SECONDS = 5
PRIVACY_CONFIRM_SECONDS = 5
AUDIO_LIST_TIMEOUT = 2.0
READY_LISTEN_SECONDS = 5
READY_GIVE_UP_SECONDS = 10
POLL_SECONDS = 5
LOW_DISK_MB = 5 * 1024
# After going live, YouTube can take a few minutes to show the stream.
CHAT_FIND_SECONDS = 300
CHAT_SPOKEN_AT_ONCE = 5
CHAT_HISTORY = 500
# OBS uses -100 for a volume slider that is all the way down.
VOLUME_OFF_DB = -100
VOLUME_MIN_DB = -60
VOLUME_MAX_DB = 0

CONF_SECTION = "obsAccess"
config.conf.spec[CONF_SECTION] = {
	"stickyLayer": "boolean(default=False)",
	"useObsConfig": "boolean(default=True)",
	"port": "integer(min=1, max=65535, default=4455)",
	"password": "string(default='')",
	"micName": "string(default='')",
	"desktopName": "string(default='')",
	"micCheck": "boolean(default=True)",
	"silentSeconds": "integer(min=5, max=600, default=30)",
	"streamAlerts": "boolean(default=True)",
	"pictureCheck": "boolean(default=True)",
	"privacyScene": "string(default='')",
	"privacyDesktop": "boolean(default=False)",
	"chatKey": "string(default='')",
	"chatChannel": "string(default='')",
	"chatAuto": "boolean(default=True)",
	"chatImportant": "boolean(default=False)",
}

OBS_WS_CONFIG = os.path.join(
	os.environ.get("APPDATA", ""), "obs-studio", "plugin_config", "obs-websocket", "config.json"
)

# Settings are copied here on the main thread so the connection thread never reads NVDA's config.
_settings = {
	"stickyLayer": False,
	"useObsConfig": True,
	"port": 4455,
	"password": "",
	"micName": "",
	"desktopName": "",
	"micCheck": True,
	"silentSeconds": 30,
	"streamAlerts": True,
	"pictureCheck": True,
	"privacyScene": "",
	"privacyDesktop": False,
	"chatKey": "",
	"chatChannel": "",
	"chatAuto": True,
	"chatImportant": False,
}
_plugin = None


def refreshSettings(*args, **kwargs):
	try:
		section = config.conf[CONF_SECTION]
		for key in _settings:
			_settings[key] = section[key]
	except Exception:
		log.error("obsAccess: could not read settings", exc_info=True)


def speak(text):
	queueHandler.queueFunction(queueHandler.eventQueue, ui.message, text)


def beep(hz, ms=90):
	queueHandler.queueFunction(queueHandler.eventQueue, tones.beep, hz, ms)


def readObsConfigFile():
	"""Read port and password from OBS's own WebSocket settings file.
	Returns None when the file is missing or the server is turned off."""
	try:
		with open(OBS_WS_CONFIG, encoding="utf-8-sig") as f:
			cfg = json.load(f)
	except (OSError, ValueError):
		return None
	if not cfg.get("server_enabled"):
		return None
	port = int(cfg.get("server_port") or 4455)
	password = cfg.get("server_password", "") if cfg.get("auth_required") else ""
	return ("127.0.0.1", port, password)


def connectionSettings():
	"""Called from the connection thread."""
	if _settings["useObsConfig"]:
		return readObsConfigFile()
	return ("127.0.0.1", int(_settings["port"]), _settings["password"])


def spokenTime(timecode):
	"""Turn OBS timecode like 00:05:03.120 into 5 minutes 3 seconds."""
	try:
		h, m, s = timecode.split(":")
		h, m, s = int(h), int(m), int(float(s))
	except (ValueError, AttributeError):
		return timecode or ""
	parts = []
	if h:
		parts.append(ngettext("{n} hour", "{n} hours", h).format(n=h))
	if m:
		parts.append(ngettext("{n} minute", "{n} minutes", m).format(n=m))
	if s or not parts:
		parts.append(ngettext("{n} second", "{n} seconds", s).format(n=s))
	return " ".join(parts)


def spokenVolume(db):
	if db <= VOLUME_OFF_DB:
		return _("volume all the way down")
	n = round(db)
	if n < 0:
		# Translators: a volume below zero. "minus" is a word because NVDA can skip the minus sign.
		return ngettext("minus {n} decibel", "minus {n} decibels", -n).format(n=-n)
	return ngettext("{n} decibel", "{n} decibels", n).format(n=n)


def helpText():
	return _(
		"OBS keys. R: start or stop recording. P: pause or resume recording. "
		"S: start or stop streaming, press twice to confirm. "
		"M: mute or unmute mic. D: mute or unmute desktop audio. "
		"I: status. Left and right arrows: switch scene. Numbers 1 to 9: go to that scene. "
		"Up and down arrows: move through sources in the scene. Space or Enter: show or hide that source. "
		"Tab and Shift Tab: move through audio sources. Page Up and Page Down: volume of that audio source, "
		"with Shift for bigger steps. U: mute or unmute that audio source. "
		"G: good to go check before you start. "
		"X: privacy, mutes your mic and goes to your safe scene. Press X twice to come back. "
		"Y: YouTube chat on or off. T: repeat the last chat message. J and K: older and newer chat messages. "
		"F: every chat message or only important ones. "
		"B: save replay. C: connection check. Escape: leave OBS keys. "
		"Shortcuts without OBS keys: NVDA plus Alt plus Shift plus R, P, S, M, D, I, B, G, X, Y or T do the same things."
	)


def sceneNames(resp):
	"""Scene names from a GetSceneList answer, top one first, like OBS shows them."""
	scenes = sorted(resp.get("scenes") or [], key=lambda s: s.get("sceneIndex", 0), reverse=True)
	return [s.get("sceneName") for s in scenes]


def recordStates():
	return {
		"OBS_WEBSOCKET_OUTPUT_STARTED": (_("Recording started"), 880),
		"OBS_WEBSOCKET_OUTPUT_PAUSED": (_("Recording paused"), 550),
		"OBS_WEBSOCKET_OUTPUT_RESUMED": (_("Recording resumed"), 880),
	}


def streamStates():
	return {
		"OBS_WEBSOCKET_OUTPUT_STARTED": (_("Stream is live"), 1000),
		"OBS_WEBSOCKET_OUTPUT_STOPPED": (_("Stream ended"), 400),
		"OBS_WEBSOCKET_OUTPUT_RECONNECTING": (_("Stream connection lost, reconnecting"), 300),
		"OBS_WEBSOCKET_OUTPUT_RECONNECTED": (_("Stream reconnected"), 1000),
	}


LAYER_GESTURES = {
	"kb:r": "record",
	"kb:p": "pauseRecord",
	"kb:s": "stream",
	"kb:m": "micMute",
	"kb:d": "desktopMute",
	"kb:i": "status",
	"kb:b": "saveReplay",
	"kb:c": "connection",
	"kb:g": "readyCheck",
	"kb:x": "privacy",
	"kb:tab": "nextAudio",
	"kb:shift+tab": "previousAudio",
	"kb:pageUp": "volumeUp",
	"kb:pageDown": "volumeDown",
	"kb:shift+pageUp": "volumeUpMore",
	"kb:shift+pageDown": "volumeDownMore",
	"kb:u": "audioMute",
	"kb:y": "chat",
	"kb:t": "chatRepeat",
	"kb:j": "chatOlder",
	"kb:k": "chatNewer",
	"kb:f": "chatFilter",
	"kb:h": "help",
	"kb:f1": "help",
	"kb:rightArrow": "nextScene",
	"kb:leftArrow": "previousScene",
	"kb:downArrow": "nextSource",
	"kb:upArrow": "previousSource",
	"kb:space": "toggleSource",
	"kb:enter": "toggleSource",
	"kb:escape": "exitLayer",
}
for _n in range(1, 10):
	LAYER_GESTURES[f"kb:{_n}"] = "sceneNumber"

_LAYER_LOOKUP = {inputCore.normalizeGestureIdentifier(k): v for k, v in LAYER_GESTURES.items()}


class ObsAccessSettingsPanel(SettingsPanel):
	# Translators: title of the add-on's category in NVDA settings.
	title = _("OBS Studio Access")

	def makeSettings(self, settingsSizer):
		helper = guiHelper.BoxSizerHelper(self, sizer=settingsSizer)
		section = config.conf[CONF_SECTION]

		self.stickyCheck = helper.addItem(
			# Translators: checkbox in the add-on settings.
			wx.CheckBox(self, label=_("&Keep OBS keys on until I press Escape"))
		)
		self.stickyCheck.SetValue(section["stickyLayer"])

		self.autoCheck = helper.addItem(
			# Translators: checkbox in the add-on settings.
			wx.CheckBox(self, label=_("&Read the WebSocket port and password from OBS automatically"))
		)
		self.autoCheck.SetValue(section["useObsConfig"])
		self.autoCheck.Bind(wx.EVT_CHECKBOX, self._onAutoChanged)

		self.portEdit = helper.addLabeledControl(
			# Translators: label of the port field in the add-on settings.
			_("WebSocket &port:"), wx.SpinCtrl, min=1, max=65535, initial=int(section["port"])
		)
		self.passwordEdit = helper.addLabeledControl(
			# Translators: label of the password field in the add-on settings.
			_("WebSocket pass&word:"), wx.TextCtrl, style=wx.TE_PASSWORD
		)
		self.passwordEdit.SetValue(section["password"])
		self._onAutoChanged()

		names = _plugin.getAudioInputNames() if _plugin else []
		self.micChoice, self._micNames = self._makeAudioChoice(
			# Translators: label of a choice in the add-on settings.
			helper, _("&Microphone that M mutes:"), names, section["micName"]
		)
		self.desktopChoice, self._desktopNames = self._makeAudioChoice(
			# Translators: label of a choice in the add-on settings.
			helper, _("&Desktop audio that D mutes:"), names, section["desktopName"]
		)
		scenes = _plugin.getSceneNames() if _plugin else []
		self.privacyChoice, self._privacyScenes = self._makeChoice(
			# Translators: label of a choice in the add-on settings.
			helper, _("Safe &scene for the privacy key:"), scenes, section["privacyScene"],
			# Translators: the first option in the safe scene choice.
			_("None, only mute"),
		)
		self.privacyDesktopCheck = helper.addItem(
			# Translators: checkbox in the add-on settings.
			wx.CheckBox(self, label=_("Privacy key also mutes desktop a&udio"))
		)
		self.privacyDesktopCheck.SetValue(section["privacyDesktop"])

		self.micCheck = helper.addItem(
			# Translators: checkbox in the add-on settings.
			wx.CheckBox(self, label=_("Warn about m&ic problems while recording or live"))
		)
		self.micCheck.SetValue(section["micCheck"])
		self.silentEdit = helper.addLabeledControl(
			# Translators: label of a number field in the add-on settings.
			_("Warn when the mic is silent for this many s&econds:"),
			wx.SpinCtrl, min=5, max=600, initial=int(section["silentSeconds"])
		)
		self.streamAlertsCheck = helper.addItem(
			# Translators: checkbox in the add-on settings.
			wx.CheckBox(self, label=_("Warn about &lost frames while recording or live"))
		)
		self.streamAlertsCheck.SetValue(section["streamAlerts"])
		self.pictureCheck = helper.addItem(
			# Translators: checkbox in the add-on settings.
			wx.CheckBox(self, label=_("Warn when the &video is black while recording or live"))
		)
		self.pictureCheck.SetValue(section["pictureCheck"])

		self.chatChannelEdit = helper.addLabeledControl(
			# Translators: label of a field in the add-on settings.
			_("&YouTube channel handle, or a link to your stream:"), wx.TextCtrl
		)
		self.chatChannelEdit.SetValue(section["chatChannel"])
		self.chatKeyEdit = helper.addLabeledControl(
			# Translators: label of a field in the add-on settings.
			_("&Google API key for YouTube chat:"), wx.TextCtrl, style=wx.TE_PASSWORD
		)
		self.chatKeyEdit.SetValue(section["chatKey"])
		self.chatAutoCheck = helper.addItem(
			# Translators: checkbox in the add-on settings.
			wx.CheckBox(self, label=_("&Turn on YouTube chat when I go live"))
		)
		self.chatAutoCheck.SetValue(section["chatAuto"])
		self.chatImportantCheck = helper.addItem(
			# Translators: checkbox in the add-on settings.
			wx.CheckBox(self, label=_("&Only read questions, Super Chats, members and moderators"))
		)
		self.chatImportantCheck.SetValue(section["chatImportant"])
		if not names:
			helper.addItem(wx.StaticText(
				self,
				# Translators: shown in the add-on settings when OBS is not connected.
				label=_("Open OBS Studio to choose from its audio sources and scenes."),
			))

	def _makeAudioChoice(self, helper, label, names, current):
		# Translators: the first option in the microphone and desktop audio choices.
		return self._makeChoice(helper, label, names, current, _("Automatic"))

	def _makeChoice(self, helper, label, names, current, first):
		values = [""] + list(names)
		if current and current not in values:
			values.append(current)
		labels = [first] + values[1:]
		choice = helper.addLabeledControl(label, wx.Choice, choices=labels)
		choice.SetSelection(values.index(current) if current in values else 0)
		return choice, values

	def _onAutoChanged(self, evt=None):
		manual = not self.autoCheck.GetValue()
		self.portEdit.Enable(manual)
		self.passwordEdit.Enable(manual)

	def onSave(self):
		section = config.conf[CONF_SECTION]
		before = (section["useObsConfig"], section["port"], section["password"])
		section["stickyLayer"] = self.stickyCheck.GetValue()
		section["useObsConfig"] = self.autoCheck.GetValue()
		section["port"] = self.portEdit.GetValue()
		section["password"] = self.passwordEdit.GetValue()
		section["micName"] = self._micNames[max(0, self.micChoice.GetSelection())]
		section["desktopName"] = self._desktopNames[max(0, self.desktopChoice.GetSelection())]
		section["privacyScene"] = self._privacyScenes[max(0, self.privacyChoice.GetSelection())]
		section["privacyDesktop"] = self.privacyDesktopCheck.GetValue()
		section["micCheck"] = self.micCheck.GetValue()
		section["silentSeconds"] = self.silentEdit.GetValue()
		section["streamAlerts"] = self.streamAlertsCheck.GetValue()
		section["pictureCheck"] = self.pictureCheck.GetValue()
		section["chatChannel"] = self.chatChannelEdit.GetValue().strip()
		section["chatKey"] = self.chatKeyEdit.GetValue().strip()
		section["chatAuto"] = self.chatAutoCheck.GetValue()
		section["chatImportant"] = self.chatImportantCheck.GetValue()
		refreshSettings()
		if _plugin:
			_plugin.settingsChanged()
		after = (section["useObsConfig"], section["port"], section["password"])
		if before != after and _plugin:
			_plugin.client.reconnect()


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	# Translators: category of the add-on's commands in NVDA's Input gestures dialog.
	scriptCategory = _("OBS Studio")

	def __init__(self):
		global _plugin
		super().__init__()
		_plugin = self
		self._layer = False
		self._layerTimer = None
		self._streamConfirmUntil = 0.0
		self._sources = []
		self._sourceIndex = -1
		self._sourceScene = None
		self._audioName = None
		self._volumeTargets = {}
		self._volumeWaiting = {}
		self._privacy = None
		self._privacyConfirmUntil = 0.0
		self._expected = {}
		self._ready = None
		self._chatReader = None
		self._chatLog = []
		self._chatPos = None
		self._resetMonitoring()
		refreshSettings()
		try:
			config.post_configProfileSwitch.register(refreshSettings)
		except Exception:
			pass
		try:
			NVDASettingsDialog.categoryClasses.append(ObsAccessSettingsPanel)
		except Exception:
			log.error("obsAccess: could not add settings panel", exc_info=True)
		self.client = ObsClient(
			getSettings=connectionSettings,
			onEvent=self._onEvent,
			onConnect=self._onConnect,
			onDisconnect=self._onDisconnect,
			onAuthFailed=lambda: speak(_(
				"OBS Studio Access could not log in to OBS. Check the WebSocket password."
			)),
			onTick=self._onTick,
		)
		self.client.start()

	def terminate(self):
		global _plugin
		self._stopLayerTimer()
		self._stopChat()
		try:
			NVDASettingsDialog.categoryClasses.remove(ObsAccessSettingsPanel)
		except ValueError:
			pass
		try:
			config.post_configProfileSwitch.unregister(refreshSettings)
		except Exception:
			pass
		try:
			self.client.stop()
		except Exception:
			log.debugWarning("obsAccess: stop failed", exc_info=True)
		_plugin = None
		super().terminate()

	# ----- audio inputs, for the settings panel -----

	def getAudioInputNames(self):
		"""Names of OBS inputs that have audio. Blocks for up to 2 seconds; only call from settings."""
		if not self.client.identified:
			return []
		done = threading.Event()
		state = {"inputs": None, "audio": {}, "waiting": 0}
		lock = threading.Lock()

		def gotMute(name, ok):
			with lock:
				if ok:
					state["audio"][name] = True
				state["waiting"] -= 1
				if state["waiting"] <= 0:
					done.set()

		def gotList(ok, resp, comment):
			inputs = [i.get("inputName") for i in (resp.get("inputs") or []) if i.get("inputName")] if ok else []
			state["inputs"] = inputs
			if not inputs:
				done.set()
				return
			with lock:
				state["waiting"] = len(inputs)
			for name in inputs:
				if not self.client.request(
					"GetInputMute", {"inputName": name}, lambda ok, r, c, n=name: gotMute(n, ok)
				):
					gotMute(name, False)

		if not self.client.request("GetInputList", None, gotList):
			return []
		done.wait(AUDIO_LIST_TIMEOUT)
		return [n for n in (state["inputs"] or []) if n in state["audio"]]

	def getSceneNames(self):
		"""Names of OBS scenes, in OBS's order. Blocks like getAudioInputNames."""
		done = threading.Event()
		names = []

		def gotList(ok, resp, comment):
			names.extend(sceneNames(resp))
			done.set()

		if self.client.request("GetSceneList", None, gotList):
			done.wait(AUDIO_LIST_TIMEOUT)
		return list(names)

	# ----- OBS keys layer -----

	def getScript(self, gesture):
		# While OBS keys are on, look the key up in our own table instead of
		# changing NVDA's gesture bindings, so turning the layer off can never fail.
		if not self._layer:
			return super().getScript(gesture)
		if getattr(gesture, "isModifier", False):
			# Shift on its own is only the start of a key like Shift+Tab.
			return None
		try:
			self._restartLayerTimer()
			for ident in gesture.normalizedIdentifiers:
				name = _LAYER_LOOKUP.get(ident)
				if name:
					return getattr(self, "script_" + name)
		except Exception:
			# Never trap the keyboard: on any problem, drop out of OBS keys.
			log.error("obsAccess: layer lookup failed", exc_info=True)
			self._layer = False
			return super().getScript(gesture)
		found = super().getScript(gesture)
		return found if found is not None else self.script_layerUnknown

	def _restartLayerTimer(self):
		self._stopLayerTimer()
		self._layerTimer = core.callLater(LAYER_TIMEOUT_MS, self._layerTimedOut)

	def _stopLayerTimer(self):
		timer = self._layerTimer
		self._layerTimer = None
		if timer is not None:
			try:
				timer.Stop()
			except Exception:
				pass

	def _layerTimedOut(self):
		self._layerTimer = None
		if self._layer:
			self._exitLayer()
			tones.beep(330, 60)
			ui.message(_("OBS keys off"))

	def _enterLayer(self):
		self._layer = True
		self._restartLayerTimer()

	def _exitLayer(self):
		self._layer = False
		self._stopLayerTimer()

	def _afterCommand(self):
		"""After a command, leave OBS keys unless the user chose to keep them on."""
		if self._layer and not _settings["stickyLayer"]:
			self._exitLayer()

	@script(
		# Translators: description of a command in Input gestures.
		description=_("Turn OBS keys on or off. Then press a letter, for example R to record. Press H for the list."),
		gesture="kb:NVDA+shift+o",
	)
	def script_obsLayer(self, gesture):
		if self._layer:
			self._exitLayer()
			ui.message(_("OBS keys off"))
			return
		self._enterLayer()
		tones.beep(660, 60)
		if self.client.identified:
			ui.message(_("OBS"))
		else:
			ui.message(_("OBS keys on, but OBS is not connected"))

	def script_layerUnknown(self, gesture):
		self._exitLayer()
		tones.beep(200, 120)

	def script_exitLayer(self, gesture):
		self._exitLayer()
		ui.message(_("OBS keys off"))

	def _needConnection(self):
		if self.client.identified:
			return True
		ui.message(_("OBS is not connected. Open OBS Studio first."))
		return False

	def _req(self, requestType, data=None, callback=None, failText=None):
		def cb(ok, resp, comment):
			if not ok:
				speak(failText or comment or _("OBS could not do that"))
				return
			if callback:
				callback(resp)
		if not self.client.request(requestType, data, cb):
			speak(_("OBS is not connected"))

	def _gather(self, requests, callback):
		"""Send several requests. callback gets a list with each answer, or None where OBS said no."""
		answers = [None] * len(requests)
		waiting = set(range(len(requests)))
		lock = threading.Lock()

		def got(i, ok, resp):
			with lock:
				if i not in waiting:
					return
				waiting.remove(i)
				answers[i] = resp if ok else None
				finished = not waiting
			if finished:
				callback(answers)

		if not requests:
			callback(answers)
		for i, (requestType, data) in enumerate(requests):
			if not self.client.request(requestType, data, lambda ok, resp, c, i=i: got(i, ok, resp)):
				got(i, False, None)

	def _isExpected(self, what, name):
		"""True for a change the privacy key made itself, which it announces in its own words."""
		until = self._expected.pop((what, name), None)
		return until is not None and time.monotonic() < until

	# ----- events from OBS -----

	def _onConnect(self):
		speak(_("OBS connected"))

		def got(answers):
			stream, record = answers
			self._live = bool(stream and stream.get("outputActive"))
			self._recording = bool(record and record.get("outputActive") and not record.get("outputPaused"))
			self._updateMonitoring()
			if self._live:
				self._autoChat()
		self._gather([("GetStreamStatus", None), ("GetRecordStatus", None)], got)

	def _onDisconnect(self):
		self._resetMonitoring()
		self._ready = None
		self._privacy = None
		self._privacyConfirmUntil = 0.0
		self._expected.clear()
		self.client.setMeters(False)
		speak(_("OBS disconnected"))

	def _onEvent(self, eventType, data):
		state = data.get("outputState")
		if eventType == "InputVolumeMeters":
			self._onMeters(data)
		elif eventType == "RecordStateChanged":
			if state == "OBS_WEBSOCKET_OUTPUT_STOPPED":
				beep(440)
				path = data.get("outputPath") or ""
				name = os.path.basename(path) if path else ""
				if name:
					speak(_("Recording stopped and saved as {name}").format(name=name))
				else:
					speak(_("Recording stopped and saved"))
			elif state in recordStates():
				text, hz = recordStates()[state]
				beep(hz)
				speak(text)
				if state == "OBS_WEBSOCKET_OUTPUT_STARTED":
					self._checkDiskSpace()
			if state in ("OBS_WEBSOCKET_OUTPUT_STARTED", "OBS_WEBSOCKET_OUTPUT_RESUMED"):
				self._recording = True
			elif state in ("OBS_WEBSOCKET_OUTPUT_STOPPED", "OBS_WEBSOCKET_OUTPUT_PAUSED"):
				self._recording = False
			self._updateMonitoring()
		elif eventType == "StreamStateChanged":
			if state in streamStates():
				text, hz = streamStates()[state]
				beep(hz)
				speak(text)
			if state == "OBS_WEBSOCKET_OUTPUT_STARTED":
				self._live = True
				self._streamDrops.reset()
				self._autoChat()
			elif state == "OBS_WEBSOCKET_OUTPUT_STOPPED":
				self._live = False
				self._stopChat()
			self._updateMonitoring()
		elif eventType == "ReplayBufferStateChanged":
			if state == "OBS_WEBSOCKET_OUTPUT_STARTED":
				speak(_("Replay buffer on"))
			elif state == "OBS_WEBSOCKET_OUTPUT_STOPPED":
				speak(_("Replay buffer off"))
		elif eventType == "ReplayBufferSaved":
			beep(1200, 60)
			speak(_("Replay saved"))
		elif eventType == "VirtualcamStateChanged":
			if state == "OBS_WEBSOCKET_OUTPUT_STARTED":
				speak(_("Virtual camera on"))
			elif state == "OBS_WEBSOCKET_OUTPUT_STOPPED":
				speak(_("Virtual camera off"))
		elif eventType == "InputMuteStateChanged":
			muted = data.get("inputMuted")
			name = data.get("inputName", "")
			if self._micMonitor and name == self._micName:
				self._micMonitor.setMuted(bool(muted), time.monotonic())
			if self._isExpected("mute", name):
				return
			beep(300 if muted else 700, 60)
			if muted:
				speak(_("{name} muted").format(name=name))
			else:
				speak(_("{name} unmuted").format(name=name))
		elif eventType == "CurrentProgramSceneChanged":
			self._sources = []
			self._sourceIndex = -1
			if not self._isExpected("scene", data.get("sceneName", "")):
				speak(_("Scene {name}").format(name=data.get("sceneName", "")))
		elif eventType == "InputNameChanged":
			if self._micMonitor:
				self._startMicMonitor()
		elif eventType == "ExitStarted":
			speak(_("OBS is closing"))

	def _checkDiskSpace(self):
		def gotStats(ok, resp, comment):
			mb = resp.get("availableDiskSpace") if ok else None
			if isinstance(mb, (int, float)) and mb < LOW_DISK_MB:
				speak(_("Warning, only {gb:.1f} gigabytes of disk space left").format(gb=mb / 1024))
		self.client.request("GetStats", None, gotStats)

	# ----- warnings while recording or live -----
	# Everything here runs on the connection thread, except settingsChanged.

	def _resetMonitoring(self):
		self._live = False
		self._recording = False
		self._micName = None
		self._micMonitor = None
		self._micStarting = False
		self._nextPoll = 0.0
		self._streamDrops = DropMonitor()
		self._computerDrops = DropMonitor()
		self._pictureMonitor = PictureMonitor()
		self._pictureBusy = False
		self._nextPicture = 0.0

	def settingsChanged(self):
		if self.client.identified:
			# Ask OBS something so the answer brings us to the connection thread.
			self.client.request("GetVersion", None, lambda ok, resp, c: self._updateMonitoring(restart=True))

	def _updateMonitoring(self, restart=False):
		wanted = (self._live or self._recording) and _settings["micCheck"]
		if not wanted:
			self._micMonitor = None
			self._micName = None
		elif restart or (self._micMonitor is None and not self._micStarting):
			self._startMicMonitor()
		if not (self._live or self._recording):
			self._computerDrops.reset()
			self._pictureMonitor.reset()
			self._nextPicture = 0.0
		self._updateMeters()

	def _updateMeters(self):
		self.client.setMeters(self._micMonitor is not None or self._ready is not None)

	def _startMicMonitor(self):
		self._micStarting = True

		def gotName(name):
			if not name:
				self._micStarting = False
				if self._live or self._recording:
					speak(_("Warning, no microphone found in OBS"))
				return
			self._gather([("GetInputMute", {"inputName": name})], lambda answers: gotMute(name, answers[0]))

		def gotMute(name, resp):
			self._micStarting = False
			if not (self._live or self._recording) or not _settings["micCheck"]:
				return
			if resp is None:
				speak(_("Warning, could not find {name} in OBS").format(name=name))
				return
			now = time.monotonic()
			muted = bool(resp.get("inputMuted"))
			self._micName = name
			self._micMonitor = MicMonitor(now, _settings["silentSeconds"])
			self._micMonitor.setMuted(muted, now)
			self._updateMeters()
			if muted and not self._privacy:
				beep(300)
				speak(_("Warning, your mic is muted"))
		self._quietFindMic(gotName)

	def _quietFindMic(self, callback):
		"""Like _findMic, but never speaks an error."""
		if _settings["micName"]:
			callback(_settings["micName"])
			return

		def got(answers):
			special, inputs = answers
			name = (special or {}).get("mic1")
			if not name:
				found = (inputs or {}).get("inputs") or []
				name = found[0].get("inputName") if found else None
			callback(name)
		self._gather([("GetSpecialInputs", None), ("GetInputList", {"inputKind": "wasapi_input_capture"})], got)

	def _onMeters(self, data):
		ready = self._ready
		if ready and ready.get("micName"):
			ready["peak"] = max(ready["peak"], peakFromMeters(data, ready["micName"]))
		monitor = self._micMonitor
		if monitor:
			self._sayMicProblem(monitor.update(time.monotonic(), peakFromMeters(data, self._micName)))

	def _sayMicProblem(self, problem):
		if problem is None:
			return
		if problem == "back":
			beep(700, 60)
			speak(_("Mic is back"))
			return
		beep(300)
		if problem == "silent":
			speak(_("Warning, no sound from your mic"))
		elif problem == "quiet":
			speak(_("Warning, your mic is very quiet"))
		elif problem == "loud":
			speak(_("Warning, your mic is too loud"))

	def _onTick(self):
		now = time.monotonic()
		if self._ready:
			self._finishReadyCheck(now)
		if self._micMonitor:
			self._sayMicProblem(self._micMonitor.tick(now))
		if (self._live or self._recording) and _settings["streamAlerts"] and now >= self._nextPoll:
			self._nextPoll = now + POLL_SECONDS
			self._gather([("GetStreamStatus", None), ("GetStats", None)], self._gotFrameCounts)
		if self._wantsPicture() and not self._pictureBusy and now >= self._nextPicture:
			self._pictureBusy = True
			self._lookAtPicture(self._gotPicture)

	def _wantsPicture(self):
		# The safe scene of the privacy key may be black on purpose.
		return (self._live or self._recording) and _settings["pictureCheck"] and not self._privacy

	def _lookAtPicture(self, callback):
		"""callback gets the scene's name, its sources or None, and whether it is black or None."""
		def gotScene(answers):
			scene = (answers[0] or {}).get("currentProgramSceneName")
			self._gather(
				[("GetSceneItemList", {"sceneName": scene}), ("GetSourceScreenshot", dict(SCREENSHOT, sourceName=scene))],
				lambda found: callback(scene, found[0] and found[0].get("sceneItems"), isBlack(found[1])),
			)
		self._gather([("GetCurrentProgramScene", None)], gotScene)

	def _gotPicture(self, scene, items, black):
		now = time.monotonic()
		self._pictureBusy = False
		if not self._wantsPicture():
			return
		nothing = items is not None and not judgeItems(items)[0]
		if black is None and nothing:
			black = True
		result = self._pictureMonitor.update(now, black, certain=nothing)
		self._nextPicture = now + self._pictureMonitor.nextCheck()
		if result == "black":
			beep(300)
			speak(_("Warning. {problem}").format(problem=self._pictureProblem(scene, items)))
		elif result == "back":
			beep(700, 60)
			speak(_("The picture is back"))

	def _pictureProblem(self, scene, items):
		showing, hidden = judgeItems(items)
		if hidden:
			return _("The video is black. {name} is hidden").format(name=hidden)
		if items is not None and not showing:
			return _("The video is black. Nothing with a picture is showing in scene {name}").format(name=scene or "")
		return _("The video is black")

	def _gotFrameCounts(self, answers):
		stream, stats = answers
		now = time.monotonic()
		if self._live and stream and stream.get("outputActive") and not stream.get("outputReconnecting"):
			result = self._streamDrops.update(
				now, stream.get("outputSkippedFrames"), stream.get("outputTotalFrames")
			)
			if result and result[0] == "bad":
				beep(300)
				speak(_("Stream trouble, losing {n} percent of frames. Your internet may be too slow.").format(n=result[1]))
			elif result:
				beep(700, 60)
				speak(_("Stream is good again"))
		if (self._live or self._recording) and stats:
			result = self._computerDrops.update(
				now,
				(stats.get("outputSkippedFrames") or 0) + (stats.get("renderSkippedFrames") or 0),
				stats.get("outputTotalFrames"),
			)
			if result and result[0] == "bad":
				beep(300)
				speak(_("OBS is falling behind, losing {n} percent of frames. Your computer may be overloaded.").format(
					n=result[1]
				))
			elif result:
				beep(700, 60)
				speak(_("OBS is keeping up again"))

	# ----- good to go check -----

	@script(
		description=_("OBS: good to go check of mic, picture and disk space before you start"),
		gesture="kb:NVDA+alt+shift+g",
	)
	def script_readyCheck(self, gesture):
		self._afterCommand()
		if not self._needConnection():
			return
		if self._ready:
			ui.message(_("Still checking"))
			return
		ready = {"started": time.monotonic(), "micName": None, "peak": -math.inf, "muted": False, "answers": None}
		self._ready = ready
		self._updateMeters()
		ui.message(_("Checking. Talk into your mic for a few seconds."))

		def gotName(name):
			requests = [("GetStats", None), ("GetStreamStatus", None)]
			if name:
				requests.append(("GetInputMute", {"inputName": name}))
			self._gather(requests, lambda answers: gotAnswers(name, answers))

		def gotAnswers(name, answers):
			mute = answers[2] if name else None
			if mute is not None:
				ready["micName"] = name
				ready["muted"] = bool(mute.get("inputMuted"))
			self._lookAtPicture(lambda scene, items, black: ready.update(
				answers=answers, scene=scene, items=items, black=black
			))
		self._quietFindMic(gotName)

	def _finishReadyCheck(self, now):
		ready = self._ready
		waited = now - ready["started"]
		if waited < READY_LISTEN_SECONDS or (ready["answers"] is None and waited < READY_GIVE_UP_SECONDS):
			return
		self._ready = None
		self._updateMeters()
		if ready["answers"] is None:
			speak(_("OBS did not answer. Try the check again."))
			return
		problems, fine = [], []

		if not ready["micName"]:
			problems.append(_("No microphone found in OBS"))
		elif ready["muted"]:
			problems.append(_("Mic is muted"))
		else:
			level = judgeLevel(ready["peak"])
			if level == "silent":
				problems.append(_("No sound from your mic"))
			elif level == "quiet":
				problems.append(_("Mic is very quiet"))
			elif level == "loud":
				problems.append(_("Mic is too loud"))
			else:
				fine.append(_("Mic sounds good"))

		scene = ready["scene"] or ""
		items, black = ready["items"], ready["black"]
		if items is None:
			problems.append(_("Could not check the scene"))
		if black or (items is not None and not judgeItems(items)[0]):
			problems.append(self._pictureProblem(scene, items))
		elif items is not None:
			shown = sum(1 for i in items if i.get("sceneItemEnabled"))
			if shown:
				fine.append(ngettext(
					"Scene {name} with {n} source showing", "Scene {name} with {n} sources showing", shown
				).format(name=scene, n=shown))
			if black is False:
				fine.append(_("The picture is not black"))

		stats, stream = ready["answers"][0], ready["answers"][1]
		mb = (stats or {}).get("availableDiskSpace")
		if not isinstance(mb, (int, float)):
			problems.append(_("Could not check disk space"))
		elif mb < LOW_DISK_MB:
			problems.append(_("Only {gb:.1f} gigabytes of disk space left").format(gb=mb / 1024))
		else:
			fine.append(_("{gb} gigabytes of disk space free").format(gb=int(mb / 1024)))
		if stream and stream.get("outputReconnecting"):
			problems.append(_("Stream connection is lost"))
		if self._privacy:
			problems.append(_("Privacy is on"))

		if problems:
			beep(300)
			start = ngettext("{n} problem", "{n} problems", len(problems)).format(n=len(problems))
		else:
			beep(1000)
			start = _("Good to go")
		speak(". ".join([start] + problems + fine))

	# ----- privacy -----

	@script(
		description=_("OBS: privacy, mute the mic and go to your safe scene (press twice to come back)"),
		gesture="kb:NVDA+alt+shift+x",
	)
	def script_privacy(self, gesture):
		if not self._needConnection():
			self._afterCommand()
			return
		if self._privacy is None:
			self._afterCommand()
			self._privacyOn()
			return
		if not self._privacy["done"]:
			ui.message(_("Privacy is turning on"))
			return
		now = time.monotonic()
		if now > self._privacyConfirmUntil:
			# Coming back turns the mic on, so a panicked second press must not do it.
			self._privacyConfirmUntil = now + PRIVACY_CONFIRM_SECONDS
			ui.message(_("Privacy is on. Press again to come back."))
			return
		self._afterCommand()
		self._privacyOff()

	def _privacyOn(self):
		target = _settings["privacyScene"]
		privacy = {"muted": [], "scene": None, "done": False}
		self._privacy = privacy
		self._privacyConfirmUntil = 0.0
		results = {}

		def finished(part, text, ok):
			results[part] = (text, ok)
			if len(results) < 2:
				return
			privacy["done"] = True
			allOk = all(r[1] for r in results.values())
			beep(300 if allOk else 200, 90 if allOk else 400)
			if not allOk and not privacy["muted"] and privacy["scene"] is None:
				# Nothing changed, so the next press should try again.
				self._privacy = None
			speak(". ".join([_("Privacy on") if allOk else _("Warning, privacy did not fully work")] + [
				results[p][0] for p in ("mute", "scene")
			]))

		# Scene and mute go out side by side, so a problem with one never holds up the other.
		def gotScene(answers):
			current = (answers[0] or {}).get("currentProgramSceneName")
			if current == target:
				finished("scene", _("Already on scene {name}").format(name=target), True)
				return
			self._expected[("scene", target)] = time.monotonic() + 2

			def switched(answers):
				if answers[0] is None:
					self._expected.pop(("scene", target), None)
					finished("scene", _("Could not go to scene {name}").format(name=target), False)
				else:
					privacy["scene"] = current
					finished("scene", _("Scene {name}").format(name=target), True)
			self._gather([("SetCurrentProgramScene", {"sceneName": target})], switched)

		if target:
			self._gather([("GetCurrentProgramScene", None)], gotScene)
		else:
			finished("scene", _("No safe scene picked, your scene is still showing"), True)

		def gotInputs(answers):
			special, mics = answers
			special = special or {}
			names = [_settings["micName"]] + [special.get(k) for k in ("mic1", "mic2", "mic3", "mic4")]
			names += [i.get("inputName") for i in (mics or {}).get("inputs") or []]
			if _settings["privacyDesktop"]:
				names += [_settings["desktopName"], special.get("desktop1"), special.get("desktop2")]
			names = list(dict.fromkeys(n for n in names if n))
			if not names:
				finished("mute", _("No microphone found in OBS"), False)
				return
			self._gather(
				[("GetInputMute", {"inputName": n}) for n in names], lambda states: gotStates(names, states)
			)

		def gotStates(names, states):
			missing = [n for n, s in zip(names, states) if s is None]
			toMute = [n for n, s in zip(names, states) if s is not None and not s.get("inputMuted")]
			for name in toMute:
				self._expected[("mute", name)] = time.monotonic() + 2

			def muted(answers):
				failed = missing + [n for n, a in zip(toMute, answers) if a is None]
				privacy["muted"] = [n for n, a in zip(toMute, answers) if a is not None]
				if failed:
					finished("mute", _("Could not mute {names}").format(names=", ".join(failed)), False)
				elif _settings["privacyDesktop"]:
					finished("mute", _("Mic and desktop audio muted"), True)
				else:
					finished("mute", _("Mic muted"), True)
			self._gather([("SetInputMute", {"inputName": n, "inputMuted": True}) for n in toMute], muted)

		self._gather([("GetSpecialInputs", None), ("GetInputList", {"inputKind": "wasapi_input_capture"})], gotInputs)

	def _privacyOff(self):
		privacy = self._privacy
		self._privacy = None
		self._privacyConfirmUntil = 0.0
		requests = []
		until = time.monotonic() + 2
		for name in privacy["muted"]:
			self._expected[("mute", name)] = until
			requests.append(("SetInputMute", {"inputName": name, "inputMuted": False}))
		if privacy["scene"]:
			self._expected[("scene", privacy["scene"])] = until
			requests.append(("SetCurrentProgramScene", {"sceneName": privacy["scene"]}))

		def done(answers):
			parts = [_("Privacy off")]
			if any(a is None for a in answers):
				parts.append(_("Warning, OBS could not put everything back"))
			elif privacy["muted"]:
				parts.append(_("Mic on"))
			else:
				parts.append(_("Mic was already muted, so it stays muted"))
			if privacy["scene"]:
				parts.append(_("Scene {name}").format(name=privacy["scene"]))
			beep(700)
			speak(". ".join(parts))
		self._gather(requests, done)

	# ----- YouTube chat -----

	def _startChat(self, findSeconds, announce=None):
		target = parseTarget(_settings["chatChannel"])
		if not target or not _settings["chatKey"]:
			return False
		self._chatLog = []
		self._chatPos = None
		# Each reader carries its own identity, so a late word from an old one is ignored.
		reader = ChatReader(
			_settings["chatKey"], target, findSeconds,
			onMessages=lambda messages, old: self._onChatMessages(reader, messages, old),
			onState=lambda code: self._onChatState(reader, code),
		)
		self._chatReader = reader
		if announce:
			ui.message(announce)
		reader.start()
		return True

	def _stopChat(self):
		reader, self._chatReader = self._chatReader, None
		if reader:
			reader.stop()

	def _autoChat(self):
		if _settings["chatAuto"] and self._chatReader is None:
			self._startChat(CHAT_FIND_SECONDS)

	def _onChatState(self, reader, code):
		if reader is not self._chatReader:
			return
		texts = {
			"on": _("YouTube chat on"),
			"back": _("YouTube chat is back"),
			"lost": _("YouTube chat connection lost, trying again"),
			"ended": _("YouTube chat ended"),
			"disabled": _("Chat is turned off for this stream on YouTube"),
			"notFound": _("Could not find your live stream on YouTube. If it is unlisted, put its link in the settings."),
			"noChannel": _("YouTube does not know that channel. Check the handle in the settings."),
			"badKey": _("YouTube did not accept the API key. Check it in the settings."),
			"apiOff": _("YouTube Data API is not turned on for your API key"),
			"quota": _("YouTube chat has used up its limit for today. It works again after midnight Pacific time."),
			"network": _("Could not reach YouTube"),
		}
		speak(texts.get(code) or texts["network"])
		if code not in ("on", "back", "lost"):
			self._chatReader = None

	def _onChatMessages(self, reader, messages, old):
		if reader is not self._chatReader:
			return
		# What you type yourself does not need reading back.
		messages = [m for m in messages if not m["owner"]]
		self._chatLog.extend(messages)
		extra = len(self._chatLog) - CHAT_HISTORY
		if extra > 0:
			del self._chatLog[:extra]
			if self._chatPos is not None:
				self._chatPos = max(0, self._chatPos - extra)
		if old:
			return
		wanted = [m for m in messages if not _settings["chatImportant"] or isImportant(m)]
		# When chat is fast, money and members always get read, then the newest of the rest.
		special = [m for m in wanted if m["kind"] != "text"]
		room = max(0, CHAT_SPOKEN_AT_ONCE - len(special))
		normal = [m for m in wanted if m["kind"] == "text"]
		normal = normal[-room:] if room else []
		if special:
			beep(1200, 60)
		for message in wanted:
			if any(message is m for m in special) or any(message is m for m in normal):
				speak(self._chatText(message))
		skipped = len(wanted) - len(special) - len(normal)
		if skipped:
			speak(ngettext("{n} more message", "{n} more messages", skipped).format(n=skipped))

	def _chatText(self, message):
		if message["kind"] == "superChat":
			text = _("Super Chat, {amount} from {name}: {text}") if message["text"] else _("Super Chat, {amount} from {name}")
		elif message["kind"] == "superSticker":
			text = _("Super Sticker, {amount} from {name}: {text}")
		elif message["kind"] == "event":
			text = _("Members: {text}")
		elif message["mod"]:
			text = _("{name}, moderator: {text}")
		else:
			text = _("{name}: {text}")
		return text.format(**message)

	@script(description=_("YouTube chat: turn on or off"), gesture="kb:NVDA+alt+shift+y")
	def script_chat(self, gesture):
		self._afterCommand()
		if self._chatReader:
			self._stopChat()
			ui.message(_("YouTube chat off"))
		elif not self._startChat(0, _("Looking for your YouTube chat")):
			ui.message(_(
				"YouTube chat is not set up. Put your channel handle and Google API key in NVDA settings, OBS Studio Access."
			))

	def _sayChat(self, pos):
		if not self._chatLog:
			ui.message(_("No chat messages"))
			return
		last = len(self._chatLog) - 1
		if pos < 0:
			ui.message(_("Oldest message"))
		elif pos > last:
			ui.message(_("Newest message"))
		self._chatPos = max(0, min(last, pos))
		ui.message(self._chatText(self._chatLog[self._chatPos]))

	@script(description=_("YouTube chat: repeat the last message"), gesture="kb:NVDA+alt+shift+t")
	def script_chatRepeat(self, gesture):
		self._afterCommand()
		self._sayChat(len(self._chatLog) - 1)

	@script(description=_("YouTube chat: older message"))
	def script_chatOlder(self, gesture):
		self._sayChat((len(self._chatLog) if self._chatPos is None else self._chatPos) - 1)

	@script(description=_("YouTube chat: newer message"))
	def script_chatNewer(self, gesture):
		self._sayChat(len(self._chatLog) if self._chatPos is None else self._chatPos + 1)

	@script(description=_("YouTube chat: switch between every message and only important ones"))
	def script_chatFilter(self, gesture):
		self._afterCommand()
		important = not _settings["chatImportant"]
		config.conf[CONF_SECTION]["chatImportant"] = important
		refreshSettings()
		if important:
			ui.message(_("Only questions, Super Chats, members and moderators"))
		else:
			ui.message(_("Every chat message"))

	# ----- volume and mute of every audio source -----

	def _withAudio(self, callback):
		"""callback gets a list of (name, muted, db) for every input that has audio."""
		def gotList(resp):
			names = [i.get("inputName") for i in resp.get("inputs") or [] if i.get("inputName")]
			requests = [("GetInputMute", {"inputName": n}) for n in names]
			requests += [("GetInputVolume", {"inputName": n}) for n in names]

			def got(answers):
				mutes, volumes = answers[:len(names)], answers[len(names):]
				callback([
					(n, bool(m.get("inputMuted")), v.get("inputVolumeDb", 0))
					for n, m, v in zip(names, mutes, volumes) if m is not None and v is not None
				])
			self._gather(requests, got)
		self._req("GetInputList", callback=gotList)

	def _withPickedAudio(self, callback):
		def got(audio):
			if not audio:
				speak(_("No audio sources in OBS"))
				return
			picked = next((a for a in audio if a[0] == self._audioName), audio[0])
			self._audioName = picked[0]
			callback(*picked)
		self._withAudio(got)

	def _moveAudio(self, step):
		if not self._needConnection():
			return

		def got(audio):
			if not audio:
				speak(_("No audio sources in OBS"))
				return
			names = [a[0] for a in audio]
			if self._audioName in names:
				i = (names.index(self._audioName) + step) % len(names)
			else:
				i = 0 if step > 0 else len(names) - 1
			name, muted, db = audio[i]
			self._audioName = name
			if muted:
				text = _("{name}, muted, {volume}, {pos} of {total}")
			else:
				text = _("{name}, on, {volume}, {pos} of {total}")
			speak(text.format(name=name, volume=spokenVolume(db), pos=i + 1, total=len(names)))
		self._withAudio(got)

	@script(description=_("OBS: next audio source"))
	def script_nextAudio(self, gesture):
		self._moveAudio(1)

	@script(description=_("OBS: previous audio source"))
	def script_previousAudio(self, gesture):
		self._moveAudio(-1)

	@script(description=_("OBS: mute or unmute the audio source you picked"))
	def script_audioMute(self, gesture):
		if self._needConnection():
			# OBS answers with an event, which says the name and muted or unmuted.
			self._withPickedAudio(lambda name, muted, db: self._req("ToggleInputMute", {"inputName": name}))

	def _changeVolume(self, step):
		if not self._needConnection():
			return

		def got(name, muted, db):
			now = time.monotonic()
			target, when = self._volumeTargets.get(name, (db, 0))
			if now - when < 1:
				# The key is held down: count from where we are going, OBS may still be catching up.
				db = target
			if step > 0:
				if db >= VOLUME_MAX_DB:
					speak(_("{name}, already at the top, {volume}").format(name=name, volume=spokenVolume(db)))
					return
				new = min(VOLUME_MAX_DB, max(VOLUME_MIN_DB, round(db) + step))
			else:
				new = round(db) + step
				if new < VOLUME_MIN_DB:
					new = VOLUME_OFF_DB
			self._volumeTargets[name] = (new, now)
			self._setVolume(name, new)
		self._withPickedAudio(got)

	def _setVolume(self, name, db):
		"""One change at a time for each source: OBS can finish quick requests in the wrong order."""
		if name in self._volumeWaiting:
			self._volumeWaiting[name] = db
			return
		self._volumeWaiting[name] = None

		def done(answers):
			latest = self._volumeWaiting.pop(name, None)
			if answers[0] is None:
				speak(_("Could not change the volume of {name}").format(name=name))
			elif latest is not None and latest != db:
				self._setVolume(name, latest)
			else:
				speak(_("{name}, {volume}").format(name=name, volume=spokenVolume(db)))
		self._gather([("SetInputVolume", {"inputName": name, "inputVolumeDb": db})], done)

	@script(description=_("OBS: turn up the audio source you picked"))
	def script_volumeUp(self, gesture):
		self._changeVolume(1)

	@script(description=_("OBS: turn down the audio source you picked"))
	def script_volumeDown(self, gesture):
		self._changeVolume(-1)

	@script(description=_("OBS: turn up the audio source you picked by 5 decibels"))
	def script_volumeUpMore(self, gesture):
		self._changeVolume(5)

	@script(description=_("OBS: turn down the audio source you picked by 5 decibels"))
	def script_volumeDownMore(self, gesture):
		self._changeVolume(-5)

	# ----- commands -----

	@script(description=_("OBS: start or stop recording"), gesture="kb:NVDA+alt+shift+r")
	def script_record(self, gesture):
		self._afterCommand()
		if self._needConnection():
			self._req("ToggleRecord")

	@script(description=_("OBS: pause or resume recording"), gesture="kb:NVDA+alt+shift+p")
	def script_pauseRecord(self, gesture):
		self._afterCommand()
		if self._needConnection():
			self._req("ToggleRecordPause", failText=_("Not recording"))

	@script(description=_("OBS: start or stop streaming (press twice to confirm)"), gesture="kb:NVDA+alt+shift+s")
	def script_stream(self, gesture):
		if not self._needConnection():
			self._afterCommand()
			return
		now = time.monotonic()
		if now > self._streamConfirmUntil:
			# First press: ask to press again within a few seconds.
			self._streamConfirmUntil = now + STREAM_CONFIRM_SECONDS

			def gotStatus(resp):
				if resp.get("outputActive"):
					speak(_("Press again to end the stream"))
				else:
					speak(_("Press again to go live"))
			self._req("GetStreamStatus", callback=gotStatus)
			return
		self._streamConfirmUntil = 0.0
		self._afterCommand()
		self._req(
			"ToggleStream",
			failText=_("OBS could not start the stream. Check your stream key in OBS settings."),
		)

	def _findInput(self, configured, special, kind, callback):
		"""Find the audio input to use: the one chosen in settings, else OBS's own pick, else the first of that kind."""
		if configured:
			callback(configured)
			return

		def gotList(resp):
			inputs = resp.get("inputs") or []
			callback(inputs[0].get("inputName") if inputs else None)

		def gotSpecial(resp):
			name = resp.get(special)
			if name:
				callback(name)
			else:
				self._req("GetInputList", {"inputKind": kind}, gotList)
		self._req("GetSpecialInputs", callback=gotSpecial)

	def _findMic(self, callback):
		self._findInput(_settings["micName"], "mic1", "wasapi_input_capture", callback)

	def _findDesktop(self, callback):
		self._findInput(_settings["desktopName"], "desktop1", "wasapi_output_capture", callback)

	def _toggleMute(self, find, notFoundText):
		def toggle(name):
			if not name:
				speak(notFoundText)
				return
			self._req(
				"ToggleInputMute", {"inputName": name},
				failText=_("Could not find {name} in OBS").format(name=name),
			)
		find(toggle)

	@script(description=_("OBS: mute or unmute the microphone"), gesture="kb:NVDA+alt+shift+m")
	def script_micMute(self, gesture):
		self._afterCommand()
		if self._needConnection():
			self._toggleMute(self._findMic, _("No microphone found in OBS"))

	@script(description=_("OBS: mute or unmute desktop audio"), gesture="kb:NVDA+alt+shift+d")
	def script_desktopMute(self, gesture):
		self._afterCommand()
		if self._needConnection():
			self._toggleMute(self._findDesktop, _("No desktop audio found in OBS"))

	@script(description=_("OBS: save replay buffer"), gesture="kb:NVDA+alt+shift+b")
	def script_saveReplay(self, gesture):
		self._afterCommand()
		if self._needConnection():
			self._req("SaveReplayBuffer", failText=_("Replay buffer is off. Turn it on in OBS first."))

	@script(description=_("OBS: say recording, stream, scene and mic status"), gesture="kb:NVDA+alt+shift+i")
	def script_status(self, gesture):
		self._afterCommand()
		if not self._needConnection():
			return
		parts = []

		def finish():
			speak(". ".join(parts))

		def gotMicMute(resp):
			parts.append(_("Mic muted") if resp.get("inputMuted") else _("Mic on"))
			finish()

		def gotMicName(name):
			if name:
				def cb(ok, resp, comment):
					if ok:
						gotMicMute(resp)
					else:
						parts.append(_("Mic not found"))
						finish()
				self.client.request("GetInputMute", {"inputName": name}, cb)
			else:
				parts.append(_("No mic"))
				finish()

		def gotScene(resp):
			parts.append(_("Scene {name}").format(name=resp.get("currentProgramSceneName", "")))
			self._findMic(gotMicName)

		def gotStream(resp):
			if resp.get("outputActive"):
				if resp.get("outputReconnecting"):
					parts.append(_("Live for {time}, reconnecting").format(time=spokenTime(resp.get("outputTimecode"))))
				else:
					parts.append(_("Live for {time}").format(time=spokenTime(resp.get("outputTimecode"))))
			else:
				parts.append(_("Not streaming"))
			self._req("GetCurrentProgramScene", callback=gotScene)

		def gotRecord(resp):
			if resp.get("outputActive"):
				if resp.get("outputPaused"):
					parts.append(_("Recording {time}, paused").format(time=spokenTime(resp.get("outputTimecode"))))
				else:
					parts.append(_("Recording {time}").format(time=spokenTime(resp.get("outputTimecode"))))
			else:
				parts.append(_("Not recording"))
			self._req("GetStreamStatus", callback=gotStream)

		self._req("GetRecordStatus", callback=gotRecord)

	@script(description=_("OBS: say if the add-on is connected to OBS"))
	def script_connection(self, gesture):
		self._afterCommand()
		if self.client.identified:
			ui.message(_("Connected to OBS"))
		elif _settings["useObsConfig"] and readObsConfigFile() is None:
			ui.message(_(
				"The WebSocket server is turned off in OBS, or OBS settings were not found. "
				"Turn it on in OBS, Tools menu, WebSocket Server Settings, "
				"or type the port and password in NVDA settings, OBS Studio Access."
			))
		else:
			ui.message(_("Not connected. OBS is closed or still starting."))

	@script(description=_("OBS: list the OBS keys"))
	def script_help(self, gesture):
		self._afterCommand()
		ui.message(helpText())

	# ----- scenes -----

	def _withScenes(self, callback):
		def gotList(resp):
			callback(sceneNames(resp), resp.get("currentProgramSceneName"))
		self._req("GetSceneList", callback=gotList)

	def _moveScene(self, step):
		if not self._needConnection():
			return

		def go(names, current):
			if not names:
				speak(_("No scenes"))
				return
			if len(names) == 1:
				speak(_("Only one scene, {name}").format(name=names[0]))
				return
			i = names.index(current) if current in names else -1
			target = names[(i + step) % len(names)]
			self._req("SetCurrentProgramScene", {"sceneName": target})
		self._withScenes(go)

	@script(description=_("OBS: next scene"))
	def script_nextScene(self, gesture):
		self._moveScene(1)

	@script(description=_("OBS: previous scene"))
	def script_previousScene(self, gesture):
		self._moveScene(-1)

	def script_sceneNumber(self, gesture):
		self._afterCommand()
		if not self._needConnection():
			return
		try:
			number = int(gesture.mainKeyName)
		except (ValueError, AttributeError):
			return

		def go(names, current):
			if number > len(names):
				speak(ngettext(
					"There is only {n} scene", "There are only {n} scenes", len(names)
				).format(n=len(names)))
			elif names[number - 1] == current:
				speak(_("Already on scene {name}").format(name=current))
			else:
				self._req("SetCurrentProgramScene", {"sceneName": names[number - 1]})
		self._withScenes(go)

	# ----- sources -----

	def _moveSource(self, step):
		if not self._needConnection():
			return

		def gotItems(sceneName, resp):
			items = sorted(resp.get("sceneItems") or [], key=lambda s: s.get("sceneItemIndex", 0), reverse=True)
			if not items:
				speak(_("No sources in this scene"))
				return
			if sceneName != self._sourceScene:
				self._sourceIndex = -1
			self._sourceScene = sceneName
			self._sources = items
			if self._sourceIndex < 0:
				self._sourceIndex = 0 if step > 0 else len(items) - 1
			else:
				self._sourceIndex = max(0, min(len(items) - 1, self._sourceIndex + step))
			item = items[self._sourceIndex]
			if item.get("sceneItemEnabled"):
				text = _("{name}, visible, {pos} of {total}")
			else:
				text = _("{name}, hidden, {pos} of {total}")
			speak(text.format(name=item.get("sourceName", ""), pos=self._sourceIndex + 1, total=len(items)))

		def gotScene(resp):
			name = resp.get("currentProgramSceneName")
			self._req("GetSceneItemList", {"sceneName": name}, lambda r: gotItems(name, r))
		self._req("GetCurrentProgramScene", callback=gotScene)

	@script(description=_("OBS: next source in the current scene"))
	def script_nextSource(self, gesture):
		self._moveSource(1)

	@script(description=_("OBS: previous source in the current scene"))
	def script_previousSource(self, gesture):
		self._moveSource(-1)

	def script_toggleSource(self, gesture):
		if not self._needConnection():
			return
		if not self._sources or self._sourceIndex < 0 or not self._sourceScene:
			ui.message(_("Use up and down arrows to pick a source first"))
			return
		item = self._sources[self._sourceIndex]
		newState = not item.get("sceneItemEnabled")

		def done(resp):
			item["sceneItemEnabled"] = newState
			if newState:
				speak(_("{name} shown").format(name=item.get("sourceName", "")))
			else:
				speak(_("{name} hidden").format(name=item.get("sourceName", "")))
		self._req(
			"SetSceneItemEnabled",
			{"sceneName": self._sourceScene, "sceneItemId": item.get("sceneItemId"), "sceneItemEnabled": newState},
			done,
		)
