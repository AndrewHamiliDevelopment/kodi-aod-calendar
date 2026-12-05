# On-device spike results

Environment: LibreELEC 12.2.1, Kodi 21.3 (Omega), x86_64, skin.estuary, 1920x1080. Add-on dir `/storage/.kodi/addons/service.alarmclock`, data dir `/storage/.kodi/userdata/addon_data/service.alarmclock`, log `/storage/.kodi/temp/kodi.log`.
**Warning: never use the JSON-RPC TCP port 9090 for scripted tests (it crashed Kodi once; see "INCIDENT and rules for driving this Kodi" below). Use HTTP JSON-RPC on `http://localhost:8080/jsonrpc` from the box instead (Basic auth, `Connection: close`).**
Remote access: SSH as root with a key; Kodi TCP JSON-RPC on `localhost:9090` needs no credentials from the box itself (HTTP on 8080 requires a login; use it, not 9090, for anything scripted). Screenshot folder (`debug.screenshotpath`) is already `/storage/screenshots/`.
Throwaway spike add-on and analysis scripts: `service.alarmclock/tools/spikes/` (excluded from the zip).

## Deploy loop (no Kodi restart needed)

1. `tar` the add-on (excluding `tests/`, `tools/`, caches) and unpack it over SSH into the add-ons dir.
1a. **Run `sync` on the box right after replacing the add-on folder** (before anything else, and before any reboot or power cut). A hard reset
    during the 1.2.0 install left the freshly copied files at 0 bytes: the data was still in the page cache, never flushed to disk.
2. `kodi-send --action="UpdateLocalAddons"` makes Kodi register a new folder (first install only).
3. `Addons.SetAddonEnabled {"addonid": "service.alarmclock", "enabled": true}` over JSON-RPC (first install only).
4. For code changes to a running service: disable then enable the add-on over JSON-RPC.
   - Upgrade note: from the version with the upgrade-lifecycle fix on, an open AOD window closes itself about two seconds after the add-on is disabled (it probes `xbmcaddon.Addon()` every tick), and a restarted service keeps the `aod_open` flag while a window is beating (no second window stacks). The old window of 1.1.0 and earlier has neither behaviour: when upgrading FROM 1.1.0 (or older) close it manually (`Input.Back` over HTTP JSON-RPC) and reopen it afterwards, or a second window can stack on it; expect the `Unknown addon id` traceback lines from it in the log.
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

## Task 8 milestone: alarm ring, dismiss, snooze on the device (2026-11-13) - PASS

Setup: bootstrap alarm armed with the flag file `<addon_data>/bootstrap_alarm` (quiet ramp 5 -> 25 over 20 s), a 90 s test tone playing at volume 15 as "the user's music". Driven over HTTP JSON-RPC from the box (see the rules below).

Cycle A (dismiss via `Addons.ExecuteAddon service.alarmclock ["dismiss"]`, i.e. the builtin `NotifyAll` path from a script):
- The alarm rang at the armed minute; the tone stopped and the alarm played alone; volume was 5 at the first sample and ramped +1 per second to 25.
- The notification toast "Alarm / Bootstrap alarm" was visible in a screenshot (Dialog notification works), with `default_alarm.wav` shown as playing.
- Dismiss restored volume 15 immediately and resumed the tone at 4.5 s, exactly the position before the ring. Log: `restore: snapshot volume=15 ... resume_media=True`, `restore verify 0: wanted volume=15 got volume=15`.

Cycle B (snooze via `JSONRPC.NotifyAll {"sender": "service.alarmclock", "message": "command", "data": {"cmd": "snooze"}}`):
- The alarm stopped, volume went back to 15, nothing was resumed (`resume_media=False`), players empty afterwards.

Findings made on the device, all fixed in commit `5d6e7dc`:
- **`deactivatescreensaver` is not a Kodi builtin.** The Kodi 21 binary only has `activatescreensaver`, `resetscreensaver` and `wakeup`; the unknown builtin never raised. `wake_screen` now runs `WakeUp`.
- **First version restored the volume AFTER resuming media and it stayed at the alarm's 25.** Cause not isolated; restoring volume and mute BEFORE the media resume (plus a read-back verification with up to 3 retries and INFO logging) fixed it on the device. The verify read matched on the first try in both cycles.
- The builtin `NotifyAll(...)` sent from a script (`ipc.send_command`) is received by the service's `onNotification`, and `JSONRPC.NotifyAll` is parsed too (the tolerant `parse_notification` handles both).

