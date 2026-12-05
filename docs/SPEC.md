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
│   │       ├── modes_calendar.py       # calendar mode: header, cache polling, redraw triggers
│   │       ├── calendar_geometry.py    # control ids, fonts, 1920x1080 geometry of the day and month views
│   │       ├── calendar_layout.py      # pure: pills, colors, truncation, overlap columns, the sliding window
│   │       ├── calendar_grid.py        # pure: the month grid, week numbers, alarm days
│   │       ├── calendar_views.py       # Kodi drivers of the two views (control pools)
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
| **Calendar + time** | Two views (`aod.calendar.view`): a **day** view (default: a sliding 12 hour timeline) and a **month** view (a full-width 7-column grid), both drawing events from the feed cache as colored pills; see section 15.6. Original plan (v1, no feeds): Python's `calendar` fills a pool of 42 label controls, a highlight image marks today, and the right pane shows time, date, and next alarm. |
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
- **Display, Claude status card:** the settings of the Claude agent bridge (section 16), see 9.1

### 9.1 Claude status card (Display tab)

A card below "Music playback" with its own Save and Discard (like the music card, and counted by the Display tab's unsaved-changes
question). It uses only the three routes of 16.3 and builds nothing server-side.

- **Fields:** the on/off switch, the bridge address, the token, "ask every" (2 to 60 s) and "show offline after" (10 to 300 s, at least
  twice the first). The page checks the same ranges and the same rules before it sends, and shows the server's 422 text on the field it
  names. Project aliases are **not** edited here: they live in the bridge's own configuration (the card says so).
- **Request body:** the PUT is a merge and the page sends only what changed. `token` is sent only when one was typed, `has_token` and
  `status` never; so a Save that does not touch the token keeps the saved one.
- **The token is write-only:** the field is never filled in, the page shows "A token is saved" with **Replace token** and **Clear token**,
  reads the field only when a request is made, empties it after a successful Save and keeps it in no variable, storage, URL, attribute,
  log or error text. A refused request leaves the typed text in the field so it need not be typed again.
- **Order rules shown on the page:** changing the address asks for the token again (no way to keep the saved one while the address
  differs; putting the old address back puts the field away again). Turning it off is what lets the address be cleared; **Clear token** on
  a bridge that is on asks first and sends `clear_token: true` with `enabled: false` in one request.
- **Check connection:** `POST /api/claude-bridge/test` with a changed address and a typed token only (nothing else; `{}` uses the saved
  ones), so the form can be checked before it is saved. Off while a check runs and for 2 s after (409 and 429 are explained, 429 counts
  down from `Retry-After`; 503 says the service is not running). It shows ok / the bridge's own source / the counts, or the reason with the
  fixed sentence (a 421 names the `host:port` to list in `allowedHosts`; a TLS error says plain http on a trusted LAN is the supported mode).
- **Status block:** polling state in words, last good answer, last check, the bridge's own source, the problem sentence, the six counts and
  what the TV shows, from `GET /api/claude-bridge`. It is read when the card opens, then every 10 s (every 2 s while a fetch is in flight
  and for a few looks after a Save), one request at a time, and not at all while the page is hidden or the Display tab is left. A refresh
  changes the status block only, never what is being typed.
- **Preview:** while the switch is on, the preview shows a **sample** of the TV's Claude line (a menu picks needs you, failed, working, idle,
  status unknown or offline), with a caption under the box saying it is a sample. The wording and the position are an assumption about
  the TV skin, kept in one table (`js/claude_strip_text.js`, `js/claude_preview.js`) so they can be aligned with it.
- **Dev server:** `tools/dev_server.py` answers the three routes with a stub poller; the scenario comes from the host name of the address
  (`unauthorized.bridge.local`, `misdirected.local`, `tls.local`, `sourceerror.local`, `slow.local`, `closed.local`, ...), the token
  `wrong-token`, or `ALARMCLOCK_DEV_CLAUDE=<scenario>` for the whole run (list in the docstring of the tool).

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
| `view` | `"day"` (default), `"week"` or `"month"`: which calendar layout the TV shows. |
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

### 15.6 The TV views (day, month and week)

`aod.calendar.view` picks one of three sibling groups inside the calendar group (9200, visible in calendar mode). The window
property `calendar_view` (`day`, `month` or `week`; anything else shows `day`) is set by `CalendarMode.apply`. Everything is a **fixed pool of
generated controls** (`tools/generate_calendar_xml.py`, never edited by hand) that Python repositions, resizes, tints and fills with
`setPosition`/`setWidth`/`setHeight`/`setColorDiffuse`/`setLabel`. Why not `addControl` like the layer renderer: XML controls live
inside the root group, so the burn-in shift and the dim overlay (9004) apply with no extra code, and they stay under the ringing UI
(9003); the pools are bounded (about 870 controls in total: 146 for the day view, 270 for the week view) and nothing is created at run time.

Code: `aod/calendar_geometry.py` (ids, fonts, geometry: constants only), `aod/calendar_layout.py` (all decisions, pure and tested without
Kodi), `aod/calendar_grid.py` (the month grid and the week's dates), `aod/calendar_views.py` (the control drivers `MonthView`, `DayView`
and `WeekView`; `Surface` guards every call) and `aod/modes_calendar.py` (`CalendarMode`: the 1 Hz header, polling
`calendar_cache.CacheReader`, and when to redraw).

