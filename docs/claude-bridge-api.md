> Copy of the Claude agent bridge contract (revision 4, commit da88bb3). Source of truth: the bridge repo, `/root/projects/claude-agent-bridge`, `docs/api.md`. Do not edit here; update by re-copying.

# claude-agent-bridge API contract

Contract version: **v1, revision 4**. Status: implemented by the reference service (Phase 2a core, Phase 2b HTTP layer). This document is normative for the service and for every client. The words MUST, SHOULD and MAY are used in the RFC 2119 sense. Behaviour described as "observed" was measured on Claude Code 2.1.334 (section 4.7); what is still unverified is listed in section 15; the decisions taken by the user are in section 16.

The contract is client-neutral. Nothing here is specific to one client; client-side behaviour (offline timers, layout, notification rules) is out of scope.

## Contents

1. [Conventions](#1-conventions)
2. [Endpoints](#2-endpoints)
3. [Response schema](#3-response-schema)
4. [State model and mapping](#4-state-model-and-mapping)
5. [Identity, aliases and aging](#5-identity-aliases-and-aging)
6. [Ordering and limits](#6-ordering-and-limits)
7. [Caching, ETag and 304](#7-caching-etag-and-304)
8. [Errors and request pipeline](#8-errors-and-request-pipeline)
9. [Authentication and network security](#9-authentication-and-network-security)
10. [Privacy and detail levels](#10-privacy-and-detail-levels)
11. [Versioning policy](#11-versioning-policy)
12. [Configuration](#12-configuration)
13. [Logging](#13-logging)
14. [Client guidance (non-normative)](#14-client-guidance-non-normative)
15. [To be confirmed](#15-to-be-confirmed)
16. [Decisions](#16-decisions)
17. [Revision history](#17-revision-history)

---

## 1. Conventions

- Transport: HTTP/1.1, plain HTTP on a trusted LAN (see section 9). v1.0 is LAN-only: plain HTTP with a bearer token MUST NOT be exposed to the internet (section 9.5). Bodies are UTF-8 JSON (`Content-Type: application/json; charset=utf-8`).
- Methods: `GET` only. Every other method, including `HEAD` and `OPTIONS`, is answered `405` once the caller is authenticated (an unauthenticated caller gets `401` first, section 8.2). A response to `HEAD` has no body. A `Content-Length` header in it, when present, is the length of the JSON error body that the same error has for the other methods, and a client MUST NOT wait for a body because of it.
- Time: every timestamp is an ISO 8601 UTC instant with millisecond precision and a `Z` suffix, for example `2026-12-02T10:15:04.512Z`. Durations in configuration are integers with the unit in the name.
- Nullability: every documented key is always present. Absent data is `null`, never a missing key (exception: keys added in a later additive revision are absent from older servers, so clients MUST tolerate missing optional keys that they did not see in the revision they target).
- Unknown fields: clients MUST ignore unknown keys in any response. Clients SHOULD treat unrecognised enum values as "unknown, display neutrally" (see section 11).
- The bridge is read-only. It has no endpoint that changes agent state, and it never writes to Claude Code's files or configuration.

## 2. Endpoints

| Method and path | Auth | Purpose |
|---|---|---|
| `GET /v1/status` | Bearer token | Sanitised snapshot of agent sessions. |
| `GET /healthz` | None | Service liveness only. No data, no dependency checks. |

Every other path answers per section 8 (`401` when unauthenticated, `404` when authenticated). A route is either guarded or explicitly public; `/healthz` is the only public route, except for the optional documentation routes below.

Paths are matched exactly and case-sensitively, with no trailing slash and no extra segment: `/v1/status/`, `/V1/Status` and `/v1/status;x` are unknown paths. The rule covers every path, `/healthz` and the documentation routes included: `/healthz/` and `/Healthz` are unknown paths too, so they are `401` without a valid token and `404` with one. The query string is not part of the path. A request target that is not an absolute path (for example the absolute form `GET http://host/v1/status`) is an unknown path.

Optional documentation routes (revision 3). Only when `docs.enabled` is `true`, which needs a loopback `server.bind` (section 12), the generated API documentation is served at `GET /docs` (interactive UI and its assets under `/docs/`), `GET /docs-json` and `GET /docs-yaml`. They are public like `/healthz` (no token, because the documentation UI cannot send one), they still pass the `Host` and rate-limit checks (section 8.2), and they are never present by default. When `docs.enabled` is `false` these paths are ordinary unknown paths. They are not part of the v1 contract and clients MUST NOT use them.

There is no push, event or streaming endpoint in v1: clients poll `GET /v1/status` (Decision 4).

### 2.1 `GET /v1/status`

Request:

```http
GET /v1/status HTTP/1.1
Host: 192.168.1.20:8787
Authorization: Bearer <token>
If-None-Match: W/"3f9a1c0e5b7d2a64"
```

Query parameters:

| Name | Values | Default | Notes |
|---|---|---|---|
| `detail` | `summary` | `summary` | Detail level, see section 10. Any other value is `400 invalid_request` in v1.0. |

`detail` is the only query parameter. Revision 3 pins what is unsupported, all `400 invalid_request`: any other parameter name (so a `?token=` or `?access_token=` parameter is rejected, and is never read as a credential), a repeated `detail`, an empty value (`?detail=`), and a value that differs in case (`Summary`). Names and values are compared after percent-decoding.

The request MUST NOT have a body. A request that announces one (a `Content-Length` other than `0`, or any `Transfer-Encoding`) is answered `400 invalid_request` after authentication; the body is never read, and the server closes the connection after answering any request that carries a body. The token MUST be sent in the `Authorization` header; a token in the URL is never accepted. Authentication is checked first (section 8.2), so a request with `?token=` and no valid `Authorization` header is `401 unauthorized` (the URL is not looked at), and only a request with a valid header reaches the query check and is `400 invalid_request`.

Success: `200` with the body in section 3, or `304` with no body when `If-None-Match` matches (section 7). The endpoint is a cheap read of an in-memory snapshot refreshed by a background poll, so request cost does not depend on request rate. A `200` is returned even when a data source is unhealthy; health is reported per source in the body (section 3.2). `5xx` means a bridge fault, not an agent-source fault.

### 2.2 `GET /healthz`

Answers `200` with:

```json
{ "status": "ok" }
```

Headers: `Cache-Control: no-store`. No authentication. It reports only that the HTTP process is alive; it does not run the data source and says nothing about agents. It is still subject to the `Host` allowlist and the rate limiter (section 8), so a health check MUST use a `Host` value present in `server.allowedHosts`.

## 3. Response schema

### 3.1 `GET /v1/status` 200 body

| Field | Type | Description |
|---|---|---|
| `v` | integer | Contract major version. Always `1` in this contract. |
| `generatedAt` | string (ISO UTC) | The end time of the most recent poll cycle, successful or not (the time the service started, before the first cycle has finished). It is neither the time of the request nor the time of the last good data, so it can be later than `sources.cli.lastOkAt`. It is not part of the ETag (section 7). |
| `sources` | object | Map from source name to source health (section 3.2). v1 defines the key `cli`. |
| `counts` | object | Number of non-aged agents per state, section 3.3. |
| `agents` | array of agent | Non-aged agents, ordered per section 6, at most `limits.maxAgents` entries. |
| `aged` | integer >= 0 | Number of agents hidden by the aging rules (section 5.4). They are in neither `agents` nor `counts`. |
| `truncated` | boolean | `true` when `agents` was cut at `limits.maxAgents`. `counts` still covers every non-aged agent. |

### 3.2 `sources` entries

`sources` is a map so that further data sources (Managed Agents API, application reports, cloud sessions) can be added later without changing the shape. Each value:

| Field | Type | Description |
|---|---|---|
| `status` | `"ok"` \| `"degraded"` \| `"off"` \| `"error"` | Health, defined below. |
| `lastOkAt` | string (ISO UTC) or `null` | Time of the last poll that produced fully usable data: a poll in which every row was understood. A poll that succeeded with unrecognised values (`degraded`, `unrecognised_values`) does not move it, and a failed poll does not move it. `null` if there has been none since the service started: it is held in memory only, so it is `null` again after every restart until the first fully understood poll, and always `null` for an `off` source. It is not part of the ETag (section 7). |
| `code` | string or `null` | Short machine-readable reason when `status` is not `ok` (below), otherwise `null`. Never contains command output, paths or free text. |

`status` meanings:

| Status | Meaning | Agents of this source in `agents` |
|---|---|---|
| `ok` | The last poll succeeded and every row was understood. | Current. |
| `degraded` | The source is working with caveats: either the last poll failed but the last good data is younger than `poll.staleAfterMs` (served as last known), or the poll succeeded but some rows or values were not recognised. | Included (last known, or recognised rows). |
| `off` | The source is disabled in configuration. | None. |
| `error` | No usable data: the source has never succeeded, or its last good data is older than `poll.staleAfterMs`. | None. Counts for this source are zero. |

A client MUST NOT read an empty `agents` array as "nothing is happening" unless every source it cares about is `ok`. When a source is `error`, an empty list means "unknown".

How `status` and `code` are decided (revision 3 states the rules that sections 3.2 and 7 left implicit). They are evaluated against the clock every time the snapshot is served, not only when a poll completes, in this order, and the first that applies wins:

1. The source is disabled: `off`, `code` `null`.
2. No poll has produced data yet, or the last data is `poll.staleAfterMs` old or older (inclusive): `error`. `code` is the failure code of the most recent failed poll, or `stale` when no poll has failed (a stalled loop, or the first poll has not finished). No agents.
3. The most recent poll failed (and the data is still younger than `poll.staleAfterMs`): `degraded` with that failure's code, serving the last known agents.
4. The most recent poll succeeded but no poll has finished for longer than the stall limit: `degraded`, `stale`. The stall limit is `min(poll.staleAfterMs, 2 x poll.intervalMs + sources.cli.timeoutMs + 500 ms)`: a healthy cycle is a pause, a poll that is killed at its timeout plus the kill grace, and a pause of slack, so a longer silence means the poll loop itself is stuck. It is never longer than `poll.staleAfterMs`; when the two are equal, a stalled source goes from `ok` straight to `error`.
5. The most recent poll succeeded but some row or value was not recognised (section 4.5): `degraded`, `unrecognised_values`.
6. Otherwise `ok`.

Right after the service starts, the HTTP listener is held back until the first poll has finished, for at most `sources.cli.timeoutMs` plus 1 s. A client therefore sees connection refused during the first moments after a start. If the first poll has still not finished by then, the listener opens anyway and answers `200` with the source `error`, `code` `stale`, and no agents (rule 2), until the first poll completes.

`code` values for `cli` in v1 (the set can grow additively): `command_not_found`, `command_timeout`, `command_failed`, `invalid_output`, `unrecognised_values`, `stale`.

### 3.3 `counts`

All six state keys are always present, zero-filled, plus `total`:

```json
{ "working": 1, "needs_you": 2, "idle": 3, "done": 0, "failed": 0, "stopped": 0, "total": 6 }
```

`total` is the sum of the six keys. Counts cover non-aged agents of all non-`off`, non-`error` sources and are not affected by `truncated`. Headline numbers SHOULD come from `counts`, not from counting `agents`.

### 3.4 Agent object

| Field | Type | Description |
|---|---|---|
| `id` | string | Opaque, stable, non-reversible identifier, 1 to 32 characters from `[A-Za-z0-9_-]`. See section 5.1. Treat it as an opaque key. |
| `alias` | string | User-chosen label from the alias rules, default `Agent`. 1 to 24 characters. |
| `source` | string | The source that reported the agent (`cli` in v1). |
| `kind` | `"interactive"` \| `"background"` | Copied from the source. A headless `claude -p` run is reported as `interactive` and cannot be told apart from a terminal session by `kind` (section 4.6). A row whose `kind` is missing or is neither value is reported as `interactive` (it invents no background behaviour and no aging), and the poll is `degraded` with `unrecognised_values` (section 4.5). |
| `state` | enum | One of `working`, `needs_you`, `idle`, `done`, `failed`, `stopped` (section 4). |
| `reason` | enum or `null` | Why the agent needs the user. Non-null only when `state` is `needs_you`: one of `permission`, `input`, `sandbox`, `worker`, `dialog`, `unknown`. |
| `since` | string (ISO UTC) | When the bridge first observed the agent in its current `state`. This is an observation time, not the true transition time (section 5.3). It resets only when `state` changes. |

No other field is present at `detail=summary`.

### 3.5 Example: agents present

```json
{
  "v": 1,
  "generatedAt": "2026-12-02T10:15:04.512Z",
  "sources": {
    "cli": { "status": "ok", "lastOkAt": "2026-12-02T10:15:04.512Z", "code": null }
  },
  "counts": { "working": 1, "needs_you": 1, "idle": 1, "done": 0, "failed": 0, "stopped": 0, "total": 3 },
  "agents": [
    {
      "id": "k3J9xQ2mT7wR1vZb8LpN4A",
      "alias": "Home Server",
      "source": "cli",
      "kind": "interactive",
      "state": "needs_you",
      "reason": "permission",
      "since": "2026-12-02T10:11:40.000Z"
    },
    {
      "id": "Zp0uB5eYcD2hF8nS6tQ1Xg",
      "alias": "Agent",
      "source": "cli",
      "kind": "background",
      "state": "working",
      "reason": null,
      "since": "2026-12-02T10:02:11.250Z"
    },
    {
      "id": "m7Vd3WqL9aKx4Hc2JrE0Ty",
      "alias": "Docs",
      "source": "cli",
      "kind": "interactive",
      "state": "idle",
      "reason": null,
      "since": "2026-12-02T09:40:02.000Z"
    }
  ],
  "aged": 0,
  "truncated": false
}
```

### 3.6 Example: empty state (healthy, nothing running)

```json
{
  "v": 1,
  "generatedAt": "2026-12-02T10:15:04.512Z",
  "sources": {
    "cli": { "status": "ok", "lastOkAt": "2026-12-02T10:15:04.512Z", "code": null }
  },
  "counts": { "working": 0, "needs_you": 0, "idle": 0, "done": 0, "failed": 0, "stopped": 0, "total": 0 },
  "agents": [],
  "aged": 0,
  "truncated": false
}
```

### 3.7 Example: source unhealthy (still `200`)

The data source failed for longer than `poll.staleAfterMs`. `agents` is empty because the state is unknown, not because nothing is running:

```json
{
  "v": 1,
  "generatedAt": "2026-12-02T10:16:04.600Z",
  "sources": {
    "cli": { "status": "error", "lastOkAt": "2026-12-02T10:15:21.100Z", "code": "command_timeout" }
  },
  "counts": { "working": 0, "needs_you": 0, "idle": 0, "done": 0, "failed": 0, "stopped": 0, "total": 0 },
  "agents": [],
  "aged": 0,
  "truncated": false
}
```

## 4. State model and mapping

### 4.1 States

| `state` | Meaning |
|---|---|
| `working` | The agent is actively running a turn. |
| `needs_you` | The agent cannot proceed without the user (permission prompt, input, dialog, and so on). `reason` says which. |
| `idle` | A live interactive session that is not running and not blocked (waiting for the next prompt). |
| `done` | A background session that finished its turn and is ready for the next instruction. |
| `failed` | A background session that ended in failure. |
| `stopped` | A background session that was stopped. |

### 4.2 Raw fields used

Only these fields of a `claude agents --json --all` row are read. Everything else is ignored and never stored or forwarded.

| Raw field | Applies to | Use |
|---|---|---|
| `kind` | all | `interactive` or `background`, copied to `kind`. |
| `state` | background | `working`, `blocked`, `done`, `failed`, `stopped`. |
| `status` | live process | `busy`, `waiting`, `idle`. |
| `waitingFor` | when waiting | Mapped to `reason` (section 4.4). The raw string is never exposed at any level. |
| `pid` | live process | Presence means "a live process exists". The value is never exposed. |
| `sessionId`, `id` | identity | Input to the stable id (section 5.1). |
| `startedAt` | all (epoch ms) | Fallback identity input. Exposed only by the reserved fuller detail level (section 10.3), never at `summary`. |
| `cwd` | all | Input to alias matching. The full path is never exposed at any level; the reserved fuller level may expose its basename only, as `project` (section 10.3). |
| `name` | optional | Not used at `summary`; the reserved fuller level may expose it (section 10.3). Never an identity key: the auto-generated value has a random suffix. |

The JSON schema of this command has no stability promise (agent view is a research preview). The parser MUST tolerate missing keys, extra keys and unknown values (section 4.5). Keys seen across all rows on the research host: `cwd`, `id`, `kind`, `name`, `pid`, `sessionId`, `startedAt`, `state`, `status`, plus `waitingFor` on a waiting row (section 4.7).

### 4.3 Mapping table

Rules are evaluated top to bottom; the first match wins.

| # | Raw condition | `state` | `reason` |
|---|---|---|---|
| 1 | `state == "failed"` | `failed` | `null` |
| 2 | `state == "stopped"` | `stopped` | `null` |
| 3 | `status == "waiting"` or `state == "blocked"` | `needs_you` | from `waitingFor`, section 4.4 |
| 4 | `state == "done"` | `done` | `null` |
| 5 | `state == "working"` or `status == "busy"` | `working` | `null` |
| 6 | `status == "idle"` | `idle` | `null` |
| 7 | anything else (no recognisable `state` or `status`) | `idle`, and the source becomes `degraded` with code `unrecognised_values` | `null` |

Notes:

- For a background row, `state` decides, except that `waiting`/`blocked` always wins over `working`/`done` (rule 3 comes before rules 4 and 5) so a real need for the user is never hidden.
- A background row in state `done` is `done` even if its process is still alive and `status` is `idle`.
- Rule 7 maps to `idle` rather than inventing activity. It is never mapped to `needs_you` or `working`.
- Rows of headless `claude -p` runs have no `state` key. They reach `working` through rule 5 on `status == "busy"`, and they never reach `done` (section 4.6).
- Rule 3 on `status == "waiting"` is observed for a permission prompt (section 4.7). Rule 6 after an interrupt is observed (section 4.7): there is no intermediate state to map.

Worked rows (raw values as observed, identity keys omitted):

| Raw row (relevant keys) | Rule | `state` | `reason` |
|---|---|---|---|
| `{"kind":"interactive","status":"waiting","waitingFor":"permission prompt"}` | 3 | `needs_you` | `permission` |
| `{"kind":"interactive","status":"busy"}` (a terminal turn, or a `claude -p` run: no `state` key) | 5 | `working` | `null` |
| `{"kind":"interactive","status":"idle"}` (including a turn just interrupted with Esc) | 6 | `idle` | `null` |

### 4.4 `waitingFor` to `reason`

The documented waiting categories are: permission prompt, input needed, sandbox request, worker request, dialog open. Only one raw string has been observed so far, `permission prompt` (section 4.7); the others are unobserved (section 15), so matching stays tolerant: the value is lower-cased and the first matching substring wins.

| Raw value contains | `reason` |
|---|---|
| `permission` | `permission` |
| `input` | `input` |
| `sandbox` | `sandbox` |
| `worker` | `worker` |
| `dialog` | `dialog` |
| anything else, missing, or `state == "blocked"` with no `waitingFor` | `unknown` |

Matching rules (revision 3): the match is a case-insensitive substring test, tried in the table order above, and the first needle in table order that occurs anywhere in the string wins, whatever its position (`"permission input"` is `permission`). A missing or empty `waitingFor` is `unknown` and is not a surprise: it does not make the source `degraded`. A non-empty `waitingFor` that matches no category is also `unknown`, but it does make the poll `degraded` (`unrecognised_values`), so that a new raw string is noticed.

The raw `waitingFor` string is never echoed to clients.

### 4.5 Tolerance rules

- A row that is not an object is skipped and the source is marked `degraded` (`unrecognised_values`).
- A row with no usable identity (section 5.1) is still reported using the fallback keys.
- Output that is not valid JSON, is not an array, or exceeds the size limit is a failed poll (`invalid_output`).
- Duplicate rows with the same identity are merged: the row carrying a background `state` is preferred, and `pid`/`status` are taken from whichever row has a live process. (Whether duplicates occur in practice is unconfirmed, section 15.)
- What makes a successful poll `degraded` with `unrecognised_values` (revision 3 lists it in full): a row that is not an object; a field that is present but unusable (wrong type or too long); a `kind` that is missing or is neither `interactive` nor `background`; a `state` or `status` outside the known values, even when another field still matched a rule; mapping rule 7; a non-empty `waitingFor` that matches no category (section 4.4); and a row with none of the identity inputs of section 5.1 (it is still reported, under a partial fallback key). The rows themselves are still reported.
- The condition is evaluated per poll and has no memory: the source is `degraded` for as long as the latest successful poll contains such a row, and returns to `ok` at the first poll without one. A single odd row that lingers in the listing, such as an exited background row, therefore keeps the source `degraded` for as long as it is listed. A client SHOULD treat `degraded` as "usable with caveats", not as a failure.

### 4.6 Behaviours worth knowing

- Short-lived headless `claude -p` runs appear in the listing while they run, after about one second of registration lag, as `kind: interactive` and `status: busy` with no `state` key, and disappear when the process exits, even with `--all`. Consequences:
  - They are reported as `working` and then simply vanish. A finished `-p` run can never appear as `done`: only background sessions reach `done`, and `--all` lists only completed background sessions.
  - They are indistinguishable from a terminal session by `kind`. The bridge does not try to tell them apart.
  - Their `name` has a random suffix, so it is not a stable key. The row `sessionId` equals the `session_id` of the run's stream-json output, so the bridge's `id` is stable for the life of the run.
  - A client polling every few seconds will miss the shortest runs.
- Subagents and agent-team teammates are not separate rows.
- An interrupt (Esc during a busy turn) needs no special handling: the row returns to `idle` on its own (section 4.7), so the bridge uses no hooks.

### 4.7 Observed behaviour

Measured on Claude Code 2.1.334 with `claude agents --json --all`, on one Linux host. Items still unverified are in section 15.

| Observation | Effect on the contract |
|---|---|
| A live interactive session at a permission dialog read `{"status":"waiting","waitingFor":"permission prompt"}` within about 2 s of the prompt being submitted (it was `busy` while the turn started) and stayed identical for 35 s or more. Row keys at that moment: `cwd`, `kind`, `name`, `pid`, `sessionId`, `startedAt`, `status`, `waitingFor`. Dismissing the dialog with Esc returned the row to `idle` by the first poll (under about 1 s). | Rule 3 holds for permission prompts. `permission prompt` maps to `reason: permission`. Because the row changes as soon as the dialog is drawn, the error of `since` for `needs_you` is bounded by `poll.intervalMs` plus the command run time. |
| After an Esc that actually interrupted a busy turn, the row returned to `status: idle` within about 0.2 to 0.4 s, with no intermediate value. | Hooks or other modifications of Claude Code are not needed to catch interrupts in v1. |
| `claude -p` runs: see section 4.6 (`interactive`, `busy`, no `state`, about 1 s registration lag, row gone at exit). | `done` is unreachable for such runs; no change to the mapping. |
| The command works with no TTY, closed stdin, `env -i`, with no `HOME` set, under `nohup` and under `setsid -w`, in about 0.17 to 0.18 s, printing a valid JSON array with empty stderr. Without `HOME` it still read the same user's data, so `HOME` is no isolation. `setsid` without `-w` returns at once with empty output (it forks when it is a process-group leader); that is not a Claude failure. | Poll cost is small. Deployment notes in section 12.1. |

## 5. Identity, aliases and aging

### 5.1 Stable id

For each agent the bridge computes:

```
key = sessionId, else background id, else "<kind>|<pid>|<startedAt>", else "<kind>|<cwd>|<startedAt>"
id  = base64url( first 16 bytes of HMAC-SHA-256( ids.secret, "<source>:" + key ) )
```

`ids.secret` is a bridge-side secret (section 12). The result is 22 characters, stable for the life of the session and across bridge restarts, and cannot be reversed to the session id or correlated with Claude's own identifiers by anyone without the secret. Changing `ids.secret` changes every id. `name` is never used as a key: it is auto-generated with a random suffix and is not stable.

### 5.2 Aliases

`alias` is chosen by matching the agent's `cwd` against `aliases.rules` from the bridge's own configuration:

- Rules are tried in file order; the first match wins.
- `match: "prefix"` (default) matches the rule's `cwd` itself and any descendant directory, on path-segment boundaries (`/a/b` matches `/a/b` and `/a/b/c`, not `/a/bc`). `match: "exact"` matches only the same path.
- Comparison is on normalised POSIX path strings (trailing slashes removed), case-sensitive, without resolving symlinks. v1 targets Linux and macOS hosts; Windows path matching is not defined.
- No match gives `aliases.default` (default `Agent`).
- An alias is 1 to 24 Unicode code points, trimmed, with no control characters. Invalid aliases fail startup validation.
- Several agents can share an alias. Clients that need to tell them apart use `id`.

### 5.3 `since`

The data source has no last-activity field, so the bridge records when it first observed each agent in each state and reports that as `since`. The record is persisted to the bridge's own state file (section 12) so that it survives restarts. It holds only hashed ids, states and timestamps. When a record is missing (first run, deleted state file), `since` is the time of the first poll that saw the agent, which can be later than the real transition. The state file never contains paths or names.

### 5.4 Aging

Some rows linger far beyond their usefulness: exited blocked background rows stay listed for days, and completed background rows stay listed with `--all`. The bridge ages them out of the response using its own first-observed time:

| Rule | Default | Applies to |
|---|---|---|
| `aging.blockedBackgroundHours` | `6` | Background rows in `needs_you` that have **no live process** (no `pid`). After this long in that state they are aged. A blocked row with a live process is never aged. |
| `aging.terminalRetentionMinutes` | `60` | Rows in `done`, `failed` or `stopped`. After this long in that state they are aged. |

Aged agents are removed from `agents` and `counts` and counted in `aged`. An aged agent returns, with a new `since`, if its state later changes (for example it is resumed). Live interactive rows (`working`, `needs_you`, `idle`) are never aged.

Revision 3 pins the edges of these rules:

- The boundary is inclusive: an agent is aged once the whole window has elapsed, that is when `now >= since + window`. One millisecond before the limit it is still listed; at the limit it is hidden.
- Aging is evaluated against the clock every time the snapshot is served, not only when a poll completes, so an agent that crosses its limit between two polls disappears (and changes the ETag) without waiting for the next poll.
- Only `done`, `failed` and `stopped` use `aging.terminalRetentionMinutes`. `needs_you` ages only for a background row with no live process. `working` and `idle` are never aged. In particular, a background row in `working` whose process is gone (an open question, section 15) is listed as `working` and is never aged.

## 6. Ordering and limits

### 6.1 Order of `agents`

1. By state priority: `needs_you`, `failed`, `working`, `done`, `idle`, `stopped`.
2. Within `needs_you`: oldest `since` first (the agent that has waited longest). Within every other state: newest `since` first.
3. Ties by `id`, ascending (byte order), so equal snapshots serialise identically.

### 6.2 Limits

| Limit | Value | Notes |
|---|---|---|
| Alias length | 24 code points | Validated at startup. |
| `id` length | 22 characters | Contract allows up to 32. |
| `limits.maxAgents` | default 50, allowed 1 to 200 | `agents` is cut after sorting; `truncated` becomes `true`. |
| Response size cap | 64 KiB | Guaranteed by construction: an agent entry is at most about 300 bytes, so 200 agents stay under the cap. A response is never cut mid-document. |
| Token length | 512 bytes | Longer values are rejected `401` before hashing. |
| Command output read | 1 MiB | Larger output is a failed poll (`invalid_output`). |

There is no pagination: the list is bounded by `maxAgents` and is meant to be read whole.

## 7. Caching, ETag and 304

`GET /v1/status` is a validated, not stored-and-reused, resource.

Response headers on both `200` and `304`:

| Header | Value |
|---|---|
| `ETag` | Weak validator `W/"<16 hex chars>"`, derived from the response body (below). |
| `Cache-Control` | `private, no-cache` (a cache may store the response but MUST revalidate). |
| `Vary` | `Authorization` |
| `X-Generated-At` | The snapshot's `generatedAt`. Lets a client that received `304` still see how fresh the snapshot is. |
| `Date` | Standard. |

ETag rules:

- The ETag is a hash of the canonical JSON of the body **excluding** `generatedAt` and `sources.*.lastOkAt`. Those two change on every poll even when nothing observable changed, which would make `304` impossible.
- `If-None-Match` uses weak comparison, supports a list of entity tags and `*`, and a match yields `304` with no body and the headers above.
- Any change to an agent, a count, a source `status` or `code`, `aged` or `truncated` changes the ETag.
- Because `generatedAt` is excluded, a `304` means "same content", not "freshly polled". A bridge whose poll loop has stalled flips the source to `degraded` and then `error` (section 3.2), which changes the content and therefore the ETag, so a stall cannot hide behind `304`. Source health is evaluated against the clock each time the snapshot is served, not only when a poll completes.

`/healthz` and every error response carry `Cache-Control: no-store`.

## 8. Errors and request pipeline

### 8.1 Error body

Every error, from every route, has this shape and `Content-Type: application/json; charset=utf-8`:

```json
{
  "v": 1,
  "error": {
    "code": "unauthorized",
    "message": "A valid bearer token is required."
  }
}
```

- `code` is stable; clients MUST switch on `code`, never on `message` or on the status text.
- `message` is for humans, can change between releases, and never echoes request data (no `Host` value, no token, no path).
- `429` adds `error.retryAfterSeconds` (integer) and the `Retry-After` header with the same value.

| HTTP | `code` | When | Extra headers |
|---|---|---|---|
| 400 | `invalid_request` | Unsupported query parameter or value (for example `detail=full` in v1.0). | |
| 401 | `unauthorized` | Token missing, malformed (including a duplicated `Authorization` header), unknown or too long. The same body is used for all of these so the response does not reveal which. Also used for every unknown route when no valid token is presented. | `WWW-Authenticate: Bearer realm="claude-agent-bridge"` |
| 403 | `forbidden` | The token is valid but its detail scope is lower than the `detail` requested. Defined now so a second detail level is additive; unreachable in v1.0, where only `summary` exists. | |
| 404 | `not_found` | Authenticated request to an unknown path. | |
| 405 | `method_not_allowed` | Any method other than `GET`. | `Allow: GET` |
| 421 | `misdirected_host` | The `Host` header is missing or not in `server.allowedHosts`. | |
| 429 | `rate_limited` | Request or failed-authentication limit exceeded. | `Retry-After` |
| 500 | `internal_error` | Unexpected bridge fault. | |

An unhealthy data source is **not** an error response; see section 3.2.

Example (`401`):

```http
HTTP/1.1 401 Unauthorized
WWW-Authenticate: Bearer realm="claude-agent-bridge"
Cache-Control: no-store
Content-Type: application/json; charset=utf-8

{"v":1,"error":{"code":"unauthorized","message":"A valid bearer token is required."}}
```

Example (`429`):

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 12
Cache-Control: no-store
Content-Type: application/json; charset=utf-8

{"v":1,"error":{"code":"rate_limited","message":"Too many requests.","retryAfterSeconds":12}}
```

### 8.1.1 Request details fixed in revision 3

- `Authorization` is read as `Bearer`, case-insensitive, followed by exactly one space and a token of 1 to 512 printable ASCII characters (`0x21` to `0x7E`). Anything else is `401`: no header, another scheme, an empty or over-long token, extra spaces, and a repeated `Authorization` header (checked on the raw header list, so a duplicate cannot hide behind the first value).
- Every request that is answered `401` counts as a failed authentication toward `rateLimit.maxAuthFailures`, including a request with no `Authorization` header and a request for an unknown path.
- `Host` must be present exactly once. A missing or repeated `Host` header is `421`. The comparison is on the whole value, case-insensitive: `agents.lan` and `agents.lan:8787` are two different entries, `agents.lan.:8787` (trailing dot) is not `agents.lan:8787`, and an IPv6 literal is written with its brackets (`[::1]:8787`).
- The limiter counts per client IP over a sliding window: the server never allows more than `rateLimit.maxRequests` accepted requests in any `rateLimit.windowSeconds` for one client. IPv4-mapped IPv6 addresses count as the IPv4 address, and IPv6 clients are counted per `/64` prefix, so rotating the lower 64 bits does not give a client fresh budget. A request answered `421` is not counted. A request rejected with `429` is not counted either, so waiting out `Retry-After` is enough.
- `Retry-After` and `retryAfterSeconds` are a whole number of seconds, at least `1`: the time until the limit has room again.
- Once `rateLimit.maxAuthFailures` failed authentications are recorded for a client in the window, every further request from it is `429` (including a request with a valid token and `GET /healthz`) until the oldest failure leaves the window. The `401` that makes the count reach the limit is still a `401`.
- HTTP-level problems that the HTTP parser rejects before the application sees the request (a malformed request line or header, a header block larger than 16 KiB, an unsupported method token, a request that does not complete within the server's header and request timeouts) are answered by Node itself with a bare `400`, `408` or `431` status and no body, or the connection is closed. Clients MUST NOT expect the JSON error body for those.

### 8.2 Request pipeline

Checks run in this order and the first failure answers the request. Earlier checks reveal less to an unauthenticated caller.

1. `Host` header against `server.allowedHosts`: `421`.
2. Rate limit per client IP: `429`.
3. `GET /healthz`: answered here, no authentication.
4. Bearer token: `401`. Failed attempts count toward `rateLimit.maxAuthFailures`.
5. Method: `405`.
6. Route: `404` unless the path is exactly one of those in section 2 (case-sensitive, no trailing slash, no extra segment, query string not included).
7. Query validation and scope: `400`, `403`.
8. Conditional request: `304`, otherwise `200`.

## 9. Authentication and network security

Threat model: a trusted home or office LAN, a read-only sanitised feed, plain HTTP by explicit choice. TLS is a later option (RFC 6750 asks for TLS when bearer tokens are used; the mitigations below are what the LAN-only decision relies on). v1.0 is LAN-only (Decision 3), and section 9.5 states what that excludes.

### 9.1 Token authentication

- Scheme: `Authorization: Bearer <token>` (RFC 6750). The token is a bridge credential, separate from every Claude or Anthropic credential, and it is never accepted in a URL or form body.
- Several tokens can be configured at once (one per client, and overlap during rotation). Each has an `id` (a non-secret label used in logs) and a `detail` scope.
- Tokens are stored as SHA-256 hashes (`auth.tokens[].sha256`), so the configuration file contains no usable token. Generate with: `openssl rand -hex 32`, then hash with `printf %s "<token>" | sha256sum`.
- Comparison: the bridge hashes the presented token and compares the digest to every configured digest with `crypto.timingSafeEqual`, always evaluating all of them, so timing does not reveal a match or a token position.
- Tokens SHOULD be at least 32 random bytes. The hash of the empty string is rejected at startup.

### 9.2 Network controls

| Control | Behaviour |
|---|---|
| Single bind address | Binds to exactly one `server.bind` address. A wildcard (`0.0.0.0`, `::`, `*`, empty) is refused at startup unless `server.allowWildcardBind` is `true`. |
| `Host` allowlist | Exact, case-insensitive match of the whole `Host` header value (`host` or `host:port`) against `server.allowedHosts`. Defends against DNS rebinding and stray name routing. An empty allowlist refuses startup. |
| Rate limiting | Per client IP, in memory: at most `rateLimit.maxRequests` requests per `rateLimit.windowSeconds` (default 60 per 60 s) and at most `rateLimit.maxAuthFailures` failed authentications in the same window (default 10). Exceeding either yields `429` with `Retry-After`. |
| GET only | Other methods yield `405`. There is no request body handling. |
| No CORS | No CORS headers are sent, so browser pages on other origins cannot read the API. A browser client would require an explicit later decision. |
| Client IP | The socket address is used. `server.trustedProxies` is empty by default (forwarded headers, including `X-Forwarded-For`, `X-Real-IP` and `X-Forwarded-Host`, are ignored). If a reverse proxy is ever placed in front, list only its address there; `X-Forwarded-For` is client-controlled and can be trusted only because the app port is closed to everyone but that proxy. The `Host` check never reads a forwarded header, so such a proxy must pass the original `Host` (with its port) through. |
| Security headers | `X-Content-Type-Options: nosniff` on every response. |

### 9.3 Fail-closed startup

The bridge refuses to start (non-zero exit, a message naming the setting and never the value) when any of these hold:

- no token is configured, a `sha256` is not 64 hex characters, or one is the hash of the empty string;
- two tokens share an `id`;
- `server.bind` is empty or a wildcard and `server.allowWildcardBind` is not `true`;
- `server.allowedHosts` is empty;
- `ids.secret` is shorter than 32 characters;
- a token has a `detail` other than `summary` (the fuller level is reserved in v1.0, section 10.3);
- no source is enabled;
- an alias or limit value is out of range.

A configuration file readable by group or others (POSIX) produces a startup warning.

### 9.4 Accepted residual risks

Plain HTTP means anyone who can observe LAN traffic can read the sanitised feed and replay a token. The impact is limited to the data in section 10. Rotate tokens if a device is lost. Off-LAN use is not an upgrade of this section; it is a separate task (section 9.5, Decision 3).

### 9.5 Internet exposure (not supported in v1.0)

v1.0 is LAN-only. **Plain HTTP with a bearer token MUST NOT be exposed to the internet**: not through port forwarding, not through a public bind, and not through a tunnel or proxy that forwards the plain HTTP port unchanged. The token crosses the network in clear text and is the only authentication, so anyone on the path can read the feed and replay the token. The bridge has no off-LAN mode, and nothing in this contract is a design for one.

A mobile client is intended to reach the bridge from outside the LAN eventually (Decision 3). That is a separate security task. It is to be designed and approved before any off-LAN use, and it is not designed here. Its inputs and options, listed neutrally and not ranked:

| Input to the task | Notes |
|---|---|
| Transport encryption | TLS, and who issues and renews the certificates. |
| Authentication stronger than one static bearer token | For example per-device credentials, mutual TLS or short-lived signed tokens. |
| Rate limiting | At the edge component as well as in the bridge, including failed-authentication limits. |
| Token rotation, expiry and revocation | The contract already allows several tokens at once (section 9.1). |
| What a lost or stolen credential exposes | Interacts with the detail scope (section 10.3). |
| Client IP, `Host` and proxy handling | `server.trustedProxies`, `server.allowedHosts` and the no-CORS rule (section 9.2) behind whatever component fronts the bridge. |
| Logging and alerting for off-LAN access | Section 13 never logs tokens; off-LAN use may need more. |

| Option for how the bridge is reached | Notes |
|---|---|
| Private overlay network (VPN) | The bridge stays on a private address; devices join the overlay. |
| TLS-terminating reverse proxy or tunnel | A component in front of the bridge terminates TLS and forwards to it. |
| TLS listener in the bridge itself | The bridge terminates TLS. |

## 10. Privacy and detail levels

### 10.1 Principle

The default response is safe to put on a wall display. Anything that can reveal what the user is working on, or any content of a session, is excluded by construction: the parser copies only the allowlisted fields of section 4.2 into its internal model, and raw rows are never stored, logged or forwarded.

### 10.2 Never in any response at `summary`

| Excluded | Why |
|---|---|
| `cwd` or any real path, including basenames | Reveals projects and usernames. Replaced by `alias`. |
| Session `name` | Auto-generated from the directory name, or user typed. |
| Raw `sessionId`, background `id`, `pid` | Internal identifiers. Replaced by the HMAC `id`. |
| Prompts, messages, commands, tool names, file names | Not provided by the data source and not read from anywhere else. |
| Raw `waitingFor` text | Only the normalised `reason` category is sent. |
| Command output, stderr, hostnames, usernames | Never copied into responses or `code` values. |
| Model, token usage, cost | Not provided by the data source. |

What `summary` does reveal: the number of sessions, which alias is active, the states, and when states changed. A descriptive alias is the user's own disclosure decision; neutral aliases are recommended for shared displays.

### 10.3 Detail levels

| Level | Status | Contents |
|---|---|---|
| `summary` | Normative in v1.0 | Exactly the fields in section 3.4. |
| `full` | **Reserved, not in v1.0** (Decisions 1 and 2) | `summary` plus, at most: `startedAt` (ISO UTC, when the session started), `project` (the basename of `cwd`, nothing more) and `name` (the Claude session name). |

The name `full` is reserved for the fuller level. The list is a ceiling, not a commitment: the exact keys, types and nullability are fixed when the level is added, and every addition widens what a lost phone or stolen token exposes.

Mechanism (decided, Decision 1):

- Each token has a `detail` scope, the maximum level it may request. The default is `summary`.
- A request chooses its level with `?detail=` and defaults to `summary`, even for a token whose scope allows more, so the least data is the default.
- Requesting a level above the token's scope is `403 forbidden`.
- In v1.0 only `summary` exists. A token whose `detail` is anything else is rejected at startup (section 9.3), and `detail=full` in a request is `400 invalid_request`. Adding the fuller level later turns that request into a success, which is additive.

Never at any level: full paths, prompts, messages, commands, tool arguments, file contents, raw identifiers (session ids, background ids, process ids) and the raw `waitingFor` string.

### 10.4 Operational privacy

- Secrets (tokens, `ids.secret`) and request headers are never logged (section 13).
- Error messages never echo request input.
- The state file holds hashed ids, states and timestamps only.
- Prior art notes: publishing prompt text to a shared display leaked pasted private content in another project, and several tools bind to all interfaces with open read endpoints. This contract avoids both by design.

## 11. Versioning policy

- The major version is in the path (`/v1`) and in the body (`v`). Within v1 the contract only grows additively.
- Additive (allowed in v1, no version bump): new endpoints; new response keys; new keys in `sources`; new `sources.*.code` values; new `reason` values; new `kind` values; new `detail` levels; new optional query parameters; new optional request headers; a new `state` value, announced in the revision history.
- Breaking (requires `/v2`): removing or renaming a key or endpoint; changing a key's type, meaning or nullability; changing the mapping in section 4.3 for an existing state; changing a status code or error `code`; making a query parameter or header mandatory.
- Clients MUST ignore unknown keys and SHOULD render unrecognised enum values (`state`, `reason`, `kind`, `code`) neutrally instead of failing.
- When `/v2` ships, `/v1` stays available for an announced deprecation period and carries `Deprecation` and `Sunset` response headers when the period is set.
- This document has a revision history (section 17). Until an implementation exists, this document is the source of truth; once it does, the generated OpenAPI spec (`docs/openapi.json`) MUST agree with it.

## 12. Configuration

The service reads one JSON file. Its path comes from the environment variable `BRIDGE_CONFIG` (default `./config.json`). The file is validated once at startup and the process exits on any error (section 9.3). Changes need a restart. JSON has no comments, so every key is explained in the tables below. A committed `config.example.json` (to be added with the implementation) mirrors this example; the real file is git-ignored.

```json
{
  "server": {
    "bind": "192.168.1.20",
    "port": 8787,
    "allowWildcardBind": false,
    "allowedHosts": ["192.168.1.20:8787", "agents.lan:8787"],
    "trustedProxies": []
  },
  "auth": {
    "tokens": [
      { "id": "display", "sha256": "REPLACE_WITH_64_HEX_CHARS", "detail": "summary" },
      { "id": "phone",   "sha256": "REPLACE_WITH_64_HEX_CHARS", "detail": "summary" }
    ]
  },
  "ids": {
    "secret": "REPLACE_WITH_AT_LEAST_32_RANDOM_CHARACTERS"
  },
  "aliases": {
    "default": "Agent",
    "rules": [
      { "cwd": "/home/me/projects/home-server", "match": "prefix", "alias": "Home Server" },
      { "cwd": "/home/me/projects/docs",        "match": "exact",  "alias": "Docs" }
    ]
  },
  "aging": {
    "blockedBackgroundHours": 6,
    "terminalRetentionMinutes": 60
  },
  "poll": {
    "intervalMs": 3000,
    "staleAfterMs": 15000
  },
  "sources": {
    "cli": {
      "enabled": true,
      "command": "claude",
      "timeoutMs": 5000
    }
  },
  "limits": {
    "maxAgents": 50
  },
  "rateLimit": {
    "windowSeconds": 60,
    "maxRequests": 60,
    "maxAuthFailures": 10
  },
  "state": {
    "path": null
  },
  "docs": {
    "enabled": false
  }
}
```

| Key | Type, default | Meaning |
|---|---|---|
| `server.bind` | string, required | The single address to listen on. It MUST be an IP address literal (IPv6 may be written with brackets). A host name is refused at startup, because it can resolve to a wildcard form (`0`, `0x0`) or to several addresses, which would defeat the single-address rule. |
| `server.port` | integer, `8787` | TCP port. |
| `server.allowWildcardBind` | boolean, `false` | Must be `true` to accept `0.0.0.0`, `::`, `*`. |
| `server.allowedHosts` | string[], required | Accepted `Host` header values (section 9.2). |
| `server.trustedProxies` | string[], `[]` | Proxy addresses whose forwarded headers are trusted. Empty means ignore them. |
| `auth.tokens[].id` | string, required | Unique label `[a-z0-9-]{1,32}` used in logs. Not secret. |
| `auth.tokens[].sha256` | string, required | 64 hex characters, SHA-256 of the token. |
| `auth.tokens[].detail` | `"summary"`, `"summary"` | Detail scope, the maximum level the token may request (Decision 1). The fuller level is reserved and any value other than `summary` is rejected at startup in v1.0. |
| `ids.secret` | string, required | At least 32 characters. HMAC key for agent ids (section 5.1). |
| `aliases.default` | string, `"Agent"` | Alias when no rule matches. |
| `aliases.rules[]` | array, `[]` | `cwd` (absolute path), `match` (`prefix` default or `exact`), `alias`. First match wins. |
| `aging.blockedBackgroundHours` | integer, `6` | Section 5.4. Range 1 to 720. |
| `aging.terminalRetentionMinutes` | integer, `60` | Section 5.4. Range 1 to 10080. |
| `poll.intervalMs` | integer, `3000` | Pause between poll cycles, 1000 to 60000. Polls never overlap and never happen per request. |
| `poll.staleAfterMs` | integer, `15000` | How long last-known data is served after polls start failing before the source becomes `error`. At least `2 x poll.intervalMs`. |
| `sources.cli.enabled` | boolean, `true` | Enables the `claude agents` source. |
| `sources.cli.command` | string, `"claude"` | Executable name or absolute path. A service manager's `PATH` is often minimal, so an absolute path is recommended. |
| `sources.cli.timeoutMs` | integer, `5000` | Kill the command after this long. Typical run time is about 0.18 s. |
| `limits.maxAgents` | integer, `50` | 1 to 200. |
| `rateLimit.*` | integers | Section 9.2. |
| `state.path` | string or `null` | Path of the state file. `null` means a default under the user's state directory (`$XDG_STATE_HOME` or `~/.local/state/claude-agent-bridge/state.json`). |
| `docs.enabled` | boolean, `false` | Serve the generated API documentation UI. Off by default; refused at startup unless `server.bind` is a loopback address (`127.0.0.0/8` or `::1`), because the documentation routes bypass the bearer guard (section 2). |

Further startup rules fixed in revision 3 (each only ever makes startup refuse more, never less):

- Unknown keys anywhere in the file are refused, so a mistyped `allowedHost` or `allowWildcardbind` cannot be ignored and silently weaken a control. Only key names that look like identifiers are echoed in the message.
- `ids.secret` equal to the placeholder in `config.example.json` is refused, although it is longer than 32 characters: it is publicly known.
- `server.trustedProxies` entries MUST be an IP address or a CIDR range, so `*`, `true` and other trust-all spellings are refused.
- `sources.cli.command` is an executable name without slashes, or an absolute path; a relative path that contains a slash is refused.
- Ranges the table does not give: `server.port` 1 to 65535, `sources.cli.timeoutMs` 100 to 60000, `poll.staleAfterMs` 1 to 3600000 (and at least twice `poll.intervalMs`), `rateLimit.windowSeconds` 1 to 3600, `rateLimit.maxRequests` 1 to 10000, `rateLimit.maxAuthFailures` 1 to 1000, at most 32 tokens, 64 allowed hosts and 256 alias rules.
- Messages name the setting and the rule, never a configured value.

Fixed, not configurable: the command arguments (`agents --json --all`), the child environment (only `PATH` and `HOME` are passed), the state enum and the mapping.

Environment variables: `BRIDGE_CONFIG` (config path) and `NODE_ENV`. A committed `.env.example` documents both.

**Secrets never logged.** The token hashes, `ids.secret`, the `Authorization` header and presented tokens never appear in logs, errors, health output or crash reports. The only secret in the file is `ids.secret`; run the service under a user that alone can read the file (mode `0600`).

The bridge MUST run as the same operating-system user as the agents it reports on, because Claude Code session state is per user. Behaviour when run as a different user is undocumented by Anthropic and unsupported here.

### 12.1 Deployment notes

- The intended deployment is a service under the agents' user. The command needs no TTY and no inherited environment (section 4.7). Running under a real systemd service has not been tested (section 15): check the unit's `User=`, give `sources.cli.command` as an absolute path, and make sure the service environment lets `claude` find the user's data.
- Do not start the command through `setsid` without `-w`. `setsid` forks when it is a process-group leader and its parent returns at once, so the output is empty. That looks like a failed poll but is not Claude's fault. The bridge spawns the command directly (no shell, no wrapper); if a wrapper is ever needed, use `setsid -w`, or redirect output to a file and wait.
- Do not rely on `HOME` for isolation: without it the command still read the same user's session data.
- A run takes about 0.18 s, so `poll.intervalMs` at its lower bound is still cheap.

## 13. Logging

Logged: startup summary (bind address, port, token `id` labels, enabled sources, aging values), poll failures (`code` only), rejected requests (status, `error.code`, client IP, token `id` for scope failures, never the token), rate-limit hits, state-file errors.

A rejection line carries only the status, the error `code` and the client IP (plus the token `id` for a scope failure); it never carries the request path, query string or any header. Repeats of the same `code` from the same client within one rate-limit window are collapsed into one line with a count, so a flood cannot flood the log.

Never logged: tokens, token hashes, `ids.secret`, request headers, `cwd`, raw rows, raw session identifiers, `name`, command output or stderr (stderr can contain paths).

## 14. Client guidance (non-normative)

- Poll `GET /v1/status` at a cadence of 2 seconds or slower. The bridge refreshes its snapshot every `poll.intervalMs` (default 3 s), so faster polling returns the same data.
- Send `If-None-Match` with the last ETag; `304` is cheap.
- Draw the headline from `counts`. Show an "unknown" indicator when a source you rely on is not `ok`.
- Decide what "offline" means yourself (for example, time since the last successful fetch). That policy belongs to the client; the bridge only reports its own health.
- Identify agents by `id`, never by `alias`.
- Ignore unknown keys; render unknown enum values neutrally.
- Treat any non-`200`/`304` as a failed fetch and honour `Retry-After` on `429`.
- There is no push in v1 (Decision 4). A client that cannot poll in the background cannot be told about `needs_you` while it is suspended.
- Do not expect `done` for short headless runs; they appear as `working` and then vanish (section 4.6).

## 15. To be confirmed

Items the contract does not assume and that the implementation must verify against a real Claude Code installation before relying on them. Behaviour that has been measured is in section 4.7 and is no longer listed here.

1. **Other `waitingFor` strings.** Only `permission prompt` has been observed. The documented categories input needed, sandbox request, worker request and dialog open have not, so their raw strings and their latency are unmeasured. Section 4.4 matches by substring to cope, and anything unmatched becomes `reason: unknown`.
2. **Esc outside vim mode.** The interrupt measurement (section 4.7) was taken in a terminal UI in vim mode, where a first Esc only left insert mode and a second Esc interrupted. A single Esc outside vim mode is untested but expected to behave the same.
3. Whether the same session can appear as two rows (a background row plus an interactive row for the same `sessionId`). Section 4.5 defines a merge; the case is unobserved.
4. How a background row in state `working` behaves after its process exits. Until it is observed, the bridge lists such a row as `working` and never ages it (section 5.4).
5. Whether `sessionId` is stable across resume of the same session.
6. Calling the command as a different OS user (undocumented).
7. **Running under a real systemd service.** `systemd-run --user` could not be tested on the research host (no user bus). The command worked with no TTY, with an empty environment, under `nohup` and under `setsid -w`, so a service is expected to work, but that is unconfirmed.

## 16. Decisions

Decisions taken by the user on 2026-12-02. They replace the open questions of revision 1. The matching design records are D-19 to D-22 in [decisions.md](decisions.md).

1. **Tokens carry a detail scope.** Each token has a maximum `detail` (default `summary`). The request picks a level with `?detail=` and defaults to `summary`, even for a token whose scope allows more. Only `summary` ships in v1.0. The fuller level stays reserved: a token with any other scope is rejected at startup in v1.0, and `detail=full` is `400`. Adding it later is additive (section 10.3).
2. **What the fuller level may include (later).** `startedAt`, `project` (the basename of `cwd` only) and `name`. Never at any level: full paths, prompts, messages, commands, raw identifiers and the raw `waitingFor` string.
3. **Off-LAN access: decide later, build LAN-only first.** The user wants a mobile client to connect over the internet eventually, and chose to build LAN-only first. v1.0 is LAN-only. Internet exposure is a separate, gated security task that must be designed before any off-LAN use; its inputs and options are listed in section 9.5. Plain HTTP with a bearer token MUST NOT be exposed to the internet.
4. **No push in v1; poll only.** Push (an outbound webhook or a push relay, for a client that cannot poll in the background) is designed separately later, either as an additive endpoint or as a v2 decision.

## 17. Revision history

| Rev | Date | Change |
|---|---|---|
| 1 | 2026-12-02 | Initial draft of the v1 contract. |
| 2 | 2026-12-02 | Recorded the user decisions (section 16): token detail scope, fields of the reserved fuller level, LAN-only v1.0 with gated internet exposure (new 9.5), poll-only. Folded in spikes 1 to 4 (new 4.7, worked mapping rows, 4.6 on headless runs, new 12.1 deployment notes) and trimmed section 15. Listed the token `detail` check among the fail-closed startup rules (9.3). No response shape, endpoint or error code changed. |
| 3 | 2026-12-02 | Clarification only; no endpoint, response shape, status code or error `code` changed, and every addition is additive. Pinned what the Phase 2a implementation does where revision 2 was silent: the stalled-poll formula and the order in which source health is decided (3.2), `lastOkAt` and `generatedAt` semantics (3.1, 3.2), the inclusive aging boundary and the unaged background `working` row (5.4, 15), a missing or unknown `kind` shown as `interactive` (3.4), what makes a poll `degraded` and that it has no memory (4.5), the `waitingFor` matching rules (4.4), and the configuration rules that refuse more at startup (`server.bind` must be an IP literal, the placeholder `ids.secret` is refused, `docs.enabled` needs a loopback bind, unknown keys are refused; 12). Recorded the request details fixed by the Phase 2b HTTP layer where revision 2 left them open: exact path matching, the `detail` parameter rules, a body on `GET` is `400`, the `Authorization` grammar, a missing `Host` or a repeated one is `421`, limiter semantics (sliding window, per-`/64` for IPv6, failed-authentication lock, `Retry-After` rounding), startup holds the listener until the first poll, the optional public documentation routes, and bare parser-level errors (2, 2.1, 3.2, 8.1.1, 9.2, 12). Reworded the status line: implemented. |
| 4 | 2026-12-02 | Clarification only; no endpoint, response shape, status code or error `code` changed. States what the reference service does where revision 3 was silent: exact path matching covers every path, `/healthz` and the documentation routes included, and is the route check of step 6 (2, 8.2); a request with `?token=` is `401` without a valid `Authorization` header and `400` with one (2.1); a response to `HEAD` has no body, and a `Content-Length` there is the length of the error body (1). |
