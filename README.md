# Alarm Clock and Always-On Display for Kodi

Copyright the add-on's authors. Licensed under GPL-2.0-or-later: you may use, change and share it under the terms of the GNU General
Public License, version 2 or (at your option) any later version. `service.alarmclock/LICENSE.txt` holds the GPL-2.0 text; its
section 9 is the "or any later version" grant. The file ships inside the add-on zip.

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

   It writes `dist/service.alarmclock-<version>.zip` (for example `dist/service.alarmclock-1.2.3.zip`) and prints its path, size and file count.
   It never overwrites an existing zip, so older versions stay in `dist/`.
2. Copy the zip to the box (or to a USB stick or a network share Kodi can see).
3. In Kodi: Settings > Add-ons > Install from zip file, pick the zip. If Kodi asks, allow installing from unknown sources
   (Settings > System > Add-ons > Unknown sources).
4. The add-on starts as a service as soon as it is installed.

## First start

- The web password is generated on first start and shown in the add-on settings (Settings > Add-ons > My add-ons > Services >
  Alarm Clock and Always-On Display > Configure > Web UI). You can replace it with your own.
- Open the web UI from any computer or phone on the same network: `http://<kodi-ip>:8099/` (the exact address is also written to
  `kodi.log`, see "web UI listening" below).
- Open the clock on the TV with Programs > Add-ons > Alarm Clock and Always-On Display, or use it as the screensaver (below).

## Upgrade

Upgrading from 1.0.0 migrates the config to version 2 automatically; your settings and alarms are kept.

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

- Only clients with a private, loopback, link-local or IPv6 unique-local address are served. The server listens on all
  interfaces, but connections from outside the home network (non-private addresses) are dropped without a reply.
- Every API request except `POST /api/login` needs the password (`Authorization: Bearer <password>`, or the session cookie you get by signing in; the web UI
  will not start without a password). The page shell (`index.html`, the JavaScript and CSS) and the bundled built-in images
  (`/builtin/*.png`) are public: they hold no data of yours.
- A Host check stops other web sites from reaching the box through your browser (DNS rebinding): you can use the box's IP address,
  `localhost` or its own hostname. If you reach it by another name (for example `libreelec.lan`), add that name in the add-on
  setting "Extra host names for the web UI", separated by commas. Any other name is refused.

### Security notes

- **Plain HTTP on the LAN, no TLS.** Anyone who can watch your network traffic can read the password and the data.
- **Session cookie.** The web UI signs you in with a cookie named `alarmclock_session` (random, kept in memory only, valid for 12 hours,
  lost when the add-on restarts). It is `HttpOnly` and `SameSite=Strict` but has no `Secure` flag (that needs HTTPS), and cookies are
  not scoped to a port: browsers also send it to other web servers on the same IP address, such as Kodi's own web interface.
- **The password is stored as plain text** in `userdata/addon_data/service.alarmclock/settings.xml`. Other add-ons can read it and, on
  LibreELEC, so can anyone who can reach the Userdata Samba share. Use a password that you use nowhere else (the add-on warns about
  one shorter than 8 characters).
- **Rate limits.** Failed login and Bearer attempts are limited per client address (5 failures per minute) and for all clients together
  (30 per minute); then the answer is 429 until the minute is over. A valid session keeps working.
- **Host header.** Requests are refused (HTTP 421) unless the Host header is an IP address, `localhost`, the box's own hostname (with
  or without `.local`) or a name you listed in the `web_ui_allowed_hosts` setting.
- **Request types and limits.** JSON API bodies must be sent as `application/json` (415 otherwise). Uploads are limited per file
  (images 5 MB, sounds 20 MB) and in total (images 50 MB, sounds 100 MB, 413 `quota_exceeded`); when the device's storage is full the
  answer is 507 `storage_full`.
- **Labels on the TV.** `[` and `]` in alarm labels and custom texts are shown as `(` and `)`, so a text cannot inject Kodi label markup.