Not verified: video playback (the library on this box is empty), PVR/plugin items, the screensaver actually waking (the `WakeUp` builtin ran without an error), which thread Kodi delivers `onPlayBackEnded`/`onPlayBackError` on, `RealKodi.play_sfx`/`stop_sfx`, and the missing-custom-sound stale-event case.

### INCIDENT and rules for driving this Kodi (read before any device test)
On 2026-11-13 16:39:48 Kodi segfaulted in `JSONRPC::CTCPServer::Announce` (crash log `/storage/.kodi/temp/kodi_crashlog_20261113163948.log`). My probe scripts opened a new JSON-RPC TCP connection (port 9090) for every call and never closed it; a volume change broadcasts an announcement to every connected client, which hit the stale connections. systemd restarted Kodi within seconds and the user's TV session was lost.
- **Never use the JSON-RPC TCP port (9090) for scripted tests.** Use HTTP JSON-RPC (`http://localhost:8080/jsonrpc`, Basic auth, `Connection: close`) from the box over SSH: HTTP has no persistent clients to announce to.
- Check `Player.GetActivePlayers` first and never stop the user's playback without their explicit go-ahead; record the volume before and restore it afterwards (it was 77, not 100).
- The service must never leave the bootstrap flag file behind: the bootstrap alarm would ring after every Kodi restart (the flag lives at `<addon_data>/bootstrap_alarm`; Task 11 removes the whole mechanism).

## Task 11 milestone: real config store, hot reload and fallbacks on the device (2026-11-13) - PASS

Driven over HTTP JSON-RPC from the box; the TV was idle (confirmed first), volume recorded (100) and restored.
- Restarting the add-on on the Task 11 code logged `service started with 0 alarms` and created `config.json` with the defaults (`state.json` appears after the first minute tick).
- A hand-edited `config.json` (one alarm, custom sound id that does not exist) was picked up in 0.9 s: `config reloaded: 1 alarms`.
- Overwriting it with invalid JSON logged `config ... changed but is invalid, keeping the last good config: ...`; the alarm still rang at its minute from the last good copy.
- The alarm rang with the default sound (the missing custom sound fell back), ramped from 5, and a script-sent dismiss restored the pre-alarm volume (`restore verify 0: wanted volume=15 got volume=15`).
- `state.json` held `{"last_tick": "<iso>"}`.
- Afterwards `config.json` was rewritten as valid defaults with no alarms and the volume restored to 100.
Known gap, being fixed as a Task 11 follow-up: a `config.json` that is already invalid at Kodi boot runs on empty defaults (nothing rings); a `<config>.last_good` fallback plus an on-screen notice is being added.

## Task 12 milestone: AOD window shell, auto-open and settings on the device (2026-11-14) - PASS

Driven over HTTP JSON-RPC from the box; the TV was idle first, the user's volume (75) and screen (Videos) restored afterwards. Test media: a 90 s tone and a 60 s synthetic MJPEG AVI generated with Pillow (no use of the user's library).
- **Over playing audio** (`Addons.ExecuteAddon service.alarmclock ["aod"]`): the window opened (property `alarmclock.aod_open` became `true`, current window "- Delay" id 13003), the tone kept playing (same file, speed 1, position advancing), and `close_aod` via `JSONRPC.NotifyAll` closed it and returned to the Videos screen with the tone still playing.
- **Over video** (fullscreen video): the video kept playing underneath (speed 1, position advancing) and was not forced out of or into fullscreen; closing returned to the fullscreen video. A screenshot shows the AOD as a full-screen black layer with the placeholder label dimmed by the overlay (the dim sits above the content).
- **Auto-open** with `auto_open_idle_minutes` = 1 (settings.xml in addon_data, read fresh each tick): the window opened by itself 58 s after the last input, closed itself within a few seconds when playback started (auto-opened windows yield), while a manually opened window stayed open during playback.
- The `Monitor.onNotification` path works inside the script process (`close_aod` command, list-wrapped or bare data); the service restart cleared the stale `aod_open` flag; no errors from this add-on in `kodi.log`.
- Window construction was done positionally (the `auto_opened` flag is set as an attribute); the keyword-through-`__new__` question was removed by that hedge, not tested.
- Labels without a `<font>` render with the skin default font; textures set from Python (`setImage` + `setColorDiffuse`) render as expected.
- Other add-ons on this box (`plugin.video.youtube`, `weather.multi`) log tracebacks unrelated to this add-on; the Spotify bridge (`librespot`) reacts to every playback start.
Not verified here: the effect of the 20 s `ResetScreensaver` calls on the actual screensaver (needs a long idle run), the burn-in shift visually (offset <= 8 px, covered by unit tests), and how the bold digits look at TV size (Tasks 13/16).

