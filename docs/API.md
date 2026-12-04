# Nuheat mobile-app API (as observed)

Reverse-engineered from the Nuheat iOS app (build 56866, December 2026) against a Signature thermostat. IDs below are placeholders. Nothing here is documented by Nuheat, so treat it as subject to change.

## Auth

`POST https://identity.nam.mynuheat.com/connect/token` (form-encoded)

| Grant | Fields |
|---|---|
| Sign in | `grant_type=password`, `username`, `password`, `client_id=mobile_app_client`, `scope=…` |
| Refresh | `grant_type=refresh_token`, `refresh_token`, `client_id=mobile_app_client`, `scope=…` |

- The app requests these scopes: `ugw.zones ugw.users ugw.profile ugw.buildings ugw.schedules ugw.thermostats ugw.firmware ugw.linking openid role offline_access vcgw.alexa vcgw.account_linking`.
- The client is public: no client secret.
- Access tokens last 3600 s. A refresh token comes back with each grant.
- Tokens from the documented developer API (audience `open-api-gateway`, scope `openapi`) are **rejected (401)** by this API.

## API

Base URL `https://user-api.nam.mynuheat.com`, header `Authorization: Bearer <token>`. Responses are wrapped as `{"data": …, "status": {"code": "OK", "traceId": "…"}}`. List responses add `"page": {…}`. Temperatures are °C.

### Reads

| Call | Returns |
|---|---|
| `GET /user` | `userId`, `email`, units, … |
| `GET /thermostats/infos` | `data.items[]`: `id`, `buildingId`, `serialNumber`, `thermostatType` |
| `GET /thermostats/{id}` | Full detail: `name`, `thermostatHeatingSettings`, `thermostatRegulationSettings`, `thermostatReadouts` (`floorTemperature`, `roomTemperature`, `softwareVersionNumber`), `mode`, `scheduleData` |
| `GET /thermostats/{id}/control` | Live: `currentTemperature`, `setpoint`, `minimumPossibleSetPoint`, `maximumPossibleSetPoint`, `isOnline`, `isHeatRelayActive`, `mode`, `scheduleData` |
| `GET /buildings/{buildingId}/overview/items?pageNumber=0&pageSize=100` | Per thermostat: `status`, `setpointTemperature`, `thermostatInfo[]` |
| `GET /schedules` | `[{id, name, creationDate, defaultScheduleType, targetThermostatType}]` (includes per-model "Default Schedule" templates) |
| `GET /schedules/{id}` | `{baseTemperature, schedules: [{days: ["Monday"], schedules: [{sequence, start, end, temperature, isActive}]}]}` |

### State

| Thermostat is… | overview `status` | `mode` (control / detail) |
|---|---|---|
| Following its schedule | `OnSchedule` | no hold fields, `fallbackMode: "Auto"` |
| On a temporary hold | `Timer` | `holdUntilSetpoint`, `holdUntilEndTime` (UTC, rounded to the minute) |
| On a permanent hold | `Infinity` | `holdUntilSetpoint`, `holdIsPermanent: true` |
| In standby | `Standby` | `isInStandby: true` |
| Off the schedule at a fixed temperature, no end time | `Manual` | `fallbackMode: "Manual"`, `manualSetpoint` (°C), no hold fields |

`Manual` was seen once, a few seconds after `PUT …/standby/True`: the thermostat kept heating at the old setpoint instead of going to standby. A repeat of the same request went to standby normally, so check `isInStandby` after asking for standby. Resume schedule (`ModeAction: 4`) leaves `Manual`.

`scheduleData`: `scheduleId`, `scheduleName`, `nextEventStartTime`, `nextEventDayOfWeek`, `nextEventSetPoint`, `currentSetPoint`.

Reads lag writes by a few seconds.

### Writes

| Action | Call |
|---|---|
| Set temperature / hold | `PUT /thermostats/{id}/mode` with `{"ModeAction": 3, "Setpoint": 27.78, "HoldUntilEndTime": "2026-12-02T02:11:35Z" \| null, "HoldIsPermanent": false, "ChangeTimestamp": "0001-01-01T00:00:00"}`. With `HoldUntilEndTime: null` and `HoldIsPermanent: false`, the hold lasts until the next scheduled event. |
| Resume schedule | `PUT /thermostats/{id}/mode` with `{"ModeAction": 4, "Setpoint": null, "HoldUntilEndTime": null, "HoldIsPermanent": null, …}` |
| Standby on / off | `PUT /thermostats/{id}/standby/True` · `…/standby/False` (no body) |
| Create schedule | `POST /schedules` with `{"Name": "Winter", "ScheduleType": 3, "TargetThermostatType": 2, "UsePreset": false, "BaseTemperature": null}` → `data.scheduleId` |
| Save schedule | `PUT /schedules` with the whole week (see below) |
| Make a schedule active | `PUT /schedules/{scheduleId}/thermostat/{thermostatId}` (no body) |
| Rename thermostat | `PUT /thermostats/{id}/identity` with `{"ThermostatName": "…", "ChangeTimestamp": …}` |
| Heating settings | `PUT /thermostats/{id}/settings/heating` with the whole group: `{"FloorLoad": 400, "FloorSensorType": 0, "FloorSensorOffset": 0.0, "RoomSensorOffset": 0.0, "IsAdaptiveHeatingEnabled": true, "IsOpenWindowDetectionEnabled": false, "ChangeTimestamp": "0001-01-01T00:00:00"}`. `FloorLoad` is the mat's wattage (W). `FloorSensorType` is written as an integer although it reads back as a name: `Type10KOhm` → `0` is the only value observed. → `data.changeTimestamp` |
| Delete schedule | `DELETE /schedules/{scheduleId}` (the app sends an empty body) |

Schedule write body (PascalCase, day numbers 0 = Sunday):

```json
{
  "BaseTemperature": 18.0,
  "Schedules": [
    {"Days": [1], "Schedules": [
      {"Sequence": 1, "Start": "07:30:00", "End": "09:30:00", "Temperature": 32.2, "IsActive": true},
      {"Sequence": 2, "Start": "09:30:00", "End": "07:30:00", "Temperature": 23.33, "IsActive": true}
    ]}
  ],
  "ScheduleType": 3, "Id": "<schedule id>", "Name": "Winter",
  "CreationDate": "2026-07-06T10:35:34Z", "DefaultScheduleType": 0, "TargetThermostatType": 2
}
```

Enum values seen: `TargetThermostatType` 2 = Signature; `DefaultScheduleType` 0 = None; `ScheduleType` 3 = user schedule. Mappings for other models (e.g. Conductor) haven't been observed, so the integration refuses to write those schedules.
