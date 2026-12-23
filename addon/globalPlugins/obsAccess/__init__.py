# OBS Studio Access: speaks what OBS Studio is doing and controls it from any app.
# Copyright (C) 2026 Leo
# This file is covered by the GNU General Public License, version 2.
# See the file COPYING.txt for more details.
#
# Press NVDA+Shift+O to turn on OBS keys, then H to hear them.

import json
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

from .obsClient import ObsClient

addonHandler.initTranslation()
if "ngettext" not in globals():
	def ngettext(singular, plural, n):
		return singular if n == 1 else plural

LAYER_TIMEOUT_MS = 10000
STREAM_CONFIRM_SECONDS = 5
AUDIO_LIST_TIMEOUT = 2.0

CONF_SECTION = "obsAccess"
config.conf.spec[CONF_SECTION] = {
	"stickyLayer": "boolean(default=False)",
	"useObsConfig": "boolean(default=True)",
	"port": "integer(min=1, max=65535, default=4455)",
	"password": "string(default='')",
	"micName": "string(default='')",
	"desktopName": "string(default='')",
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


def helpText():
	return _(
		"OBS keys. R: start or stop recording. P: pause or resume recording. "
		"S: start or stop streaming, press twice to confirm. "
		"M: mute or unmute mic. D: mute or unmute desktop audio. "
		"I: status. Left and right arrows: switch scene. Numbers 1 to 9: go to that scene. "
		"Up and down arrows: move through sources in the scene. Space or Enter: show or hide that source. "
		"B: save replay. C: connection check. Escape: leave OBS keys. "
		"Shortcuts without OBS keys: NVDA plus Alt plus Shift plus R, P, S, M, D, I or B do the same things."
	)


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
		if not names:
			helper.addItem(wx.StaticText(
				self,
				# Translators: shown in the add-on settings when OBS is not connected.
				label=_("Open OBS Studio to choose from its audio sources."),
			))

	def _makeAudioChoice(self, helper, label, names, current):
		values = [""] + list(names)
		if current and current not in values:
			values.append(current)
		# Translators: the first option in the microphone and desktop audio choices.
		labels = [_("Automatic")] + values[1:]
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
		refreshSettings()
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
			onConnect=lambda: speak(_("OBS connected")),
			onDisconnect=lambda: speak(_("OBS disconnected")),
			onAuthFailed=lambda: speak(_(
				"OBS Studio Access could not log in to OBS. Check the WebSocket password."
			)),
		)
		self.client.start()

	def terminate(self):
		global _plugin
		self._stopLayerTimer()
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

	# ----- OBS keys layer -----

	def getScript(self, gesture):
		# While OBS keys are on, look the key up in our own table instead of
		# changing NVDA's gesture bindings, so turning the layer off can never fail.
		if not self._layer:
			return super().getScript(gesture)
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

	# ----- events from OBS -----

	def _onEvent(self, eventType, data):
		state = data.get("outputState")
		if eventType == "RecordStateChanged":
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
		elif eventType == "StreamStateChanged":
			if state in streamStates():
				text, hz = streamStates()[state]
				beep(hz)
				speak(text)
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
			beep(300 if muted else 700, 60)
			name = data.get("inputName", "")
			if muted:
				speak(_("{name} muted").format(name=name))
			else:
				speak(_("{name} unmuted").format(name=name))
		elif eventType == "CurrentProgramSceneChanged":
			self._sources = []
			self._sourceIndex = -1
			speak(_("Scene {name}").format(name=data.get("sceneName", "")))
		elif eventType == "ExitStarted":
			speak(_("OBS is closing"))

	def _checkDiskSpace(self):
		def gotStats(ok, resp, comment):
			mb = resp.get("availableDiskSpace") if ok else None
			if isinstance(mb, (int, float)) and mb < 5 * 1024:
				speak(_("Warning, only {gb:.1f} gigabytes of disk space left").format(gb=mb / 1024))
		self.client.request("GetStats", None, gotStats)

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
			scenes = sorted(resp.get("scenes") or [], key=lambda s: s.get("sceneIndex", 0), reverse=True)
			callback([s.get("sceneName") for s in scenes], resp.get("currentProgramSceneName"))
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
