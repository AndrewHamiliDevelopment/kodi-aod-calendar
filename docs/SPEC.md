# Kodi AOD + Alarm Add-on: Build Plan

*Consolidated plan, v2.1, 13 Nov 2026*

An add-on that turns a Kodi device into an always-on display (analog, digital, calendar, or custom) with a full alarm clock, configured from a web UI on your LAN.

---

## 1. Goals and non-goals

**Goals**

- Alarm clock service with repeats, snooze, volume ramp, and custom sounds (MP3 or WAV)
- AOD window with four modes: digital, analog, calendar + time, custom
- Web UI (desktop and phone) for alarms, sounds, and display customization with live preview
- **Never interferes with normal playback**, except when a scheduled alarm fires (see section 2)

**Non-goals for v1**

- Hardware brightness control (Kodi can't do it on most devices; dimming is a dark overlay)
- Streaming or add-on sources for alarm sounds (MP3 and WAV files only)
- Cloud sync, multi-device sync, accounts
- Official Kodi repo submission (private repo or zip install first)

---

## 2. Playback etiquette (hard rules)

The add-on must behave like a polite guest. Only a **scheduled alarm** (or a **test alarm** the user explicitly triggers) may touch the player.

| # | Rule |
|---|---|
| 1 | **Read-only by default.** Outside an active alarm, the add-on only *reads* player state (`Player.isPlaying`, `Player.GetActivePlayers`). It never starts, stops, pauses, seeks, skips, or changes repeat/shuffle. |
| 2 | **Single choke point.** All player and volume calls live in one module (`playback.py`). No other module may import `xbmc.Player` or call `Player.*` / `Application.SetVolume` over JSON-RPC. A unit test greps for violations. |
| 3 | **Every player call needs a reason.** `playback.py` entry points require `reason in {"scheduled", "test"}`; anything else raises. The web server, AOD window, and config code cannot reach the player. |
| 4 | **Showing the AOD never interrupts anything.** Audio and video that are already playing keep playing untouched while the AOD is displayed. The AOD auto-opens only when nothing is playing. If it was auto-opened and playback starts, it closes itself. If the user opened it manually while media plays, it stays, but never forces fullscreen video or visualization and never changes the playing item. |
| 5 | **No hostile screen control.** `InhibitScreensaver` is held only while the AOD window is open and idle, and released the moment it closes or playback starts. |
| 6 | **Alarms are the only exception, and they never mix.** When a scheduled alarm fires it takes over playback: whatever is playing is stopped, the alarm sound plays on its own, and the AOD opens in ringing state. The alarm is never played alongside other media. |
| 7 | **Leave things as found.** After dismiss or auto-stop, restore volume and mute state, then (if enabled) resume the previous media. |
| 8 | **Own repeat logic.** The alarm loops by replaying on `onPlayBackEnded`, so the add-on never changes Kodi's repeat setting. |
| 9 | **Test alarms are explicit.** Only an authenticated `POST .../test` or a button press on the add-on's own UI can fire one. |

### Behavior when media is playing and an alarm fires

There is one behavior and no per-alarm option: the alarm **takes over**. The playing media is stopped, the alarm plays alone through Kodi's player (MP3 or WAV), and the previous media is restored afterward if enabled. The add-on never plays the alarm over or alongside other media, and there is no mix or overlay mode.

**State snapshot** (taken just before the alarm takes over): media type, file or channel, playback position, paused flag, playlist position, volume, mute state.

**Restore** is best effort: local files resume at the saved position; live TV and streams resume live, not at the old position; `plugin://` items that need re-resolving may fail, in which case the add-on logs it and carries on without an error dialog.

---

## 3. Architecture

One add-on, three cooperating parts.

```
Kodi
 ├── service.py ──────────────┐   background, starts with Kodi
 │    ├── scheduler thread     │   evaluates alarms, fires them
 │    ├── HTTP server thread   │   REST API + static web UI
 │    └── playback.py          │   ONLY module allowed to touch the player
 ├── default.py (script) ──► AOD window (WindowXML)   launched by user or by service
 ├── screensaver.py ───────► the same window, as Kodi's screensaver (Settings > Interface > Screensaver)
 └── resources/web/ ──► browser on LAN ──► REST API
```

- **Service** is the single writer of config and the only owner of alarm state.
- **AOD window** reads config; live updates arrive through window properties and `NotifyAll`.
- **Web UI** talks only to the REST API.

### Repo layout

```
service.alarmclock/
├── addon.xml
├── service.py
├── default.py
├── screensaver.py
├── icon.png / fanart.jpg
├── changelog.txt
├── resources/
│   ├── settings.xml                # web UI on/off, port, password, grace window
│   ├── language/resource.language.en_gb/strings.po
│   ├── lib/
│   │   ├── config.py               # load/validate/save (atomic), migrations
│   │   ├── scheduler.py            # next-fire computation, snooze, repeats
│   │   ├── playback.py             # the only player/volume code
│   │   ├── sounds.py               # sound storage + validation
│   │   ├── server.py               # HTTP server + REST API
│   │   └── aod/
│   │       ├── window.py           # WindowXML controller
│   │       ├── modes_digital.py
│   │       ├── modes_analog.py
│   │       ├── modes_calendar.py
│   │       └── modes_custom.py     # layer renderer + templates
│   ├── skins/Default/1080i/aod.xml
│   ├── media/                      # dial faces, hands, digit sprites
│   ├── sounds/default_alarm.wav    # bundled default alarm sound
│   └── web/                        # built static web UI
├── tools/generate_default_alarm.py
└── tests/
```

`addon.xml` declares three extension points (the third makes the AOD selectable as a screensaver; a screensaver-started window never holds the screensaver off and closes when Kodi stops the script):

```xml
<extension point="xbmc.service" library="service.py"/>
<extension point="xbmc.python.script" library="default.py">
  <provides>executable</provides>
</extension>
<extension point="xbmc.ui.screensaver" library="screensaver.py"/>
```

---

## 4. Data model (`addon_data/<id>/config.json`)

```json
{
  "version": 1,
  "playback": {
    "resume_after_alarm": true,
    "restore_volume": true,
    "override_mute": true,
    "yield_aod_to_playback": true,
    "grace_minutes": 5
  },
  "alarms": [
    {
      "id": "uuid",
      "label": "Weekday wake-up",
      "enabled": true,
      "time": "06:30",
      "days": [1, 2, 3, 4, 5],
      "one_shot_date": null,
      "sound": { "type": "default" },
      "volume": { "start": 20, "end": 80, "ramp_seconds": 60 },
      "snooze_minutes": 9,
      "max_snoozes": 3,
      "auto_stop_minutes": 30
    }
  ],
  "aod": {
    "mode": "digital",
    "common": {
      "background": { "type": "solid", "value": "#000000" },
      "dim_level": 0.6,
      "burn_in_shift": true,
      "show_next_alarm": true
    },
    "digital":  { "time_format": "24h", "show_seconds": false, "show_date": true,
                  "date_format": "dddd, d MMMM", "style": "thin", "size": "xl", "color": "#FFFFFF" },
    "analog":   { "face": "classic", "show_seconds": true, "smooth_seconds": false,
                  "hand_color": "#FFFFFF", "show_date": true },
    "calendar": { "first_day": "mon", "week_numbers": false,
                  "mark_alarm_days": true, "time_format": "24h" },  // v2 adds show_seconds, view, feeds (section 15)
    "custom":   { "template": "split", "params": {}, "layers": [] }
  }
}
```

Rules: validate on load and on save; write atomically (temp file then rename); migrate by `version`; the service is the only writer, guarded by a lock.

---

## 5. Alarm sounds

### 5.1 Default sound (bundled)

Kodi has no sound library to borrow from (it ships only short UI sounds), so the add-on includes its own.

- File: `resources/sounds/default_alarm.wav`
- Original synthesis, 22.05 kHz, 16-bit, mono, about 10 s, about 450 KB
- Rising E-minor bell arpeggio repeated four times, with a short silent tail so looping restarts cleanly
- Released CC0 / public domain, so it carries no licensing baggage
- Reproducible and editable with `tools/generate_default_alarm.py`

### 5.2 Custom sounds (MP3 or WAV)

- **Upload** from the web UI to `addon_data/<id>/sounds/`
- **Raw-body upload**, no multipart: `PUT /api/sounds/{filename}` with `Content-Type: audio/mpeg` or `audio/wav` and a `Content-Length` limit. This avoids the deprecated `cgi` module and keeps the server stdlib-only.
- **Validation**
  - Extension is `.mp3` or `.wav`
  - Magic bytes match: `RIFF....WAVE` for WAV; `ID3` or an MPEG frame sync for MP3
  - Size cap (suggest 20 MB per file) and a total storage cap
  - Stored under a generated id; the original filename is kept only as a display name (stops path tricks)
- **Browser preview** before saving, via an HTML `<audio>` element and `GET /api/sounds/{id}/file`
- **Delete** from the UI. Alarms that referenced a deleted sound fall back to the default.

### 5.3 Fallback chain at fire time

1. The chosen custom file
2. If it is missing or fails to start: `default_alarm.wav`
3. If that fails: `xbmc.playSFX()` on the default WAV, repeated by a timer (used only after the alarm has already taken over playback, so nothing else is playing)
4. If everything fails: ringing UI plus a notification, and the failure is logged

### 5.4 Looping and volume

- Loop by replaying on `onPlayBackEnded` (rule 8), with a guard against a tight replay loop if playback fails instantly
- Volume ramp through JSON-RPC `Application.SetVolume` from `start` to `end` over `ramp_seconds`
- `override_mute`: unmute for the alarm and restore the previous mute state afterward
- Previous volume is restored on dismiss or auto-stop when `restore_volume` is on

---

## 6. Alarm lifecycle

```
IDLE ──fire time──► RINGING ──snooze──► SNOOZED ──timer──► RINGING
                      │                                      │
                      └──dismiss / auto-stop / max snoozes───┴──► RESTORE ──► IDLE
```

**On fire (scheduled):**

1. Check the grace window: if the fire time is more than `grace_minutes` ago (device was off or asleep), skip it and log
2. Snapshot player and volume state (section 2)
3. Open the AOD window in ringing state if it isn't open
4. Wake the screen (`WakeUp`; with the `cec_wake` setting on, also `CECActivateSource`)
5. Stop whatever is playing (the alarm never plays alongside other media); start the alarm sound; begin the volume ramp
6. Wait for Snooze, Dismiss, or auto-stop

**On snooze:** stop the sound, keep the previous media *not* resumed, and re-fire after `snooze_minutes`.

**On dismiss, auto-stop, or max snoozes:** stop the sound, restore volume and mute, resume previous media if enabled, return the AOD to its normal state.

**Remote keys:** OK = snooze, Back or Stop = dismiss (configurable).

**Scheduling:** store local wall-clock time and compute the next occurrence with `datetime`, never "plus 24 hours", to stay correct across DST and midnight rollover. The service loop uses `Monitor.waitForAbort(1)`.

---

## 7. AOD display modes

All coordinates live in **1920x1080 space**, which also drives the web preview so the browser matches the TV.

| Mode | Rendering |
|---|---|
| **Digital** | Static XML. Time and date from Kodi's `$INFO[System.Time(...)]` and `System.Date(...)`; options switch skin variables. |
| **Analog** | Image layers: dial, hour hand, minute hand, optional second hand, center cap. Python rotates hands each tick with `Control.setAnimations()` (rotate effect). All hand images are the size of the dial, transparent, drawn pointing up, so `center=auto` rotates around the right point. |
| **Calendar + time** | Python's `calendar` fills a pool of 42 label controls, a highlight image marks today, and the right pane shows time, date, and next alarm. Month header via `$INFO[System.Date(mmmm yyyy)]` (localized). Refresh at midnight. |
| **Custom** | Layer renderer creating `ControlImage`, `ControlLabel`, `ControlTextBox` through `window.addControl()`. Time and date layers update on the shared 1-second tick. |

### Custom mode

- **Layer types:** `image`, `ascii`, `time`, `date`, `text`, `next_alarm`. Cap of about 20 layers.
- **Templates first.** A template is a function returning layers from a few parameters, so the editor shows simple controls:

| Template | Parameters |
|---|---|
| Clock only | position (3x3 grid), size, color |
| Clock + date | position, stacked or inline, sizes |
| Image background + clock | image, fit/fill, overlay darkness, clock position |
| ASCII art + clock | art, side, clock position |
| Split | image or ASCII on one half, time and date on the other |
| Corner widget | small clock over a full-screen image |

- **Drag-and-drop is a later, optional add-on** (Phase 5c and 5d). The layer model is already free-form, so no Kodi or API changes are needed. Templates store `"template": "<name>"` plus params; once the user drags something it becomes `"freeform"`.
- **ASCII art** is rendered to a PNG in the browser (canvas) and uploaded, so alignment is exact and no monospace font is needed on the device. The source text stays in the config for re-editing.
- **Images** are uploaded to `addon_data/<id>/media/`, downscaled in the browser to at most 1920x1080, PNG/JPG/WebP only, with a server-side size cap.

### Common behavior

- **Dimming:** a dark overlay with adjustable alpha, always above content and below the ringing UI
- **Burn-in shift:** the top-level group moves a few pixels every minute, affecting every mode and layer
- **Safe area:** editor clamps to about a 5% margin for TV overscan
- **Mode hot-swap:** switching modes or editing layers from the web UI updates the open window without closing it

---

## 8. REST API

All routes require auth (token or password) **(corrected in the Deviations section)**. The server binds to the LAN only **(corrected in the Deviations section)** and refuses to start without a password set; on first run it generates a random one and shows it in the add-on settings.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/state` | Config, next alarm, ringing status |
| GET, POST | `/api/alarms` | List, create |
| PUT, DELETE | `/api/alarms/{id}` | Update, remove |
| POST | `/api/alarms/{id}/test` | Fire now (explicit test, rule 9) |
| POST | `/api/alarm/snooze`, `/api/alarm/dismiss` | Control a ringing alarm |
| GET, PUT | `/api/aod` | Read and update display settings |
| POST | `/api/aod/open`, `/api/aod/close` | Show or hide the window |
| POST | `/api/aod/preview` | Push a draft to the TV without saving |
| GET | `/api/sounds` | List sounds (default plus uploaded) |
| PUT | `/api/sounds/{filename}` | Upload MP3 or WAV (raw body) |
| GET | `/api/sounds/{id}/file` | Download or stream for browser preview |
| DELETE | `/api/sounds/{id}` | Remove an uploaded sound |
| GET, PUT, DELETE | `/api/media/...` | Image uploads for custom mode |

Hardening: request-size limits, path sanitization (ids, never user paths), CORS off, no secrets in responses, rate-limit the test endpoint.

---

## 9. Web UI

Small SPA built to static files committed under `resources/web/` (vanilla JS or React with Vite). Mobile-first.

- **Alarms:** list with enable toggle; editor with time picker, day chips, sound picker (default or uploaded, with preview), volume ramp, snooze, "Test on TV"
- **Sounds:** upload, rename (display name), delete, preview
- **Display:** mode picker with thumbnails; per-mode settings panel; **live preview** in a 16:9 box scaled from 1920x1080
- **Custom:** template picker and parameters; media upload; ASCII textarea with monospace preview; later, the drag-and-drop canvas with a numeric X/Y fallback for touch
- **Status header:** next alarm, ringing state, connection state

---

## 10. Build phases

### Phase 0: Setup and spikes (about half a day)
- [ ] Install Kodi and `Kodistubs`; symlink the project into `addons`
- [ ] Skeleton `addon.xml`, service and script entry points; confirm both start and log
- [ ] **Spike:** does `Control.setAnimations()` rotate an image dynamically on your Kodi version and device?
- [ ] **Spike:** does Kodi load a `Font.xml` from the add-on skin folder? (fallback: digit-image sprites)
- [ ] **Spike:** can the AOD window open and stay up while audio and video play, without touching the playing item, and does starting an alarm replace the playback cleanly?

### Phase 1: Alarm engine and playback controller
- [ ] `scheduler.py` with next-fire computation, repeats, DST, one-shot, snooze (pure Python, unit-tested)
- [ ] `playback.py`: reason-gated API, state snapshot and restore, volume ramp, sound loop, fallback chain
- [ ] Choke-point test (rule 2) and fake-player tests
- [ ] Service loop with `waitForAbort(1)`

*Milestone: a hardcoded alarm fires, plays the default sound, snoozes, dismisses, and restores prior playback.*

### Phase 2: Config and sound storage
- [ ] `config.py` with validation, atomic writes, migrations
- [ ] `sounds.py`: validation, storage, fallback to default
- [ ] Service reloads on config change

*Milestone: edit `config.json` by hand and see alarms and sounds change.*

### Phase 3: AOD window
- [ ] 3a Digital, background, dim, burn-in shift, mode switching by window property
- [ ] 3b Analog (rotation, 2 or 3 faces)
- [ ] 3c Calendar (label pool, today highlight, midnight refresh)
- [ ] 3d Custom layer renderer and templates
- [ ] 3e Mode hot-swap and ringing UI (Snooze/Dismiss)
- [ ] Yield-to-playback behavior (rules 4 and 5)

*Milestone: full-screen clock that follows config and never disturbs playback.*

### Phase 4: Web server and API
- [ ] `server.py`: routing, JSON, auth, size limits, static files
- [ ] Sound and media uploads (raw body, magic-byte checks)
- [ ] Locking around config; notify the window on change

*Milestone: `curl` can create an alarm, upload a sound, and change the clock color live.*

### Phase 5: Web UI
- [ ] 5a Mode picker, digital/analog/calendar settings, live previews
- [ ] 5b Alarm editor, sound manager, custom mode with templates, ASCII-to-PNG, image upload
- [ ] 5c *(optional)* Move-only drag on the preview canvas, snap grid, safe-area guide
- [ ] 5d *(optional)* Resize handles, layer ordering

*Milestone: configure everything from a phone browser.*

### Phase 6: Hardening
- [ ] Real-device tests: sleep and suspend, CEC wake, screensaver conflicts, restart with missed alarms
- [ ] Logging levels and error handling around missing media
- [ ] Android and Fire TV background-service behavior, if targeted

### Phase 7: Packaging
- [ ] Zip with folder name equal to the add-on ID
- [ ] Icon, fanart, `changelog.txt`, `strings.po`
- [ ] Optional: `kodi-addon-checker`, private repo

---

## 11. Testing strategy

- **Scheduler:** pure-Python unit tests (DST transitions, midnight rollover, one-shot, snooze limits, grace window)
- **Playback etiquette:** inject a fake player and fake JSON-RPC into `playback.py`
  - Opening and closing the AOD, saving config, hitting every non-test API route, and web-server activity must produce **zero** player calls
  - A scheduled fire must produce the expected snapshot, stop, play, loop, restore sequence, with the previous media never playing underneath the alarm
  - A grep test fails the build if `xbmc.Player` or `Application.SetVolume` appears outside `playback.py`
- **Sounds:** valid and invalid files (wrong extension, spoofed magic bytes, oversize, path-traversal names)
- **API:** auth required on every route, size limits, malformed JSON
- **Manual device matrix:** target hardware, plus one low-end device if you have it

---

## 12. Risks and open spikes

| Risk | Mitigation |
|---|---|
| Kodi must be running and awake at alarm time | Document it; grace window; no sleep on the target device |
| Fonts for very large digits | Phase 0 spike; fallback to digit-image sprites |
| Analog rotation cost on weak hardware | Measure in Phase 3b; fall back to minute-resolution hands |
| Restore of previous media is not always possible | Best effort; log and continue silently |
| MP3 vs WAV differences on some platforms | Default is WAV; fallback chain in section 5.3 |
| Unauthenticated LAN endpoint | Mandatory auth, LAN bind, random first-run password |
| Too many dynamic controls in custom mode | Layer cap (about 20) enforced by the server |
| Android/Fire TV may kill background services | Test early if targeted |
| Official repo may disallow a listening network port | Use a private repo or manual install |

---

## 13. Decisions log

| Decision | Choice |
|---|---|
| Add-on type | Service + script in one add-on |
| Web UI hosting | Embedded stdlib HTTP server inside the service |
| Config ownership | Service is the single writer |
| Playback priority | Alarms only; everything else read-only; one choke point module |
| Alarm vs. playing media | Alarm takes over (stops current media, never mixes); showing the AOD never interrupts playback; previous media restored afterward |
| Alarm sound formats | MP3 and WAV; bundled default WAV |
| Upload method | Raw-body `PUT`, no multipart |
| Custom display | Template-first, layer model underneath; drag-and-drop later |
| ASCII art | Rendered to PNG in the browser |
| Dimming | Overlay, not hardware brightness |

---

## 14. Licensing

- Add-on code: `GPL-2.0-or-later` (declared in `addon.xml`)
- `default_alarm.wav`: CC0, original synthesis (reproducible with the bundled generator)
- Any bundled dial faces, hands, or digit sprites: create your own or use assets with a clear permissive license, and list them in `changelog.txt`

---

## 15. Calendar feeds (iCal)

The calendar display mode can show the events of up to eight iCal feeds (a public Google Calendar link, a private
"secret address", a Nextcloud or Radicale export, any `.ics` URL). The service downloads and expands the feeds in the
background and writes the result to one cache file; the display (a different process) only reads that file.

### 15.1 Config (`config.json`, version 2)

`CURRENT_VERSION` is now `2`. The v1 to v2 migration adds `view` and `feeds` (and `show_seconds` joins them in the same version, default `true`) to `aod.calendar` and keeps everything else.

```json
"calendar": {
  "first_day": "mon", "week_numbers": false, "mark_alarm_days": true, "time_format": "24h", "show_seconds": true,
  "view": "day",
  "feeds": [
    { "id": "6f1c2c1e-6a3b-4a79-9d0e-0a8f4d6d2b11", "name": "Work",
      "url": "https://calendar.example.com/ical/work/basic.ics", "color": "#4FC3F7",
      "enabled": true, "poll_minutes": 30 }
  ]
}
```

| Key | Rule |
|---|---|
| `show_seconds` | Boolean, default `true`: show the seconds in the calendar mode clock (like `digital.show_seconds`). Not kept when a `PUT /api/aod` body omits it: validation fills the default, as for `week_numbers`. |
| `view` | `"day"` (default) or `"month"`: which calendar layout the TV shows. |
| `feeds` | List of at most **8**. Errors name the entry, for example `aod.calendar.feeds[1].poll_minutes: must be between 15 and 1440`. |
| `feeds[].id` | 1 to 64 letters, digits, `-` or `_`. The server assigns a UUID when the key is missing; a client keeps the ids it got back. Unique. |
| `feeds[].name` | Required, trimmed, 1 to 60 characters. |
| `feeds[].url` | Required, at most 2048 ASCII characters, `http://`, `https://` or `webcal://`. `webcal://` is stored as `https://`. LAN addresses are allowed. Error messages never contain the URL. |
| `feeds[].color` | `#RRGGBB` (stored upper case). Any value except the alarm-marker amber `#FFB000`, which is reserved. Omitted: the next unused palette color. Two feeds may share a color (the web UI only warns). |
| `feeds[].enabled` | Boolean, default `true`. |
| `feeds[].poll_minutes` | Integer, **15 to 1440**, default `30`. The minimum is enforced by the server, not only by the UI. |

Palette (all readable on black, none close to the amber): `#4FC3F7 #81C784 #F06292 #BA68C8 #FF8A65 #DCE775 #4DB6AC #9FA8DA`.
`config.next_palette_color(used)` returns the first one not in `used` (the least-used when all eight are taken).

Feeds are edited through `PUT /api/aod` like every other display setting. A body whose `calendar` section leaves out `view`
or `feeds` keeps the stored values, so an editor written before the feeds existed cannot erase them. A feed URL is a
secret (private calendar links carry a token): it is stored in `config.json` (and `config.json.last_good`) as plain text,
like the web password, it is returned to the authenticated web UI, and it never appears in a log line, an error
message, the status route, the cache file or the preview sent to the TV.

### 15.2 Parser (`resources/lib/ical.py`)

Pure, standard library only, never raises; a malformed VEVENT is skipped and counted. Input handling: line unfolding
(CRLF, LF, CR), text unescaping, parameters with quoted values, case-insensitive names, VALARM contents ignored.

- Times: UTC (`Z`), floating (kept as local wall time), `TZID=` (the `zoneinfo` database when the interpreter has it,
  else the file's own VTIMEZONE with its DST rules, else treated as local time with a warning), `VALUE=DATE` (all-day).
  No DTEND: all-day lasts one day, a timed event has zero length; DURATION is honoured.
- RRULE: `FREQ` DAILY, WEEKLY, MONTHLY, YEARLY with `INTERVAL`, `COUNT`, `UNTIL`, `BYDAY` (also `1MO`, `-1FR` for monthly and
  for yearly with `BYMONTH`), `BYMONTHDAY`, `BYMONTH`, `WKST`; `RDATE`. Recurrence is computed on the event's own wall clock
  (a 09:00 New York series stays at 09:00 across DST) and then converted. Anything else (`BYSETPOS`, `BYHOUR`, `FREQ=HOURLY`
  ...) keeps only the first instance and adds a warning (logged once per feed).
- `EXDATE`, `RECURRENCE-ID` overrides (the override replaces the instance it names; one without a master is shown as it is),
  `STATUS:CANCELLED` (event, series or one instance).
- Only the window **today - 31 days to today + 92 days** (local dates) is expanded. At most 5000 events per feed, 6000
  instances and 20000 periods per rule, 20000 VEVENT blocks per file, 64 KiB per content line.
- Output events are plain dicts in device local time: `{"title", "start", "end", "all_day"}`.

### 15.3 Fetcher and poller (`ical_fetch.py`, `ical_poller.py`)

- One scheduler thread (`alarmclock-calendar`, daemon) keeps a due time per feed; each fetch runs in its own short-lived
  daemon worker, so a slow or failing feed only delays itself.
- A feed is fetched at start, when it is added or enabled, and then every `poll_minutes`. Changing a feed's interval
  reschedules only that feed; changing its URL starts it over (old events dropped); removing or disabling it drops its
  events from the cache. The service tells the poller about config changes when the config revision changes (web edits and
  hand edits of `config.json`), at most one second late.
- A failing feed is retried after 60 s, 120 s, 240 s ... never later than its own interval, and keeps its last good events.
  A 304 counts as success. A manual refresh (`POST /api/calendar/...`) makes a feed due now, at least 10 s after its previous
  fetch.
- HTTP: connect/read timeout 10 s per socket operation, 30 s in total, 5 MB body at most, 3 redirects at most, only
  `http` and `https` (also for redirects), `User-Agent: service.alarmclock-ical/1 (Kodi add-on; iCalendar feed reader)`,
  `If-None-Match` / `If-Modified-Since` from the previous answer. The body must contain `BEGIN:VCALENDAR`.
- Logging: only the feed name and `scheme://host`; each distinct problem once until the feed recovers. Errors shown to
  people are short fixed phrases (`HTTP 404`, `timed out`, `DNS lookup failed`, `TLS error`, `feed too large`, `not an
  iCalendar feed` ...).
- Shutdown: `service.run()` stops the engine first, then the poller (its thread is told to stop and joined for at most
  2 s; running fetches see an abort flag between 64 KiB chunks; workers are daemon threads), then the web server.

### 15.4 Cache file (`<profile>/calendar_cache.json`)

Written atomically (temp file, fsync, rename) as compact JSON; rewritten when the events, the feed list, a name or color or
an error changed, and at most once an hour when only `last_ok` moved. Read at start, so the display has data before the
first fetch ends (after a reboot too). Only enabled feeds appear.

```json
{
  "version": 1,
  "generated_at": "2026-11-26T09:30:00",
  "feeds": [
    {"id": "6f1c2c1e-...", "name": "Work", "color": "#4FC3F7",
     "last_ok": "2026-11-26T09:29:58", "last_error": null, "event_count": 12}
  ],
  "events": [
    {"feed_id": "6f1c2c1e-...", "color": "#4FC3F7", "title": "Standup",
     "start": "2026-11-26T10:00:00", "end": "2026-11-26T10:15:00", "all_day": false},
    {"feed_id": "6f1c2c1e-...", "color": "#4FC3F7", "title": "Holiday",
     "start": "2026-11-26T00:00:00", "end": "2026-11-27T00:00:00", "all_day": true}
  ]
}
```

All times are naive device-local ISO 8601 strings (no offset). An all-day event starts at 00:00 of its first day and its
`end` is 00:00 of the day after its last day (exclusive). `title` may be empty and may contain `[` and `]`, which the display
must neutralise like other user text. Events are sorted by `start`.

Helpers for the display (`resources/lib/calendar_cache.py`, pure, never raise):

| Function | Use |
|---|---|
| `cache_path(data_dir)` | `<profile>/calendar_cache.json`. |
| `read_cache(path)` | The cleaned cache, or `None` (missing, damaged, newer version). |
| `CacheReader(path)` | Holds the last good cache; `poll()` is one `stat` and returns `True` when the file was replaced since the last call (the first call returns `True`); `.cache` is the data (an empty cache when there is no file); a damaged file keeps the last good data. |
| `events_for_day(cache, date)` | Events touching that local date, all-day first, then by start, end, title. A multi-day event is in every day it covers. |
| `month_summary(cache, year, month, max_colors=3)` | `{day_of_month: [colors]}` for the days that have events, each feed color once, in feed order. |

### 15.5 API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/calendar/status` | `{"feeds": [{id, name, color, enabled, poll_minutes, last_ok, last_error, event_count, next_poll, fetching}]}` for every configured feed, in config order. `last_error` is a short phrase without the URL; `next_poll` is a local ISO time or `null` (disabled, or fetching now). |
| POST | `/api/calendar/refresh` | Make every enabled feed due now. 202 `{"ok": true, "queued": N}`. |
| POST | `/api/calendar/feeds/{id}/refresh` | Make one feed due now. 202 `{"ok": true, "queued": 0|1}`; 404 `not_found` for an unknown id; 409 `feed_disabled` for a disabled feed. |

All three need auth like every route and answer 503 `unavailable` when the service has no poller. Refresh never waits for the
fetch. Feed validation errors on `PUT /api/aod` are the existing 422 `invalid` answers.

---

## Deviations and corrections (as built, v1.0.0)

The text above is the original plan and is kept as written. Where the shipped add-on differs, this section is the authority.

- **`digital.show_seconds` defaults to true** (section 4 said false): the as-built default config (`config.py`) shows the seconds.
- **Digital and custom modes are drawn by the layer renderer, not static XML** (`LayerRenderer` adds its controls with `addControl`); only analog and calendar are XML groups in `aod.xml`: a free-form layer list cannot be expressed as static skin XML.
- **Rules 4 and 5 are relaxed only behind the opt-in music mode and the screensaver entry.** With the setting `aod_during_music` on, audio (never video) does not make the AOD yield and the open window holds the screensaver off, or Kodi's screensaver would cover the clock mid-song; when the add-on itself is the screensaver it never holds the screensaver off: ResetScreensaver from inside the screensaver would end its own window.
- **`deactivatescreensaver` does not exist in Kodi.** Waking the screen uses the `WakeUp` builtin (plus `CECActivateSource` when the `cec_wake` setting is on), and `ResetScreensaver` is used for the screensaver hold: these are the builtins Kodi actually provides.
- **The server binds 0.0.0.0 and filters by source address**, not LAN-only binding: non-private clients are dropped at accept time without a reply (the 403 for them is only a second line of defence). A Host-header check (HTTP 421, setting `web_ui_allowed_hosts`) was added against DNS rebinding.
- **Auth scope:** all API routes require auth except `POST /api/login`; the static page shell and `GET /builtin/*.png` are public, because the login page itself must load without credentials and they hold no user data.
- **Storage caps:** images are 5 MB each and 50 MB in total (the plan's figure for the total was 100 MB); sounds are 20 MB each and 100 MB in total (`media.py`, `sounds.py`). A full device disk or OS quota answers 507 `storage_full`.
- **Extra routes beyond section 8** (from `register_routes` in `api.py`, `register_upload_routes` in `api_uploads.py` and `ApiServer`): `POST /api/login`, `POST /api/logout`, `GET /api/ping`, `POST /api/aod/expand`, `POST /api/aod/controls`, `GET /api/aod/templates`, `GET, PUT /api/playback`, `GET, PUT /api/music`, `PATCH /api/sounds/{id}` (rename), `GET /api/media` (list), `GET /api/media/{id}` and the public `GET /builtin/*.png`; `POST /api/alarms/{id}/test` is rate-limited to one per 5 s per alarm. They back the web UI (sign-in, the custom-mode editor and its preview, the playback and music options).
- **Phases 5c and 5d (drag-and-drop, resize handles, layer ordering) are deferred**: they were optional and are not built; the template-first editor ships instead.
- **Extra add-on settings:** `cec_wake` (also ask the TV to switch input), `debug_logging`, `web_ui_allowed_hosts`, and the music options (`aod_during_music`, `music_show_now_playing`, `music_show_cover_art`); they were not in the original settings list.
- **Playback reason "recovery":** rule 3's reason set `{"scheduled", "test"}` gained a third reason, `recovery`, accepted for restore and stop only (never for starting a sound or raising the volume): after a Kodi crash or service stop during an alarm, the service puts back the volume and mute state at the next start and stops a leftover alarm sound.
- **Calendar feeds (config version 2):** `aod.calendar` gained `view` and `feeds`, `CURRENT_VERSION` is 2 (the migration fills the new keys), `config.atomic_write_json` takes an `indent` (the cache is compact), and three routes were added (`GET /api/calendar/status`, `POST /api/calendar/refresh`, `POST /api/calendar/feeds/{id}/refresh`). The service owns a background poller and a cache file, `calendar_cache.json`; section 15 describes all of it. The original table in section 4 shows the v1 calendar block.