**Pill.** Every event is a rounded shape filled with its calendar's color (`feeds[].color`, taken from the cache event) with its text
written in it, in black or white, whichever has the better WCAG contrast **as it appears under the AOD dim overlay** (formula below). A pill is an image control (texture `resources/skins/Default/media/pill.png`, declared `<texture border="10">` so
the 10 px rounded corners are not stretched, tinted with `setColorDiffuse`; made by `tools/generate_pill.py`) plus a label above it
(`setLabel(text, font=..., textColor=...)`). Pill images start fully transparent in the XML (`colordiffuse 00FFFFFF`). The text is the
start time and the title, `09:30 Standup` (12h: `9:30am Standup`); an all-day event is the title alone; an empty title is `(no title)`.
Text is cleaned of control characters, truncated with an ellipsis to what the pill's width holds (`CHAR_PX` pixels per character, a
conservative estimate: the time is never cut, the title is) and has `[` and `]` replaced by `(` and `)` (`formats.neutralise_label`).
The font is the smallest the active skin offers: `FONT_SMALL = "font10"` (Estuary; about 20 px, **assumed**, see the device checks).
No pill is shorter than `PILL_MIN_H = 30` px (one text line plus at least 2 px under the descenders). The label is vertically centred in its
pill and then moved `TEXT_NUDGE_Y = 2` px up (`calendar_layout.text_rect`; the label has no background, so it may reach above the pill). On the
device 1.2.0's 28 px pills had 0 px under the "y" of "Busy"; the model used by the tests is "glyphs fill a 28 px box centred in the label", which
gives 3 px for a 30 px pill. The all-day pills, the week's all-day pills and the color key are 30 px as well.

**Text color under the dim overlay (the exact rule; the web preview mirrors it).** The AOD dims everything with a black image drawn over
the whole window (control 9004) whose alpha is the common `dim_level` *d* (0.0 to 1.0, default 0.6), so every channel on screen is
multiplied by *k = 1 - d*, the pill and its text alike (Kodi blends in sRGB-encoded values; no gamma correction). With the fill `#RRGGBB`
and `lum` the WCAG relative luminance (sRGB to linear: `c/12.92` for `c <= 0.04045`, else `((c+0.055)/1.055)^2.4`, then
`0.2126 R + 0.7152 G + 0.0722 B`) and `ratio(a, b) = (max(a, b) + 0.05) / (min(a, b) + 0.05)`:

```
pill  = lum(R*k, G*k, B*k)          # channels as 0..255 floats, no rounding
white = lum(255*k, 255*k, 255*k)    # white text as seen; black text stays 0
text  = black  if ratio(pill, 0) >= ratio(white, pill)  else white      # ties: black
```

