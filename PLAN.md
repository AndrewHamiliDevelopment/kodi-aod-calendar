# Kodi AOD + Alarm Add-on Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the `service.alarmclock` Kodi add-on: an alarm clock service plus an always-on display (digital, analog, calendar, custom), configured from a LAN web UI, that never touches normal playback except when a scheduled or test alarm fires.

**Architecture:** One add-on, three cooperating parts. `service.py` runs a 1 Hz loop (alarm engine, config hot-reload) and a stdlib HTTP server thread. `playback.py` is the only module allowed to touch the player or volume, behind a `reason`-gated API and an injectable `KodiPort`. The AOD is a `WindowXML` launched as a separate script; it reads `config.json` itself and receives live updates through window properties and `NotifyAll` (`ipc.py`). The web UI is vanilla-JS static files that talk only to the REST API.

**Tech Stack:** Python 3 (Kodi 19+), `pytest` + `Kodistubs` for tests, Pillow (dev-only, dial-face generation), stdlib `http.server`, vanilla JS ES modules tested with `node --test` (Node 18+), Playwright (via the session's MCP) for browser checks.

**Spec:** `docs/SPEC.md` (v2.1, 13 Nov 2026), the original spec kept unchanged. This plan is self-contained for execution, and the traceability table at the end maps every spec section to a task. Section numbers below (§) refer to the spec.

## Global Constraints

- Add-on id `service.alarmclock`; license `GPL-2.0-or-later` declared in `addon.xml`; `addon.xml` declares `xbmc.service` (library `service.py`) and `xbmc.python.script` (library `default.py`, `<provides>executable</provides>`). Target: Kodi 19+ (`xbmc.python` 3.0.0) on an always-on, non-Android box; Android/Fire TV is a best-effort check only (Task 25). The web UI is English-only; only add-on settings labels go through `strings.po`.
- Repo root is `/root/projects/kodi-aod-alarm`; the add-on lives in `service.alarmclock/` (layout per §3). All test/run commands below run from `service.alarmclock/` with the venv active.
- **Playback etiquette (§2):** only a scheduled alarm or an explicit test alarm may touch the player; gated entry points accept `reason in {"scheduled", "test"}` and raise otherwise; `xbmc.Player`, `Player.*` / `Application.SetVolume` JSON-RPC and `playSFX` appear only in `resources/lib/playback.py`; the alarm takes over (stops current media, never mixes); showing the AOD never interrupts playback; the add-on never changes Kodi's repeat setting (loop on `onPlayBackEnded`).
- Scheduling uses local wall-clock `datetime`, never "plus 24 hours"; the service loop uses `Monitor.waitForAbort(1)`.
- Config: `config.json` with `"version": 1`, validate on load and save, atomic write (temp file then rename), service is the only writer, guarded by a lock.
- Defaults: `grace_minutes` 5, `snooze_minutes` 9, `max_snoozes` 3, `auto_stop_minutes` 30, volume ramp `20 -> 80` over `60` s.
- Default sound: `resources/sounds/default_alarm.wav`, 22.05 kHz, 16-bit, mono, about 10 s, about 450 KB, CC0.
- Custom sounds: `.mp3` / `.wav` only, magic bytes checked (`RIFF....WAVE`; `ID3` or MPEG frame sync), 20 MB per file, stored under a generated id, raw-body `PUT /api/sounds/{filename}` (no multipart).
- Display coordinates are 1920x1080 space; editor safe area about 5% margin; custom layers capped at 20; images PNG/JPG/WebP, at most 1920x1080.
- API: every route requires auth, LAN clients only, refuses to start without a password, CORS off, request-size limits, server is stdlib-only.
- **Non-goals (do not build):** hardware brightness control, streaming or add-on sources for alarm sounds, cloud/multi-device sync or accounts, official Kodi repo submission, TLS, a separate test environment, a deploy script, a private repository (test and production are the same device; releases are manual zip installs).
- Every commit message ends with the trailer `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Plan decisions beyond the spec

The spec is silent or ambiguous on these; the plan fixes them so implementers do not guess. Flag any you disagree with before execution.

- **New modules** (not in §3 layout): `engine.py` (alarm lifecycle), `ipc.py` (window props + NotifyAll), `blobstore.py` (shared upload storage), `media.py` (image store), `kodi_ui.py` (UI/AOD ports), `api.py` + `api_uploads.py` (routes; `server.py` is only the HTTP core), `aod/policy.py`, `aod/formats.py`, `aod/digits.py`, `aod/templates.py`, `aod/ringing.py` (pure logic, no `xbmc` imports where possible), plus `PlaybackReader` (the read-only half of `playback.py`, the only player class the AOD window and web server may import) and `config.atomic_write_json` (shared by config, blob store and the last-tick store).
- **API additions:** `POST /api/login` (sets an HttpOnly `session` cookie so `<audio>`/`<img>` work; `Authorization: Bearer <password>` also accepted for curl; login and static UI files are the only unauthenticated paths), `PATCH /api/sounds/{id}` (rename, §9 needs it), `POST /api/aod/expand`, `POST /api/aod/controls` and `GET /api/aod/templates` (Python stays the single source of template and layout logic), `GET/PUT /api/playback` (the §4 playback options need an editor).
- **Auto-open trigger:** §2 says the AOD auto-opens only when nothing plays but gives no trigger. Plan: setting `auto_open_idle_minutes` (default `0` = never); the service opens the AOD when Kodi has been idle that long and nothing is playing.
- **Snooze and restore (deviates from §5.4/§6):** snooze stops the sound and restores volume and mute (not media); the media snapshot is kept; each re-ring re-reads volume and mute, and if something else is playing at re-ring the whole snapshot is replaced because the user has moved on; media resumes only at dismiss or auto-stop. A snooze request when `snoozes_used == max_snoozes` behaves as dismiss. Auto-stop counts from the start of each ringing period.
- **Screensaver (deviates from rule 5):** inhibit is held while the AOD is open and either idle or ringing.
- **One-shot alarms** set `enabled: false` when the alarm ends (dismiss, auto-stop, max-snooze dismiss), never at fire time; the service does the save through an `on_one_shot_done` callback.
- **Missed alarms:** the engine persists its last tick (`state.json`, saved at most once a minute, clamped to 7 days) so alarms missed while Kodi was off are either rung (within grace) or reported with one summary notification ("Missed alarm: <label> HH:MM" or "Missed N alarms"), as well as logged.
- **Snooze display:** the AOD's next-alarm text shows "Snoozed until HH:MM" while snoozed (the service publishes it through `ipc`).
- **Test alarms:** the web UI asks for confirmation only when `GET /api/state` reports `playing: true`.
- **Loop model:** the 1 Hz loop runs on the service's main thread (not a separate scheduler thread); the HTTP server has its own thread.
- **Deployment:** manual zip install on the same device used for testing; no staging, deploy script or repository. Releases are uniquely versioned, the previous zip is the rollback, and the README carries a post-install smoke checklist (Task 26).
- **Git:** `git init -b main`, no remote, one commit per task. Review pauses after Tasks 8, 11, 17 and 21.
- **Web security:** plain HTTP on the LAN with a shared password is accepted and documented in the README and changelog.
- **Spike-driven display design (Task 2):** Kodi ignores add-on fonts, so the clock is drawn from digit sprites (`resources/media/digits/<style>/`, own geometric artwork generated by `tools/generate_digits.py`, tinted with `setColorDiffuse`); small text uses skin font names (Estuary's `font37`..`font_clock`) and falls back to the default font on other skins. Time and date text is built in Python (`aod/formats.py`, localized names from `xbmc.getLocalizedString`) because Kodi's `System.Time/Date` tokens are quirky. **Digital mode is a built-in layout** (`templates.digital_layers`) drawn by the same `LayerRenderer` as custom mode, not static XML. Analog rotation takes counter-clockwise degrees (`(360 - clockwise) % 360`). The web preview is drawn from controls planned by the server (`POST /api/aod/controls`), so layout code is not duplicated in JavaScript.
- **Layer schema** (undefined in §4): `{id, type, x, y, w, h, opacity}` plus per type: `image {src, fit}`, `ascii {src, text}`, `time {format, show_seconds, size, color, align, style}`, `date {format, size, color, align}`, `text {text, size, color, align}`, `next_alarm {size, color, align}`. `src` is a media id or `builtin:<name>` (bundled `resources/media/<name>.png`, e.g. `builtin:black`). `style` (time layers) is `thin|regular|bold`, `format` is `24h|12h`, `align` is `left|center|right`. List order is z-order. `custom.template` is a template name or `"freeform"`; for templates `layers` stays empty and consumers call `templates.effective_layers()`.
- **Sound reference:** `{"type": "default"}` or `{"type": "custom", "id": "<sound id>"}`.
- **Caps picked:** total sound storage 100 MB, image upload 5 MB each and 50 MB total (as built), web port default 8099, LAN check = client IP is loopback/private/link-local.
- **No web build step:** `resources/web/` holds hand-written ES modules (the spec allows vanilla JS).
- **Grace window** lives only in `config.json` (`playback.grace_minutes`), edited from the web UI; it is not duplicated in `settings.xml`.

## Review Focus

Failure modes the spec implies but its own tests do not cover, most likely first. Each has a pinning test in the task named.

1. **Double fire / wall-clock jumps** (NTP step back, DST fall-back repeats 01:30): the same alarm occurrence must ring once. Task 6.
2. **Hand-edited `config.json` is corrupt or invalid** (bad JSON, `"time": "25:99"`): the service keeps the last good config, logs, and alarms still fire. Tasks 9 and 11.
3. **Alarm edited, disabled, or deleted while ringing or snoozed:** it stops cleanly (restore, back to idle) and never re-fires. Task 6.
4. **Truncated, oversized, or disconnected uploads:** no partial file is left behind and the server keeps serving. Tasks 10 and 20.
5. **Web UI disabled, or its port already in use:** the alarm loop is unaffected; the server error never crashes the service. Task 21.

---

## Task 1: Scaffold, tooling, default sound, choke-point guard

**Files:**
- Create: `service.alarmclock/addon.xml`, `service.py` (stub), `default.py` (stub), `pytest.ini` (`pythonpath = .`, `testpaths = tests`), `requirements-dev.txt` (`pytest`, `Kodistubs`, `Pillow`), `.gitignore` (at repo root: `.venv`, `__pycache__`, `dist/`), `resources/lib/__init__.py`, `resources/lib/log.py`, `resources/__init__.py`
- Move: `generator.py` -> `service.alarmclock/tools/generate_default_alarm.py` (unchanged)
- Create (generated): `resources/sounds/default_alarm.wav`
- Test: `tests/test_default_alarm.py`, `tests/test_addon_xml.py`, `tests/test_choke_point.py`

**Interfaces:**
- Produces: `resources.lib.log` with `debug(msg, *args)`, `info(...)`, `warning(...)`, `error(...)` (prefix `[service.alarmclock]`, wraps `xbmc.log`); `tests/test_choke_point.py::find_violations(root: Path) -> list[str]`.

- [ ] **Step 1: Init repo and env.** `git init -b main` (no remote); first commit `docs: add spec and plan` containing `PLAN.md`, `docs/SPEC.md` and `generator.py` exactly as they are now; then `python3 -m venv .venv && .venv/bin/pip install -r service.alarmclock/requirements-dev.txt`.
- [ ] **Step 2: Write failing tests**

```python
def test_default_alarm_format():           # tests/test_default_alarm.py
    with wave.open(WAV) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 22050)
        assert 10.0 <= w.getnframes() / 22050 <= 10.5
        frames = w.readframes(w.getnframes())
    assert 400_000 <= os.path.getsize(WAV) <= 500_000
    tail = struct.unpack("<%dh" % (22050 * 3 // 10), frames[-22050 * 3 // 10 * 2:])
    assert all(s == 0 for s in tail)       # silent tail so loops restart cleanly

def test_addon_xml():                      # tests/test_addon_xml.py
    root = ET.parse("addon.xml").getroot()
    assert root.get("id") == "service.alarmclock"
    points = {e.get("point"): e.get("library") for e in root.iter("extension")}
    assert points["xbmc.service"] == "service.py" and points["xbmc.python.script"] == "default.py"
    assert root.find(".//license").text == "GPL-2.0-or-later"

@pytest.mark.parametrize("src", ["import xbmc\nxbmc.Player().play('a')\n", "from xbmc import Player\n", "from xbmc import Monitor, Player\n"])
def test_guard_flags_violation(tmp_path, src):  # the guard itself works
    (tmp_path / "x.py").write_text(src)
    assert find_violations(tmp_path)
def test_no_player_calls_outside_playback():
    assert find_violations(ADDON_ROOT) == []   # skips resources/lib/playback.py and tests/
```

`find_violations` regex-matches `xbmc\.Player\b`, `from\s+xbmc\s+import[^\n]*\bPlayer\b`, `Player\.(Open|Stop|PlayPause|Seek|GoTo|SetRepeat|SetShuffle|GetActivePlayers|GetProperties|GetItem)`, `Application\.(SetVolume|SetMute|GetProperties)`, `playSFX`, returning `"path:line: text"`.
- [ ] **Step 3: Run `pytest -q`; expect FAIL** (missing wav / addon.xml / `find_violations`).
- [ ] **Step 4: Implement.** Move the generator, run `python tools/generate_default_alarm.py resources/sounds/default_alarm.wav`; write `addon.xml` (id, version `0.1.0`, `xbmc.python` 3.0.0, both extensions, metadata license, `<platform>all</platform>`); stub entry points that only log; write `log.py` and `find_violations`.
- [ ] **Step 5: Run `pytest -q`; expect all pass.**
- [ ] **Step 6: Commit** `chore: scaffold add-on, default alarm sound, choke-point guard`.

---

## Task 2: On-device spikes (done 2026-11-13; results in `docs/spikes.md`)

**Files:**
- Create: `service.alarmclock/tools/spikes/` (throwaway scripts, excluded from the zip), `docs/spikes.md`

This needs a real Kodi (symlink `service.alarmclock/` into the Kodi `addons` dir). Record each result (yes/no, Kodi version, device, notes) in `docs/spikes.md`.

- [x] **Step 1: Skeleton starts.** Done: both entry points log on the LibreELEC device.
- [x] **Step 2: Spike A (rotation).** Pass: `setAnimations([('conditional', 'effect=rotate start=D end=D center=auto time=0 condition=true')])` re-applies on every call and pivots on the control centre. Kodi rotates counter-clockwise: pass `D = (360 - clockwise_degrees) % 360`.
- [x] **Step 3: Spike B (fonts).** Fail: an add-on `Font.xml` is ignored (Kodi 21.3, skin.estuary) and the skin's largest font is 70 px. Replanned with the user: digit-image sprites drawn from our own geometric artwork for the clock (Tasks 12, 15, 16); skin font names only for small text.
- [x] **Step 4: Spike C (coexistence).** Pass for audio: the window leaves playback untouched; takeover, restore position and re-pause work over JSON-RPC. Video, live TV and `plugin://` items are still to be checked (Task 12 step 5).
- [x] **Step 5: Spike D (formats).** Kodi's `System.Date`/`System.Time` tokens are case-sensitive, a comma breaks the date format, and 12h/24h follows the regional setting. Replanned: time and date text is built in Python (`aod/formats.py`) with localized names from `xbmc.getLocalizedString` (ids 11-17, 41-47, 21-32, 51-62).
- [x] **Step 6: Spike A did not fail,** so Task 13 keeps rotation (with the counter-clockwise conversion).
- [x] **Step 7: Commit** `docs: record on-device spike results` (done).

---

## Task 3: Scheduler (pure Python)

**Files:**
- Create: `resources/lib/scheduler.py`, `tests/helpers.py`, `tests/conftest.py` (fixture `us_eastern`: sets `TZ=EST5EDT,M3.2.0,M11.1.0`, calls `time.tzset()`, restores both afterwards)
- Test: `tests/test_scheduler.py`

**Interfaces:**
- Produces: `@dataclass(frozen=True) Fire(alarm_id: str, fire_at: datetime)`; `next_fire(alarm: dict, after: datetime) -> datetime | None` (strictly after `after`; naive local datetimes); `fires_on(alarm: dict, day: date) -> bool`; `next_alarm(alarms: list[dict], now: datetime) -> tuple[str, datetime] | None`; `due_fires(alarms: list[dict], last_check: datetime, now: datetime, grace_minutes: int) -> tuple[list[Fire], list[Fire]]` returning `(to_fire, skipped_late)`.
- `tests/helpers.py` produces `T(y, m, d, h=0, mi=0, s=0) -> datetime`, `make_alarm(**overrides) -> dict` (§4 example alarm, id `"a1"`), `make_cfg(alarms=None, **playback_overrides) -> dict` (§4 shape).
- Alarm fields used: `enabled`, `time` (`"HH:MM"`), `days` (ISO weekday 1=Mon..7=Sun), `one_shot_date` (`"YYYY-MM-DD"` or null; takes precedence over `days`).

- [ ] **Step 1: Write failing tests**

```python
def test_next_fire_skips_weekend():     # 2026-11-13 is a Friday
    a = make_alarm(time="06:30", days=[1,2,3,4,5])
    assert next_fire(a, T(2026,11,13,7,0)) == T(2026,11,16,6,30)
def test_next_fire_is_strictly_after():
    a = make_alarm(time="06:30", days=[5])
    assert next_fire(a, T(2026,11,13,6,30)) == T(2026,11,20,6,30)
def test_midnight_rollover():
    assert next_fire(make_alarm(time="00:05", days=[1,2,3,4,5,6,7]), T(2026,11,13,23,59)) == T(2026,11,14,0,5)
def test_one_shot_and_disabled():
    a = make_alarm(time="07:00", days=[], one_shot_date="2026-11-14")
    assert next_fire(a, T(2026,11,13,9)) == T(2026,11,14,7,0)
    assert next_fire(a, T(2026,11,14,7,1)) is None
    assert next_fire(make_alarm(enabled=False), T(2026,11,13)) is None
def test_fires_on():
    assert fires_on(make_alarm(days=[1]), date(2026,11,16)) and not fires_on(make_alarm(days=[1]), date(2026,11,17))
def test_due_fire_within_window():
    a = make_alarm(time="06:30", days=[1,2,3,4,5,6,7])
    to_fire, skipped = due_fires([a], T(2026,11,14,6,29,59), T(2026,11,14,6,30,0), 5)
    assert [f.fire_at for f in to_fire] == [T(2026,11,14,6,30)] and skipped == []
def test_missed_while_asleep_is_skipped_beyond_grace():
    a = make_alarm(time="06:30", days=[1,2,3,4,5,6,7])
    to_fire, skipped = due_fires([a], T(2026,11,14,3,0), T(2026,11,14,6,40), 5)
    assert to_fire == [] and len(skipped) == 1
def test_woke_within_grace_still_fires():
    a = make_alarm(time="06:30", days=[1,2,3,4,5,6,7])
    to_fire, _ = due_fires([a], T(2026,11,14,3,0), T(2026,11,14,6,33), 5)
    assert len(to_fire) == 1
def test_dst_spring_forward_gap_still_fires(us_eastern):   # wall clock jumps 01:59:59 -> 03:00:00 while running (1 s of real time)
    a = make_alarm(time="02:30", days=[1,2,3,4,5,6,7])
    to_fire, skipped = due_fires([a], T(2026,3,8,1,59,59), T(2026,3,8,3,0,0), 5)
    assert len(to_fire) == 1 and skipped == []
def test_one_hour_sleep_is_not_mistaken_for_dst(us_eastern):   # same UTC offset, 3601 s gap: the device was asleep
    a = make_alarm(time="06:30", days=[1,2,3,4,5,6,7])
    to_fire, skipped = due_fires([a], T(2026,11,14,5,39,59), T(2026,11,14,6,40,0), 5)
    assert to_fire == [] and len(skipped) == 1
def test_sleep_across_spring_forward_is_still_asleep(us_eastern):   # 00:59:59 -> 04:00:00 wall clock is 2 h real
    a = make_alarm(time="02:30", days=[1,2,3,4,5,6,7])
    to_fire, skipped = due_fires([a], T(2026,3,8,0,59,59), T(2026,3,8,4,0,0), 5)
    assert to_fire == [] and len(skipped) == 1
def test_clock_goes_backwards_returns_nothing():    # DST fall-back / NTP step
    a = make_alarm(time="01:30", days=[1,2,3,4,5,6,7])
    assert due_fires([a], T(2026,11,1,1,59,59), T(2026,11,1,1,0,0), 5) == ([], [])
def test_next_alarm_picks_earliest():
    a, b = make_alarm(id="a", time="08:00"), make_alarm(id="b", time="07:00")
    assert next_alarm([a, b], T(2026,11,16,6,0))[0] == "b"
```

Rule for lateness: a candidate in `(last_check, now]` is skipped-late only if `now - fire_at > grace_minutes` **and** the real time elapsed since `last_check` exceeds 120 s, where real elapsed = `(now - last_check)` minus the change in local UTC offset between the two instants (`dt.astimezone().utcoffset()` on the naive datetimes, which works on Python 3.8). A forward DST jump of a running loop is then about 1 s of real time (not asleep), while a one-hour sleep stays 3,600 s (asleep). Do not special-case gap lengths.
- [ ] **Step 2: Run `pytest tests/test_scheduler.py -q`; expect FAIL** (ImportError).
- [ ] **Step 3: Implement** the four functions with `datetime.combine` / `timedelta(days=1)` stepping on dates (never adding 24 h to a datetime); `due_fires` loops `next_fire` from `last_check` until past `now`.
- [ ] **Step 4: Run; expect all pass.**
- [ ] **Step 5: Commit** `feat: scheduler with DST-safe next-fire and grace window`.

---

## Task 4: `playback.py` core (gate, snapshot, take over, restore)

**Files:**
- Create: `resources/lib/playback.py`, `tests/fakes.py`
- Test: `tests/test_playback_core.py`

**Interfaces:**
- Produces: `class PlaybackReasonError(ValueError)`; `class KodiRpcError(Exception)`; `Protocol KodiPort` with `rpc(method: str, params: dict | None = None) -> dict` (raises `KodiRpcError` on an error reply), `play_file(path: str) -> bool`, `play_sfx(path: str) -> None`, `set_ended_callback(callback: Callable[[], None]) -> None`; `class RealKodi` (implements `KodiPort`; the only place `xbmc.Player`, `xbmc.executeJSONRPC` and `playSFX` appear; its `Player` subclass forwards `onPlayBackEnded`); `@dataclass(frozen=True) VolumeRamp(start: int, end: int, ramp_seconds: int)`; `@dataclass(frozen=True) Snapshot(media_type: str | None, file: str | None, position_s: float, paused: bool, playlist_id: int | None, playlist_position: int | None, volume: int, muted: bool)` with property `has_media`; `class PlaybackReader(kodi: KodiPort | None = None)` with `is_playing() -> bool` and `snapshot() -> Snapshot` (read-only, no reason; the only player class the AOD window and web server may import); `class Playback(PlaybackReader)` constructed as `Playback(kodi: KodiPort | None = None, clock: Callable[[], float] = time.monotonic)` adding the gated methods `take_over(*, reason: str, sound_path: str, fallback_path: str, ramp: VolumeRamp, override_mute: bool) -> bool` (True if some audio path started), `stop_alarm_sound(*, reason: str) -> None`, `restore(snap: Snapshot, *, reason: str, resume_media: bool, restore_volume: bool, restore_mute: bool) -> None`. All methods guarded by one `RLock` (Kodi callbacks arrive on another thread).
- `tests/fakes.py` produces `FakeKodi(now_playing: dict | None = None, volume: int = 50, muted: bool = False)` implementing `KodiPort`: handles `Player.GetActivePlayers/GetProperties/GetItem/Stop/Open/Seek/PlayPause/GoTo`, `Application.GetProperties/SetVolume/SetMute`; attributes `calls: list[tuple]` (every rpc, play_file, play_sfx in order), `mutating_calls` (calls not in the read-only set `{Player.GetActivePlayers, Player.GetProperties, Player.GetItem, Application.GetProperties, Playlist.GetItems}`), `now_playing`, `volume`, `muted`, `fail_play: set[str]` (paths whose `play_file` returns False), `fail_rpc: set[str]` (methods that raise `KodiRpcError`), `fire_ended()` invoking the registered callback, and `start_playing(item: dict)` (sets `now_playing` as if the user had started that media).

- [ ] **Step 1: Write failing tests** (tests use `FakeKodi`; `VIDEO = dict(type="video", file="/m/a.mkv", position_s=123.4, paused=True, playlist_id=1, playlist_position=2)`)

```python
@pytest.mark.parametrize("bad", ["", None, "config", "preview", "SCHEDULED"])
def test_gated_calls_reject_bad_reason(bad):
    k = FakeKodi(VIDEO); p = Playback(k)
    with pytest.raises(PlaybackReasonError): p.take_over(reason=bad, sound_path="s.wav", fallback_path="d.wav", ramp=RAMP, override_mute=True)
    with pytest.raises(PlaybackReasonError): p.stop_alarm_sound(reason=bad)
    with pytest.raises(PlaybackReasonError): p.restore(SNAP, reason=bad, resume_media=True, restore_volume=True, restore_mute=True)
    assert k.calls == []
def test_reads_never_mutate():
    k = FakeKodi(VIDEO); p = Playback(k); p.is_playing(); p.snapshot()
    assert k.mutating_calls == []
def test_reader_exposes_no_gated_methods():     # rule 3: the AOD/web side cannot reach the player
    r = PlaybackReader(FakeKodi(VIDEO)); assert r.is_playing() and r.snapshot().has_media
    assert not any(hasattr(r, n) for n in ("take_over", "stop_alarm_sound", "restore", "tick", "on_playback_ended"))
def test_snapshot_captures_state():
    k = FakeKodi(VIDEO, volume=55, muted=True)
    assert Playback(k).snapshot() == Snapshot("video", "/m/a.mkv", 123.4, True, 1, 2, 55, True)
def test_snapshot_when_idle_has_no_media():
    assert not Playback(FakeKodi()).snapshot().has_media
def test_take_over_stops_media_then_plays_alone():
    k = FakeKodi(VIDEO); p = Playback(k)
    assert p.take_over(reason="scheduled", sound_path="s.wav", fallback_path="d.wav", ramp=RAMP, override_mute=False)
    names = [c[0] for c in k.mutating_calls]
    assert names.index("Player.Stop") < names.index("play_file")
    assert k.now_playing["file"] == "s.wav"            # never both
def test_restore_playlist_item_resumes_position_and_pause():
    k = FakeKodi(VIDEO); p = Playback(k); snap = p.snapshot()
    p.take_over(reason="test", sound_path="s.wav", fallback_path="d.wav", ramp=RAMP, override_mute=False)
    p.stop_alarm_sound(reason="test"); p.restore(snap, reason="test", resume_media=True, restore_volume=True, restore_mute=True)
    assert k.now_playing["playlist_position"] == 2 and abs(k.now_playing["position_s"] - 123.4) < 1 and k.now_playing["paused"]
def test_restore_file_without_playlist_opens_file():       # snapshot with playlist_position=None
    ...assert k.now_playing["file"] == "/m/b.mp3"
@pytest.mark.parametrize("f", ["pvr://channels/tv/1.pvr", "http://x/stream", "rtsp://x/y"])
def test_restore_live_or_stream_never_seeks(f):
    ...assert "Player.Seek" not in [c[0] for c in k.calls]
def test_restore_failure_is_silent():
    k.fail_rpc = {"Player.Open"}; p.restore(snap_with_media, reason="scheduled", resume_media=True, restore_volume=True, restore_mute=True)  # no exception
def test_restore_volume_and_mute_only():
    p.restore(snap_no_media_vol30_unmuted, reason="scheduled", resume_media=True, restore_volume=True, restore_mute=True)
    assert (k.volume, k.muted) == (30, False) and "Player.Open" not in [c[0] for c in k.calls]
def test_restore_respects_flags():
    p.restore(snap, reason="scheduled", resume_media=False, restore_volume=False, restore_mute=False)
    assert k.mutating_calls == []
```
- [ ] **Step 2: Run `pytest tests/test_playback_core.py -q`; expect FAIL** (ImportError).
- [ ] **Step 3: Implement** per the interfaces. `take_over` here does: stop every active player via `Player.Stop`, `play_file(sound_path)`, on failure `play_file(fallback_path)`, set start volume (Task 5 adds the ramp, loop and sfx stage). Streaming schemes that skip seek: `pvr://`, `http://`, `https://`, `rtsp://`, `rtmp://`, `udp://`, `rtp://` (a live stream seen on the device), `mms://`. `KodiPort.rpc()` returns the full JSON-RPC reply dict (callers read `reply["result"]`). `Player.GetItem` must request `"properties": ["file"]` (real Kodi omits `file` otherwise; a missing file means no resumable media) and `FakeKodi` returns `file` only when requested. Restore opens a playlist item (`{"playlistid", "position"}`) only when `playlist_position` is not None AND a read-only `Playlist.GetItems` shows `snap.file` at that position (real Kodi's playlist behavior after `Player.Open` of a single file is unverified), else the file (`FakeKodi(playlist_survives_open=...)` covers both); then waits (polling `Player.GetActivePlayers`, up to 10 s) until a player is active, seeks with `Player.Seek {"playerid", "value": {"time": {hours, minutes, seconds, milliseconds}}}` (local files only; the reply reports a stale position, so `FakeKodi` mimics that and tests verify with `Player.GetProperties`) and re-applies pause with `Player.PlayPause {"playerid", "play": false}` (shapes verified on device in Task 2, spike C); every restore RPC failure is caught and logged.
- [ ] **Step 4: Run; expect all pass, and `pytest tests/test_choke_point.py -q` still passes.**
- [ ] **Step 5: Commit** `feat: reason-gated playback core with snapshot and restore`.

---

## Task 5: `playback.py` ramp, loop, mute override, fallback chain

**Files:**
- Modify: `resources/lib/playback.py`
- Test: `tests/test_playback_alarm_sound.py`

**Interfaces:**
- Consumes: Task 4 `Playback`, `FakeKodi`.
- Produces: `Playback.tick() -> None` (called once per second: volume ramp step, sfx repeat timer); `Playback.on_playback_ended() -> None` (registered via `KodiPort.set_ended_callback`; replays the alarm sound); constants `SFX_REPEAT_SECONDS = 10.5`, `QUICK_END_SECONDS = 2.0`, `QUICK_END_LIMIT = 3`.

- [ ] **Step 1: Write failing tests** (clock is `lambda: t[0]`)

```python
def test_ramp_is_linear_and_stops():
    take_over(ramp=VolumeRamp(20, 80, 60)); assert k.volume == 20
    t[0] = 30; p.tick(); assert k.volume == 50
    t[0] = 60; p.tick(); assert k.volume == 80
    n = len(k.calls); t[0] = 90; p.tick(); assert len(k.calls) == n          # no more SetVolume
def test_zero_ramp_sets_end_volume_immediately():
    take_over(ramp=VolumeRamp(20, 80, 0)); assert k.volume == 80
def test_override_mute_unmutes_and_restore_resets():
    k = FakeKodi(volume=40, muted=True); snap = p.snapshot(); take_over(override_mute=True); assert not k.muted
    p.stop_alarm_sound(reason="scheduled"); p.restore(snap, reason="scheduled", resume_media=False, restore_volume=True, restore_mute=True)
    assert k.muted and k.volume == 40
def test_mute_untouched_when_override_off():
    k = FakeKodi(muted=True); take_over(override_mute=False); assert k.muted
def test_loops_on_ended_without_touching_repeat():
    take_over(); k.fire_ended()
    assert [c for c in k.calls if c[0] == "play_file"].count(("play_file", "s.wav")) == 2
    assert not any("Repeat" in str(c) for c in k.calls)
def test_tight_replay_guard_advances_fallback():
    take_over(); t[0] += 0.1
    for _ in range(QUICK_END_LIMIT + 3): k.fire_ended()       # sound "ends" instantly each time
    assert len([c for c in k.calls if c[0] == "play_file"]) <= 1 + QUICK_END_LIMIT + 1   # bounded, then sfx
    assert any(c[0] == "play_sfx" for c in k.calls)
def test_fallback_chain_custom_then_default_then_sfx():
    k.fail_play = {"s.wav"}; assert take_over(); assert k.now_playing["file"] == "d.wav"
    k2.fail_play = {"s.wav", "d.wav"}; assert take_over2(); assert ("play_sfx", "d.wav") in k2.calls
    t[0] += 11; p2.tick(); assert [c for c in k2.calls if c[0] == "play_sfx"].__len__() == 2   # repeated by timer
def test_everything_fails_returns_false():
    k.fail_play = {"s.wav", "d.wav"}; k.fail_sfx = True; assert take_over() is False
def test_stop_cancels_loop_and_ramp():
    take_over(); p.stop_alarm_sound(reason="scheduled"); n = len(k.calls)
    k.fire_ended(); t[0] += 100; p.tick(); assert len(k.calls) == n
```
(`FakeKodi` gains `fail_sfx: bool`.)
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** Linear ramp `start + (end-start) * min(1, elapsed/ramp_seconds)` rounded, one `Application.SetVolume` per changed value; loop state machine `custom -> default -> sfx` that advances when `play_file` fails or after `QUICK_END_LIMIT` consecutive endings within `QUICK_END_SECONDS` of the last start; `stop_alarm_sound` cancels loop, ramp, and sfx timer, then stops the player.
- [ ] **Step 4: Run `pytest tests/test_playback_core.py tests/test_playback_alarm_sound.py -q`; expect all pass.**
- [ ] **Step 5: Commit** `feat: alarm sound ramp, loop, mute override, fallback chain`.

---

## Task 6: Alarm engine (lifecycle)

**Files:**
- Create: `resources/lib/engine.py`
- Test: `tests/test_engine.py`

**Interfaces:**
- Consumes: `scheduler.due_fires/next_alarm`, `Playback` (Tasks 4-5), `FakeKodi`, `tests.helpers`.
- Produces: `Protocol UiPort` with `show_ringing(label: str, alarm_id: str) -> None`, `show_snoozed(until: datetime) -> None` (clears the ringing state and publishes the snooze time), `show_idle() -> None`, `wake_screen() -> None`, `notify(message: str) -> None`; `Protocol LastTickStore` with `load() -> datetime | None` and `save(when: datetime) -> None`; `class AlarmEngine(get_config: Callable[[], dict], playback: Playback, ui: UiPort, resolve_sound: Callable[[dict], str], default_sound_path: str, last_tick_store: LastTickStore, on_one_shot_done: Callable[[str], None], now: Callable[[], datetime] = datetime.now)` with `tick() -> None` (also calls `playback.tick()`), `fire_test(alarm_id: str) -> bool`, `snooze() -> bool`, `dismiss() -> bool`, `status() -> dict` (`{"state": "idle"|"ringing"|"snoozed", "alarm_id": str|None, "snoozes_used": int, "next_fire": iso|None}`), `next_alarm() -> tuple[str, datetime] | None`. `get_config` returns the §4 shape. Engine guarded by an `RLock` (snooze/dismiss arrive from other threads). Keeps a pruned set of fired `(alarm_id, fire_at)` to dedupe.

- [ ] **Step 1: Write failing tests** (real `Playback(FakeKodi)` unless noted; `now` is a mutable clock)

```python
def test_scheduled_fire_sequence():          # video playing, alarm due 06:30:00
    tick_at(6,30,0)
    assert engine.status()["state"] == "ringing" and ui.events[:2] == [("show_ringing","Weekday wake-up","a1"), ("wake_screen",)]
    names = [c[0] for c in k.mutating_calls]       # Task 5: volume and mute are set before the sound starts
    assert names[0] == "Player.Stop" and names.index("Application.SetVolume") < names.index("play_file")
def test_late_fire_beyond_grace_is_skipped():
    tick_at(5,0,0); tick_at(6,40,0); assert engine.status()["state"] == "idle" and k.mutating_calls == []
def test_dismiss_restores_and_idles():
    ring(); assert engine.dismiss(); assert engine.status()["state"] == "idle" and ui.events[-1] == ("show_idle",)
    assert k.now_playing["file"] == "/m/a.mkv"                       # resume_after_alarm True
def test_snooze_refires_without_resuming_media():
    ring(at=(6,30,10)); assert engine.snooze() and engine.status()["state"] == "snoozed"
    assert "Player.Open" not in [c[0] for c in k.calls]
    tick_at(6,39,9); assert engine.status()["state"] == "snoozed"
    tick_at(6,39,10); assert engine.status()["state"] == "ringing"
def test_snooze_beyond_max_acts_as_dismiss():       # max_snoozes=3
    ring(); [snooze_and_refire() for _ in range(3)]; assert engine.snooze(); assert engine.status()["state"] == "idle"
def test_auto_stop_after_minutes():                 # auto_stop_minutes=30
    ring(at=(6,30,0)); tick_at(6,59,59); assert ringing; tick_at(7,0,0); assert engine.status()["state"] == "idle"
def test_fire_test_uses_reason_test():              # MagicMock(spec=Playback)
    assert engine.fire_test("a1"); assert pb.take_over.call_args.kwargs["reason"] == "test"
    assert engine.fire_test("nope") is False
def test_scheduled_fire_uses_reason_scheduled():
    ...assert pb.take_over.call_args.kwargs["reason"] == "scheduled"
def test_second_alarm_while_ringing_is_ignored():
    ring(); other_alarm_due(); assert pb.take_over.call_count == 1
def test_sound_failure_notifies_but_keeps_ringing():
    pb.take_over.return_value = False; ring(); assert ui.events_contain("notify") and engine.status()["state"] == "ringing"
def test_restore_failure_never_raises_or_notifies_error():
    k.fail_rpc = {"Player.Open"}; ring(); assert engine.dismiss(); assert engine.status()["state"] == "idle"
def test_same_occurrence_never_rings_twice():                       # Review Focus 1
    ring(at=(6,30,0)); engine.dismiss(); tick_at(6,29,58); tick_at(6,30,1); assert engine.status()["state"] == "idle"
def test_alarm_deleted_or_disabled_while_ringing_dismisses():       # Review Focus 3
    ring(); cfg["alarms"] = []; tick_at(6,30,5); assert engine.status()["state"] == "idle" and restored(k)
def test_alarm_deleted_while_snoozed_cancels():
    ring(); engine.snooze(); cfg["alarms"][0]["enabled"] = False; tick_at(6,39,10); assert engine.status()["state"] == "idle" and pb.take_over.call_count == 1
def test_next_alarm_reports_snooze_time():
    ring(at=(6,30,10)); engine.snooze(); assert engine.status()["next_fire"].startswith("2026-11-16T06:39:10")
def test_snooze_shows_snoozed_ui_with_time():
    ring(at=(6,30,10)); engine.snooze(); assert ui.events[-1] == ("show_snoozed", T(2026,11,16,6,39,10))
def test_snooze_restores_volume_and_mute_but_not_media():
    k = FakeKodi(VIDEO, volume=40, muted=True); ring(); engine.snooze()
    assert (k.volume, k.muted) == (40, True) and "Player.Open" not in [c[0] for c in k.calls]
def test_re_ring_recaptures_volume_but_keeps_media_snapshot():
    ring(); engine.snooze(); k.volume = 25; refire(); engine.dismiss()
    assert k.volume == 25 and k.now_playing["file"] == "/m/a.mkv"
def test_re_ring_with_new_media_replaces_whole_snapshot():
    ring(); engine.snooze(); k.start_playing(OTHER); refire(); engine.dismiss(); assert k.now_playing["file"] == OTHER["file"]
def test_one_shot_disabled_when_alarm_ends_not_at_fire():
    ring_one_shot(); assert done_calls == []; engine.dismiss(); assert done_calls == ["a1"]
def test_one_shot_also_disabled_after_auto_stop_and_max_snooze_dismiss(): ...
def test_missed_alarms_raise_one_summary_notification():
    tick_at(6,0,0); tick_at(9,0,0)                      # two alarms missed while asleep
    assert notifies == ["Missed 2 alarms"]              # a single miss reads "Missed alarm: Weekday wake-up 06:30"
def test_restart_uses_persisted_last_tick():
    store.save(T(2026,11,16,6,0,0)); e = new_engine(now=T(2026,11,16,6,32,0)); e.tick(); assert e.status()["state"] == "ringing"   # 06:30 is within the 5 min grace
    store.save(T(2026,11,16,6,0,0)); e = new_engine(now=T(2026,11,16,6,40,0)); e.tick(); assert e.status()["state"] == "idle" and notifies[-1].startswith("Missed alarm")
def test_persisted_gap_is_capped_at_seven_days(): ...  # store 60 days old -> at most 7 days of occurrences evaluated
def test_last_tick_saved_at_most_once_per_minute(): ...
```
- [ ] **Step 2: Run `pytest tests/test_engine.py -q`; expect FAIL.**
- [ ] **Step 3: Implement** the state machine of §6: on fire, check grace (via `due_fires`), `playback.snapshot()`, `ui.show_ringing`, `ui.wake_screen`, `playback.take_over(...)` (volume/override from the alarm and `playback` config); snooze calls `playback.stop_alarm_sound`, then `restore(snap, resume_media=False, restore_volume=True, restore_mute=True)` and `ui.show_snoozed(until)`; each re-ring re-reads volume and mute (if media is playing at re-ring the whole snapshot is replaced, otherwise only volume and mute are refreshed); dismiss/auto-stop call `playback.stop_alarm_sound` then `restore(...)` with the config flags, then `ui.show_idle()`; a ringing or snoozed alarm missing or disabled in the current config is treated as dismiss. One-shot alarms call `on_one_shot_done(alarm_id)` when the alarm ends, never at fire time. Skipped alarms produce one summary `ui.notify`. On construction `last_check` comes from `last_tick_store.load()` (clamped to `now - 7 days`, else `now`), and `tick()` saves `now` when the minute changes; this also lets alarms missed during a restart ring (within grace) or be reported.
- [ ] **Step 4: Run; expect all pass.**
- [ ] **Step 5: Commit** `feat: alarm engine lifecycle with snooze, auto-stop, dedupe`.

---

## Task 7: IPC between service, AOD window, and web server

**Files:**
- Create: `resources/lib/ipc.py`
- Test: `tests/test_ipc.py`

**Interfaces:**
- Produces (module-level, `ADDON_ID = "service.alarmclock"`): `send_command(cmd: str) -> None` (cmd in `{"snooze", "dismiss", "close_aod"}`; `NotifyAll(ADDON_ID, "command", {"cmd": cmd})`), `notify_config_changed() -> None`, `parse_notification(sender: str, method: str, data: str) -> tuple[str, dict] | None` returning `("command", {"cmd": ...})`, `("config_changed", {})`, or `None` for foreign senders/unknown messages (Kodi passes `method` as `"Other.command"` etc.), `publish_ringing(info: dict | None) -> None` / `read_ringing() -> dict | None`, `publish_preview(aod_cfg: dict | None) -> None` / `read_preview() -> dict | None` (JSON in Window(10000) properties `alarmclock.ringing` / `alarmclock.preview`), `publish_snooze(until: datetime | None) -> None` / `read_snooze() -> datetime | None` (property `alarmclock.snooze_until`, ISO string), `publish_aod_open(is_open: bool) -> None` / `is_aod_open() -> bool`, `open_aod() -> None` (`RunScript(service.alarmclock,aod)`).

- [ ] **Step 1: Write failing tests** (monkeypatch `xbmc.executebuiltin` to a recorder and `xbmcgui.Window` to a dict-backed fake)

```python
def test_send_command_builds_notifyall():
    ipc.send_command("snooze"); assert recorded == ['NotifyAll(service.alarmclock,command,{"cmd": "snooze"})']
def test_send_command_rejects_unknown(): pytest.raises(ValueError, ipc.send_command, "format_disk")
def test_parse_notification():
    assert ipc.parse_notification("service.alarmclock", "Other.command", '{"cmd": "dismiss"}') == ("command", {"cmd": "dismiss"})
    assert ipc.parse_notification("other.addon", "Other.command", '{"cmd": "dismiss"}') is None
    assert ipc.parse_notification("service.alarmclock", "Other.command", "not json") is None
    assert ipc.parse_notification("service.alarmclock", "Other.command", '{"cmd": "rm -rf"}') is None
def test_property_round_trips():
    ipc.publish_ringing({"label": "x", "alarm_id": "a1"}); assert ipc.read_ringing()["alarm_id"] == "a1"
    ipc.publish_ringing(None); assert ipc.read_ringing() is None
    ipc.publish_preview({"mode": "analog"}); assert ipc.read_preview() == {"mode": "analog"}
    ipc.publish_aod_open(True); assert ipc.is_aod_open() is True
    ipc.publish_snooze(T(2026,11,16,6,39,10)); assert ipc.read_snooze() == T(2026,11,16,6,39,10)
    ipc.publish_snooze(None); assert ipc.read_snooze() is None
def test_corrupt_property_reads_as_none(): window["alarmclock.preview"] = "{bad"; assert ipc.read_preview() is None
```
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement** with `json` and `xbmc.executebuiltin` / `xbmcgui.Window(10000)`; the command whitelist is a module constant.
- [ ] **Step 4: Run; expect pass; `test_choke_point` still passes.**
- [ ] **Step 5: Commit** `feat: ipc helpers for commands, properties, notifications`.

---

## Task 8: `service.py` with a hardcoded alarm (Phase 1 milestone)

**Files:**
- Modify: `service.py`, `default.py`
- Create: `resources/lib/kodi_ui.py`
- Test: `tests/test_service_boot.py`

**Interfaces:**
- Consumes: `AlarmEngine`, `Playback`/`RealKodi`, `ipc.parse_notification`.
- Produces: `kodi_ui.KodiUi` implementing `UiPort` (for now `show_ringing` logs plus `xbmcgui.Dialog().notification`, `show_idle` and `show_snoozed` are no-ops, `wake_screen` runs the `WakeUp` builtin (the spec's `deactivatescreensaver` does not exist in Kodi 21: its binary only has `activatescreensaver`, `resetscreensaver` and `wakeup`), `notify` shows a notification); `service.build(kodi_port: KodiPort | None = None, now=datetime.now) -> AlarmEngine` (temporary bootstrap config: one alarm at now + 1 minute, default sound; passes an in-memory `LastTickStore` and a no-op `on_one_shot_done`); `service.run() -> None` (loop `while not monitor.waitForAbort(1): engine.tick()`; a `Monitor` subclass maps `ipc` `command` notifications to `engine.snooze()` / `engine.dismiss()`).

- [ ] **Step 1: Write failing test**

```python
def test_build_returns_ticking_engine_with_one_alarm():
    engine = service.build(FakeKodi(), now=lambda: T(2026,11,16,6,0))
    assert engine.next_alarm() is not None and engine.status()["state"] == "idle"
    engine.tick()
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement** as above. **Step 4: Run; expect pass.**
- [ ] **Step 5: Manual milestone on a Kodi device.** Play a video; at the alarm minute confirm: video stops, the default sound plays alone with a rising volume; `curl` Kodi JSON-RPC `JSONRPC.NotifyAll {"sender":"service.alarmclock","message":"command","data":{"cmd":"snooze"}}` stops the sound and it returns after 9 minutes; `{"cmd":"dismiss"}` restores volume and resumes the video at its position. Record the result in `docs/spikes.md`.
- [ ] **Step 6: Commit** `feat: service loop with bootstrap alarm`.

---

## Task 9: Config load, validate, migrate, save

**Files:**
- Create: `resources/lib/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: `aod/templates.TEMPLATE_NAMES` is **not** available yet; define `TEMPLATE_NAMES = ("clock", "clock_date", "image_clock", "ascii_clock", "split", "corner")` as a constant in `config.py` and have Task 15 import it from here.
- Produces: `atomic_write_json(path: str, data: Any) -> None` (temp file in the same directory, then `os.replace`; used by `ConfigStore`, `BlobStore` and the last-tick store); `class ConfigError(ValueError)` (message starts with the field path, e.g. `alarms[0].time`); `DEFAULT_CONFIG: dict` (§4 values, `alarms: []`); `new_alarm(**overrides) -> dict` (uuid4 id, §4 example defaults, `sound: {"type": "default"}`); `validate(cfg: dict) -> dict` (normalized copy; unknown keys dropped); `validate_layers(layers: list[dict]) -> list[dict]`; `migrate(cfg: dict) -> dict`; `read_config(path: str) -> dict` (read-only; defaults on any error; used by the AOD window); `class ConfigStore(path: str)` with `load() -> dict`, `get() -> dict` (deep copy), `update(mutator: Callable[[dict], None]) -> dict` (lock, mutate a copy, validate, atomic save, `revision += 1`), `reload_if_changed() -> bool` (mtime poll; on an invalid or unreadable file keeps the last good config, sets `last_error`, returns False), properties `revision: int`, `last_error: str | None`.
- Validation rules: `time` matches `HH:MM` 00:00-23:59; `days` subset of 1..7; an alarm needs non-empty `days` or a `one_shot_date`; `sound` per the layer/sound decisions above; volumes 0-100, `ramp_seconds >= 0`, `snooze_minutes >= 1`, `max_snoozes >= 0`, `auto_stop_minutes >= 1`; `aod.mode` in `digital|analog|calendar|custom`; colors `#RRGGBB`; `dim_level` 0-1; at most 20 layers, each inside 1920x1080 with `opacity` 0-1 and the per-type fields from the decisions section; `custom.template` in `TEMPLATE_NAMES + ("freeform",)`; `version` greater than 1 raises `ConfigError("newer version")`, missing `version` migrates from v0. AOD enumerations (the spec leaves them open): `common.background.type` in `solid|image` (`value` is `#RRGGBB` or a media id), `burn_in_shift` and `show_next_alarm` booleans; digital `time_format` `24h|12h`, `style` `thin|regular|bold`, `size` `s|m|l|xl`, `date_format` a non-empty string; analog `face` in `classic|minimal|bold`; calendar `first_day` `mon|sun|sat` and `time_format` `24h|12h`; layers: `time.style` `thin|regular|bold`, `time.format` `24h|12h`, `align` `left|center|right`.

- [ ] **Step 1: Write failing tests**

```python
def test_defaults_match_spec():
    c = DEFAULT_CONFIG
    assert c["version"] == 1 and c["alarms"] == [] and c["aod"]["mode"] == "digital"
    assert c["playback"] == {"resume_after_alarm": True, "restore_volume": True, "override_mute": True, "yield_aod_to_playback": True, "grace_minutes": 5}
    assert validate(c) == c
def test_new_alarm_defaults():
    a = new_alarm(time="06:30", days=[1,2,3,4,5])
    assert (a["snooze_minutes"], a["max_snoozes"], a["auto_stop_minutes"]) == (9, 3, 30)
    assert a["volume"] == {"start": 20, "end": 80, "ramp_seconds": 60} and a["sound"] == {"type": "default"} and a["id"]
@pytest.mark.parametrize("patch,path", [({"time": "25:00"}, "alarms[0].time"), ({"time": "6:30"}, "alarms[0].time"),
    ({"days": [0]}, "alarms[0].days"), ({"days": [8]}, "alarms[0].days"), ({"days": []}, "alarms[0]"),
    ({"volume": {"start": 101, "end": 80, "ramp_seconds": 0}}, "alarms[0].volume"), ({"sound": {"type": "tape"}}, "alarms[0].sound")])
def test_invalid_alarm_names_the_field(patch, path):
    with pytest.raises(ConfigError, match=re.escape(path)): validate(cfg_with_alarm(**patch))
def test_invalid_aod_values():
    for bad in ({"mode": "neon"}, ):  ...  # mode, color "red", dim_level 1.5, 21 layers, layer outside 1920x1080, template "nope"
def test_migrate_missing_version_and_future_version():
    assert migrate({"alarms": []})["version"] == 1
    with pytest.raises(ConfigError, match="newer version"): validate({**DEFAULT_CONFIG, "version": 2})
def test_missing_file_creates_defaults(tmp_path):
    s = ConfigStore(str(tmp_path / "config.json")); assert s.load() == DEFAULT_CONFIG and (tmp_path / "config.json").exists()
def test_atomic_save_keeps_old_file_on_failure(tmp_path, monkeypatch):
    s = loaded_store(tmp_path); monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError): s.update(add_alarm)
    assert json.loads(path.read_text()) == before and not list(tmp_path.glob("*.tmp"))
def test_update_is_serialized():
    threads = [Thread(target=lambda: s.update(add_alarm)) for _ in range(8)]; ...; assert len(s.get()["alarms"]) == 8
def test_update_rejects_invalid_mutation_and_keeps_state():
    with pytest.raises(ConfigError): s.update(lambda c: c["alarms"].append({"time": "99:99"})); assert s.get()["alarms"] == []
def test_corrupt_hand_edit_keeps_last_good():           # Review Focus 2
    s = store_with_one_alarm(); path.write_text("{not json"); assert s.reload_if_changed() is False
    assert len(s.get()["alarms"]) == 1 and s.last_error
    write_invalid_time("25:99"); assert s.reload_if_changed() is False and len(s.get()["alarms"]) == 1
    write_valid_two_alarms(); assert s.reload_if_changed() is True and len(s.get()["alarms"]) == 2 and s.revision > r
def test_read_config_falls_back_to_defaults(tmp_path): assert read_config(str(tmp_path / "missing.json")) == DEFAULT_CONFIG
@pytest.mark.parametrize("path,value", [("aod.digital.style", "neon"), ("aod.digital.size", "huge"), ("aod.digital.time_format", "36h"),
    ("aod.calendar.first_day", "tue"), ("aod.analog.face", "gold"), ("aod.common.background.type", "video")])
def test_aod_enumerations_enforced(path, value): ...   # set the path on DEFAULT_CONFIG; ConfigError message starts with the path
```
- [ ] **Step 2: Run `pytest tests/test_config.py -q`; expect FAIL.** **Step 3: Implement** per the interfaces (temp file in the same directory then `os.replace`; `reload_if_changed` compares `os.stat().st_mtime_ns`). **Step 4: Run; expect pass.**
- [ ] **Step 5: Commit** `feat: validated, atomic, hot-reloadable config store`.

---

## Task 10: Blob storage and sounds

**Files:**
- Create: `resources/lib/blobstore.py`, `resources/lib/sounds.py`
- Test: `tests/test_blobstore.py`, `tests/test_sounds.py`

**Interfaces:**
- Produces: `class BlobError(ValueError)` with `.code in {"bad_extension", "bad_magic", "too_large", "quota", "bad_length", "incomplete"}`; `@dataclass(frozen=True) Blob(id: str, display_name: str, ext: str, size: int)`; `class BlobStore(directory: str, kinds: dict[str, Callable[[bytes], bool]], max_file_bytes: int, max_total_bytes: int)` with `save(filename: str, stream: BinaryIO, length: int) -> Blob`, `list() -> list[Blob]`, `get(blob_id: str) -> Blob | None`, `path(blob_id: str) -> str | None`, `rename(blob_id: str, name: str) -> Blob`, `delete(blob_id: str) -> bool` (`kinds` maps extension to a check over the first 16 bytes; metadata in `index.json`, atomic); `sounds.py`: `MAX_SOUND_BYTES = 20 * 1024 * 1024`, `MAX_TOTAL_SOUND_BYTES = 100 * 1024 * 1024`, `class Sounds(data_dir: str, bundled_default: str)` with `list() -> list[dict]` (default first: `{"id": "default", "name": "Default alarm", "builtin": True, ...}`), `save(filename, stream, length) -> dict`, `rename(sound_id, name) -> dict`, `delete(sound_id) -> None` (raises `BlobError` for `"default"`), `file_path(sound_id) -> str | None`, `resolve(sound: dict) -> str` (alarm `sound` dict to a path; the bundled default when the custom id is missing).

- [ ] **Step 1: Write failing tests**

```python
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\0" * 40;  MP3_ID3 = b"ID3\x04\x00" + b"\0" * 40;  MP3_SYNC = b"\xff\xfb\x90\x00" + b"\0" * 40
def test_accepts_valid_wav_and_both_mp3_forms(): ...   # .wav/WAV, .mp3/ID3, .mp3/frame sync -> Blob with display_name, size
def test_rejects_bad_extension(): assert code_of(lambda: s.save("a.exe", io.BytesIO(WAV), len(WAV))) == "bad_extension"
def test_rejects_spoofed_magic():                        # .wav containing MP3, .mp3 containing RIFF, random bytes
    assert code_of(lambda: s.save("a.wav", io.BytesIO(MP3_ID3), len(MP3_ID3))) == "bad_magic"
def test_rejects_oversize_before_reading():
    stream = ExplodingStream(); assert code_of(lambda: s.save("a.wav", stream, 21 * 1024 * 1024)) == "too_large" and not stream.read_called
def test_enforces_total_quota(): ...  # fill to the cap with a small max_total_bytes -> "quota"
def test_reads_only_declared_length():
    b = s.save("a.wav", io.BytesIO(WAV + b"EXTRA"), len(WAV)); assert b.size == len(WAV)
def test_truncated_stream_leaves_no_files():             # Review Focus 4
    assert code_of(lambda: s.save("a.wav", io.BytesIO(WAV[:20]), len(WAV))) == "incomplete"
    assert os.listdir(dir) == [] or os.listdir(dir) == ["index.json"]
def test_path_tricks_are_neutralized():
    b = s.save("../../etc/passwd.wav", io.BytesIO(WAV), len(WAV))
    assert b.display_name == "passwd.wav" and os.path.dirname(store.path(b.id)) == dir and ".." not in os.path.basename(store.path(b.id))
def test_display_name_sanitized_and_truncated(): ...   # control chars stripped, <= 100 chars, unicode kept
def test_rename_delete_list(): ...
def test_sounds_list_has_default_first_and_cannot_delete_it(): ...
def test_resolve_falls_back_to_default_after_delete():
    snd = sounds.save("a.wav", ...); sounds.delete(snd["id"])
    assert sounds.resolve({"type": "custom", "id": snd["id"]}) == BUNDLED and sounds.resolve({"type": "default"}) == BUNDLED
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** Write `index.json` with `config.atomic_write_json`. Stream into a temp file in 64 KiB chunks, count bytes, delete the temp file on any error, then `os.replace` into `<uuid4 hex><ext>`; display name is the basename with control characters stripped. **Step 4: Run; expect pass.**
- [ ] **Step 5: Commit** `feat: blob store and sounds with magic-byte validation`.

---

## Task 11: Service uses config, sounds, and hot reload (Phase 2 milestone)

**Files:**
- Modify: `service.py`
- Test: `tests/test_service_config.py`

**Interfaces:**
- Consumes: `ConfigStore`, `Sounds`, `AlarmEngine`, `Playback`, `KodiUi`.
- Produces: `@dataclass Services(store: ConfigStore, sounds: Sounds, engine: AlarmEngine, playback: Playback)` with `poll() -> None` (`store.reload_if_changed()` then `engine.tick()`); `service.build(data_dir: str, kodi_port: KodiPort | None = None, now=datetime.now, ui: UiPort | None = None) -> Services` (data dir `addon_data/service.alarmclock/`; bundled default from `resources/sounds/default_alarm.wav`). The bootstrap config from Task 8 is removed; `run()` calls `services.poll()` each second. Wiring: a file-backed `LastTickStore` (`addon_data/service.alarmclock/state.json`, written with `config.atomic_write_json`) and `on_one_shot_done = lambda alarm_id: store.update(<set that alarm's enabled to False>)`.

- [ ] **Step 1: Write failing tests**

```python
def test_hand_edited_config_changes_next_alarm(tmp_path):
    svc = service.build(str(tmp_path), FakeKodi(), now=clock); assert svc.engine.next_alarm() is None
    write_config(tmp_path, alarms=[make_alarm(time="06:30")]); svc.poll()
    assert svc.engine.next_alarm()[0] == "a1"
def test_corrupt_edit_keeps_old_alarm_firing(tmp_path):              # Review Focus 2
    svc = build_with_alarm(tmp_path); (tmp_path / "config.json").write_text("{oops")
    clock.set(6,30,0); svc.poll(); assert svc.engine.status()["state"] == "ringing"
def test_custom_sound_missing_at_fire_time_uses_default(tmp_path):
    ...alarm sound {"type": "custom", "id": "gone"}; fire; assert k.now_playing["file"].endswith("default_alarm.wav")
def test_one_shot_is_disabled_in_config_after_dismiss(tmp_path):
    svc = build_with_alarm(tmp_path, one_shot_date="2026-11-16"); ring(svc); svc.engine.dismiss()
    assert svc.store.get()["alarms"][0]["enabled"] is False and json.load(open(tmp_path / "config.json"))["alarms"][0]["enabled"] is False
def test_last_tick_survives_service_restart(tmp_path):                # alarm missed while Kodi was off but within grace still rings
    svc = build_with_alarm(tmp_path, now=clock_at(6, 0, 0)); svc.poll(); svc2 = service.build(str(tmp_path), FakeKodi(), now=clock_at(6, 32, 0)); svc2.poll()
    assert svc2.engine.status()["state"] == "ringing"
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect pass.**
- [ ] **Step 5: Manual milestone.** On a device, hand-edit `config.json` and confirm alarms and sounds change within a few seconds without restarting Kodi.
- [ ] **Step 6: Commit** `feat: service wired to config store and sounds`.

---

## Task 12: AOD window shell, policy, formats, digit sprites (Phase 3a)

**Files:**
- Create: `resources/skins/Default/1080i/aod.xml`, `resources/lib/aod/__init__.py`, `aod/window.py`, `aod/policy.py`, `aod/formats.py`, `aod/digits.py`, `tools/generate_digits.py`, `resources/media/digits/<style>/{0,1,2,3,4,5,6,7,8,9,colon}.png` (generated; styles `thin|regular|bold`)
- Modify: `default.py` (launches the window; argv `aod`), `service.py` (auto-open via `policy`), `resources/settings.xml` + `strings.po` entry for `auto_open_idle_minutes` (full settings come in Task 21)
- Test: `tests/test_aod_policy.py`, `tests/test_aod_formats.py`, `tests/test_digits.py`, `tests/test_digit_sprites.py`

Spike results shape this task (see Task 2): Kodi ignores an add-on `Font.xml`, so none is shipped; the clock is drawn from digit sprites and time/date text is built in Python. The window here only provides background, dim, burn-in, yield and screensaver inhibit; digital and custom modes are drawn by the layer renderer in Task 16.

**Interfaces:**
- Consumes: `config.read_config`, `ipc.*`, `PlaybackReader.is_playing()` (read-only; the window never imports `Playback`), `scheduler.next_alarm`.
- Produces: `policy.should_auto_open(is_playing: bool, idle_seconds: float, idle_minutes_setting: int, window_open: bool) -> bool`; `policy.should_close_on_playback(auto_opened: bool, yield_cfg: bool, is_playing: bool, ringing: bool) -> bool`; `policy.wants_inhibit(window_open: bool, is_playing: bool, ringing: bool) -> bool` (open and either idle or ringing); `policy.burn_in_offset(minute_of_day: int, radius: int = 8) -> tuple[int, int]`.
- `formats` (pure; `KodiNames` imports `xbmc` lazily): `Protocol Names` with `weekday_long(i)`, `weekday_short(i)` (0 = Monday), `month_long(i)`, `month_short(i)` (0 = January), each returning `str`; `ENGLISH: Names`; `class KodiNames` (uses `xbmc.getLocalizedString(11 + i)`, `41 + i`, `21 + i`, `51 + i`); `format_time(now: datetime, time_format: str, show_seconds: bool) -> tuple[str, str]` returning `(digits, suffix)`, e.g. `("06:30", "")`, `("6:05:09", "PM")`; `format_date(day: date, fmt: str, names: Names) -> str` (tokens `dddd ddd dd d MMMM MMM MM M yyyy yy`; `'quoted'` text is literal; everything else, including commas, is literal); `format_next_alarm(nxt: tuple[str, datetime] | None, names: Names) -> str` (`"Alarm Mon 06:30"`, `""` when none); `format_snooze(until: datetime | None) -> str` (`"Snoozed until 06:39"`, `""` for None; the window shows it instead of the next-alarm text while `ipc.read_snooze()` is set); `font_for_px(px: int) -> str` (`<=37` `font37`, `<=45` `font45`, `<=52` `font52_title`, `<=60` `font60`, else `font_clock`; skin font names, so another skin falls back to its default font; used by Tasks 13, 14 and 16).
- `digits` (pure): `DIGIT_STYLES = ("thin", "regular", "bold")`; `GLYPHS = "0123456789:"`; `SOURCE_HEIGHT = 480`; `ADVANCE = {digits: 0.60, ":": 0.28, " ": 0.28}` (advance width divided by digit height; shared with the generator); `glyph_texture(char: str, style: str) -> str` (`"builtin:digits/<style>/<name>"`, name `colon` for `:`); `@dataclass(frozen=True) Glyph(char, x, y, w, h, texture)`; `row_width(text: str, height_px: int) -> int`; `plan_digit_row(text: str, height_px: int, style: str, align: str = "left", box_w: int | None = None) -> list[Glyph]` (spaces advance but yield no glyph; glyphs packed by advance, `x` relative to the row origin or aligned inside `box_w`); `fit_height(template: str, max_width: int) -> int` (largest height at which `template` fits `max_width`).
- `class AodWindow(xbmcgui.WindowXML)` with `__init__(self, *args, auto_opened: bool = False, **kwargs)` (extra keyword arguments work, verified in Task 2), a 1 s tick thread, a `Monitor` subclass for `ipc.parse_notification`; window properties `mode`, `dim`, `ringing`.

- [ ] **Step 1: Write failing tests**

```python
def test_auto_open_only_when_idle_long_enough_and_nothing_plays():
    assert policy.should_auto_open(False, 600, 5, False) is True
    assert policy.should_auto_open(True, 600, 5, False) is False        # playing
    assert policy.should_auto_open(False, 100, 5, False) is False       # not idle long enough
    assert policy.should_auto_open(False, 600, 0, False) is False       # setting off
    assert policy.should_auto_open(False, 600, 5, True) is False        # already open
def test_closes_only_auto_opened_when_playback_starts_and_not_ringing():
    assert policy.should_close_on_playback(True, True, True, False) is True
    assert policy.should_close_on_playback(False, True, True, False) is False   # user opened it: stays
    assert policy.should_close_on_playback(True, False, True, False) is False   # yield disabled
    assert policy.should_close_on_playback(True, True, True, True) is False     # the alarm itself is playing
    assert policy.should_close_on_playback(True, True, False, False) is False
def test_inhibit_only_while_open_and_idle_or_ringing():
    assert policy.wants_inhibit(True, False, False) and not policy.wants_inhibit(True, True, False)
    assert policy.wants_inhibit(True, True, True)                     # the alarm itself is playing: keep the screen awake
    assert not policy.wants_inhibit(False, False, False) and not policy.wants_inhibit(False, True, True)
def test_burn_in_is_bounded_deterministic_and_moves():
    pts = [policy.burn_in_offset(m) for m in range(1440)]
    assert all(abs(x) <= 8 and abs(y) <= 8 for x, y in pts) and pts == [policy.burn_in_offset(m) for m in range(1440)]
    assert all(pts[i] != pts[i + 1] for i in range(1439))

def test_format_time():                                              # tests/test_aod_formats.py
    assert formats.format_time(T(2026,11,16,6,30,5), "24h", False) == ("06:30", "")
    assert formats.format_time(T(2026,11,16,6,30,5), "24h", True) == ("06:30:05", "")
    assert formats.format_time(T(2026,11,16,18,5,9), "12h", True) == ("6:05:09", "PM")
    assert formats.format_time(T(2026,11,16,0,0,0), "12h", False) == ("12:00", "AM")
    assert formats.format_time(T(2026,11,16,12,15,0), "12h", False) == ("12:15", "PM")
def test_format_date_tokens():                                       # 2026-11-13 is a Friday
    d = date(2026,11,13)
    assert formats.format_date(d, "dddd, d MMMM", formats.ENGLISH) == "Friday, 13 November"   # Kodi's own tokens reject commas
    assert formats.format_date(d, "ddd d MMM yyyy", formats.ENGLISH) == "Fri 13 Nov 2026"
    assert formats.format_date(date(2026,3,5), "dd/MM/yy", formats.ENGLISH) == "05/03/26"
    assert formats.format_date(date(2026,3,5), "d.M.yyyy", formats.ENGLISH) == "5.3.2026"
    assert formats.format_date(d, "d 'of' MMMM", formats.ENGLISH) == "13 of November"
def test_format_date_uses_injected_names(): ...     # a fake Names returning "vendredi"/"novembre" shows up in "dddd d MMMM"
def test_kodi_names_use_localized_string_ids(monkeypatch):
    calls = []; monkeypatch.setattr(xbmc, "getLocalizedString", lambda n: calls.append(n) or "x")
    k = formats.KodiNames(); k.weekday_long(0); k.weekday_short(6); k.month_long(0); k.month_short(11)
    assert calls == [11, 47, 21, 62]
def test_next_alarm_text():
    assert formats.format_next_alarm(("a1", T(2026,11,16,6,30)), formats.ENGLISH) == "Alarm Mon 06:30" and formats.format_next_alarm(None, formats.ENGLISH) == ""
def test_snooze_text():
    assert formats.format_snooze(T(2026,11,16,6,39,10)) == "Snoozed until 06:39" and formats.format_snooze(None) == ""

def test_font_for_px_thresholds(): assert [formats.font_for_px(p) for p in (30, 37, 45, 52, 60, 70, 200)] == ["font37", "font37", "font45", "font52_title", "font60", "font_clock", "font_clock"]

def test_digit_row_geometry():                                       # tests/test_digits.py
    row = digits.plan_digit_row("06:30", 200, "regular")
    assert [g.char for g in row] == list("06:30") and all(g.h == 200 for g in row) and row[0].x == 0
    assert row[1].x == row[0].x + row[0].w and digits.row_width("06:30", 200) == row[-1].x + row[-1].w
def test_digit_row_alignment_in_box():
    w = digits.row_width("06:30", 200)
    assert digits.plan_digit_row("06:30", 200, "thin", "center", 1000)[0].x == (1000 - w) // 2
    assert digits.plan_digit_row("06:30", 200, "thin", "right", 1000)[0].x == 1000 - w
def test_digit_row_scales_with_height(): assert abs(digits.row_width("08:15", 400) - 2 * digits.row_width("08:15", 200)) <= 5
def test_glyph_textures(): assert digits.glyph_texture("0", "thin") == "builtin:digits/thin/0" and digits.glyph_texture(":", "bold") == "builtin:digits/bold/colon"
def test_fit_height_never_overflows():
    h = digits.fit_height("88:88:88", 1728); assert digits.row_width("88:88:88", h) <= 1728 and digits.row_width("88:88:88", h + 1) > 1728
    assert digits.fit_height("88:88", 10_000) >= 480
def test_unknown_char_or_style_raises():
    with pytest.raises(ValueError): digits.plan_digit_row("6x30", 200, "regular")
    with pytest.raises(ValueError): digits.plan_digit_row("06:30", 200, "neon")

def test_sprites_exist_with_expected_geometry():                     # tests/test_digit_sprites.py (run after the generator)
    for style in digits.DIGIT_STYLES:
        for ch in digits.GLYPHS:
            img = Image.open(sprite_path(style, ch)).convert("RGBA")
            assert img.height == 480 and img.width == round(digits.ADVANCE[ch] * 480)
            assert {p[:3] for p in img.getdata() if p[3] > 0} <= {(255, 255, 255)}            # white; tinted at runtime
def test_heavier_styles_cover_more_pixels():
    area = lambda s: sum(p[3] > 0 for p in Image.open(sprite_path(s, "8")).convert("RGBA").getdata())
    assert area("thin") < area("regular") < area("bold")
```
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement** `policy`, `formats`, `digits` (pure) and `tools/generate_digits.py` (Pillow: draw `0-9` and the colon as stroked paths in three weights, stroke width about 4%, 8% and 14% of the height, 4x supersampling downsampled with LANCZOS, white on transparent, advance widths from `digits.ADVANCE`; own artwork, same licence as the add-on, list in `changelog.txt`), then run the generator and commit the PNGs. Then the window shell: `aod.xml` with a top-level group (burn-in shift), background (solid color via a tinted image, or an image from config), a dim overlay with alpha from `dim_level` above content, hidden `ringing` group placeholder and a small placeholder label in the default font (removed in Task 16). `onInit` publishes `ipc.publish_aod_open(True)` and holds `InhibitScreensaver(true)` only while `wants_inhibit`; the tick closes the window when `should_close_on_playback(...)`; it never calls any player API (reads `PlaybackReader.is_playing()` only). `service.py` opens the window when `should_auto_open(...)` using `xbmc.getGlobalIdleTime()`.
- [ ] **Step 4: Run `pytest -q`; expect all pass (including the choke-point guard).**
- [ ] **Step 5: Manual check on the device (deploy loop in `docs/spikes.md`).** Open via `RunScript(service.alarmclock)` while music plays, and again while a **video** plays (the case Task 2 could not test): playback untouched, no forced fullscreen. With the setting at 1 minute and nothing playing the window opens by itself and closes when playback starts; opened manually it stays open. Record the results, including the video check, in `docs/spikes.md`.
- [ ] **Step 6: Commit** `feat: AOD window shell, policy, formats, digit sprites`.

---

## Task 13: Analog mode (Phase 3b)

**Files:**
- Create: `resources/lib/aod/modes_analog.py`, `tools/generate_faces.py`, `resources/media/analog/<face>/{dial,hour,minute,second,cap}.png` (generated), `tests/fixtures/angles.json`
- Modify: `resources/skins/Default/1080i/aod.xml` (analog group), `aod/window.py`
- Test: `tests/test_modes_analog.py`, `tests/test_faces.py`

**Interfaces:**
- Produces: `hand_angles(hour: int, minute: int, second: float, smooth_seconds: bool) -> tuple[float, float, float]` (degrees clockwise from 12; second is floored unless smooth); `kodi_rotation(clockwise_deg: float) -> float` (Kodi rotates counter-clockwise: `(360 - deg) % 360`); `FACES = ("classic", "minimal", "bold")`; `class AnalogMode(window, cfg)` with `apply(cfg) -> None`, `tick(now: datetime) -> None` (rotates the three hand controls with `setAnimations`, throttled to angle changes).
- `tests/fixtures/angles.json`: cases shared with the web preview (Task 22).

- [ ] **Step 1: Write failing tests**

```python
CASES = json.load(open("tests/fixtures/angles.json"))   # [{"h":3,"m":0,"s":0,"smooth":false,"expect":[90,0,0]}, ...]
@pytest.mark.parametrize("c", CASES)
def test_hand_angles_fixture(c): assert hand_angles(c["h"], c["m"], c["s"], c["smooth"]) == pytest.approx(c["expect"])
def test_kodi_rotation_is_counter_clockwise():
    assert [kodi_rotation(d) for d in (0, 90, 180, 270, 45, 360)] == [0, 270, 180, 90, 315, 0] and kodi_rotation(187.75) == pytest.approx(172.25)
# fixture must include: 3:00:00 -> (90,0,0); 12:30:00 -> (15,180,0); 6:15:30 -> (187.75,93,180); 6:15:30.5 smooth -> second 183, not smooth -> 180
def test_every_face_has_consistent_layers():           # tests/test_faces.py
    for face in FACES:
        sizes = {Image.open(p).size for p in face_pngs(face)}
        assert len(sizes) == 1
        hand = Image.open(face_path(face, "minute")).convert("RGBA"); w, h = hand.size
        top = first_opaque_row(hand); assert abs(opaque_center_x(hand, top) - w / 2) <= 4 and last_opaque_row(hand) >= h // 2
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement** `hand_angles`, `tools/generate_faces.py` (Pillow; dial-sized transparent PNGs, hands drawn pointing up so `center=auto` rotates about the dial center; own artwork, list in `changelog.txt`), the analog `aod.xml` group (dial, hour, minute, optional second, cap, optional date label), and window wiring honoring `analog.*` config (`face`, `show_seconds`, `smooth_seconds`, `hand_color`, `show_date`); `AnalogMode.tick` passes `kodi_rotation(angle)` to `setAnimations` (`%.1f` degrees; if Kodi rejects fractional degrees, round to int); the date label uses `formats.format_date(..., formats.KodiNames())` with a skin font name from `formats.font_for_px`.
- [ ] **Step 4: Run; expect pass.**
- [ ] **Step 5: Manual check + measurement.** On the target (and a low-end device if available) confirm hands track real time; measure tick duration with `smooth_seconds` on; if it exceeds 100 ms, make smooth seconds fall back to once per second and note it in `docs/spikes.md`.
- [ ] **Step 6: Commit** `feat: analog AOD mode with generated faces`.

---

## Task 14: Calendar mode (Phase 3c)

**Files:**
- Create: `resources/lib/aod/modes_calendar.py`, `tests/fixtures/grids.json`
- Modify: `resources/skins/Default/1080i/aod.xml` (42 label pool, highlight, right pane), `aod/window.py`
- Test: `tests/test_modes_calendar.py`

**Interfaces:**
- Consumes: `scheduler.fires_on`.
- Produces: `month_grid(year: int, month: int, first_day: str) -> list[int | None]` (always 42 entries; `first_day in {"mon", "sun", "sat"}`); `week_numbers(year: int, month: int) -> list[int]` (6 ISO week numbers for Monday-first grids; ignored for other first days); `alarm_days(alarms: list[dict], year: int, month: int) -> set[int]`; `weekday_order(first_day: str) -> list[int]` (weekday indexes for the header row, 0 = Monday: `mon` -> `[0..6]`, `sun` -> `[6,0,1,2,3,4,5]`, `sat` -> `[5,6,0,1,2,3,4]`); `class CalendarMode(window, cfg)` with `apply(cfg)`, `tick(now)` (rebuilds when the date changes, highlights today, marks alarm days if `mark_alarm_days`).

- [ ] **Step 1: Write failing tests**

```python
def test_november_2026_monday_first():                 # Nov 1 2026 is a Sunday
    g = month_grid(2026, 11, "mon"); assert len(g) == 42 and g[6] == 1 and g[35] == 30 and g[:6] == [None] * 6 and g[36:] == [None] * 6
def test_sunday_first(): assert month_grid(2026, 11, "sun")[0] == 1
def test_leap_february(): assert sum(d is not None for d in month_grid(2028, 2, "mon")) == 29
def test_week_numbers(): assert week_numbers(2026, 11) == [44, 45, 46, 47, 48, 49]
def test_weekday_order(): assert weekday_order("mon") == list(range(7)) and weekday_order("sun")[0] == 6 and weekday_order("sat")[:2] == [5, 6]
def test_alarm_days():
    a = make_alarm(days=[1], time="06:30"); assert alarm_days([a], 2026, 11) == {2, 9, 16, 23, 30}
    assert alarm_days([make_alarm(days=[], one_shot_date="2026-11-14")], 2026, 11) == {14}
    assert alarm_days([make_alarm(enabled=False)], 2026, 11) == set()
# tests/fixtures/grids.json holds the same cases for the web preview (Task 22)
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement** with `calendar.Calendar(firstweekday=...)`; the month header uses `formats.format_date(today, "MMMM yyyy", formats.KodiNames())` and the weekday headers use `KodiNames().weekday_short(i)` in `weekday_order(first_day)`; the right pane shows time (skin font `font_clock`, 70 px), date and next alarm as plain labels (no sprites, so this task does not depend on Task 16). **Step 4: Run; expect pass.**
- [ ] **Step 5: Manual check.** Window shows the correct month, today highlighted, alarm days marked, and rolls over at midnight (set the device clock to 23:59 to verify).
- [ ] **Step 6: Commit** `feat: calendar AOD mode`.

---

## Task 15: Custom mode templates (pure)

**Files:**
- Create: `resources/lib/aod/templates.py`, `resources/media/black.png`
- Test: `tests/test_templates.py`

**Interfaces:**
- Consumes: `config.TEMPLATE_NAMES`, `config.validate_layers`.
- Produces: `SIZE_PX = {"s": 120, "m": 200, "l": 320, "xl": 480}`; `SAFE_X, SAFE_Y = 96, 54`; `expand(template: str, params: dict) -> list[dict]` (layers per the layer schema; params merged over defaults); `effective_layers(custom_cfg: dict) -> list[dict]` (`custom_cfg["layers"]` when `template == "freeform"`, else `expand(...)`); `digital_layers(digital_cfg: dict, show_next_alarm: bool) -> list[dict]` (the digital mode as layers: a `time` layer with the config's `format`, `show_seconds`, `style`, `size` (px from `SIZE_PX`, clamped with `digits.fit_height`) and `color`; a `date` layer when `show_date`, using `date_format`; a `next_alarm` layer when `show_next_alarm`; centered inside the safe area); every template accepts an optional `style` (`thin|regular|bold`, default `regular`) for its time layer and clamps time layers with `digits.fit_height`; `describe() -> list[dict]` (`[{"name", "label", "params": [{"key", "type": "select|color|media|number", "label", "options"?, "default"}]}]`). Templates and params (§7): `clock` (position 3x3 grid `tl|tc|tr|ml|mc|mr|bl|bc|br`, size, color), `clock_date` (position, layout `stacked|inline`, time_size, date_size, color), `image_clock` (image, fit, overlay 0-1 darkness via `builtin:black` at that opacity, clock_position), `ascii_clock` (art, side `left|right`, clock_position), `split` (media, kind `image|ascii`, side, time and date on the other half), `corner` (image, clock_position corner, clock_size).

- [ ] **Step 1: Write failing tests**

```python
@pytest.mark.parametrize("name", config.TEMPLATE_NAMES)
def test_every_template_expands_valid_layers_within_safe_area(name):
    layers = expand(name, {}); assert 1 <= len(layers) <= 20 and config.validate_layers(layers) == layers
    for l in layers:
        if l["type"] in ("time", "date", "text", "next_alarm"):
            assert l["x"] >= SAFE_X and l["y"] >= SAFE_Y and l["x"] + l["w"] <= 1920 - SAFE_X and l["y"] + l["h"] <= 1080 - SAFE_Y
def test_clock_positions_map_to_grid_cells():
    tl, br = expand("clock", {"position": "tl"})[0], expand("clock", {"position": "br"})[0]
    assert tl["x"] < br["x"] and tl["y"] < br["y"] and tl["type"] == "time"
def test_image_clock_overlay_uses_builtin_black_with_opacity():
    layers = expand("image_clock", {"image": "m1", "overlay": 0.5})
    assert layers[0]["src"] == "m1" and layers[1]["src"] == "builtin:black" and layers[1]["opacity"] == 0.5
def test_split_puts_clock_on_other_side():
    left = expand("split", {"media": "m1", "kind": "image", "side": "left"}); art = next(l for l in left if l["type"] == "image"); t = next(l for l in left if l["type"] == "time")
    assert art["x"] + art["w"] <= 960 and t["x"] >= 960
def test_unknown_template_and_bad_param_raise():
    with pytest.raises(ValueError): expand("nope", {})
    with pytest.raises(ValueError): expand("clock", {"position": "zz"})
def test_effective_layers_freeform_returns_stored_layers():
    stored = [{"id": "l1", "type": "text", ...}]; assert effective_layers({"template": "freeform", "layers": stored, "params": {}}) == stored
def test_describe_covers_every_template(): assert [d["name"] for d in describe()] == list(config.TEMPLATE_NAMES)
CFG = dict(time_format="12h", show_seconds=True, show_date=True, date_format="dddd, d MMMM", style="bold", size="xl", color="#FFFFFF")
def test_digital_layers_follow_config():
    layers = digital_layers(CFG, show_next_alarm=True); t = layers[0]
    assert [l["type"] for l in layers] == ["time", "date", "next_alarm"] and (t["style"], t["format"], t["show_seconds"], t["color"]) == ("bold", "12h", True, "#FFFFFF")
    assert layers[1]["format"] == "dddd, d MMMM" and config.validate_layers(layers) == layers
def test_digital_layers_omit_disabled_parts(): assert [l["type"] for l in digital_layers({**CFG, "show_date": False}, False)] == ["time"]
def test_widest_time_text_is_clamped_to_fit_the_safe_area():          # xl with seconds would be wider than the screen at 480 px
    t = digital_layers(CFG, False)[0]
    assert t["size"] < SIZE_PX["xl"] and digits.row_width("88:88:88", t["size"]) <= 1920 - 2 * SAFE_X and t["x"] >= SAFE_X
    assert digital_layers({**CFG, "show_seconds": False}, False)[0]["size"] == SIZE_PX["xl"]       # no seconds: full size fits
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement** (every returned layer is fully populated, with `id`, `opacity` 1.0 and all per-type fields, so `config.validate_layers(layers) == layers` holds; pure; no `xbmc` import; `black.png` generated by `tools/generate_faces.py` or a one-off Pillow call; digit width metrics come from `digits.py`). **Step 4: Run; expect pass.**
- [ ] **Step 5: Commit** `feat: custom-mode template expansion`.

---

## Task 16: Layer renderer, digital and custom modes (Phase 3d)

**Files:**
- Create: `resources/lib/aod/modes_custom.py`
- Modify: `aod/window.py` (digital mode renders `templates.digital_layers(...)` and custom mode renders `templates.effective_layers(...)`, both through `LayerRenderer`; remove the Task 12 placeholder label)
- Test: `tests/test_modes_custom.py`

**Interfaces:**
- Consumes: `templates.effective_layers`, `templates.digital_layers`, `formats.format_time/format_date/format_next_alarm/format_snooze/font_for_px/Names`, `digits.plan_digit_row/glyph_texture`, media resolution (`builtin:<name>` to `resources/media/<name>.png`, which covers `builtin:digits/<style>/<glyph>` and `builtin:black`; other ids to the media store path from Task 20, so until Task 20 lands the window's resolver returns None for non-builtin ids; missing files are skipped).
- Produces: `@dataclass(frozen=True) RenderContext(names: Names, next_alarm: tuple[str, datetime] | None, snooze_until: datetime | None)`; `@dataclass(frozen=True) ControlSpec(kind: str, x: int, y: int, w: int, h: int, texture: str | None, text: str | None, font: str | None, color: str | None, align: str | None, opacity: float)` where `kind in {"image", "label"}` (a `time` layer becomes one tinted `image` per glyph plus, in 12h mode, a small `label` for AM/PM; `date`, `text` and `next_alarm` layers become `label`s; `image` and `ascii` layers become `image`s); `plan_controls(layers: list[dict], resolve_media: Callable[[str], str | None], now: datetime, ctx: RenderContext) -> list[ControlSpec]` (pure; layer order preserved; unresolvable media dropped; the server also uses it, Task 19); `class LayerRenderer(window, resolve_media)` with `apply(layers: list[dict]) -> None`, `tick(now: datetime, ctx: RenderContext) -> None` (replans; when the structure (kinds, geometry, count) is unchanged only textures, text and colors are updated with `setImage`/`setLabel`/`setColorDiffuse`, otherwise controls are rebuilt with `removeControl`/`addControl`), `set_offset(dx: int, dy: int) -> None` (re-positions every created control with `setPosition`; the window calls it with `policy.burn_in_offset(...)` each minute, because controls made with `addControl` sit outside the XML group that carries the burn-in shift), `clear() -> None`.

- [ ] **Step 1: Write failing tests** (a fake window records `addControl`, `removeControl`, `setImage`, `setLabel`, `setColorDiffuse`, `setPosition`)

```python
CTX = RenderContext(formats.ENGLISH, ("a1", T(2026,11,16,6,30)), None)
def test_time_layer_becomes_tinted_aligned_digit_glyphs():
    layer = time_layer(format="24h", show_seconds=False, size=200, color="#FFAA00", style="regular", align="center", x=0, y=0, w=1920, h=300)
    specs = plan_controls([layer], resolve, T(2026,11,16,6,30), CTX)
    assert [s.texture for s in specs] == [resolve(digits.glyph_texture(c, "regular")) for c in "06:30"] and all(s.color == "#FFAA00" and s.h == 200 for s in specs)
    assert abs(specs[0].x + digits.row_width("06:30", 200) // 2 - 960) <= 1                  # centred in the 1920 box
def test_12h_time_adds_a_small_ampm_label():
    specs = plan_controls([time_layer(format="12h", show_seconds=False, size=200)], resolve, T(2026,11,16,18,5), CTX)
    assert [s.kind for s in specs[:-1]] == ["image"] * 4 and specs[-1].kind == "label" and specs[-1].text == "PM"
def test_date_layer_uses_format_date_with_injected_names():
    specs = plan_controls([date_layer(format="dddd, d MMMM")], resolve, T(2026,11,13,9), CTX); assert specs[0].text == "Friday, 13 November"
def test_next_alarm_layer_and_snooze_override():
    assert plan_controls([next_alarm_layer()], resolve, T(2026,11,16,6,0), CTX)[0].text == "Alarm Mon 06:30"
    snoozed = RenderContext(formats.ENGLISH, None, T(2026,11,16,6,39,10)); assert plan_controls([next_alarm_layer()], resolve, T(2026,11,16,6,31), snoozed)[0].text == "Snoozed until 06:39"
def test_text_layer_passthrough_with_font_for_size(): specs = plan_controls([text_layer(text="hi", size=45)], resolve, NOW, CTX); assert (specs[0].text, specs[0].font) == ("hi", "font45")
def test_order_preserved_and_missing_media_skipped():
    assert [s.kind for s in plan_controls([img_layer(src="m1"), time_layer(...)], resolve, NOW, CTX)][0] == "image"
    assert plan_controls([img_layer(src="gone")], lambda s: None, NOW, CTX) == []
def test_builtin_media_resolves_to_bundled_png(): assert resolve_builtin("builtin:black").endswith("resources/media/black.png") and resolve_builtin("builtin:digits/thin/colon").endswith("digits/thin/colon.png")
def test_opacity_and_geometry_pass_through(): ...
def test_apply_same_layers_twice_does_not_rebuild():
    r.apply(L); r.tick(NOW, CTX); r.tick(NOW, CTX); assert win.added == n_controls and win.removed == 0
def test_seconds_tick_updates_textures_without_rebuilding():
    r.apply([time_layer(show_seconds=True, ...)]); r.tick(T(2026,11,16,6,30,5), CTX); added = win.added; r.tick(T(2026,11,16,6,30,6), CTX)
    assert win.added == added and win.removed == 0 and win.set_image_calls >= 1
def test_12h_hour_rollover_changes_glyph_count_and_rebuilds():
    r.apply([time_layer(format="12h", ...)]); r.tick(T(2026,11,16,9,59), CTX); r.tick(T(2026,11,16,10,0), CTX); assert win.removed > 0
def test_apply_changed_layers_replaces_controls(): r.apply(L); r.tick(NOW, CTX); r.apply(L2); r.tick(NOW, CTX); assert win.removed == n_first and win.added == n_first + n_second
def test_layer_cap_respected_by_renderer(): ...  # 20 layers render; never more layers than the cap
def test_burn_in_offset_moves_every_dynamic_control():
    r.apply(L); r.tick(NOW, CTX); r.set_offset(3, -2); assert all(c.position == (spec.x + 3, spec.y - 2) for c, spec in zip(win.controls, r.specs))
    r.set_offset(0, 0); assert all(c.position == (spec.x, spec.y) for c, spec in zip(win.controls, r.specs))
def test_new_controls_created_after_offset_use_current_offset(): ...
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** Glyph images are `xbmcgui.ControlImage` tinted with `setColorDiffuse`; labels are `ControlLabel` with the skin font from `font_for_px`; the window ticks once a second with a `RenderContext` built from `formats.KodiNames()`, `scheduler.next_alarm(...)` and `ipc.read_snooze()`. **Step 4: Run; expect pass.**
- [ ] **Step 5: Manual check on the device.** Set `aod.mode` in `config.json` to `digital` with each `style`, `size`, `time_format` and `show_seconds` combination, then to `custom` with each template and one hand-written freeform layer set. Verify with screenshots over SSH (deploy loop and screenshot steps in `docs/spikes.md`): digits sit where the layout says, tint colors apply, the clock ticks each second, and the burn-in shift moves sprites and labels together. Note the per-tick cost.
- [ ] **Step 6: Commit** `feat: layer renderer for digital and custom modes`.

---

## Task 17: Ringing UI, mode hot-swap, AOD ports (Phase 3e)

**Files:**
- Modify: `resources/skins/Default/1080i/aod.xml` (ringing group with Snooze and Dismiss buttons), `aod/window.py`, `kodi_ui.py`, `resources/settings.xml` + `strings.po` (`ringing_ok_action`, `ringing_back_action`)
- Create: `aod/ringing.py`
- Test: `tests/test_ringing.py`, `tests/test_kodi_ui.py`

**Interfaces:**
- Produces: `ringing.resolve_action(action_id: int, ok_action: str, back_action: str) -> str | None` (returns `"snooze"` / `"dismiss"` / `None`; OK = `ACTION_SELECT_ITEM` 7, Back = `ACTION_PREVIOUS_MENU` 10 or `ACTION_NAV_BACK` 92, Stop = `ACTION_STOP` 13 always maps to `back_action`); `kodi_ui.KodiUi.show_ringing/show_snoozed/show_idle` now publish through `ipc` (`show_snoozed` clears the ringing property and publishes the snooze time; `show_idle` clears both) and `show_ringing` opens the AOD when `not ipc.is_aod_open()`; `kodi_ui.KodiAodPort` with `open() -> None`, `close() -> None`, `preview(aod_cfg: dict | None) -> None`, `config_changed() -> None` (used by Task 19). The window reacts to `ipc` notifications: `config_changed` reloads config and re-applies the mode in place (no close), `command close_aod` closes, a preview property overrides the config until cleared; `ringing` property toggles the ringing group; window buttons call `ipc.send_command(...)`. A window opened by the alarm is `auto_opened=True`. The ringing group is drawn above the dim overlay (§7: dim is above content, below the ringing UI).

- [ ] **Step 1: Write failing tests**

```python
def test_resolve_action_defaults():
    assert ringing.resolve_action(7, "snooze", "dismiss") == "snooze"
    assert ringing.resolve_action(10, "snooze", "dismiss") == "dismiss" and ringing.resolve_action(92, "snooze", "dismiss") == "dismiss"
    assert ringing.resolve_action(13, "snooze", "dismiss") == "dismiss"
    assert ringing.resolve_action(999, "snooze", "dismiss") is None
def test_resolve_action_configurable(): assert ringing.resolve_action(7, "dismiss", "snooze") == "dismiss" and ringing.resolve_action(10, "dismiss", "snooze") == "snooze"
def test_show_ringing_publishes_and_opens_once_when_closed(): ...  # ipc recorder: publish_ringing called, open_aod called once; not called when ipc.is_aod_open()
def test_show_idle_clears_ringing_property(): ...
def test_show_snoozed_publishes_time_and_clears_ringing(): ...    # ipc.read_snooze() == until; ipc.read_ringing() is None
def test_show_idle_clears_snooze_property(): ...
def test_aod_port_forwards_to_ipc(): ...
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run `pytest -q`; expect all pass.**
- [ ] **Step 5: Manual check.** Fire an alarm with the AOD closed: it opens in ringing state; OK snoozes, Back/Stop dismisses; if media had been playing it resumes and the auto-opened AOD closes itself. With the AOD manually open the window stays after dismiss. Editing `config.json` mode while open swaps modes without closing.
- [ ] **Step 6: Commit** `feat: ringing UI, hot-swap, AOD ports`.

---

## Task 18: HTTP server core

**Files:**
- Create: `resources/lib/server.py`
- Test: `tests/test_server_core.py`

**Interfaces:**
- Produces: `class HttpError(Exception)` (`status: int`, `code: str`, `message: str`); `@dataclass Request(method, path, query: dict[str, str], headers, content_length: int, stream: BinaryIO, params: dict[str, str], client_ip: str)` with `json() -> dict | list` (raises `HttpError(400, "bad_json", ...)`); `@dataclass Response(status: int = 200, body: bytes | dict | list | None = None, headers: dict | None = None, file_path: str | None = None, content_type: str | None = None)`; `class Router` with `add(method: str, pattern: str, handler: Callable[[Request], Response], *, auth: bool = True, max_body: int = 64 * 1024) -> None` (`{name}` path params, URL-decoded), `routes` property; `is_lan_ip(ip: str) -> bool`; `class ApiServer(*, host: str, port: int, password: str, web_root: str, builtin_root: str, router: Router)` (`GET /builtin/<path>` serves `builtin_root`, i.e. `resources/media/`, read-only with the same traversal protection and no auth, so the web preview can load the digit sprites and `black.png`) with `start() -> None` (daemon thread, `ThreadingHTTPServer`, per-connection timeout 30 s), `stop() -> None`, `port` property (actual bound port; `port=0` supported); constructor raises `ValueError` when `password` is empty. Built-in routes: `POST /api/login` (unauthenticated; body `{"password": ...}`; sets `session=<random>; HttpOnly; SameSite=Strict; Path=/`). Auth accepts a valid session cookie or `Authorization: Bearer <password>` (`hmac.compare_digest`). Errors are JSON `{"error": {"code", "message"}}`. Files are served with `Range` support (206, `Content-Range`, `Accept-Ranges: bytes`).

- [ ] **Step 1: Write failing tests** (real server on port 0 in a fixture, `http.client`)

```python
def test_empty_password_refused(): pytest.raises(ValueError, ApiServer, host="127.0.0.1", port=0, password="", web_root=ROOT, router=Router())
def test_every_registered_route_requires_auth():
    for m, pattern in router.routes_requiring_auth(): assert request(m, fill(pattern)).status == 401
def test_bearer_and_cookie_auth():
    assert get("/api/ping", auth="Bearer pw").status == 200
    r = post_json("/api/login", {"password": "pw"}); cookie = r.getheader("Set-Cookie")
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and get("/api/ping", cookie=cookie).status == 200
def test_wrong_password_401_then_rate_limited():
    codes = [post_json("/api/login", {"password": "bad"}).status for _ in range(6)]; assert codes[:5] == [401] * 5 and codes[5] == 429
def test_lan_only():
    assert all(is_lan_ip(i) for i in ["127.0.0.1", "192.168.1.5", "10.0.0.1", "172.16.0.1", "::1", "fe80::1", "fd00::1"])
    assert not is_lan_ip("8.8.8.8") and not is_lan_ip("2001:4860:4860::8888")
def test_non_lan_client_gets_403(): ...  # server fixture with a patched client-ip resolver
def test_body_over_limit_413_without_reading(): ...   # Content-Length 10_000_000 on a 64 KiB route; connection closed
def test_malformed_json_400_and_unknown_route_404_and_wrong_method_405(): ...
def test_no_cors_headers(): assert get("/api/ping", auth="Bearer pw").getheader("Access-Control-Allow-Origin") is None
def test_static_files_public_and_traversal_blocked():
    assert get("/").status == 200 and get("/js/app.js").getheader("Content-Type").startswith("text/javascript")
    for p in ["/../../etc/passwd", "/%2e%2e/%2e%2e/etc/passwd", "/..%2f..%2fetc/passwd"]: assert get(p).status == 404
def test_builtin_route_serves_media_and_blocks_traversal():
    assert get("/builtin/digits/thin/0.png").getheader("Content-Type") == "image/png"
    for p in ["/builtin/../../etc/passwd", "/builtin/%2e%2e/%2e%2e/etc/passwd"]: assert get(p).status == 404
def test_file_range_requests():
    r = get("/api/test-file", headers={"Range": "bytes=0-99"}); assert r.status == 206 and r.getheader("Content-Range").startswith("bytes 0-99/") and len(r.read()) == 100
def test_handler_exception_returns_500_and_server_survives(): ...
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement** with `http.server` only; static files from `web_root` resolved with `os.path.realpath` and a prefix check. **Step 4: Run; expect pass.**
- [ ] **Step 5: Commit** `feat: stdlib HTTP server core with auth, limits, ranges`.

---

## Task 19: REST API routes for state, alarms, display, playback options

**Files:**
- Create: `resources/lib/api.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `Router`/`Request`/`Response`/`HttpError`, `ConfigStore`, `AlarmEngine`, `KodiAodPort`-shaped port (tests use a recording fake), `templates.expand/describe`, `config.new_alarm/validate`.
- Produces: `@dataclass ApiDeps(store: ConfigStore, engine: AlarmEngine, aod: AodPort, reader: PlaybackReader)` where `AodPort` has `open()`, `close()`, `preview(aod_cfg: dict | None)`, `config_changed()`; `register_routes(router: Router, deps: ApiDeps) -> None` adding: `GET /api/state` (`{"config", "next_alarm": {"id", "fire_at"} | null, "ringing": engine.status(), "playing": reader.is_playing()}`), `GET /api/alarms`, `POST /api/alarms` (201), `PUT /api/alarms/{id}`, `DELETE /api/alarms/{id}` (204), `POST /api/alarms/{id}/test` (rate limit 1 per 5 s, then 429; 404 for unknown id), `POST /api/alarm/snooze`, `POST /api/alarm/dismiss` (409 when not ringing), `GET /api/aod`, `PUT /api/aod` (validate, save, `aod.config_changed()`), `POST /api/aod/open`, `POST /api/aod/close`, `POST /api/aod/preview` (body `{"aod": {...} | null}`; validated, never saved), `POST /api/aod/expand` (body `{"template", "params"}` to `{"layers": [...]}`), `POST /api/aod/controls` (body `{"aod": {...}, "now": "<iso, optional>"}`; for `digital` and `custom` modes returns `{"layers": [...], "controls": [...]}` where `controls` are `modes_custom.plan_controls(...)` output as dicts with textures as browser URLs (`/builtin/...`, `/api/media/{id}`); 400 for `analog` and `calendar`, which the browser draws itself), `GET /api/aod/templates`, `GET /api/playback`, `PUT /api/playback`. Validation failures return 422 with the `ConfigError` message (field path included).

- [ ] **Step 1: Write failing tests**

```python
def test_alarm_crud_round_trip(): ...   # POST -> GET list -> PUT time change -> DELETE -> 404 on repeat; store reflects each
def test_create_alarm_fills_defaults(): assert post({"time": "06:30", "days": [1]}).json()["snooze_minutes"] == 9
def test_invalid_alarm_is_422_with_field_path(): r = post({"time": "25:00", "days": [1]}); assert r.status == 422 and "alarms" not in r.text or "time" in r.json()["error"]["message"]
def test_test_endpoint_fires_once_then_rate_limits():
    assert post("/api/alarms/a1/test").status == 202 and engine.fire_test_calls == ["a1"]; assert post("/api/alarms/a1/test").status == 429
def test_test_endpoint_unknown_id_404(): ...
def test_snooze_dismiss_409_when_idle(): assert post("/api/alarm/snooze").status == 409
def test_put_aod_saves_and_notifies(): assert put("/api/aod", valid_aod).status == 200 and aod_port.calls == ["config_changed"]
def test_preview_does_not_save(): post("/api/aod/preview", {"aod": draft}); assert store.get()["aod"] != draft and aod_port.previews == [draft]
def test_preview_null_clears(): post("/api/aod/preview", {"aod": None}); assert aod_port.previews[-1] is None
def test_controls_endpoint_plans_digital_and_custom_modes():
    r = post("/api/aod/controls", {"aod": digital_cfg(), "now": "2026-11-16T06:30:05"}).json()
    assert [c["texture"] for c in r["controls"][:5]] == ["/builtin/digits/regular/%s.png" % n for n in ("0", "6", "colon", "3", "0")]
    assert post("/api/aod/controls", {"aod": analog_cfg()}).status == 400
def test_expand_and_templates(): assert post("/api/aod/expand", {"template": "clock", "params": {}}).json()["layers"] and len(get("/api/aod/templates").json()) == 6
def test_state_never_contains_password(): assert "pw" not in get("/api/state").text
def test_state_reports_playing_flag():
    assert get("/api/state").json()["playing"] is True            # FakeKodi(VIDEO)
    kodi.now_playing = None; assert get("/api/state").json()["playing"] is False and kodi.mutating_calls == []
def test_every_non_test_route_makes_zero_player_calls():   # spec section 2 rule 3, section 11
    fake = FakeKodi(VIDEO); wire_real_engine_with(fake)
    for route in router.routes: if not route.pattern.endswith("/test"): call_with_minimal_valid_body(route)
    assert fake.mutating_calls == []
def test_opening_closing_aod_and_saving_config_make_zero_player_calls(): ...
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement** as thin handlers over `store.update` / `engine`. **Step 4: Run; expect pass.**
- [ ] **Step 5: Commit** `feat: REST API for alarms, display, playback options`.

---

## Task 20: Upload routes for sounds and media

**Files:**
- Create: `resources/lib/media.py`, `resources/lib/api_uploads.py`
- Modify: `resources/lib/aod/modes_custom.py` (media id to path via `Media`), `service.py`
- Test: `tests/test_media.py`, `tests/test_api_uploads.py`

**Interfaces:**
- Consumes: `BlobStore`, `Sounds`, `Router`/`Request`/`Response`/`HttpError`.
- Produces: `media.MAX_IMAGE_BYTES = 5 * 1024 * 1024`, `media.Media(data_dir: str)` (a `BlobStore` over `media/` accepting `.png` (`\x89PNG`), `.jpg`/`.jpeg` (`\xff\xd8\xff`), `.webp` (`RIFF....WEBP`); methods as `BlobStore`); `register_upload_routes(router: Router, sounds: Sounds, media: Media) -> None` adding: `GET /api/sounds`; `PUT /api/sounds/{filename}` (201; requires `Content-Length` else 411; `Content-Type` in `audio/mpeg|audio/mp3|audio/wav|audio/x-wav|audio/wave` else 415; `max_body` = `MAX_SOUND_BYTES`; `BlobError` maps to 413 for `too_large`/`quota`, 422 otherwise); `GET /api/sounds/{id}/file` (Range); `PATCH /api/sounds/{id}` (`{"name"}`); `DELETE /api/sounds/{id}` (409 for `default`); `GET /api/media`; `PUT /api/media/{filename}` (`image/png|jpeg|webp`, 5 MB); `GET /api/media/{id}`; `DELETE /api/media/{id}`.

- [ ] **Step 1: Write failing tests**

```python
def test_upload_wav_then_list_stream_rename_delete(): ...   # PUT 201 -> GET /api/sounds contains it -> GET file == bytes -> PATCH name -> DELETE 204
def test_upload_requires_content_length_and_known_type():
    assert raw_put("/api/sounds/a.wav", WAV, headers={"Content-Type": "audio/wav"}, chunked=True).status == 411
    assert put("/api/sounds/a.wav", WAV, ctype="text/plain").status == 415
def test_spoofed_and_bad_extension_422(): assert put("/api/sounds/a.wav", MP3_ID3, ctype="audio/wav").status == 422 and put("/api/sounds/a.exe", WAV, ctype="audio/wav").status == 422
def test_oversize_declared_length_413_without_reading(): ...
def test_traversal_filename_stored_under_id():
    r = put("/api/sounds/..%2f..%2fx.wav", WAV, ctype="audio/wav"); assert r.status == 201 and os.listdir(sounds_dir) == [r.json()["id"] + ".wav", "index.json"]
def test_disconnect_mid_upload_leaves_no_partial_file():       # Review Focus 4
    s = socket.create_connection(...); s.sendall(headers_with_length(1000) + WAV[:40]); s.close(); wait_for_handler()
    assert only_index_json(sounds_dir) and put("/api/sounds/ok.wav", WAV, ctype="audio/wav").status == 201     # server still up
def test_cannot_delete_default_sound(): assert delete("/api/sounds/default").status == 409
def test_image_upload_validates_magic_and_size(): ...  # png ok; png bytes named .jpg -> 422; 6 MB -> 413; webp ok
def test_media_requires_auth_and_serves_with_session_cookie(): ...   # <img> use case
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** Reject oversize before reading and send `Connection: close`; the handler timeout (Task 18) bounds slow clients. **Step 4: Run; expect pass.**
- [ ] **Step 5: Commit** `feat: sound and media upload API`.

---

## Task 21: Start the server from the service (Phase 4 milestone)

**Files:**
- Modify: `service.py`
- Create: `resources/settings.xml` (complete), `resources/language/resource.language.en_gb/strings.po`
- Test: `tests/test_service_web.py`, `tests/test_strings.py`

**Interfaces:**
- Consumes: `ApiServer`, `register_routes`, `register_upload_routes`, `KodiAodPort`, `Services`.
- Produces: `Protocol SettingsPort` with `get_bool(key: str) -> bool`, `get_int(key: str) -> int`, `get_str(key: str) -> str`, `set_str(key: str, value: str) -> None` (Kodi impl wraps `xbmcaddon.Addon()`); `service.ensure_password(settings: SettingsPort) -> str` (generates `secrets.token_urlsafe(12)` once and stores it as `web_ui_password`); `service.start_web(services: Services, settings: SettingsPort, notify: Callable[[str], None]) -> ApiServer | None` (returns `None` when `web_ui_enabled` is false or binding raises `OSError`, after logging and calling `notify` once). Settings keys: `web_ui_enabled` (default true), `web_ui_port` (8099), `web_ui_password` (readable text), `auto_open_idle_minutes` (0), `ringing_ok_action`, `ringing_back_action`.

- [ ] **Step 1: Write failing tests**

```python
def test_password_generated_once_and_persisted():
    s = FakeSettings(); p1 = ensure_password(s); assert len(p1) >= 12 and ensure_password(s) == p1 == s.get_str("web_ui_password")
def test_existing_password_kept(): assert ensure_password(FakeSettings(web_ui_password="mine")) == "mine"
def test_disabled_web_ui_returns_none_and_loop_still_fires():      # Review Focus 5
    assert start_web(svc, FakeSettings(web_ui_enabled=False), notify) is None; fire_alarm(svc); assert svc.engine.status()["state"] == "ringing"
def test_port_in_use_returns_none_notifies_once_and_loop_survives():
    busy = socket.socket(); busy.bind(("0.0.0.0", 0)); busy.listen()
    assert start_web(svc, FakeSettings(web_ui_port=busy.getsockname()[1]), notify) is None and notify_calls == 1
    fire_alarm(svc); assert svc.engine.status()["state"] == "ringing"
def test_server_exception_does_not_stop_alarm_loop(): ...   # handler raises -> 500, svc.poll() still works
def test_started_server_creates_alarm_over_http(): ...      # start_web on port 0 -> POST /api/alarms with Bearer -> store has alarm
def test_settings_labels_all_defined():                      # tests/test_strings.py
    ids = set(re.findall(r'label="(\d+)"', open("resources/settings.xml").read())); po = open(STRINGS_PO).read()
    assert all('msgctxt "#%s"' % i in po for i in ids)
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement**; `run()` starts the server after `build`, stops it on abort. **Step 4: Run `pytest -q`; expect all pass.**
- [ ] **Step 5: Manual milestone (Phase 4).** From another LAN machine with the password from add-on settings: `curl` creates an alarm, uploads a `.wav` with `PUT`, and changes the digital clock color with `PUT /api/aod` while the AOD is open, which updates live. A non-LAN or unauthenticated request is rejected.
- [ ] **Step 6: Commit** `feat: start web server from service with settings and generated password`.

---

## Task 22: Web UI shell, dev server, Display tab (Phase 5a)

**Files:**
- Create: `resources/web/index.html`, `css/app.css`, `js/api.js`, `js/app.js`, `js/status.js`, `js/preview.js`, `js/display.js`, `tools/dev_server.py`, `web-tests/preview.test.mjs`, `web-tests/fixtures.test.mjs`

**Interfaces:**
- Consumes: the REST API (Tasks 19-20); `tests/fixtures/angles.json` and `grids.json`.
- Produces: `api.js` exports `login(password)`, `getJson(path)`, `sendJson(method, path, body)`, `putRaw(path, blob, contentType)`; `preview.js` exports `STAGE = {w: 1920, h: 1080}`, `scaleFor(boxWidth: number) -> number`, `controlToCss(control: object, scale: number) -> object` (CSS for a server-planned control: left/top/width/height/opacity, `background-image` or label text with `font-size`, `color`, `text-align`), `handAngles(h, m, s, smooth) -> [number, number, number]`, `monthGrid(year, month, firstDay) -> (number|null)[]` (must match the Python fixtures); `tools/dev_server.py` runs `ApiServer` on `:8099` (password `dev`) with `FakeKodi`, a temp data dir, and no Kodi.
- Tabs: Alarms, Sounds, Display (Tasks 23-24 fill the first two). Status header: next alarm, ringing state, connection state (polls `/api/state` every 5 s; shows offline on failure). Display tab: mode picker with thumbnails; per-mode panel (digital: time format, seconds, date, date format, style, size, color; analog: face, seconds, smooth, hand color, date; calendar: first day, week numbers, mark alarm days, time format; common: background, dim, burn-in shift, show next alarm); a 16:9 live preview scaled from 1920x1080 (digital and custom previews draw the controls returned by `POST /api/aod/controls`, refreshed each second, so layout and digit metrics live only in Python; analog and calendar are drawn client-side from `handAngles` and `monthGrid`); edits are debounced (300 ms) to `POST /api/aod/preview`; Save sends `PUT /api/aod`; leaving the tab or Discard sends `{"aod": null}`.

- [ ] **Step 1: Write failing tests** (`node --test web-tests/`)

```js
test('scaleFor maps 1920 stage to box width', () => { assert.equal(scaleFor(960), 0.5); assert.equal(scaleFor(1920), 1); });
test('controlToCss scales geometry', () => { const css = controlToCss({kind:'image',x:192,y:108,w:960,h:200,texture:'/builtin/digits/thin/0.png',opacity:0.5,color:'#FFAA00'}, 0.5);
  assert.deepEqual([css.left, css.top, css.width, css.height, css.opacity], ['96px','54px','480px','100px',0.5]); assert.match(css.backgroundImage, /digits\/thin\/0\.png/); });
test('controlToCss scales label fonts', () => { const css = controlToCss({kind:'label',x:0,y:0,w:400,h:60,text:'hi',font:'font45',color:'#FFFFFF',align:'center',opacity:1}, 0.5); assert.equal(css.fontSize, '22.5px'); assert.equal(css.textAlign, 'center'); });
test('handAngles matches Python fixtures', () => { for (const c of angles) assert.deepEqual(handAngles(c.h,c.m,c.s,c.smooth).map(round2), c.expect.map(round2)); });
test('monthGrid matches Python fixtures', () => { for (const c of grids) assert.deepEqual(monthGrid(c.year,c.month,c.first), c.expect); });
```
- [ ] **Step 2: Run `node --test web-tests/`; expect FAIL** (modules missing).
- [ ] **Step 3: Implement** the modules (vanilla ES modules, mobile-first CSS, 16 px gutters, login screen using `api.login`, password kept only in the session cookie). **Step 4: Run; expect pass.**
- [ ] **Step 5: Browser check.** `python tools/dev_server.py`; with Playwright at 390 px width log in, switch modes, change settings, and confirm: preview updates, `scrollWidth <= innerWidth`, the recorded preview calls hit the dev server, Save persists after reload, and the offline indicator appears when the server stops.
- [ ] **Step 6: Commit** `feat: web UI shell, display tab, live preview`.

---

## Task 23: Web UI alarms, sounds, playback options (Phase 5b, part 1)

**Files:**
- Create: `resources/web/js/alarms.js`, `js/alarm_form.js`, `js/sounds.js`, `js/playback_options.js`, `web-tests/alarm_form.test.mjs`
- Modify: `js/app.js`

**Interfaces:**
- Consumes: `api.js`, REST routes for alarms, sounds, playback.
- Produces: `alarm_form.js` exports `formToAlarm(form: object) -> object`, `alarmToForm(alarm: object) -> object`, `describeDays(days: number[]) -> string` (`[1..7]` -> `"Every day"`, `[1..5]` -> `"Weekdays"`, `[6,7]` -> `"Weekends"`, otherwise short names `"Mon, Wed"`; empty -> `"Once"`); `needsTestConfirm(state: {playing: boolean}) -> boolean` (true only when `state.playing === true`).
- UI: alarm list with enable toggle and next-fire text; editor with `<input type="time">`, Mon..Sun day chips (ISO 1..7), one-shot date, sound picker (default or uploaded) with an `<audio controls>` preview, volume start/end/ramp, snooze minutes, max snoozes, auto-stop, label, **Test on TV** (asks "This will stop whatever is playing on the TV." first, only when `needsTestConfirm(state)`; disables for 5 s on 429); Sounds tab: upload (client-side extension and 20 MB check, a local `<audio>` preview of the chosen file via `URL.createObjectURL` before the upload starts (§5.2), `Content-Type` from `file.type` or extension), rename, delete (confirm lists the alarms that will fall back to default), preview; Playback panel: the five §4 playback options including `grace_minutes`.

- [ ] **Step 1: Write failing tests**

```js
test('describeDays', () => { assert.equal(describeDays([1,2,3,4,5,6,7]),'Every day'); assert.equal(describeDays([1,2,3,4,5]),'Weekdays'); assert.equal(describeDays([6,7]),'Weekends'); assert.equal(describeDays([1,3]),'Mon, Wed'); assert.equal(describeDays([]),'Once'); });
test('form round trip', () => { const a = {id:'x',label:'L',enabled:true,time:'06:30',days:[1,2],one_shot_date:null,sound:{type:'default'},volume:{start:20,end:80,ramp_seconds:60},snooze_minutes:9,max_snoozes:3,auto_stop_minutes:30}; assert.deepEqual(formToAlarm(alarmToForm(a)), a); });
test('form coerces numeric inputs and sorts days', () => { assert.deepEqual(formToAlarm({...base, days:['3','1'], snooze_minutes:'9'}).days, [1,3]); assert.strictEqual(formToAlarm({...base, snooze_minutes:'9'}).snooze_minutes, 9); });
test('one-shot form clears days', () => { assert.deepEqual(formToAlarm({...base, one_shot_date:'2026-11-14'}).days, []); });
test('test-on-TV confirms only while something is playing', () => { assert.equal(needsTestConfirm({playing:true}), true); assert.equal(needsTestConfirm({playing:false}), false); assert.equal(needsTestConfirm({}), false); });
```
- [ ] **Step 2: Run `node --test web-tests/`; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect pass.**
- [ ] **Step 5: Browser check** against `tools/dev_server.py` at 390 px: create/edit/disable/delete an alarm, upload a `.wav` and an invalid file (error shown, list unchanged), rename and delete a sound, press Test on TV twice (second shows the rate-limit state), change a playback option.
- [ ] **Step 6: Commit** `feat: web UI alarm editor, sound manager, playback options`.

---

## Task 24: Web UI custom mode (Phase 5b, part 2)

**Files:**
- Create: `resources/web/js/custom.js`, `js/ascii.js`, `js/images.js`, `web-tests/ascii.test.mjs`, `web-tests/images.test.mjs`
- Modify: `js/display.js` (Custom panel, preview uses `/api/aod/controls`)

**Interfaces:**
- Consumes: `GET /api/aod/templates`, `POST /api/aod/expand`, `POST /api/aod/controls`, media routes, `preview.js`.
- Produces: `ascii.js` exports `asciiMetrics(text: string) -> {cols: number, rows: number}`, `renderAscii(text: string, opts: {fontPx: number, color: string}) -> HTMLCanvasElement` (exact grid, no device font needed), `canvasToBlob(canvas) -> Promise<Blob>` (PNG); `images.js` exports `fitWithin(w: number, h: number, maxW: number, maxH: number) -> {w: number, h: number}` (never upscales, keeps aspect) and `downscaleImage(file: File) -> Promise<Blob>` (max 1920x1080, keeps PNG/JPG/WebP type).
- UI: the template picker and parameter form are generated from `GET /api/aod/templates`; media params open an uploader/picker backed by `/api/media`; ASCII textarea (monospace) with live canvas preview, upload as a PNG whose media id goes into the layer `src` and the source text into `text`; the Custom preview draws the controls returned by `/api/aod/controls` via `controlToCss` (template parameters go through `/api/aod/expand`).

- [ ] **Step 1: Write failing tests**

```js
test('asciiMetrics', () => { assert.deepEqual(asciiMetrics('ab\nabcd\n'), {cols:4, rows:2}); assert.deepEqual(asciiMetrics(''), {cols:0, rows:0}); });
test('fitWithin never upscales and keeps aspect', () => { assert.deepEqual(fitWithin(3840,2160,1920,1080), {w:1920,h:1080}); assert.deepEqual(fitWithin(1000,500,1920,1080), {w:1000,h:500}); assert.deepEqual(fitWithin(1000,4000,1920,1080), {w:270,h:1080}); });
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect pass.**
- [ ] **Step 5: Browser check** with the dev server: pick each template, change parameters, upload an image (large image is downscaled; a non-image is refused), paste ASCII art and confirm the preview and the saved layer.
- [ ] **Step 6: Commit** `feat: web UI custom mode with templates, images, ASCII art`.

---

## Task 24b: AOD during music playback ("visualisation" mode) (added 2026-11-18 at the user's request, before hardening)

Kodi's own music visualisations (`xbmc.player.musicviz`) are native C/C++ add-ons and cannot be written in Python, so this is NOT a Kodi visualisation add-on. Instead the AOD can be shown while audio-only playback runs. This deliberately relaxes SPEC rule 4 ("auto-opens only when nothing is playing; auto-opened windows close when playback starts") behind an opt-in setting that defaults to OFF, so the default behaviour is unchanged.
- Setting `aod_during_music` (bool, default false) in settings.xml + strings.po; read fresh each tick like `auto_open_idle_minutes`.
- Behaviour when on: while the player is playing AUDIO ONLY (never video, never when an alarm is not involved in any other way), the idle auto-opener may open the AOD and an auto-opened AOD does NOT close when audio playback starts; it still closes (yields) when VIDEO starts. Read-only player access through `PlaybackReader` only; the AOD never changes the playing item or volume (rules 2-4 stay). Optional `now playing` text (artist, title) shown as an extra info line from `PlaybackReader` (read-only `Player.GetItem`), as a new layer type or a field on the common settings; cover art is out of scope.
- No audio-reactive graphics: Python add-ons cannot read the audio samples.
- Cover art (optional, added 2026-11-18): when enabled the AOD also shows the current track's cover art next to the now-playing text, read-only through `PlaybackReader` (`Player.GetItem` `art`/thumbnail; shown with a `ControlImage` pointed at the Kodi image path; a missing image shows nothing, never an error). Off by default.
- ONE source of truth, two places to edit: the three options live in the add-on settings (`aod_during_music` default false, `music_show_now_playing` default true, `music_show_cover_art` default false), so Kodi's settings dialog edits them directly; the web configurator reads and writes the SAME settings through new `GET/PUT /api/music` routes that use the service's existing `SettingsPort` (fresh `xbmcaddon.Addon()` per call), so neither side can drift. The AOD script reads them fresh each tick like `auto_open_idle_minutes`. Web: a "Music" section in the Display tab (Task 22 panel conventions), with a preview showing a sample title/artist and a placeholder cover (the browser cannot know what is playing).
- Tests: pure policy tests (audio vs video vs none, setting on/off, manual vs auto-opened), API tests (validation, unknown keys 422, round trip through a fake SettingsPort), web tests, the choke-point test stays green.
- Device check: music playing + idle -> AOD opens and stays; start a video -> AOD closes; alarm during music still works exactly as before.

## Task 24c: Kodi screensaver entry (spike first) (moved here from after Task 26)

Spike on the device whether one add-on can be `xbmc.service` + `xbmc.ui.screensaver` (Kodi 21.3), then a thin screensaver that opens the same AOD window, selectable in Settings > Interface > Screensaver, with the idle-open setting `auto_open_idle_minutes` kept as the alternative. If the spike fails, document and drop it.

---

## Task 25: Hardening (Phase 6; mostly on-device)

**Files:**
- Modify: `resources/lib/kodi_ui.py` (optional CEC wake via setting `cec_wake`, default false, running `CECActivateSource`), `resources/settings.xml` + `strings.po` (`cec_wake`, `debug_logging`), `resources/lib/log.py` (honor `debug_logging`)
- Create: `docs/device-matrix.md`
- Test: `tests/test_hardening.py`

- [ ] **Step 1: Write failing tests**

```python
def test_cec_wake_only_when_enabled(): ...   # KodiUi.wake_screen runs WakeUp always, CECActivateSource only with cec_wake
def test_debug_logging_gated(): ...          # log.debug emits nothing unless enabled
def test_renderer_skips_missing_media_and_logs(): ...      # media deleted after config references it: no exception
def test_alarm_sound_file_deleted_between_save_and_fire(): ...   # engine falls back to default (resolve + fallback chain)
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run `pytest -q`; expect all pass.**
- [ ] **Step 5: On-device matrix (target hardware plus one low-end device if available; test and production are the same device, so run it when nobody depends on the alarm).** Record pass/fail and notes in `docs/device-matrix.md` for: Kodi asleep/suspended at alarm time (grace-window skip logged), restart with a missed alarm, screensaver conflict (AOD open, then screensaver timeout), CEC wake, media playing/paused/live-TV/plugin item at fire time with restore, volume and mute restore, long idle (24 h) memory and CPU, and, best effort only (not a v1 target), Android/Fire TV background-service survival.
- [ ] **Step 6: Commit** `feat: CEC wake option, debug logging, hardening checks`.

---

## Task 26: Packaging (Phase 7)

**Files:**
- Create: `tools/build_zip.py`, `service.alarmclock/changelog.txt`, `icon.png`, `fanart.jpg`, `README.md` (repo root)
- Modify: `addon.xml` (news from changelog), `strings.po` (completeness)
- Test: `tests/test_build_zip.py`

**Interfaces:**
- Produces: `build_zip(addon_dir: str, out_dir: str) -> str` (writes `service.alarmclock-<version>.zip` whose single top-level folder is `service.alarmclock/`; excludes `tests/`, `web-tests/`, `tools/spikes/`, `__pycache__`, `*.pyc`, `.venv`, `docs/`; returns the zip path; raises `FileExistsError` if that version's zip already exists in `out_dir`, so older zips stay available for rollback).

- [ ] **Step 1: Write failing test**

```python
def test_zip_layout(tmp_path):
    z = zipfile.ZipFile(build_zip(ADDON_DIR, str(tmp_path))); names = z.namelist()
    assert all(n.startswith("service.alarmclock/") for n in names)
    for need in ["addon.xml", "service.py", "default.py", "changelog.txt", "icon.png", "resources/sounds/default_alarm.wav", "resources/web/index.html", "resources/skins/Default/1080i/aod.xml"]:
        assert "service.alarmclock/" + need in names
    assert not any("/tests/" in n or "__pycache__" in n or "/tools/spikes/" in n for n in names)
def test_zip_name_uses_addon_version(tmp_path): assert build_zip(...).endswith("service.alarmclock-%s.zip" % version_from_addon_xml())
def test_refuses_to_overwrite_an_existing_version(tmp_path):
    build_zip(ADDON_DIR, str(tmp_path)); pytest.raises(FileExistsError, build_zip, ADDON_DIR, str(tmp_path))
def test_readme_documents_install_upgrade_rollback_and_limits():
    text = open(README).read().lower()
    for needle in ["install from zip", "upgrade", "rollback", "plain http", "awake", "smoke"]: assert needle in text
```
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement**; write `changelog.txt` listing bundled assets and their licenses (default sound CC0, generated dial faces under the add-on license). Write `README.md` with: install ("Install from zip file"), upgrade (install the newer zip over the old; `addon_data` is kept), rollback (install the previous zip from `dist/`), the plain-HTTP-on-LAN warning, "Kodi must be running and awake at alarm time (disable system sleep)", and a post-install smoke checklist: (1) the service-started line is in `kodi.log`; (2) the web UI is reachable and shows the next alarm; (3) a test alarm fires and prior playback is restored; (4) the AOD opens; (5) after an upgrade, alarms, sounds and the password are unchanged. **Step 4: Run `pytest -q` and `node --test web-tests/`; expect all pass.**
- [ ] **Step 5: Optional checks.** `kodi-addon-checker` on the unzipped folder; install the zip over the existing install on the device and run the README smoke checklist; then deliberately install the previous zip to prove the rollback path.
- [ ] **Step 6: Commit** `chore: packaging, changelog, store assets`.

---

## Deferred (not planned in detail)

Phase 5c (move-only drag on the preview canvas, snap grid, safe-area guide) and 5d (resize handles, layer ordering). No Kodi or API changes are needed; the layer model is already free-form and `custom.template = "freeform"` already exists. Plan them after Task 24 is in use.

## Spec traceability

| Spec section | Covered by |
|---|---|
| §1 goals and non-goals | Whole plan; non-goals are listed in Global Constraints |
| §2 rules 1-3 (read-only, choke point, reason gate) | Task 1 (guard), Task 4 (`reason` gate, `PlaybackReader`), Task 19 (zero-player-call route test) |
| §2 rules 4-5 (AOD never interrupts, screensaver) | Tasks 12 and 17 |
| §2 rules 6-8 (takeover, restore, own loop) | Tasks 4, 5, 6 |
| §2 rule 9 (explicit test alarms) | Tasks 6 and 19 |
| §2 snapshot and restore | Task 4 |
| §3 architecture and layout | Tasks 1, 8, 11, 21 (module additions listed under "Plan decisions") |
| §4 data model | Task 9 (including AOD enumerations); settings in Task 21 |
| §5.1 default sound | Task 1 |
| §5.2 custom sounds | Tasks 10, 20, 23 (local preview before upload) |
| §5.3-5.4 fallback chain, loop, ramp, mute | Tasks 4, 5, 6 |
| §6 lifecycle, remote keys, scheduling | Tasks 3, 6, 17 |
| §7 modes and common behavior | Tasks 12-17 (shell, dim, burn-in 12/16; analog 13; calendar 14; digital layout and templates 15; renderer for digital and custom 16; hot-swap 17; safe area 15). Digital is no longer static XML (Spike B/D) |
| §8 REST API | Tasks 18-20 (plus the listed additions) |
| §9 web UI | Tasks 22-24 |
| §10 phases 0-7 | Tasks 2; 3-8; 9-11; 12-17; 18-21; 22-24 (5c/5d deferred); 25; 26 |
| §11 testing strategy | Each task's tests; device matrix in Task 25 |
| §12 risks | Tasks 2, 13, 25; README documents "running and awake" (Task 26) |
| §13 decisions log | "Plan decisions beyond the spec" section |
| §14 licensing | Tasks 1, 13, 26 |

## Self-review notes

- **Spec coverage:** see the traceability table above; the spec was re-read in full against the plan, and its gaps (restart with a missed alarm, rule 3 reader split, burn-in on dynamic controls, `from xbmc import Player` in the guard, preview before upload, AOD enumerations) are fixed in the tasks.
- **Types:** `Snapshot`, `VolumeRamp`, `KodiPort`, `UiPort`, `AodPort`, `ConfigStore`, `Services`, and the layer schema are defined once and consumed with the same names in later tasks.
- **Proportion:** tests are written out only where they pin spec values or failure modes; implementation bodies are left to the implementer.

## Execution handoff

Chosen: **subagent-driven** (a fresh subagent implements each task and a fresh reviewer checks it). Pause for the user's review after Tasks 8, 11, 17 and 21. Manual device steps (Tasks 2, 8, 11-14, 16-17, 21, 25, 26) are handed back to the user, since no agent can run them without a Kodi device.
