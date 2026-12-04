# Nuheat (app API) for Home Assistant

A Home Assistant custom integration for nVent **Nuheat Signature** floor-heating thermostats, using the same cloud API as the official Nuheat mobile app. Integration domain: `mynuheat`.

On top of normal thermostat control it can **read, edit, create and switch weekly heating schedules**. Nuheat's documented developer API currently disables its schedule endpoints (they return HTTP 405), so the app's API is the only way to do this.

> **Unofficial.** This talks to Nuheat's undocumented mobile-app API and signs in the way the app does. Nuheat can change that API at any time, which would break this integration until it's updated. Not affiliated with or endorsed by nVent / Nuheat.

## What you get

For each thermostat on your Nuheat account:

| Entity | What it does |
|---|---|
| `climate` | Current and target temperature. HVAC modes: **Auto** (follow the schedule), **Heat** (hold, or the thermostat's own Manual mode), **Off** (standby, confirmed by a re-read about 6 s later and retried once, so the action takes up to ~15 s; it fails if standby still doesn't take). Presets: `run_schedule`, `temporary_hold`, `permanent_hold`. Attribute `thermostat_status` shows the thermostat's own state. |
| `select` Active schedule | Shows and switches which schedule the thermostat runs. |
| `sensor` Floor temperature | Floor-sensor reading. Room temperature is also available but disabled by default. |
| `sensor` Next scheduled temperature | The next schedule change's temperature; attributes `day`, `time`, `schedule_name`. |
| `binary_sensor` Heating | On while the heating relay is on. |
| `binary_sensor` Connectivity | Thermostat online/offline (diagnostic). |
| `number` Floor load | The heating mat's wattage, used by the thermostat's energy reporting (configuration). |
| `switch` Adaptive heating | Start heating early so the floor is at temperature when a period begins (configuration). |
| `switch` Open window detection | Pause heating when a sudden temperature drop suggests an open window (configuration). |

Setting a temperature behaves like the app: it holds until the next scheduled change. If the thermostat is already on a permanent hold, the hold stays permanent.

### Services

All target the thermostat's `climate` entity. Temperatures are in your Home Assistant unit (°F or °C).

**`mynuheat.get_schedule`** returns a schedule (the active one unless `schedule` names another):

```yaml
action: mynuheat.get_schedule
target: { entity_id: climate.bathroom }
response_variable: sched
```

**`mynuheat.set_schedule`** replaces the periods of the days you list. Other days are left alone. Day keys: `monday` … `sunday`, or `weekdays`, `weekend`, `everyday`:

```yaml
action: mynuheat.set_schedule
target: { entity_id: climate.bathroom }
data:
  days:
    weekdays:
      - { start: "06:00", end: "10:00", temperature: 74 }
      - { start: "10:00", end: "18:00", temperature: 62 }
      - { start: "18:00", end: "23:00", temperature: 82 }
      - { start: "23:00", end: "06:00", temperature: 62 }
```

Times are when you want the floor **at** temperature. With adaptive heating on, the thermostat starts heating early by itself (about 1–1.5 h for a large jump).

**`mynuheat.create_schedule`** creates a schedule, optionally copying one (`copy_from`) and making it active (`activate: true`).

**`mynuheat.set_temporary_hold`** holds `temperature` for `duration`, or until the next scheduled change if no duration is given.

**`mynuheat.delete_schedule`** deletes a schedule by name or id. It refuses Nuheat's built-in templates and any schedule a thermostat is currently running.

## Install

1. HACS → ⋮ → **Custom repositories** → add `https://github.com/kfiducia/nuheat` as an **Integration**.
2. Install **Nuheat (app API)** and restart Home Assistant.
3. Settings → Devices & services → **Add integration** → *Nuheat (app API)*, then sign in with your Nuheat app email and password.

It can run alongside the Core or community `nuheat` integration (different domain), which is handy while you move automations over.

## Credentials

Your Nuheat email and password are stored in Home Assistant's config entry, like most cloud integrations do. They're used to sign in again if the refresh token stops working. Tokens are renewed automatically. If the password stops working, Home Assistant asks you to sign in again.

## Polling

The integration polls every 60 s: about five requests per minute for one thermostat. After a command it re-reads about 4 s later, because Nuheat's status reads lag writes by a few seconds.

## Development

```bash
uv sync --group test
uv run pytest
```

The API client (`api.py`) and schedule/state logic (`model.py`) have no Home Assistant imports and are unit-tested. [`docs/API.md`](docs/API.md) describes the endpoints.
