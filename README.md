# Alarm Clock and Always-On Display for Kodi

`service.alarmclock` turns a Kodi box into an always-on clock (digital, analog, calendar or a custom layout) with a full alarm clock:
repeats, snooze, a volume ramp and your own alarm sounds. Everything is set up from a web page on your home network. Normal
playback is never touched except when an alarm fires: the alarm takes over, then the previous playback is restored.

## Requirements

- Kodi 19 (Matrix) or newer with Python 3 add-ons, on a box that is not Android (Android and Fire TV may kill background
  services; they are not a target).
- Tested on LibreELEC with Kodi 21.3 (Omega).
- Kodi must be running and awake at alarm time: disable system sleep and suspend on the box (see "Alarms need Kodi awake" below).

## Install

1. Build the zip on a computer with Python 3.8 or newer:

   ```
   python service.alarmclock/tools/build_zip.py
   ```

   It writes `dist/service.alarmclock-<version>.zip` (for example `dist/service.alarmclock-1.0.0.zip`) and prints its path, size and file count.
   It never overwrites an existing zip, so older versions stay in `dist/`.
2. Copy the zip to the box (or to a USB stick or a network share Kodi can see).
3. In Kodi: Settings > Add-ons > Install from zip file, pick the zip. If Kodi asks, allow installing from unknown sources
   (Settings > System > Add-ons > Unknown sources).
4. The add-on starts as a service as soon as it is installed.

## First start

- The web password is generated on first start and shown in the add-on settings (Settings > Add-ons > My add-ons > Services >
  Alarm Clock and Always-On Display > Configure > Web UI). You can replace it with your own.
- Open the web UI from any computer or phone on the same network: `http://<kodi-ip>:8099/` (the exact address is also written to
  `kodi.log`, see "web server listening" below).
- Open the clock on the TV with Programs > Add-ons > Alarm Clock and Always-On Display, or use it as the screensaver (below).

## Upgrade

Build or obtain the newer zip and install it over the old one with Install from zip file. The add-on's data folder
(`addon_data/service.alarmclock`: alarms, uploaded sounds and images, the display settings and the web password) is kept, so nothing
needs to be set up again. Check the post-install smoke list below after an upgrade.

## Rollback

Every build is a separate file in `dist/` named with its version. To go back, install the previous zip
(`dist/service.alarmclock-<older version>.zip`) with Install from zip file. The data folder is kept in both directions. Keep the zips
you have used until the new version has proved itself.

## Security: plain HTTP, LAN only

The web UI and API are plain HTTP: there is no TLS, so the password and everything you upload travel unencrypted. Use it on a
network you trust and never forward the port to the internet.

- Only clients with a private, loopback or link-local address are served; any other client gets 403.
- Every request needs the password (token or password; the API refuses to start without one).
- A Host check stops other web sites from reaching the box through your browser (DNS rebinding): you can use the box's IP address,
  `localhost` or its own hostname. If you reach it by another name (for example `libreelec.lan`), add that name in the add-on
  setting "Extra host names for the web UI", separated by commas. Any other name is refused.

## Alarms need Kodi awake

An alarm can only ring while Kodi is running and the box is awake. Disable system sleep, suspend and hibernate on the machine (on
LibreELEC: Settings > LibreELEC > System or the power settings of your hardware), and do not use Kodi's shutdown timers. The
screen is woken automatically when an alarm rings; with `cec_wake` on it also asks the TV to switch input over HDMI-CEC.

## Using the clock

- **Open it:** Programs > Add-ons > Alarm Clock and Always-On Display (it runs the add-on script, which opens the clock), or bind a key to `RunScript(service.alarmclock)`.
- **Screensaver:** choose the add-on under Settings > Interface > Screensaver > Screensaver mode. Any key press leaves it.
- **Idle auto-open:** set "Open the clock after this many idle minutes" (0 = never). It opens only when nothing is playing and nobody
  has used the device for that long. With the add-on chosen as the screensaver you can leave it at 0.
- **While an alarm rings:** OK snoozes and Back or Stop dismisses (both can be swapped in the settings).
- **Music mode:** by default the clock does not open during music. Turn on "Keep the clock on screen while music plays" to let it
  open and stay while audio plays (it still closes when a video starts); it shows the song title, artist and optionally the cover
  art, and only reads what is playing.
- **Display modes** (digital, analog, calendar, custom with templates and layers), alarms, sounds and images are edited in the web UI.

## Settings

Settings > Add-ons > My add-ons > Services > Alarm Clock and Always-On Display > Configure.

