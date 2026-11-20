# On-device test matrix

A template for the hardening run (Task 25, step 5). Nothing in the scenario table has been run yet: every Result is `not run`
and gets filled in (pass, fail, partial, plus the date and the add-on commit) when the scenario is executed on the device.
The test box and the production box are the same device, so run it when nobody depends on the alarm.

Reference device for the earlier checks: LibreELEC 12.2.1, Kodi 21.3 (Omega), x86_64, skin.estuary, 1920x1080. Add one low-end
device if one is available.

## Rules for driving the device (from `docs/spikes.md`)

- Drive Kodi over HTTP JSON-RPC (`http://localhost:8080/jsonrpc`, Basic auth, `Connection: close`) from the box over SSH. Never
  use the JSON-RPC TCP port 9090 for scripted tests: stale connections crashed Kodi once (2026-11-13).
- Check `Player.GetActivePlayers` first and never stop the user's playback without their explicit go-ahead. Record the volume (and
  mute) before each scenario and restore it afterwards.
- Keep the test media in a scratch folder and delete screenshots and test alarms afterwards.
- Do not leave `cec_wake` or `debug_logging` switched on after a scenario unless the scenario says so.

## Already verified (summary of `docs/spikes.md`)

The evidence (commands, observations, what was not verified) is in `docs/spikes.md`; this table only says what was checked and when.
All of it ran on the reference device above.

| What | Date | Where recorded | Not verified at the time |
|------|------|----------------|--------------------------|
| Skeleton add-on starts as a service, script runs | 2026-11-13 | Step 1 | |
| Dynamic rotation (Spike A); add-on `Font.xml` not loaded, so digit sprites are used (Spike B); a window over playing audio leaves the player untouched, and a takeover and restore of paused music done with manual JSON-RPC calls, not through the add-on's alarm (Spike C); time and date format tokens, mostly resolved (Spike D) | spikes A to D (undated) | Spike A, B, C, D | Spike C: video, PVR live TV and `plugin://` items. Spike D: 12h against 24h could not be separated |
| Alarm ring, dismiss and snooze: the alarm plays alone, volume ramps 5 to 25, a playing tone is resumed at its position (4.5 s) and the volume restored on dismiss, snooze restores the volume and resumes nothing | 2026-11-13 | Task 8 | video, PVR and plugin items, the screensaver actually waking, `RealKodi.play_sfx`/`stop_sfx` |
| Config store: a hand-edited `config.json` is picked up in 0.9 s, invalid JSON keeps the last good config, and an alarm whose custom sound id does not exist rang with the default sound | 2026-11-13 | Task 11 | an already invalid config at Kodi boot (a known gap at the time) |
| AOD over playing audio and over fullscreen video (playback untouched, the window closes back to what was there), auto-open after idle, an auto-opened window closes when playback starts while a manually opened one stays | 2026-11-14 | Task 12 | the effect of the 20 s `ResetScreensaver` calls on the real screensaver |
| Digital (thin, regular, bold; 12h and 24h), analog, calendar and custom (templates with no media chosen, one freeform set) modes, dim, hot-swap on `config_changed` | 2026-11-14 | Tasks 13 to 16 (deployed 653b484) | alarm markers and the next-alarm line with real alarms, per-tick CPU, images and ASCII art media |
| Ringing UI in digital, analog and calendar mode, retry-open after a refused window, OK (snooze), Back and Stop (dismiss) keys, snooze re-ring one minute later, volume restore with nothing playing | 2026-11-17 | Task 17 | auto-close after dismiss when media resumes, OK with a focused button, the "Test on TV" path |
| Web server: add-on restart, auth (200 and 401, from the box and from a LAN host), API (state, alarm create and validation, sound upload and Range, an unknown test id, snooze while idle), a live display change applied in place with the AOD open over a playing video | 2026-11-17 | Task 21 | Kodi settings dialog rendering of the new settings, a spurious `onSettingsChanged`, long-run behaviour, the non-LAN 403 |
| Music band: now-playing text and cover art over music in digital, analog and calendar mode, sub-toggles applied live, flag off while auto-opened closes the window | 2026-11-18 | Task 24b | screensaver hold during music, video start closing an auto-opened AOD with the flag on, an alarm during music, an untagged file's cover, PVR radio |
| One add-on as service plus screensaver (spike) | 2026-11-18 | Task 24c spike | |
| The AOD as Kodi's screensaver, started with `GUI.ActivateScreensaver` and woken with `Input.Back`; an alarm ringing while it was up showed the RINGING panel with Snooze and Dismiss and was dismissed through the API | 2026-11-18 | Task 24c device check (a878ab6) | the idle picture by eye (no screenshot while the screensaver was active); verified by state, window and log only |