## Crash and suspend behaviour

- If Kodi crashes or the service stops while an alarm rings, the service restores the volume and mute state from before the alarm at the
  next start and stops a leftover alarm sound; a snooze that was running and is still inside the grace window is re-armed.
- A snooze fires on whichever of the wall clock or the monotonic clock is due first, so a suspend of the box does not delay it.
  Auto-stop follows the monotonic clock only, so a clock correction (NTP, daylight saving) never silences a ringing alarm early;
  after a suspend it simply ends late. An alarm that falls due while another one is snoozed or ringing waits and rings when that one ends.

## Alarms need Kodi awake

An alarm can only ring while Kodi is running and the box is awake. Disable system sleep, suspend and hibernate on the machine (on
LibreELEC: Settings > LibreELEC > System or the power settings of your hardware), and do not use Kodi's shutdown timers. The
screen is woken automatically when an alarm rings; with `cec_wake` on it also asks the TV to switch input over HDMI-CEC.

## Using the clock

- **Open it:** Programs > Add-ons > Alarm Clock and Always-On Display (it runs the add-on script, which opens the clock), or bind a key to `RunScript(service.alarmclock)`.
- **Screensaver:** choose the add-on under Settings > Interface > Screensaver > Screensaver mode. Any key press leaves it.
- **Idle auto-open:** set "Open the clock after this many idle minutes" (0 = never). It opens only when nothing is playing (with the music mode on, audio does not count) and nobody
  has used the device for that long. With the add-on chosen as the screensaver you can leave it at 0.
- **While an alarm rings:** OK snoozes and Back or Stop dismisses (both can be swapped in the settings).
- **Calendar view on the remote:** with the Calendar display open as a program (not as the screensaver) and no alarm ringing, Right switches Day, Week, Month, Day
  and Left goes the other way; a small card names the new view for 2 seconds. The choice lasts until the clock closes and is never saved (the web UI's view is
  used the next time it opens, or at once if you save another one).
- **Music mode:** by default the clock does not open during music. Turn on "Keep the clock on screen while music plays" to let it
  open and stay while audio plays (it still closes when a video starts); it shows the song title, artist and optionally the cover
  art, and only reads what is playing. While the clock is open during audio it also holds the screensaver off.
- **Display modes** (digital, analog, calendar, custom with templates and layers), alarms, sounds and images are edited in the web UI.

## Calendar feeds

The calendar display shows the events of up to **8 iCal feeds** as colored pills, on a day timeline (the default), in a week view or in a month grid. A feed is any `.ics` link: a public
or "secret address" link from Google Calendar, an export from Nextcloud, Radicale, Outlook or iCloud (`webcal://` links work and
are stored as `https://`). Feeds are set up in the web UI (display settings, calendar) or through `PUT /api/aod`
(`aod.calendar.feeds`); the settings are not in the Kodi settings dialog.

| Feed field | Meaning |
|---|---|
| `name` | Label, 1 to 60 characters. |
| `url` | `http://`, `https://` or `webcal://`, up to 2048 characters. Addresses on your home network are fine. |
| `color` | `#RRGGBB` for the feed's events. Optional (a free palette color is picked); `#FFB000` is taken by the alarm markers. |
| `enabled` | Switch a feed off without deleting it (its events leave the display). |
| `poll_minutes` | How often the feed is downloaded: 15 to 1440 minutes, default 30. 15 is the floor; the server refuses anything lower. |

`aod.calendar.view` (`day`, `week` or `month`) picks the layout. Each feed is downloaded on its own schedule in the background, so a slow
or broken feed never holds up the others or the alarms. A feed that fails keeps showing its last good events and is retried after
1, 2, 4 ... minutes (never later than its own interval). Only the days from a month ago to about three months ahead are read; a
very large feed is capped at 5 MB and 5000 events. Repeating events (daily, weekly, monthly, yearly, with exceptions and moved
instances), all-day and multi-day events and time zones are understood; unusual repeat rules show only their first date.

