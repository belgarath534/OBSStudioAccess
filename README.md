# OBS Studio Access

An NVDA add-on that makes OBS Studio usable for blind streamers and creators. It tells you what OBS is doing and lets you control OBS from any app, even while you are in a game.

## What it says by itself

- Recording started, paused, resumed, stopped and saved, with the file name.
- Stream is live, stream ended, connection lost, reconnected.
- Mic or desktop audio muted or unmuted.
- Scene changes.
- A warning when you start recording with less than 5 gigabytes of disk space left.
- "OBS connected" when you open OBS, and "OBS disconnected" when you close it.

## Requirements

- NVDA 2024.1 or newer.
- OBS Studio 28 or newer. Older OBS does not have the built-in WebSocket server.

## Setup

1. In OBS, open the Tools menu, then WebSocket Server Settings.
2. Check "Enable WebSocket server" and "Enable Authentication", and set a password.
3. Install the add-on and restart NVDA. When OBS is open you hear "OBS connected".

The add-on reads the port and password straight from OBS, so there is nothing to set up in NVDA. If you use portable OBS, or the add-on cannot find OBS's settings, type the port and password in NVDA settings (see below).

## OBS keys

Press **NVDA+Shift+O** to turn on OBS keys. You hear a beep and "OBS". Then press one of these:

| Key | What it does |
| --- | --- |
| R | Start or stop recording |
| P | Pause or resume recording |
| S | Start or stop streaming. Press S twice within 5 seconds so you never go live by accident |
| M | Mute or unmute your mic |
| D | Mute or unmute desktop audio |
| I | Status: recording and streaming time, scene, and mic |
| Left and Right arrows | Previous or next scene |
| 1 to 9 | Go to that scene |
| Up and Down arrows | Move through the sources in the scene, with visible or hidden |
| Space or Enter | Show or hide the source you are on |
| B | Save a replay, if the replay buffer is on |
| C | Check the connection to OBS |
| H or F1 | Hear the list of keys |
| Escape | Turn off OBS keys |

Most keys turn OBS keys off after you use them, so your keys go straight back to your game. The arrow keys keep them on. Any key that is not an OBS key also turns them off, and so do 10 seconds with no key presses, so your keyboard never gets stuck.

## Shortcuts without OBS keys

These work any time, in one press:

| Shortcut | What it does |
| --- | --- |
| NVDA+Alt+Shift+R | Start or stop recording |
| NVDA+Alt+Shift+P | Pause or resume recording |
| NVDA+Alt+Shift+S | Start or stop streaming (press twice within 5 seconds) |
| NVDA+Alt+Shift+M | Mute or unmute your mic |
| NVDA+Alt+Shift+D | Mute or unmute desktop audio |
| NVDA+Alt+Shift+I | Status |
| NVDA+Alt+Shift+B | Save a replay |

You can change any of these, or give the other commands their own keys, in NVDA menu, Preferences, Input gestures, under "OBS Studio".

## Settings

NVDA menu, Preferences, Settings, then the "OBS Studio Access" category:

- **Keep OBS keys on until I press Escape**: handy when you want to do several things in a row.
- **Read the WebSocket port and password from OBS automatically**: on by default. Turn it off to type the port and password yourself.
- **Microphone that M mutes** and **Desktop audio that D mutes**: "Automatic" uses OBS's own Mic/Aux and Desktop Audio. Open OBS before opening settings to pick from your audio sources.

## Privacy

The add-on only connects to OBS on your own computer (127.0.0.1). It does not send anything anywhere else.

## Building

Run `python build.py` with Python 3.11 or newer. It makes `dist/obsAccess-<version>.nvda-addon` and updates the translation template `obsAccess.pot`.

Tests that use a fake NVDA and a fake OBS:

```
python tests/test_layer.py addon/globalPlugins/obsAccess
python tests/test_obsclient.py addon/globalPlugins/obsAccess
```

## Translating

Copy `obsAccess.pot` to `addon/locale/<language>/LC_MESSAGES/nvda.po`, translate it with a tool like Poedit, and run `python build.py`.

## License

GNU General Public License, version 2. See [COPYING.txt](COPYING.txt).
