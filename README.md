# OBS Studio Access

An NVDA add-on that makes OBS Studio usable for blind streamers and creators. It tells you what OBS is doing and lets you control OBS from any app, even while you are in a game. It can also read your YouTube live chat to you.

## What it says by itself

- Recording started, paused, resumed, stopped and saved, with the file name.
- Stream is live, stream ended, connection lost, reconnected.
- Mic or desktop audio muted or unmuted.
- Scene changes.
- New YouTube chat messages while you are live, once you set that up.
- A warning when you start recording with less than 5 gigabytes of disk space left.
- Mic problems while you record or stream: muted when you start, no sound, very quiet, or too loud.
- Black video while you record or stream, and the name of your screen, window, game or camera capture if it is hidden.
- Lost frames while you record or stream, how many, and whether your internet or your computer is the likely cause. It also tells you when things are good again.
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
| Tab and Shift+Tab | Move through all audio sources, with volume and muted or on |
| Page Up and Page Down | Turn that audio source up or down by 1 decibel. Hold Shift for 5 |
| U | Mute or unmute that audio source |
| G | Good to go check, before you start |
| X | Privacy: mute your mic and go to your safe scene. Press X twice to come back |
| Y | YouTube chat on or off |
| T | Repeat the last chat message |
| J and K | Older and newer chat messages |
| F | Hear every chat message, or only important ones |
| B | Save a replay, if the replay buffer is on |
| C | Check the connection to OBS |
| H or F1 | Hear the list of keys |
| Escape | Turn off OBS keys |

Most keys turn OBS keys off after you use them, so your keys go straight back to your game. The arrow keys, the audio source keys, and J and K keep them on. Any key that is not an OBS key also turns them off, and so do 10 seconds with no key presses, so your keyboard never gets stuck.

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
| NVDA+Alt+Shift+G | Good to go check |
| NVDA+Alt+Shift+X | Privacy on. Press twice within 5 seconds to come back |
| NVDA+Alt+Shift+Y | YouTube chat on or off |
| NVDA+Alt+Shift+T | Repeat the last chat message |

You can change any of these, or give the other commands their own keys, in NVDA menu, Preferences, Input gestures, under "OBS Studio".

## Good to go check

Press G and talk into your mic. After about 5 seconds you hear "Good to go", or what is wrong: mic muted, silent, quiet or too loud, a black picture, nothing showing in your scene, or low disk space.

It also looks at the picture, so it tells you if the video is black. It cannot tell if the right thing is showing. It cannot test your internet before you go live. Once you are live, the lost frames warning does that.

## Privacy key

Press X when someone walks in or something private comes up. It mutes every microphone OBS knows about and goes to your safe scene. Make a scene in OBS for this, such as "Be right back", and pick it in the settings below. Until you pick one, the privacy key only mutes, and it tells you your scene is still showing.

Coming back needs two presses, so a panicked second press never turns your mic back on. Mics that were already muted stay muted.

Desktop audio keeps playing unless you turn on that setting. A mic added inside a scene as a different kind of source, such as a capture card, is only muted if you pick it as your microphone in the settings.

## YouTube chat

When you go live, new chat messages are read to you, with who wrote them. Super Chats, Super Stickers and new members get a beep first. What you write yourself is not read.

### Does it read the whole chat?

Yes, unless chat is very fast. The add-on looks for new messages every 8 to 12 seconds and reads up to 5 each time. If there are more, you hear the newest ones and how many more there were. Super Chats and members are never skipped. J and K go back through the last 500 messages, including the ones that were not read.

If that is too much talking, press F in OBS keys. Then you only hear questions, Super Chats, members and moderators. Press F again for everything, or Y to turn chat off.

### Set it up

You do this once. It is free. YouTube only lets programs read chat with a key from Google, so everyone who uses this needs their own.

Get the key:

1. Go to [console.cloud.google.com](https://console.cloud.google.com) and sign in with a Google account. It does not have to be the one your channel is on.
2. Make a new project. Any name is fine, such as "OBS chat".
3. Open "APIs and services", then "Library". Search for "YouTube Data API v3", open it and press Enable.
4. Open "APIs and services", then "Credentials". Press "Create credentials", then "API key".
5. If you are asked to restrict the key, choose YouTube Data API v3.
6. Copy the key. It is a long line of letters and numbers.

Give it to the add-on:

1. Open the NVDA menu, Preferences, Settings, then the "OBS Studio Access" category.
2. In "YouTube channel handle, or a link to your stream", type your handle, such as @yourname.
3. In "Google API key for YouTube chat", paste the key.
4. Press OK.

Next time you go live, you hear "YouTube chat on". You can also press Y in OBS keys to turn it on.

Keep the key to yourself, and never show or say it on stream. NVDA saves it in its own settings file, not encrypted. If someone gets it, delete it on the Credentials page and make a new one.

### Keep your viewers from hearing NVDA

If OBS records your desktop audio, your viewers hear NVDA read the chat. To stop that, send NVDA to a different sound device, such as a USB headset, than the one OBS records. In newer NVDA the output device is in NVDA settings, under Audio. In older NVDA it is in the Select Synthesizer window.

### If it does not work

| You hear | What to do |
| --- | --- |
| YouTube chat is not set up | Fill in both the handle and the key in the settings |
| Could not find your live stream on YouTube | A new stream can take a few minutes to show up. Wait, then press Y. If the stream is unlisted, put its link in the settings in place of your handle |
| YouTube does not know that channel | Check the spelling of your handle |
| YouTube did not accept the API key | Copy the key again, all of it |
| YouTube Data API is not turned on for your API key | Do step 3 above, in the same project as the key |
| Chat is turned off for this stream | Turn on chat for the stream in YouTube Studio |
| YouTube chat has used up its limit for today | The free limit covers about 4 to 6 hours of chat a day. It starts again at midnight Pacific time |

Private and members-only streams do not work. Twitch chat is not supported yet.

## Settings

NVDA menu, Preferences, Settings, then the "OBS Studio Access" category:

- **Keep OBS keys on until I press Escape**: handy when you want to do several things in a row.
- **Read the WebSocket port and password from OBS automatically**: on by default. Turn it off to type the port and password yourself.
- **Microphone that M mutes** and **Desktop audio that D mutes**: "Automatic" uses OBS's own Mic/Aux and Desktop Audio. Open OBS before opening settings to pick from your audio sources.
- **Safe scene for the privacy key** and **Privacy key also mutes desktop audio**.
- **Warn about mic problems while recording or live**: on by default.
- **Warn when the mic is silent for this many seconds**: 30 by default. If you use a noise gate and get warnings when you are just not talking, make this longer.
- **Warn about lost frames while recording or live**: on by default.
- **Warn when the video is black while recording or live**: on by default. If you only record sound, turn this off.
- **YouTube channel handle, or a link to your stream** and **Google API key for YouTube chat**: see YouTube chat above.
- **Turn on YouTube chat when I go live**: on by default, once the two fields above are filled in.
- **Only read questions, Super Chats, members and moderators**: off by default.

## Privacy

The add-on connects to OBS on your own computer (127.0.0.1). If you set up YouTube chat, it also asks YouTube for your stream and its chat, using your API key. It does not send anything anywhere else.

## Building

Run `python build.py` with Python 3.11 or newer. It makes `dist/obsAccess-<version>.nvda-addon` and updates the translation template `obsAccess.pot`.

Tests that use a fake NVDA and a fake OBS:

```
python tests/test_layer.py addon/globalPlugins/obsAccess
python tests/test_obsclient.py addon/globalPlugins/obsAccess
python tests/test_features.py addon/globalPlugins/obsAccess
python tests/test_chat.py addon/globalPlugins/obsAccess
python tests/test_picture.py addon/globalPlugins/obsAccess
```

## Translating

Copy `obsAccess.pot` to `addon/locale/<language>/LC_MESSAGES/nvda.po`, translate it with a tool like Poedit, and run `python build.py`.

## License

GNU General Public License, version 2. See [COPYING.txt](COPYING.txt).