In the web UI, open Display, choose the Calendar mode and scroll to **Calendars**:

- **View** is Day (today as a timeline, all-day events on top), Week (seven day columns starting on the weekday you choose,
  an all-day row, and a time grid with hour and half-hour lines; the live preview sketches it with sample events) or Month
  (a grid with up to three small pills per day and "+N" for more). **Week starts on**, **Show week numbers** and **Mark days
  that have an alarm** apply to the Month and Week views. **Show seconds** adds the seconds to the clock of this mode.
- Each calendar row has a name, the address, a colour (a sample pill shows how events will look, with black or white text,
  whichever reads better, also when the display is dimmed), an on/off switch, and how often it is checked (15 to 1440 minutes). The same colour on two calendars
  only gets a warning; the amber `#FFB000` is refused because it marks alarm days. Remove asks first.
- Under each row you see when it was last updated and how many events it has, when the next check is due, or what went wrong
  (for example `HTTP 404`). The page looks again every 30 seconds while it is open. **Refresh now** (one calendar) and
  **Refresh all** ask the clock to download right away; they need the calendar to be saved and turned on.
- Changes are part of the display draft: they show in the live preview (with clearly marked sample events, since the preview has
  no real ones) and on the TV preview, and only count after **Save**. **Discard** drops them.

Read the state and ask for an immediate refresh with the API (password as for every route, see "Security"):

```
curl -H "Authorization: Bearer $PW" http://<kodi-ip>:8099/api/calendar/status
curl -X POST -H "Authorization: Bearer $PW" http://<kodi-ip>:8099/api/calendar/refresh
curl -X POST -H "Authorization: Bearer $PW" http://<kodi-ip>:8099/api/calendar/feeds/<feed id>/refresh
```

`status` lists, per feed, `last_ok`, `last_error` (a short phrase such as `HTTP 404` or `timed out`), `event_count` and `next_poll`.

Privacy: the link of a private calendar contains a secret. It is stored as plain text in `config.json` (like the web password),
shown only to the signed-in web UI, and never written to `kodi.log`, to the status route or to the event cache: logs mention the
feed name and `https://host` only. The events themselves are kept in `userdata/addon_data/service.alarmclock/calendar_cache.json`
(readable by anything that can read that folder) so the clock has them straight after a reboot.

## Settings

Settings > Add-ons > My add-ons > Services > Alarm Clock and Always-On Display > Configure.

| Group | Setting | What it does |
|---|---|---|
| Web UI | Enable the web UI (`web_ui_enabled`) | Serves the editor and API to the LAN. |
| Web UI | Web UI port (`web_ui_port`) | Listening port, 1024 to 65535, default 8099. |
| Web UI | Web UI password (`web_ui_password`) | Generated on first start; replace it or clear it to generate a new one. Stored as plain text (see Security notes). |
| Web UI | Extra host names for the web UI (`web_ui_allowed_hosts`) | Extra names allowed in the Host check. |
| Alarm screen | While an alarm rings, the OK button (`ringing_ok_action`) | Snooze or dismiss. |
| Alarm screen | While an alarm rings, the Back and Stop buttons (`ringing_back_action`) | Snooze or dismiss. |
| Alarm screen | Also wake the TV over HDMI-CEC when an alarm rings (`cec_wake`) | Asks the TV to switch to this device. |
| Display | Open the clock after this many idle minutes (`auto_open_idle_minutes`) | Idle auto-open, 0 = never. |
| Music playback | Keep the clock on screen while music plays (`aod_during_music`) | Lets the clock open and stay during audio. |
| Music playback | Show the song title and artist (`music_show_now_playing`) | Now-playing text at the bottom left; a title or artist line too long for the band scrolls. |
| Music playback | Show the cover art (`music_show_cover_art`) | Cover image next to the title. |
| Troubleshooting | Write debug lines to the Kodi log (`debug_logging`) | Extra DEBUG detail in `kodi.log`; no passwords. |

