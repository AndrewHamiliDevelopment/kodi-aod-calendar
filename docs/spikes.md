# On-device spike results

Environment: LibreELEC 12.2.1, Kodi 21.3 (Omega), x86_64, skin.estuary, 1920x1080. Add-on dir `/storage/.kodi/addons/service.alarmclock`, data dir `/storage/.kodi/userdata/addon_data/service.alarmclock`, log `/storage/.kodi/temp/kodi.log`.
Remote access: SSH as root with a key; Kodi TCP JSON-RPC on `localhost:9090` needs no credentials from the box itself (HTTP on 8080 requires a login). Screenshot folder (`debug.screenshotpath`) is already `/storage/screenshots/`.
Throwaway spike add-on and analysis scripts: `service.alarmclock/tools/spikes/` (excluded from the zip).

## Deploy loop (no Kodi restart needed)

1. `tar` the add-on (excluding `tests/`, `tools/`, caches) and unpack it over SSH into the add-ons dir.
2. `kodi-send --action="UpdateLocalAddons"` makes Kodi register a new folder (first install only).
3. `Addons.SetAddonEnabled {"addonid": "service.alarmclock", "enabled": true}` over JSON-RPC (first install only).
4. For code changes to a running service: disable then enable the add-on over JSON-RPC.
5. `Addons.ExecuteAddon {"addonid", "params": [...]}` runs the script; `params` arrive as `sys.argv[1:]`.
6. `Input.ExecuteAction {"action": "screenshot"}` writes `screenshotNNNNN.png` (1920x1080) to the screenshot folder; pull with `ssh ... 'tar -cf - ...'`.

## Step 1: skeleton starts (2026-11-13) - PASS

- `Addons.GetAddonDetails` reported `service.alarmclock` v0.1.0, type `xbmc.service`, after `UpdateLocalAddons`.
- After enabling: `[service.alarmclock] service started` in the log; `Addons.ExecuteAddon` ran `default.py` (`script started argv=[]`). No tracebacks from the add-on.

## Spike A: dynamic rotation - PASS

- `control.setAnimations([("conditional", "effect=rotate start=D end=D center=auto time=0 condition=true")])` re-applied on every call: five consecutive angles each took effect (measured from screenshots; image drawn pointing up, 1080x1080, placed so its centre is the screen centre).
- It pivots around the control's centre (`center=auto`), as the spec assumed.
- **Direction: Kodi rotates COUNTER-clockwise.** Set 0, 90, 180, 270, 45 measured 0, 270.3, 180.3, 90.0, 315.1 degrees clockwise. So for a clockwise hand angle `theta`, pass `D = (360 - theta) % 360`.
- Not measured: CPU cost per tick (Task 13 step 5 does that).

## Spike B: add-on Font.xml - FAIL (fallback needed)

- A `Font.xml` in `resources/skins/Default/1080i/` defining 200 px and 480 px fonts was NOT loaded: the labels using `spike_xl`, `spike_xxl` and a non-existent font name all rendered identically at the skin default (text height 21 px). No warning is logged.
- The active skin's largest font is `font_clock` (Roboto-Thin, 70 px), then `font60`, `font_MainMenu` (60), `font52_title` (52). Font names belong to the skin, so they differ on other skins; an unknown name falls back to the default font.
- Consequence: clock digits at the planned sizes (120 to 480 px) cannot come from fonts. Use digit-image sprites (the spec's fallback). Small text (date, next alarm) can use skin font names with graceful fallback.

## Spike C: coexistence and takeover - PASS for audio (video not tested)

With a 90 s test tone playing (volume lowered to 15 for the test and restored to 100):
- Opening a `WindowXML` over playing audio left the player untouched: same item, one player, speed 1, time kept advancing, no fullscreen switch (`GUI.GetProperties` showed Home, then `System(13000)` while our window was open, then Home).
- The window shows as a full-screen black layer with its controls on top (no video underneath for audio).
- A `WindowXML` subclass with an extra keyword argument works: `SpikeWindow("x.xml", path, "Default", "1080i", mode="rotate")` with `__init__(self, *args, **kwargs)`.
- Takeover: `Player.Open {"item": {"file": alarm}}` while music was paused replaced it cleanly: exactly one player, item = the alarm.
- Restore: `Player.Stop`, then `Player.Open {"item": {"file": music}}`; wait until `Player.GetActivePlayers` is non-empty (about 1 s) before `Player.Seek {"playerid", "value": {"time": {"hours", "minutes", "seconds", "milliseconds"}}}`; then `Player.PlayPause {"playerid", "play": false}` re-paused it (`{"speed": 0}`). Final position drift was 0.4 s. The `Player.Seek` reply reports a stale position, so verify with `Player.GetProperties`.
- Not tested: video, PVR live TV, `plugin://` items (no video file available without touching your library). Repeat the "window over playing video never forces fullscreen" check with a real video in Task 12 step 5.

## Spike D: time and date format tokens - mostly resolved

`XBMC.GetInfoLabels` with `System.Date(fmt)` / `System.Time(fmt)`:
- **Date tokens** (case matters): `DDDD`/`DDD` full weekday ("Friday"); `dddd`/`ddd` short weekday ("Fri"); `d`/`dd`/`D`/`DD` day number; `MMMM`/`MMM` full month ("November"); `mmmm`/`mmm` short month ("Nov"); `M`/`MM`/`m`/`mm` month number; `yyyy`/`YYYY` four-digit year; `yy`/`YY` two-digit year. Spaces, `-`, `/` and `.` are fine as separators; **a comma anywhere makes Kodi ignore the whole format and return its default long date** (`Friday, November 13, 2026`). Leading-zero behavior of `d` vs `dd` could not be checked on the 13th.
- **Time tokens:** `System.Time(...)` accepted `HH:mm`, `hh:mm`, `h:mm:ss` etc. but the 12/24-hour result follows the regional setting (`locale.use24hourclock` is `24hours` here), `xx` (AM/PM) only appeared with `h:mm:ss xx` / `H:mm:ss xx`, and unrecognised formats silently fall back to the regional default. The probe ran at 12:2x, where 12h and 24h look identical, so 12h/24h could not be separated.
- **Localized names** are available from Python: `xbmc.getLocalizedString(n)` for n = 11-17 (Monday..Sunday), 41-47 (Mon..Sun), 21-32 (January..December), 51-62 (Jan..Dec). `$LOCALIZE[n]` is NOT expanded by `XBMC.GetInfoLabels`.
- Decision: build time and date text in Python (deterministic 12h/24h, no comma problem). Use `System.Date(<single token>)` or `getLocalizedString` only to obtain localized names.