| Group | Setting | What it does |
|---|---|---|
| Web UI | Enable the web UI (`web_ui_enabled`) | Serves the editor and API to the LAN. |
| Web UI | Web UI port (`web_ui_port`) | Listening port, 1024 to 65535, default 8099. |
| Web UI | Web UI password (`web_ui_password`) | Generated on first start; replace it or clear it to generate a new one. |
| Web UI | Extra host names for the web UI (`web_ui_allowed_hosts`) | Extra names allowed in the Host check. |
| Alarm screen | While an alarm rings, the OK button (`ringing_ok_action`) | Snooze or dismiss. |
| Alarm screen | While an alarm rings, the Back and Stop buttons (`ringing_back_action`) | Snooze or dismiss. |
| Alarm screen | Also wake the TV over HDMI-CEC when an alarm rings (`cec_wake`) | Asks the TV to switch to this device. |
| Display | Open the clock after this many idle minutes (`auto_open_idle_minutes`) | Idle auto-open, 0 = never. |
| Music playback | Keep the clock on screen while music plays (`aod_during_music`) | Lets the clock open and stay during audio. |
| Music playback | Show the song title and artist (`music_show_now_playing`) | Now-playing text at the bottom left. |
| Music playback | Show the cover art (`music_show_cover_art`) | Cover image next to the title. |
| Troubleshooting | Write debug lines to the Kodi log (`debug_logging`) | Extra DEBUG detail in `kodi.log`; no passwords. |

## Troubleshooting

Look at `kodi.log` (on LibreELEC: `/storage/.kodi/temp/kodi.log`); the add-on's lines start with `[service.alarmclock]`:

```
grep "service.alarmclock" /storage/.kodi/temp/kodi.log | grep -E "service started|web server listening|alarm ringing|restore verify"
```

- `service started with N alarms`: the service is up and loaded N alarms.
- `web server listening on <host>:<port>`: the web UI is reachable at that address.
- `alarm ringing: <label> (<id>)`: an alarm fired.
- `restore verify`: the volume and mute check after an alarm; it should show the values you wanted.
- Turn on "Write debug lines to the Kodi log" for more detail; turn it off again afterwards.
- No wake-up of the TV: turn on the CEC setting and check that Kodi's own CEC support works with your TV.
- Cannot open the web UI: check the port setting, that you use `http://` (not https), and the Host check above.

## Post-install smoke checklist

Run this after a first install and after every upgrade or rollback:

1. The `service started` line is in `kodi.log`.
2. The web UI is reachable and shows the next alarm.
3. A test alarm fires and the prior playback is restored.
4. The clock (AOD) opens.
5. After an upgrade, alarms, sounds and the password are unchanged.

## Development

Python 3.8-compatible code, no third-party runtime dependencies. Dev tools: `pytest`, `Kodistubs`, Pillow (see
`service.alarmclock/requirements-dev.txt`), Node 18+ for the browser-side tests.

```
python3 -m venv .venv && .venv/bin/pip install -r service.alarmclock/requirements-dev.txt
cd service.alarmclock && ../.venv/bin/python -m pytest
cd service.alarmclock && node --test web-tests/
```

The web UI and API can run on a computer with no Kodi (fake player, password `dev`):

```
cd service.alarmclock && ../.venv/bin/python tools/dev_server.py --seed
```

Layout:

- `service.alarmclock/` is the add-on: `addon.xml`, `service.py`, `default.py`, `screensaver.py`, `resources/` (lib, web, media, skins,
  sounds, language, `settings.xml`), `changelog.txt`, `icon.png`, `fanart.jpg`.
- `service.alarmclock/tests/` (pytest) and `web-tests/` (node) are not shipped; neither is `tools/`, which holds the asset generators
  (`generate_default_alarm.py`, `generate_digits.py`, `generate_faces.py`, `generate_store_assets.py`), the dev server and
  `build_zip.py`.
- `docs/` holds the spec (`SPEC.md`), the device notes (`spikes.md`) and the on-device test matrix (`device-matrix.md`).
- `dist/` is git-ignored build output.

To release: bump the version in `addon.xml`, add the matching entry at the top of `changelog.txt` (and the same text in `<news>`),
then run `python service.alarmclock/tools/build_zip.py`. The build refuses to run when the changelog has no entry for the version.

## Licensing

- Add-on code: GPL-2.0-or-later.
- Default alarm sound `default_alarm.wav`: CC0, original synthesis, reproducible with `tools/generate_default_alarm.py`.
- Dial faces, hands, digit sprites, icon and fanart: original artwork generated by this repository's scripts, under the add-on's license.
- No third-party fonts or images are bundled. The full list is in `service.alarmclock/changelog.txt`.