## Troubleshooting

Look at `kodi.log` (on LibreELEC: `/storage/.kodi/temp/kodi.log`); the add-on's lines start with `[service.alarmclock]`:

```
grep "service.alarmclock" /storage/.kodi/temp/kodi.log | grep -E "service started|web UI listening|alarm ringing|restore verify"
```

- `service started with N alarms`: the service is up and loaded N alarms.
- `web UI listening: http://<ip>:<port>/` (or `web UI listening on port N` when the box's address is unknown): the web UI is reachable at that address.
- `alarm ringing: <label> (<id>)`: an alarm fired.
- `restore verify`: the volume and mute check after an alarm; it should show the values you wanted.
- Turn on "Write debug lines to the Kodi log" for more detail; turn it off again afterwards.
- No wake-up of the TV: turn on the CEC setting and check that Kodi's own CEC support works with your TV.
- The password field is missing from the settings dialog: look in `kodi.log` for `CSettingString` errors (`error reading the default value of "web_ui_password"`) and update to the latest zip; older builds declared the empty-default string settings without `allowempty`, so Kodi dropped them from the dialog.
- A calendar feed shows no events: open `GET /api/calendar/status`; `last_error` says why (`HTTP 403`/`404` usually means the link was
  reset or copied wrongly, `not an iCalendar feed` means the link opens a web page, `timed out` or `DNS lookup failed` is the
  network). In `kodi.log` look for `calendar feed '<name>' (https://<host>)`; the full link is never logged.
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

The dev server runs the real calendar poller with a stub downloader (no network): any feed URL answers with a generated calendar
around today. A host name containing `fail` answers HTTP 500, `notfound` HTTP 404, `bad` "not an iCalendar feed", `slow` takes 5 s;
`--calendar-fetch real` downloads the URLs for real.

Layout:

- `service.alarmclock/` is the add-on: `addon.xml`, `service.py`, `default.py`, `screensaver.py`, `resources/` (lib, web, media, skins,
  sounds, language, `settings.xml`), `changelog.txt`, `LICENSE.txt`, `icon.png`, `fanart.jpg`.
- `service.alarmclock/tests/` (pytest) and `web-tests/` (node) are not shipped; neither is `tools/`, which holds the asset generators
  (`generate_digits.py`, `generate_faces.py`, `generate_solids.py`, `generate_pill.py`, `generate_calendar_xml.py`, `generate_default_alarm.py`,
  `generate_store_assets.py`), `build_zip.py`, the dev server (`dev_server.py`) and `spikes/` (the on-device spike scripts and
  analysis helpers used while planning).
- `docs/` holds the spec (`SPEC.md`), the device notes (`spikes.md`) and the on-device test matrix (`device-matrix.md`).
- `dist/` is git-ignored build output.

To release: bump the version in `addon.xml`, add the matching entry at the top of `changelog.txt` (and the same text in `<news>`),
then run `python service.alarmclock/tools/build_zip.py`. The build refuses to run when the changelog has no entry for the version.

## Licensing

- Add-on code: GPL-2.0-or-later. `service.alarmclock/LICENSE.txt` contains the GPL-2.0 text; the "or any later version" grant is its
  section 9.
- Default alarm sound `default_alarm.wav`: CC0, original synthesis, reproducible with `tools/generate_default_alarm.py`.
- Dial faces, hands, digit sprites, the solid textures `resources/media/black.png` and `white.png` (generated by
  `tools/generate_solids.py`), icon and fanart: original artwork generated by this repository's scripts; it is part of the add-on and
  licensed under GPL-2.0-or-later like the rest.
- No third-party fonts or images are bundled. The full list is in `service.alarmclock/changelog.txt`.