## Tasks 13-16 device check: analog, calendar, digital and custom modes (2026-11-14) - PASS

Deployed commit 653b484 as a clean `git archive` (the working tree was mid-Task 17). TV idle first (`Player.GetActivePlayers` empty), volume 90 recorded and restored, Home window restored; driven over HTTP JSON-RPC from the box with config edits plus a `config_changed` NotifyAll; screenshots pulled over SSH and deleted from the box afterwards.
- Cases run with zero add-on errors in the log: digital thin/regular/bold at xl (24h), bold xl 12h with seconds, regular m with seconds and a custom colour, thin s 12h; custom templates clock, clock_date, image_clock, ascii_clock, split, corner (all with no media chosen, so only the clock draws); analog; calendar Monday-first and Sunday-first with week numbers; one hand-written freeform set (green seconds clock plus a text layer at opacity 0.6).
- Digit sprites render crisply at TV size in all three styles; bold is legible. Colour tint and opacity (AARRGGBB alpha) work. The 12h AM/PM label sits right of the digits and inside the safe area. Modes hot-swapped in place on `config_changed` without closing the window.
- Dim (0.6) applies once in digital/custom (renderer overlay) and once in analog/calendar (XML 9004): text reads about 40% grey, as intended.
- Analog at 12:13: hour hand just past 12, minute hand at 78 degrees (13 min), second hand moving. Calendar Nov 2026 (Monday-first): 1 Nov on Sunday, ISO weeks 44-49, today highlighted, 30 Nov on the 6th row.
- Seconds tick in digital mode changes only the trailing digit glyphs (diff of two screenshots 1 s apart is confined to the last digits).
- Not yet verified: alarm markers and the next-alarm line with real alarms, the negative-end second-hand glide across the 0/360 wrap, a long-run `ResetScreensaver` cadence, per-tick CPU, images/ASCII art media (needs Task 20 uploads).

## Task 17 device check: ringing UI, retry-open, keys (2026-11-17) - PASS (after one fix)

Deployed 4232c20 as a clean `git archive`. TV idle first (no players, Videos window, volume 97 recorded and restored). Three one-minute alarms (volume 5 to 12 over 20 s) in digital, analog and calendar mode, keys sent through HTTP JSON-RPC only once `alarmclock.aod_open` was true.
- **Defect found with 16a9a5c and fixed in 4232c20:** with the AOD closed, the service launched the AOD script in the same instant the alarm sound's busy dialog was up; Kodi logged `Activate of window '13001' refused because there are active modal dialogs`, the script ended and nothing retried (no ringing UI at all, 3 of 3 rings). With `RingingOpener` the log shows the refusal at +0.09 s, `retrying to open the AOD ... (attempt 1)` at +2 s, and the window opened.
- Ringing UI (RINGING, alarm label, Snooze and Dismiss buttons) is fully visible and undimmed in digital and analog mode (the clock is hidden while ringing in digital/custom; analog/calendar content is covered by the panel). The calendar ring was handled the same way (key results below). The Kodi toast "Alarm / T17 test" shows on top.
- OK (no button focused) snoozed per `ringing_ok_action`: sound stopped, volume back to 97, window stayed open, the clock showed "Snoozed until 09:19", and the alarm rang again one minute later. Back dismissed (`ringing_back_action`) with volume restored to 97 and nothing playing. Stop (analog) and Back (calendar) dismissed too. Restore logs show `wanted volume=97 got volume=97` every time.
- The alarm-opened window stayed open after dismiss because nothing was playing to resume (spec: it closes itself only when media resumes). The test closed it afterwards; the previous window (Videos) and volume were restored; the screenshots were deleted from the box.
- Not verified: auto-close after dismiss when media resumes (needs playback, not touched); whether OK follows the focused button when a button has focus (no button was focused: the buttons show no focus highlight, only a text colour change); the "Test on TV" path (Task 19).

## Task 21 milestone: web server on the device (2026-11-17) - PASS