## Scenarios still to run

Result is one of `not run`, `pass`, `fail`, `partial`. Put the date, the add-on commit and anything surprising in Notes.

| # | Scenario | Steps | Expected result | Result | Notes |
|---|----------|-------|-----------------|--------|-------|
| 1 | Kodi asleep or suspended at alarm time | 1. Create an alarm a few minutes ahead and a `grace_minutes` of 5 (default). 2. Put the box to sleep or suspend it (or stop Kodi's process) past the alarm time. 3. Wake it more than `grace_minutes` after the alarm time. | The alarm does not ring. `kodi.log` has the skip and an INFO line `Missed alarm: <label> HH:MM`, and Kodi shows a "Missed alarm" notification. The next occurrence is still scheduled. Waking inside the grace window instead rings the alarm late. | not run | |
| 2 | Restart with a missed alarm | 1. Create an alarm a few minutes ahead. 2. Restart Kodi (or disable and enable the add-on) before the alarm time and bring it back after it: once inside the grace window, once outside. | Inside the window the alarm rings after start-up (the last tick is read from `state.json`). Outside it is skipped, logged and notified once, and is not retried. | not run | |
| 3 | Screensaver conflict | 1. Open the AOD by hand with no media playing. 2. Wait past Kodi's screensaver timeout. 3. Repeat with the add-on selected as the screensaver (Settings, Interface, Screensaver). 4. Repeat with an alarm ringing while Kodi's own screensaver is active. | A hand-opened or auto-opened AOD holds the screensaver off (`ResetScreensaver` about every 20 s) and releases it when it closes or playback starts. As the screensaver it never holds it off and closes when Kodi stops the script. A ring while the screensaver is active wakes the screen and shows the RINGING panel. | not run | On 2026-11-18 the add-on as screensaver was started with `GUI.ActivateScreensaver` (not by waiting for the timeout) and woken with Back, and an alarm rang while it was up; verified by state, not by image. Waiting for the real timeout is not recorded. |
| 4 | CEC wake | 1. Put the TV in standby (or switch it to another input) with `cec_wake` off. Fire a test alarm. 2. Turn `cec_wake` on in the add-on settings, put the TV in standby again, fire a test alarm. 3. Switch it off again. | Off: only `WakeUp` runs; the TV is not asked to switch and `kodi.log` has no `CEC` line from the add-on. On: `WakeUp` then `CECActivateSource`; `kodi.log` has one INFO line `[service.alarmclock] CEC: activate source requested` per ring (no debug logging needed); the TV powers on and switches to this input if the CEC setup supports it. The alarm rings either way, and a failing builtin is logged as an ERROR with a traceback (`CEC activate source failed`, once until it recovers), never raised. The change takes effect on the next alarm without a restart. | not run | |
| 5a | Media playing at fire time | 1. Start a local video or audio file (volume known). 2. Let a scheduled alarm fire, dismiss it. 3. Repeat with snooze, then dismiss. | The alarm sound plays alone, the AOD/ringing UI shows. Dismiss resumes the item at the position it had, volume and mute as before. Snooze restores volume and mute but does not resume media until dismiss. | not run | A playing audio tone was resumed at its position after dismiss on 2026-11-13 (Task 8); video was not tested. |
| 5b | Media paused at fire time | Pause the item, fire the alarm, dismiss. | The item is restored at the same position and is paused again. | not run | A paused-media restore appears in `docs/spikes.md` only in Spike C (undated), done with manual JSON-RPC calls, not through the add-on's alarm. |
| 5c | Live TV (PVR) at fire time | Watch a live channel, fire the alarm, dismiss. | The alarm sound plays; on dismiss the channel is restored (or, if it cannot be, the failure is logged and the alarm still ended cleanly). | not run | `docs/spikes.md` lists PVR live TV as not tested. |
| 5d | Plugin item at fire time | Play a `plugin://` stream, fire the alarm, dismiss. | The alarm rings; on dismiss the item is reopened if Kodi can; a failure is logged, nothing raises. | not run | `docs/spikes.md` lists `plugin://` items as not tested. |
| 6 | Volume and mute restore | 1. Set the volume to a known value, then mute. Fire an alarm with `override_mute` and `restore_volume` on. 2. Dismiss; repeat with snooze then dismiss. 3. Repeat with both flags off. | The ramp starts at the alarm's start volume and unmutes if `override_mute` is on. Dismiss and snooze put the old volume and mute back (the log shows `restore verify ... got volume=<old>`). With the flags off the alarm's volume and mute stay. | not run | Volume restore after the add-on's alarm was recorded with playing audio resumed (2026-11-13, Task 8) and with nothing playing (2026-11-17, Task 17). Mute restore and the flags-off case are not recorded. |
| 7 | Alarm sound deleted | Upload a custom sound, assign it to an alarm, delete the sound in the web UI (and, separately, delete the file on disk), fire the alarm. | The alarm rings with the default sound; the log has one WARNING naming the sound id. | not run | An alarm whose custom sound id did not exist rang with the default sound on 2026-11-13 (Task 11); the single WARNING is new. |
| 8 | Media deleted after being used by the AOD | Upload an image, use it in a custom layout, open the AOD, delete the image in the web UI. | The AOD keeps drawing the clock; the image layer disappears; the log has one warning for the id, not one per second. | not run | |
| 9 | Debug logging | Set `debug_logging` on, use the web UI, snooze and dismiss a test alarm, then switch it off. | On: lines `[service.alarmclock] DEBUG ...` (for example `DEBUG alarm snoozed until ...`, `DEBUG alarm idle`, `DEBUG http <ip>: ...`) appear in `kodi.log` at the normal log level within about 5 s of the change, with no need for Kodi's own debug mode. Off: none appear within about 5 s. No password in any line. | not run | |
| 10 | Long idle (24 h) | 1. Note the add-on's memory and CPU (e.g. `top`, `ps` for the Kodi process) at the start. 2. Leave the AOD open (and, separately, only the service running) for 24 h with an alarm in between. 3. Note both again. | Memory grows by no more than noise (record the numbers); CPU of the idle AOD stays low and flat; the 24 h alarm still fires on time and the log has no growing error stream. | not run | Per-tick CPU is listed as not measured in `docs/spikes.md` (Spike A, Tasks 13 to 16). |
| 11 | Android and Fire TV (best effort, not a v1 target) | Install the add-on, create an alarm, leave Kodi in the background and let the device idle. | Record whether the background service survives and the alarm fires. A failure is a known limit, not a v1 defect. | not run | Record the device and Android version. |

## Settings dialog finding (2026-11-20)

Kodi drops string settings with an empty default unless allowempty is true; symptom: field missing in the dialog and thousands of CSettingString errors in kodi.log (`error reading the default value of "web_ui_password"`); found on the device after the settings screen was opened; the unit tests cannot detect this (kodistubs), so settings.xml is checked structurally by a test (`tests/test_settings.py`). Fix: `<constraints><allowempty>true</allowempty></constraints>` on `web_ui_password` and `web_ui_allowed_hosts`.

## Status (2026-11-20)

The hardening matrix above was skipped at the user's request as too long. Every scenario remains `not run`. The packaged 1.0.0 build was smoke-tested on the device instead (see docs/spikes.md, "Final build smoke check").