`d` is clamped to 0..1 and anything that is not a number counts as 0 (`text_color_for(fill, dim=0.0)`; with no dim this is the plain rule
and every palette color gets black). Limits of the rule: with only black and white to choose from, the overlay caps what is readable. At
`d = 0.6` the best black text on the default blue `#4FC3F7` is 2.3:1 (white would be 1.6:1) and the others of the palette reach 2.0 to 3.0:1;
only the mid-tones pink `#F06292` and purple `#BA68C8` flip to white. A lower `dim_level` is the real remedy. `CalendarMode` takes `d` from
`apply(cfg, alarms, dim_level=...)` / the constructor (the AOD window's `view["dim_level"]`), else from `cfg["dim_level"]`, else from the
config default (0.6).

**Clock (all views).** `time_format` as before; seconds are shown when `show_seconds` is true (`18:30:05`, 12h `6:30:05 PM`), otherwise
`18:30`. The header is rewritten every tick; the body only when something it shows changed.

**Month view** (`view: "month"`). Header row: the month name left; next alarm, date and time right (`font45`/`font37`, smaller than the old
right pane). Weekday names, then a full-width grid of 7 columns of 240 px (x 144 to 1824; week numbers use the gutter at x 96 to 140) and
6 rows (y 182 to 886 with a 118 px pitch, always 42 cells; padding cells have no box). Each day box: the day number small at the top left, a small `+N`
right-aligned on the same line when there are more events than the cap, and up to `MONTH_CAP = 3` pills of 30 px (the number line is 20 px, the pill gap 2 px, the cell 114 px: 20 + 3 x 30 + 2 x 2 = 114; all-day events first,
then by start time; with more events than the cap, `+N` counts the ones not shown). A multi-day event is a pill on every day it covers.
Today's box is highlighted (`40FFFFFF`), `mark_alarm_days` puts a small amber (`#FFB000`, reserved) square after the day number,
`week_numbers` (Monday-first only) and `first_day` work as before. Redrawn when the date, the config, the alarms or the cache change.

**Day view** (`view: "day"`, the default). Header: time, date, next alarm. A row of small all-day pills (today's all-day events, at most
8, `+N` after the last one that fits) at y 112 (30 px). The timeline (y 156 to 876, 1 px per minute) covers **12 hours starting 1 hour before the
current minute**, so the window slides up one pixel a minute and "now" is always at y 216 (a 3 px red line, `NOW_TINT`). Hour lines and
labels on the left (`09:00`, 12h `9am`) move with the window; between them every :30 has its own line (`HALF_LINE_TINT`, fainter than the
hour line) and its own label (`09:30`, 12h `9:30am`, in `HALF_LABEL_COLOR`, dimmer than the hour labels; up to 12 of each; see "Half-hour grid"
below). A timed event is a pill from its start for its duration (height in
proportion, never shorter than 30 minutes = a 30 px pill with no gap, so back-to-back 30 minute events still share one column), clipped to the window; when the window reaches past midnight it shows the
next day's events too (the all-day row and the date roll over at midnight). Events whose drawn extents overlap form a cluster and sit
side by side in up to `DAY_COLUMNS = 3` columns (first free column in start order; a cluster's pills share the full width); events that
would need a fourth column, and any beyond the pool of `DAY_POOL = 30` pills, are not drawn but counted: a `+N` per hour band at the right
end of the timeline. Redrawn when the minute, the date, the config or the cache change.

**Week view** (`view: "week"`). Seven day columns for the calendar week that contains today, starting on `first_day` (mon, sun or sat); the
view shows the next week from the moment the week has ended. *Header* (y 54): the clock (as above), the date range and the next alarm;
the range is `23 – 29 November` inside a month and `30 Nov – 6 Dec` across two (the localized names of `formats.Names`), followed by
`  ·  Week 48` (ISO week) when `week_numbers` is on and `first_day` is `mon`. *Day header row* (y 114): `Mon 23` over each column of 234 px
(x 186 to 1824; the hour labels use x 96 to 176); today's column is tinted from its header down to the bottom of the grid (`40FFFFFF`),
and with `mark_alarm_days` a day on which an enabled alarm fires gets the amber (`#FFB000`) square at the right end of its header
(`calendar_grid.alarm_dates`, which also feeds the month markers). *All-day row* (y 148, 30 px): one pill per day with that day's first
all-day event (the cache order); with more, the pill gets narrower and a right-aligned `+N` sits in the same column. A multi-day event
is a pill on every day it covers. *Time grid* (y 184 to 876, so it ends above the color key at 890 and the music band at 930): an hour
line and label (`08:00`, 12h `8am`) on every hour (up to 25) and a fainter line (`HALF_LINE_TINT`) at every :30 (up to 24), with a :30 label
(`08:30`, 12h `8:30am`) next to each line **when the range is 12 hours or shorter** (up to 13 labels; see "Half-hour grid").
**The visible range is fitted to the week's timed events** (`calendar_layout.week_range`): from the earliest start to the latest end of
the week, each event clipped to its own day (an event over midnight counts to 24:00 on the first day and from 00:00 on the next),
rounded out to the half hour; at least 8 hours (a shorter span is widened around the events, centred, then moved inside 00:00 to 24:00),
at most 24, and 08:00 to 18:00 for a week without timed events. The scale is the grid's 692 px over the range (1.15 px a minute for
10 hours, 0.48 for 24). *Pills* are placed by start with a height in proportion to the duration but never below 30 px
(`MIN_EXTENT_PX` = 30 px on the axis; at 0.48 px a minute that is 62 minutes); the same `plan_timed` as the day view decides the columns,
with each day planned on its own: up to `WEEK_DAY_COLUMNS = 2` overlapping events side by side, up to `WEEK_DAY_POOL = 8` pills a day;
what does not fit becomes a `+N` at its hour in that day's column (up to 4 hour bands a day, the rest merge into the last), and a column
with a `+N` keeps a strip of 40 px free for it. The text is `09:30 Busy`, shortened to the column and, when fewer than 3 characters of
the title would fit (two side by side), just the time. *Now line*: red, 3 px, in today's column only and only while now is inside the
range, moved once a minute. The color key works as in the other views. Redrawn when the minute, the date (and so the week), the config,
the alarms or the cache change; the header date text is written by the mode every tick.

**Half-hour grid (tints and the label rule; the web preview mirrors both).** The lines and labels are under the dim overlay like everything
else, so what reaches the eye on a black background is `alpha * 255 * (1 - dim)` per channel (`calendar_layout.shown_level`). At the default
dim 0.6 (factor 0.4):

| Element | Tint | Shown as RGB at dim 0.6 | 1.2.0 |
|---|---|---|---|
| hour line (`LINE_TINT`) | `50FFFFFF` | 32 | `26FFFFFF` = 15 |
| half-hour line (`HALF_LINE_TINT`) | `30FFFFFF` | 19 | `1AFFFFFF` = 10 (invisible on the device) |
| hour label (`SOFT`) | `CCFFFFFF` | 82 | unchanged |
| :30 label (`HALF_LABEL_COLOR`) | `A0FFFFFF` | 64 (78 % of the hour label) | none |

The :30 line is now clearer than 1.2.0's hour line (19 against 15) and the hour line stays clearly apart from it (32 against 19; labels differ
too). The :30 label is `half_label(when, time_format)`: `09:30`, 12h `9:30am` (the hour label's style with the minutes). It sits in the hour
label column (x 96 to 176, right-aligned, 24 px tall, centred on its line). **Density rule:** `:30` labels are drawn only when a half hour is at
least `HALF_LABEL_MIN_PX = 28` px tall on the axis (`calendar_layout.half_labels_shown(px_per_minute)`: `px_per_minute * 30 >= 28`); otherwise
only the :30 labels are hidden and the :30 lines stay. The day view (1 px a minute = 30 px) always shows them; the week view shows them for
ranges up to 12 hours (692 / 720 x 30 = 28.8 px) and hides them from 12.5 hours (27.7 px), so 24 h ranges keep just the 25 hour labels.
The pools hold the most that can be shown: 12 day labels (9720-9731, one per :30 mark of a 12 h window) and 13 week labels (11150-11162, a 12 h
range that starts on a :30).

**Color key.** With two or more enabled feeds a row under the grid or timeline (y 890, above the music band at 930) shows each calendar's
name in a pill of its color, left to right (names are shortened step by step until all fit). The key is built from the config's enabled
feeds (name, color); a feed URL is never read.

**Cache.** `CalendarMode` polls `CacheReader(<profile>/calendar_cache.json)` once per tick (one `stat`) and redraws the body only when it
reports a replaced file; a missing file is an empty calendar and both views render cleanly without events. Nothing here raises: every
control call is guarded, a failure is logged once per control until it works again, and a failed redraw is retried on the next tick.

**Control ids** (group 9200 holds the month group 9201, the day group 9202 and the week group 9203; the rest are in `calendar_geometry.py`;
9000 - 9199, 9400 - 9403 and 9410 - 9412 belong to the window, the analog clock, the ringing UI, the music band and the Claude status strip):

| Range | Month view | Day view | Week view |
|---|---|---|---|
| 9210 - 9247 | title, time, date, next (9210-9213), weekday names 9214-9220, week numbers 9221-9226, today 9227, color key images 9230-9237 and labels 9240-9247 | | |
| 9250 - 9395 | | time, date, next 9250-9252, now line 9253, all-day pill images 9260-9267, labels 9270-9277, all-day `+N` 9278, hour lines 9280-9291, hour labels 9292-9303, hour-band `+N` 9304-9316, timed pill images 9320-9349 and labels 9350-9379, color key images 9380-9387 and labels 9388-9395 | |
| 9500 - 9691 | day boxes 9500-9541, day numbers 9550-9591, `+N` 9600-9641, alarm markers 9650-9691 | | |
| 9700 - 9711 | | half-hour lines (`:30`) | |
| 9720 - 9731 | | half-hour (`:30`) labels | |
| 10100 - 10609 | pill images 10100+ and labels 10400+ (`cell * MONTH_CAP + slot`; room for a cap of 5) | | |
| 11000 - 11459 | | | time, date, next 11000-11002, now line 11003, today highlight 11004, day headers 11010-11016, alarm markers 11020-11026, all-day pill images 11030-11036, labels 11040-11046, all-day `+N` 11050-11056, hour lines 11060-11084, hour labels 11090-11114, half-hour lines 11120-11143, `:30` labels 11150-11162, timed pill images 11200-11255 and labels 11300-11355 (`day * 8 + slot`), per-day `+N` 11400-11427 (`day * 4 + n`), color key images 11440-11447 and labels 11450-11457 |

Device checks needed (none of this could be seen on a real screen when it was written):

1. **Font.** Does the skin have `font10`, and how big is it? A skin without it falls back silently to its default font (about 28 px), which makes
   the pills too tight. If so, change `FONT_SMALL` (try `font12`) and, if needed, `CHAR_PX`, `PILL_MIN_H` or `NUM_HEIGHT` in
   `calendar_geometry.py`, then regenerate the XML.
2. **Pill texture.** The rounded ends must not distort: this relies on `<texture border="10">pill.png</texture>` resolving from
   `resources/skins/Default/media/` (Python also calls `setImage` with the absolute path as a safety net) and on Kodi keeping the border
   when the file name is set from Python.
3. **Resizing.** `setWidth`/`setHeight` on image and label controls (day view, rows) and `setLabel(..., font=, textColor=)` on XML labels.
4. **Legibility and fit.** Black or white text on every palette color at TV distance; the truncated text of a month pill (about 19 characters)
   and of a day pill never spills out; three pills and a `+N` fit a day box; 12h strings (`12:15pm Title`) fit.
5. **Timeline.** The pills move once a minute without flicker; a window across midnight; three overlapping events; the `+N` at an hour; the 1 px hour lines.
6. **Layout.** The grid and the color key stay above the music band (930) and inside the safe area with the burn-in shift (up to 8 px); the dim level.
7. **Descenders.** A "y" or "g" must clear the bottom edge of a 30 px pill by at least 2 px in all three views, key and all-day rows included
   (1.2.0's 28 px pills had 0 px). If it does not, raise `TEXT_NUDGE_Y` or `PILL_MIN_H` (the month cell is 114 px and holds 3 pills of 30 px
   exactly: more height needs a smaller `NUM_HEIGHT` or `PILL_GAP`, or a taller `CELL_HEIGHT` / `ROW_PITCH` with the grid still ending above 890)
   and look at the top of capital letters (the nudge moves the text up).
8. **Dim-aware text.** At the device's dim level (0.6) check the black/white choice per palette color against the table in this section, and that
   the AOD window passes `dim_level` (an unchanged `window.py` falls back to the default 0.6 whatever the user set).
9. **Half-hour grid.** At the device's dim level (0.6) measure on a screenshot: hour lines about RGB 32, :30 lines about 19 (1.2.0 measured 15
   and 10 and was unreadable), hour labels about 82, :30 labels about 64; the :30 labels of the day view (30 px apart) and of a week range of up
   to 12 h are readable and do not touch the hour labels, and a week with a range over 12 h shows the :30 lines without labels.