Deployed 4e73542 as a clean `git archive` while a video was playing fullscreen (the user explicitly allowed interrupting playback; nothing needed to be stopped: restarting the add-on and opening the AOD left the video playing, volume 97 unchanged). Driven from the box itself over HTTP with the generated password (never printed or logged), then probed once from the sandbox at <LAN host> (a private LAN address).
- Add-on restart: password generated and stored in `settings.xml`, `web UI listening: http://<ip>:8099/`, URL logged without the password.
- Auth: `GET /` 200 (placeholder page), `GET /api/state` without or with a wrong Bearer 401 (one `failed authentication` line logged, no secrets); the sandbox on <LAN host> got the same 200/401. The non-LAN 403 could not be exercised from a LAN host (unit-tested only).
- API: state (no password in the body, `playing: true`), alarm create 201, invalid alarm 422, PUT missing fields 422, list, sound upload 201 (the bundled default wav), spoofed content 422, bad extension 422, Range GET 206 with `Content-Range: bytes 0-99/458684`, test-endpoint unknown id 404, snooze while idle 409.
- Live display change: with the AOD open over the video, `PUT /api/aod` changing the digital clock to bold orange (#FF8800) was applied in place within 3 s (screenshot checked); the stored config was restored afterwards, the test alarm and sound deleted, the AOD closed, the video still playing.
- Found: the "password generated" toast is longer than Kodi's toast width and scrolls, so only part of "...Find it under My add-ons > Services..." is visible in a screenshot. Shorten the text (follow-up).
- Not verified: the Kodi settings dialog rendering of the new settings, a spurious `onSettingsChanged`, long-run behaviour, and the non-LAN 403 on a real network.

## Task 24b device check: AOD during music with now-playing and cover art (2026-11-18) - PASS (partial)

Deployed 513444b-era code (HEAD of that moment) as a clean `git archive`; the TV was idle (no players, AOD on screen); volume 83 recorded and restored. A 40 s quiet tone WAV tagged with an ID3 title (containing `[B]x[/B]` markup), artist, album and an embedded JPEG cover (made with mutagen/Pillow in a scratch dir, copied to `/storage/music_test/`, played through Kodi's own player at volume 15 with repeat-one; the user's media was not touched); settings changed through `PUT /api/music` over the real service.
- Kodi info labels on 21.3 for that file: `MusicPlayer.Title/Artist/Album` return the tags verbatim (markup included); `MusicPlayer.Cover` and `Player.Art(thumb)` both return `image://music@%2fstorage%2fmusic_test%2ftagged.wav/` (an image:// URL, accepted by `ControlImage.setImage`; the embedded cover renders). No skin default icon appeared for a tagged file (an untagged file was not tested).
- With the flag on and music playing, the AOD opened by itself (the user's `auto_open_idle_minutes` = 1 was already set) and stayed; the bottom-left band shows the real cover (80x80), the title (clipped with an ellipsis at the 24-character limit, the `[B]` markup neutralised) and "Artist - Album"; the clock keeps its seconds counting (default seconds on). Band verified in digital, analog and calendar modes (no overlap with the dial or the calendar grid), dimmed like the rest, and shifted with the burn-in offset.
- Sub-toggles apply live within about 4 s: cover off hides the image and the text stays; now-playing off keeps only the cover. Flag off while the AOD was auto-opened and music plays: the window yielded and closed (rule 4 as before) with the music still playing.
- A manual launch (`Addons.ExecuteAddon`) 3 s after starting playback produced no window (Kodi refused activation while the player's busy dialog was up); the idle auto-opener retried later and succeeded. Only the ringing path retries immediately; a manual launch during a player start can be refused (harmless, user retries).
- Not verified: screensaver hold during music (the screensaver never started within the test), video start closing an auto-opened AOD with the flag on, an alarm firing during music, an untagged file's cover label, PVR radio.

## Task 24c spike: one add-on as service plus screensaver on Kodi 21.3 (2026-11-18) - FEASIBLE

A throwaway add-on `service.spike.dual` declaring BOTH `xbmc.service` and `xbmc.ui.screensaver` (python libraries) was installed on the box and removed afterwards.
- Kodi listed it under both `Addons.GetAddons` types (`xbmc.service` and `xbmc.ui.screensaver`; the screensaver list grew from 2 builtin ones to 3); the service started normally.
- With `screensaver.mode` temporarily set to it (original `screensaver.xbmc.builtin.dim`, restored and verified) and `GUI.ActivateScreensaver`, its screensaver entry script executed (`System.ScreenSaverActive` true) and `Input.Back` woke it. So a thin screensaver entry that opens the AOD window is possible; the open question left for Task 24c proper is how the AOD window behaves when started from the screensaver context (Kodi tears the screensaver down on input; a WindowXML may need to be a dialog, and the wake/close hand-off must be tested). Nothing from the spike remains on the box.

## Task 24c device check: the AOD as Kodi's screensaver (2026-11-18) - PASS

Deployed a878ab6 (clean `git archive`); TV idle; `screensaver.mode` temporarily switched to `service.alarmclock` (original `screensaver.xbmc.builtin.dim`, restored and verified); volume 83 restored.
- The add-on appears in the screensaver list next to the two builtin ones (needs `UpdateLocalAddons` and an add-on restart after the manifest change).
- `GUI.ActivateScreensaver`: the screensaver script started (`screensaver script started`), `System.ScreenSaverActive` true, the AOD window was up (window id of the AOD, `aod_open` true). `Input.Back` woke it: screensaver inactive, the AOD closed, flag cleared, back on Videos (log: `screensaver: the AOD window ended`).
- An alarm ringing while the screensaver AOD was up (test alarm at volume 5-12, 20 s ramp): Kodi's screensaver was deactivated by the alarm's wake, the window stayed up and showed the RINGING panel with Snooze and Dismiss (screenshot checked), the alarm sound played; dismissing via the API closed the window and cleared `aod_open`/`ringing`; the test alarm was deleted. No ResetScreensaver is sent by a screensaver-started window.
- A screenshot taken while the screensaver itself was active was not produced (`Input.ExecuteAction screenshot` saved nothing then), so the idle picture was verified by state (window, flags, log), not by image: the user should confirm by eye.
- Noted: an `Unknown addon id` traceback appears while the add-on is disabled/re-enabled during a deploy (the running window script cannot read settings in between); harmless test artefact.

## Task 26 device check: the packaged 1.0.0 zip, README smoke checklist (2026-11-20) - PASS

Built `service.alarmclock-1.0.0.zip` (133 files, 1.0 MB, byte-identical on a second build, kodi-addon-checker omega: no errors, 44 advisory warnings: xbmc.python 3.0.1 suggestion, entry-point size, non-whitelisted web .js files). The unpacked zip replaced the add-on folder on the box (add-on disabled, folder removed, zip contents extracted, `UpdateLocalAddons`, re-enabled), the way Kodi's "Install from zip" does; the Kodi dialog itself was not exercised. TV idle; volume restored.
- Kodi reports version 1.0.0; the service started and the web UI listened on 8099 (README items 1-2); the web password hash, the alarm list (0) and the sounds directory were unchanged after the upgrade (item 5).
- A test alarm fired through the API: ringing, the AOD opened by the alarm, the sound played; dismiss restored the pre-alarm volume (15) and playback state (`restore verify ... got volume=15`); the test alarm was deleted (item 3). The AOD also opens by `RunScript` (item 4).
- While the add-on is disabled during the swap, the still-running service and window processes log `auto-open check failed` and `cannot read the music settings` tracebacks (Unknown addon id): harmless, upgrade-time only.
- Not exercised: the rollback to an older zip (only 1.0.0 exists yet), the Kodi "Install from zip" dialog.

## Settings dialog finding (2026-11-20)

Kodi drops string settings with an empty default unless allowempty is true; symptom: field missing in the dialog and thousands of CSettingString errors in kodi.log (`error reading the default value of "web_ui_password"`); found on the device after the settings screen was opened; the unit tests cannot detect this (kodistubs), so settings.xml is checked structurally by a test (`tests/test_settings.py`). Fix: `<constraints><allowempty>true</allowempty></constraints>` on `web_ui_password` and `web_ui_allowed_hosts`.

## Final build smoke check on the device (2026-11-20) - PASS

Deployed `dist/service.alarmclock-1.0.0.zip` (sha256 7be74752..., 135 files, built from b96d6dc) over the existing install the way Kodi's zip installer does (add-on disabled, folder replaced, `UpdateLocalAddons`, re-enabled). TV idle; volume 77 restored.
- Version 1.0.0; the service started and the web UI listened; the web password hash and the user's existing alarm (1) and the sounds directory were unchanged after the swap.
- Kodi logged 0 `CSettingString` / `unable to read setting` errors after the swap (the allowempty settings fix works).
- A test alarm fired through the API: ringing, the AOD opened by the alarm, sound played; dismiss restored the pre-alarm volume (`restore verify ... got volume=15`); the test alarm was deleted. The AOD also opened by `RunScript`.
- Not yet run: the device-matrix hardening scenarios (crash during an alarm, restart while snoozed, truncated sound, suspend, 24 h idle).
