# On-device spike results

Environment: LibreELEC 12.2.1, Kodi 21.3 (Omega), x86_64. Add-on dir `/storage/.kodi/addons/service.alarmclock`, data dir `/storage/.kodi/userdata/addon_data/service.alarmclock`, log `/storage/.kodi/temp/kodi.log`.
Remote access: SSH as root with a key; Kodi TCP JSON-RPC on `localhost:9090` needs no credentials from the box itself (HTTP on 8080 requires a login).

## Deploy loop (no Kodi restart needed)

1. `tar` the add-on (excluding `tests/`, `tools/`, caches) and unpack it over SSH into the add-ons dir.
2. `kodi-send --action="UpdateLocalAddons"` makes Kodi register a new folder (first install only).
3. `Addons.SetAddonEnabled {"addonid": "service.alarmclock", "enabled": true}` over JSON-RPC (first install only).
4. For code changes to a running service: disable then enable the add-on over JSON-RPC.

## Step 1: skeleton starts (2026-11-13) - PASS

- `Addons.GetAddonDetails` reported `service.alarmclock` v0.1.0, type `xbmc.service`, after `UpdateLocalAddons`.
- After enabling: `[service.alarmclock] service started` in the log.
- `Addons.ExecuteAddon` ran `default.py`: `[service.alarmclock] script started argv=[]`.
- No tracebacks from the add-on.

## Spike A (rotation), B (fonts), C (coexistence), D (formats)

Not run yet.