10. **Week view.** The 7 columns of 234 px (headers, today's tint, the amber markers), the all-day row, pills of the minimum height on a 24 h range,
    two side by side with only the time, the `+N` strip, the red now line once a minute, the hour labels of a 24 h range (25 lines, 29 px apart) and
    the last label clear of the color key.

## 16. Claude agent status (service side)

The service can poll a **Claude agent bridge** (contract: `docs/claude-bridge-api.md`, revision 4) on the LAN and tell the
display how many Claude agents are working, waiting for the user, failed or idle. This section is the service half: the
settings, the API, the fetcher, the poller and the one window property the display reads. The TV layout that shows it and
the web page that edits it are separate work and use only what is written here.
The TV strip is described in 16.9.

### 16.1 Config (`config.json`, version 3)

`CURRENT_VERSION` is now `3`. The v2 to v3 migration adds a top-level `claude_bridge` section and keeps everything else. It is
**outside `aod`** on purpose: `PUT /api/aod` replaces the whole display section and cannot touch it, and a body that carries a
`claude_bridge` key inside `aod` has it dropped like any unknown key. Every writer edits only its own section through
`ConfigStore.update`, so no route can reset it by omission.

```json
"claude_bridge": { "enabled": false, "url": "", "token": "", "poll_seconds": 5, "stale_after_seconds": 30 }
```

| Key | Rule |
|---|---|
| `enabled` | Boolean, default `false`. The API refuses `true` without a url and a token; a hand-edited file may hold it (the poller then reports `invalid_config`) so that the alarms in the same file are never invalidated. |
| `url` | `""` (not set) or `scheme://host[:port]`: `http` or `https`, a host name or IP literal (IPv6 in brackets), nothing else (no user info, path, query or fragment), at most 200 characters. Stored lower case. The fetcher asks for the one fixed path `/v1/status` and sends the host and port written here as the `Host` header, so the bridge's `allowedHosts` must list **exactly that** `host[:port]`. |
| `token` | `""` or 1 to 512 printable ASCII characters, no spaces (the bridge's rule), trimmed. |
| `poll_seconds` | Integer 2 to 60, default 5. |
| `stale_after_seconds` | Integer 10 to 300, default 30, and at least twice `poll_seconds`. |

Errors are `claude_bridge.<field>: <rule>` and never contain the url or the token.

### 16.2 The token is a secret

The bridge token is stored in `config.json` (mode 0600, as is `config.json.last_good` and the `.corrupt` copy) as plain text,
like the web password. It is **write-only**: no route returns it. It is not in `GET /api/state` (the section is returned
without it), not in the preview sent to the TV, not in the cache, not in a window property, not in a notification, not in a log
line and not in an exception message. Logs carry only `scheme://host[:port]`, a reason code and a fixed sentence. Window
properties can be read by other add-ons, so the one property this feature publishes (16.6) holds counts, short cleaned
aliases and fixed codes only. Plain `http` is for a trusted LAN: the token travels in the clear on it; use `https` when the bridge
is behind a TLS proxy (certificates are verified).

### 16.3 API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/claude-bridge` | The settings (no token) and the poller's status. |
| PUT | `/api/claude-bridge` | Change settings. A **merge**: only the fields sent change. |
| POST | `/api/claude-bridge/test` | One real check of the bridge with the saved or the given url and token. |

`GET` and a successful `PUT` answer 200 with the same shape:

```json
{ "enabled": true, "url": "http://192.168.1.20:8787", "has_token": true, "poll_seconds": 5, "stale_after_seconds": 30,
  "status": {
    "polling": "active", "display_open": true, "fetching": false,
    "result": "ok", "reason": null, "message": null, "http_status": 200,
    "last_ok": "2026-12-02T10:15:04", "last_attempt": "2026-12-02T10:15:04", "stale": false,
    "source": "ok", "source_code": null,
    "counts": { "working": 2, "needs_you": 1, "idle": 3, "done": 0, "failed": 0, "stopped": 0 },
    "shows": "ok" } }
```

`status` is `null` when the service has no poller. Its fields: `polling` is `off` (disabled), `needs_setup` (enabled without a
url or token), `waiting` (display closed) or `active` (display open); `result` is `null` (no answer yet), `ok`, `source` (the
bridge answered but its own source has nothing usable) or `error`; `reason` is one of the codes in 16.7 and `message` its fixed
sentence; `last_ok` and `last_attempt` are naive device-local ISO times; `stale` is true when the last good answer is older than
`stale_after_seconds`; `source` is `ok`, `degraded`, `off`, `error` or `unknown`; `shows` is what the TV shows (`ok`,
`source`, `offline`, or `null` for nothing).

`PUT` body: any of `enabled`, `url`, `token`, `poll_seconds`, `stale_after_seconds`, `clear_token`. Unknown fields are 422
(`has_token` and `status` are read-only). Rules:

 * omit `token` to keep the saved one; send a new one to replace it; `clear_token: true` removes it (it cannot be combined
   with `token`); an empty or blank `token` is 422, not "no change";
 * `enabled: true` needs a url and a token after the merge (422 `enabled: set the url and the token first`); so clearing the
   token or the url of an enabled bridge needs `enabled: false` in the same request;
 * a **changed `url` needs the `token` sent again** (422 `token: send the token again when the url changes`), so the saved
   token is never sent to an address it was not saved with. The same address written differently, and clearing the url, need
   nothing;
 * 422 `invalid` messages name the field (`claude_bridge.url: must start with http:// or https://`) and never echo the value;
 * a saved change wakes the poller; a refused one saves nothing and wakes nothing.

`POST /api/claude-bridge/test` takes an optional body `{"url": ..., "token": ...}` (omitted fields use the saved ones; no body is
fine); the same rule applies: a url that is not the saved one needs the token in the body. It always answers 200 once the values
are valid:

```json
{ "ok": true, "reason": null, "message": null, "http_status": 200, "source": "ok", "source_code": null,
  "counts": { "working": 2, "needs_you": 1, "idle": 0, "done": 0, "failed": 0, "stopped": 0 }, "elapsed_ms": 38 }
```

`ok` is true when the bridge answered with a valid document, even when its own source is down (`source` says so); otherwise `ok`
is false and `reason` and `message` say why (a 421 names the `host:port` that was sent: copy that into the bridge's
`allowedHosts`). With no url or token to use it answers `reason: "invalid_config"` without a request. One check runs at a time
(409 `busy`) and at most one starts per 2 s (429 `rate_limited`, `Retry-After`); a check takes at most 3 s. Invalid values are 422.
Without a poller it is 503 `unavailable`. Checking an address makes the device connect to it, so the answer can tell an open
port from a closed one: the route needs auth like every other, and the limits above bound its use.

### 16.4 The fetcher (`bridge_fetch.py`, `bridge_model.py`)

One `GET /v1/status` (no query string: `detail=summary` is the default) with a hand-written request on a plain socket, so no
proxy variable, redirect handler or cookie jar can change it. Headers: `Host`, `Authorization: Bearer`, `Accept: application/json`,
`Accept-Encoding: identity`, `User-Agent`, `Connection: close` and `If-None-Match` when it has an ETag. Limits: **3 s for
the whole exchange** (the socket timeout is set to the time that is left before every read, at most 0.25 s, and the abort flag is
looked at each time, so a server that sends one byte a second cannot hold it and neither can a shutdown), 64 KiB of body (a bigger
`Content-Length` is refused before a byte is read), about 16 KiB of headers. A redirect is never followed (the token cannot go
elsewhere). Only a host name lookup cannot be interrupted from Python; the poller's watchdog covers it (16.5). The result is a
small `Snapshot` (counts, up to 12 aliases cut to 24 characters, the source status); the body never leaves the module. Unknown
fields and unknown states are ignored; a missing count or a wrong type is `bad_response`; a major version above 1 is
`unsupported_version`. Failures are reduced to a stable code by their type, never by the text of an exception.

Every text from the bridge that can reach the TV (aliases, the source code) goes through `bridge_model.clean_text`: control,
zero-width, bidirectional and surrogate characters become spaces, `[` and `]` become `(` and `)` (they are Kodi label markup),
whitespace collapses, and the text is cut to its limit.

### 16.5 The poller (`claude_poller.py`)

One scheduler thread (`alarmclock-claude`, daemon) and one short-lived daemon worker per fetch; the pattern of the calendar poller
(injected clock, fetch and spawn; a generation counter drops late results). The service builds it with the other services, tells it
when the config revision changes and stops it with a bounded join.

 * **Display gate.** "Display open" is `ipc.is_aod_window_alive()`: an AOD window is up **and beating** (a flag left by a killed script
   does not count). Only then is the bridge polled (every `poll_seconds`) and only then is anything published. Opening the
   display polls at once; closing it clears the property. A disabled poller does nothing; an enabled one looks at the display once a
   second. Enabling it, or saving a changed url or token, while the display is closed makes **one probe fetch** so the web page can
   show whether the settings work; after that it waits for the display.
 * **Backoff.** After a failure the next try is `poll_seconds * 2^(failures-1)` later, at most 60 s, stretched by up to 20 % jitter,
   and not before a 429's `Retry-After` (at least 10 s without one). A problem that only a settings change fixes (`unauthorized`,
   `forbidden`, `misdirected_host`, `unsupported_version`, `redirect_refused`, `invalid_config`) is retried **once a minute**: the bridge
   locks a client out after 10 wrong tokens in 60 s. A changed config retries at once; reopening the display never fetches before the
   retry time.
 * **Stale and offline** (what the TV shows, 16.6): a transient failure keeps the last good summary for `stale_after_seconds` after
   the last good answer, then `offline` with the reason and the time of that answer; a settings problem is `offline` at once; with no
   answer and no failure yet nothing is published. A 304 counts as fresh. An empty agent list is never published as "idle" unless the
   bridge's source is `ok` (a `degraded` source with agents is `ok` plus a hint; without agents it is `source`).
 * **No pile-up.** A fetch is told to give up when the settings change or the service stops, and is written off as a timeout 2 s
   after its own 3 s deadline; no new fetch starts while a worker is still alive, so a lookup that never returns costs one thread, not
   one per poll. The scheduler is the only publisher, and publishes only when the summary changed.
 * **Cost.** A fetch is one short-lived connection to a LAN host (`Connection: close`) and a document of a few hundred bytes to a few
   KiB; a 304 is a few hundred bytes. The poll cost on the real device is a spike (12) and has not been measured.

### 16.6 What the TV reads (`claude_summary.py`, `ipc.py`)

One window property, `alarmclock.claude_status` (Window 10000), compact JSON, **at most 512 bytes** of UTF-8. Absent means "nothing to
show": the feature is off or the display is not open. It is cleared at service start, when the display closes, when the feature is
disabled and when the poller stops. The reader is `ipc.read_claude_status()`, which returns a `claude_summary.Summary` or `None`
(oversize, not exactly what the writer produces, wrong version: all `None`); it never raises.

```
{"v":1,"s":"ok","c":[1,0,2,0,3,0],"a":[["Home Server","needs_you"],["Docs","working"]]}
{"v":1,"s":"ok","c":[0,0,1,0,0,0],"a":[["Agent","working"]],"why":"degraded"}
{"v":1,"s":"source","c":[0,0,0,0,0,0],"a":[],"why":"error","code":"command_timeout"}
{"v":1,"s":"offline","c":[0,0,0,0,0,0],"a":[],"why":"unreachable","t":"2026-12-02T10:15"}
```

| Field | Meaning |
|---|---|
| `v` | Format version, `1`. |
| `s` | What to show. `ok`: fresh data, show `c` and `a`. `source`: the bridge answered but its own source has nothing usable; show "unknown", **never "idle"** (`c` zeros, `a` empty). `offline`: no usable answer; show the reason (`c` zeros, `a` empty). |
| `c` | Counts in the order `needs_you, failed, working, done, idle, stopped`, each 0 to 9999. |
| `a` | Up to 12 `[alias, state]` rows, most urgent first (the order of `c`). Cut from the end until the line fits, so `sum(c) - len(a)` agents are not named (`Summary.unnamed`). An alias is 1 to 24 characters, printable, with no brackets or control characters: it can be used in a label as it is. |
| `why` | `ok`: `"degraded"` (a hint, not an error). `source`: `error`, `off`, `degraded` or `unknown`. `offline`: a reason code (16.7). |
| `code` | Only with `source`: the bridge's own failure code (for example `command_timeout`), at most 32 characters. |
| `t` | Only with `offline`: the minute of the last good answer, naive local time, `YYYY-MM-DDTHH:MM`. Left out when there was none. |

`ok` changes only when an agent changes state, so the property is written a few times an hour, not every poll. The reader accepts no
other key.

### 16.7 Failure codes

| Code | Meaning | Retried |
|---|---|---|
| `unauthorized`, `forbidden` | HTTP 401 or 403: the token is wrong, or not allowed | every 60 s |
| `misdirected_host` | HTTP 421: the bridge's `allowedHosts` does not list the `host:port` written in the url | every 60 s |
| `unsupported_version` | the bridge's `v` is above 1 | every 60 s |
| `redirect_refused` | the address answered with a redirect | every 60 s |
| `invalid_config` | enabled without a url or token | when the config changes |
| `rate_limited` | HTTP 429 | after its `Retry-After` |
| `server_error` | HTTP 5xx | backoff |
| `unreachable` | refused, no route, or the name does not resolve | backoff |
| `timeout` | no answer within 3 s (or a fetch written off) | backoff |
| `bad_response` | not a status document, a missing field, a status that is none of the above | backoff |
| `too_large` | more than 64 KiB | backoff |
| `tls_error` | `https` with an untrusted or mismatching certificate | backoff |
| `aborted` | cancelled (shutdown, changed settings); never shown or counted as a failure | in 5 s |

`bridge_model.explain(code, url)` has the fixed English sentence for each (no data from the bridge; a `misdirected_host` sentence
names the `host:port` that was sent).

### 16.8 Tests

`test_config_claude_bridge.py` (the section, the migration, the file modes), `test_bridge_model.py`, `test_bridge_fetch.py` (against a
real loopback server: redirects, oversize, slow-drip deadline, abort, proxy variables, no token anywhere), `test_claude_summary.py`,
`test_ipc_claude.py`, `test_claude_poller.py` (fake clock: gate, backoff, stale, watchdog, secrecy), `test_api_claude_bridge.py` and
`test_service_claude.py`.

### 16.9 The TV strip (`aod/status_strip.py`, group 9410 of `aod.xml`)

A thin strip at the **bottom right** of the AOD shows what the service published (16.6). It is the mirror of the music band
(which holds the bottom left, x 96 to 656): the same two rows, y 930 to 974 and 974 to 1018, at **x 1264 to 1824** (560 px, the
right edge of the safe area; 1264 is 1920 minus the band's 656). Nothing else lives there: the calendar's grid and color key end at
930, the clock, the date and the alarm line of the built-in modes end at 855, the ringing UI is in the middle, and the opaque
pixels of the shipped analog dials end at x 1259 in the first row and x 1216 in the second (a test measures all three faces).
No existing element was moved or resized.

 * **Build.** `plan_strip(summary, now)` is pure (the `Summary` of `ipc.read_claude_status()`, or `None`, and the time in; a
   `StripView` of two lines and their colors out). `StatusStrip` is the thin driver: the window calls `tick` from its own once-a-second
   tick, which reads the property (one property read and a parse of at most 512 bytes), plans, and **writes a label only when its
   text or color changed**, so a steady tick makes no control call. No thread, no network, nothing that can block. Every Kodi call is
   guarded and logged once; a failed write is retried on the next tick. The group is inside root group 9000, so it takes the
   burn-in shift and the dim overlay like every XML control, and it is **hidden while an alarm rings** by the same condition as
   the music band (`!String.IsEqual(Window.Property(ringing),true)`); it is not read at all while ringing. Its window property is
   `claude_strip` (on the AOD window, not the service's `alarmclock.claude_status`). Control ids: group 9410, main line 9411,
   detail line 9412 (the label is `font37`, right aligned, never scrolling).
 * **Absent property: hidden.** The feature is off, the display is not open yet, or nothing has been published.
 * **Colors.** Amber `FFFFD000` when something needs you (the amber of the focused ringing button), red `FFFF5A4F` when something
   failed and nothing needs you, white while agents are working, `B3FFFFFF` (dimmer) when nothing needs attention, `80FFFFFF`
   (dimmest) for "unknown" and "offline". The second line is `99FFFFFF`, except the names of agents that need you, which take the
   urgent color. The quiet states are the only lines that stay up for hours; they are the dimmest, they move with the burn-in
   shift, and no other text is added to the band: no icon, no border, no background.
 * **Text budget.** Both lines are cut to 32 characters (560 px at about 17 px per character of `font37`, an estimate, see the
   device check below). Whole segments are dropped from the end, never half of one, so the most urgent part is always shown; a
   line that still did not fit would be shortened by the label itself.

| Published | Main line | Second line |
|---|---|---|
| none | hidden | hidden |
| `ok`, 1 needs you, 2 working | `Claude: 1 needs you · 2 working` (amber) | the names that need you: `Docs` or `Docs, Home Server +1` |
| `ok`, counts | `Claude: ` and the non-zero counts, most urgent first: `N needs you`, `N failed`, `N working`, `N done`, `N idle`, joined with ` · `, as many as fit | the names of the agents that need you (as many as fit, then `+N`); empty when none needs you |
| `ok`, only stopped agents | `Claude: N stopped` (stopped agents are left out when anything else is counted) | |
| `ok`, no agent at all | `Claude: idle` (the source is ok, so the empty list is real) | |
| `ok` with `why: degraded` | as above | `bridge source degraded` when there are no names to show |
| `source` | `Claude: status unknown` (never idle, never counts) | `bridge source error`, `bridge source is off`, `bridge source degraded` or `no data from the bridge` |
| `offline`, `unauthorized`, `forbidden`, `misdirected_host`, `unsupported_version`, `invalid_config`, `redirect_refused`, `tls_error` | `Claude: offline` | `check bridge settings` |
| `offline`, `unreachable` | `Claude: offline` | `unreachable` |
| `offline`, `timeout` | `Claude: offline` | `no answer` |
| `offline`, `server_error`, `rate_limited`, `bad_response`, `too_large` | `Claude: offline` | `bridge error`, `rate limited`, `unexpected answer`, `answer too large` |
| `offline` with a last good answer `t` | `Claude: offline` | the phrase above and, when it fits, ` · last ok 10:15` (today), `last ok yesterday` or `last ok N days ago` (2 to 99; a time in the future or older is left out) |

The short phrases are the strip's own fixed table (the sentences of `bridge_model.explain` are too long for a line and one of them
names a host); a test requires a phrase for every code in `bridge_model.REASONS` and `check bridge settings` for all of
`CONFIG_REASONS`. The time is 24 hour, whatever the clock shows. The strings are fixed English text like the other XML text; there
is no `strings.po` entry.

**What never appears on the TV:** the token, the URL or host, the bridge's own failure text (`Summary.code`, for example
`command_timeout`), agent ids, session text, or any text of the bridge other than the agent aliases. An alias is shown only after
`bridge_model.clean_text` (control, zero-width and bidirectional characters become spaces, at most 24 characters) and
`formats.neutralise_label` (`[` and `]` become parentheses, so `$INFO[...]` and `[COLOR]` cannot be injected); every other part of a
line is a fixed template or an integer. The strip reads the property only through `ipc.read_claude_status()`.

**Known limit.** In custom mode the user places the layers, so a clock or text at a bottom position (`bl`, `bc` or `br`, or a
freeform layer over the lower right) is drawn above the strip, as it already is above the music band at the lower left. The built-in
digital layout, the analog dial and the calendar never reach it.

**Device checks needed** (none of this could be seen on a real screen): (1) that `font37` is about 17 px per character, so 32
characters fit 560 px (if it is wider, lower `CHAR_PX` in `status_strip.py`; the label truncates meanwhile); (2) that
`setLabel(text, textColor=...)` recolors the XML label (the calendar relies on the same call); (3) the legibility of the dimmest
color at the device's dim level; (4) the cost of polling every 5 s, which is spike 5 and is still open.

Tests: `test_status_strip.py` (every state and wording, zero, one and many, source never idle, the offline reasons and the last good
time, hostile aliases, the size budget, no redraw of an unchanged summary, retries), and the layout and wiring tests in
`test_aod_xml.py` (ids, safe area, below the calendar, clear of the band and of the dial pixels, hidden while ringing, ringing group
still last) and `test_aod_window.py`.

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
- **Music band text scrolls instead of being cut:** the title and the "artist - album" line are handed to Kodi whole (brackets neutralised, a 200-character safety cap), and the two 460 px wide labels (9402, 9403) of the band have `scroll` on, so Kodi scrolls only a line that does not fit; the label is set only when the track changes, so a steady tick never restarts the scroll.
- **Phases 5c and 5d (drag-and-drop, resize handles, layer ordering) are deferred**: they were optional and are not built; the template-first editor ships instead.
- **Extra add-on settings:** `cec_wake` (also ask the TV to switch input), `debug_logging`, `web_ui_allowed_hosts`, and the music options (`aod_during_music`, `music_show_now_playing`, `music_show_cover_art`); they were not in the original settings list.
- **Playback reason "recovery":** rule 3's reason set `{"scheduled", "test"}` gained a third reason, `recovery`, accepted for restore and stop only (never for starting a sound or raising the volume): after a Kodi crash or service stop during an alarm, the service puts back the volume and mute state at the next start and stops a leftover alarm sound.
- **Calendar feeds (config version 2):** `aod.calendar` gained `view` and `feeds`, `CURRENT_VERSION` is 2 (the migration fills the new keys), `config.atomic_write_json` takes an `indent` (the cache is compact), and three routes were added (`GET /api/calendar/status`, `POST /api/calendar/refresh`, `POST /api/calendar/feeds/{id}/refresh`). The service owns a background poller and a cache file, `calendar_cache.json`; section 15 describes all of it. The original table in section 4 shows the v1 calendar block.
- **Calendar TV views (day and month):** `aod.calendar.view` selects a day timeline (default) or a redesigned full-width month grid, both drawn from the feed cache as colored pills in fixed XML control pools (section 15.6); the window property `calendar_view` shows one of two groups. The old right pane and the 9201-9332 control ids are gone; `modes_calendar.py` keeps the Kodi class and re-exports the pure grid functions that moved to `calendar_grid.py`. New files: `calendar_geometry.py`, `calendar_layout.py`, `calendar_views.py`, `tools/generate_pill.py` and `resources/skins/Default/media/pill.png`.
- **Half-hour labels and descender room (1.2.1):** the Day and Week views label every :30 (`HALF_LABEL_COLOR`, dimmer than the hour labels; week ranges over 12 h keep the lines and drop the labels), the grid tints are brighter (hour `50FFFFFF`, :30 `30FFFFFF`; 1.2.0's were 15 and 10 on screen at dim 0.6 and unreadable), pills are at least 30 px with their text 2 px higher (`TEXT_NUDGE_Y`), and the month grid is `GRID_TOP` 182, pitch 118, cell 114 (number line 20 px). New ids: 9720-9731 and 11150-11162. See 15.6.
- **"Updated" stamp under the calendar (1.2.2):** a small right-aligned label on the colour key row (`STAMP_RECT`, ids 9248, 9396, 11458; the key is narrower by `KEY_WIDTH`) shows the newest successful poll of any enabled calendar ("Updated 09:29", "Updated Wed 09:29" when not today, in the calendar's 12h/24h format), plus a red " · N calendars not updating" when a feed's latest attempt failed (`calendar_layout.stamp_text`). The cache file only rewrites `last_ok` hourly, so the poller publishes `{"last_ok": naive local ISO | null, "failing": N}` through the window property `alarmclock.calendar_polled` (`ipc.publish_calendar_polled`, only on change; cleared at service start); the TV reads it every tick and falls back to the cache's feeds until the first publish. The label is not part of the body key.
- **Switching the calendar view with the remote (1.2.3):** as a program (not the screensaver), in calendar mode and not ringing, `ACTION_MOVE_LEFT`/`ACTION_MOVE_RIGHT` cycle day, week, month (`modes_calendar.next_view`). The choice is a `ViewOverride` owned by the window, never written to `config.json`; it ends with the window, is dropped when the saved `aod.calendar.view` changes (hot reload) or while a web preview is up (`AodController.preview_active`), and survives other config changes. `CalendarMode.switch` redraws the header and rebuilds the body once; a shared hint group (ids 9204-9206, outside the three view groups, visible while the window property `calendar_hint` is not empty) shows the view's name for `HINT_SECONDS` (2 s, hidden by the 1 Hz tick, so 2 to 3 s on screen). No API change.
- **Calendar week view and readability (after 1.1.0):** `aod.calendar.view` also accepts `week` (a third group 9203 with its own id block 11000-11459, a time grid fitted to the week's events, hour and half-hour lines), the day view gained half-hour lines (9700-9711), pill text colors are chosen as seen under the dim overlay (formula in 15.6; `text_color_for(fill, dim=0.0)`), and pills are never shorter than 28 px (month pills were 26 px). New code: `calendar_grid.week_dates`/`alarm_dates`, the week functions of `calendar_layout.py`, `WeekView`.
- **Claude agent status (config version 3):** a top-level `claude_bridge` section (outside `aod`), `CURRENT_VERSION` is 3 (the migration adds it), and three routes (`GET, PUT /api/claude-bridge`, `POST /api/claude-bridge/test`). The service owns a second background poller (`claude_poller.py`) that polls a Claude agent bridge only while the AOD window is up and beating and publishes one window property, `alarmclock.claude_status` (at most 512 bytes, `ipc.publish_claude_status`, cleared at service start). The bridge token is write-only (never returned, logged or published). Validation errors are 422 `invalid`, like every other route in this API (the bridge contract's own errors are 400). Section 16 describes all of it.
