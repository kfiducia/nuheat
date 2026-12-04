"""Pure data helpers for the Nuheat app API (no Home Assistant imports, unit-tested).

Wire formats, as observed from the Nuheat mobile app:

* Schedules are READ camelCase with day names::

    {"baseTemperature": 18, "schedules": [
        {"days": ["Monday"], "schedules": [
            {"sequence": 0, "start": "07:30:00", "end": "09:30:00",
             "temperature": 32.2, "isActive": true}]}]}

* and WRITTEN (PUT /schedules) PascalCase with day numbers (0 = Sunday) plus the
  schedule's metadata::

    {"BaseTemperature": 18.0, "Schedules": [{"Days": [1], "Schedules": [
        {"Sequence": 1, "Start": "07:30:00", "End": "09:30:00",
         "Temperature": 32.2, "IsActive": true}]}],
     "ScheduleType": 3, "Id": "...", "Name": "...", "CreationDate": "...",
     "DefaultScheduleType": 0, "TargetThermostatType": 2}

Temperatures are always Celsius.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

DAYS: tuple[str, ...] = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
DAY_INDEX = {d.lower(): i for i, d in enumerate(DAYS)}

# Enum values the app sends on write. Only the values seen in captures are mapped.
THERMOSTAT_TYPE_IDS = {"Signature": 2}
DEFAULT_SCHEDULE_TYPE_IDS = {"None": 0}
SCHEDULE_TYPE_USER = 3
# floorSensorType as read -> the integer the app writes back in the heating settings.
FLOOR_SENSOR_TYPE_IDS = {"Type10KOhm": 0}
# Typo guard, not a hardware limit: residential mats are a few hundred to a few thousand W.
FLOOR_LOAD_MAX_W = 5000

_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?$")


class ThermostatState(StrEnum):
    """What the thermostat is doing, from the building overview ``status``."""

    SCHEDULE = "OnSchedule"
    TEMPORARY_HOLD = "Timer"
    PERMANENT_HOLD = "Infinity"
    # Off the schedule, holding a fixed temperature (``mode.manualSetpoint``) with no
    # end time. Reported with ``mode.fallbackMode: "Manual"``; seen after a standby
    # request that didn't take.
    MANUAL = "Manual"
    STANDBY = "Standby"
    UNKNOWN = "unknown"


def state_from(status: str | None, mode: dict[str, Any] | None) -> ThermostatState:
    """Derive the thermostat state, preferring the control ``mode`` flags.

    The overview ``status`` and the control ``mode`` are both reported; ``mode`` is
    authoritative for standby/permanent, ``status`` disambiguates the rest.
    """
    mode = mode or {}
    if mode.get("isInStandby"):
        return ThermostatState.STANDBY
    if mode.get("holdIsPermanent"):
        return ThermostatState.PERMANENT_HOLD
    if mode.get("holdUntilEndTime"):
        return ThermostatState.TEMPORARY_HOLD
    if mode.get("fallbackMode") == "Manual":
        return ThermostatState.MANUAL
    try:
        return ThermostatState(status) if status else ThermostatState.SCHEDULE
    except ValueError:
        return ThermostatState.UNKNOWN


def normalize_time(value: str) -> str:
    """Return ``HH:MM:SS`` for ``H:MM``, ``HH:MM`` or ``HH:MM:SS``; raise ValueError otherwise."""
    m = _TIME_RE.match(str(value).strip())
    if not m:
        raise ValueError(f"invalid time {value!r}, expected HH:MM")
    return f"{int(m.group(1)):02d}:{m.group(2)}:{m.group(3) or '00'}"


@dataclass
class Period:
    """One schedule period: from ``start`` to ``end`` at ``temperature`` (°C)."""

    start: str
    end: str
    temperature: float
    active: bool = True


@dataclass
class Schedule:
    """A weekly schedule. ``days`` maps day index (0 = Sunday) to its periods."""

    id: str
    name: str
    base_temperature: float | None = None
    days: dict[int, list[Period]] = field(default_factory=dict)
    # metadata from GET /schedules, needed to write it back
    creation_date: str | None = None
    default_schedule_type: str = "None"
    target_thermostat_type: str = "Signature"

    @classmethod
    def from_api(cls, meta: dict[str, Any], detail: dict[str, Any]) -> Schedule:
        """Build from a ``GET /schedules`` list item and a ``GET /schedules/{id}`` body."""
        days: dict[int, list[Period]] = {}
        for group in detail.get("schedules") or []:
            periods = [
                Period(
                    start=normalize_time(p["start"]),
                    end=normalize_time(p["end"]),
                    temperature=float(p["temperature"]),
                    active=bool(p.get("isActive", True)),
                )
                for p in group.get("schedules") or []
            ]
            periods.sort(key=lambda p: p.start)
            for day in group.get("days") or []:
                idx = DAY_INDEX[str(day).lower()] if isinstance(day, str) else int(day)
                days[idx] = list(periods)
        base = detail.get("baseTemperature")
        return cls(
            id=meta["id"],
            name=meta.get("name", ""),
            base_temperature=float(base) if base is not None else None,
            days=days,
            creation_date=meta.get("creationDate"),
            default_schedule_type=meta.get("defaultScheduleType") or "None",
            target_thermostat_type=meta.get("targetThermostatType") or "Signature",
        )

    def to_api(self) -> dict[str, Any]:
        """Serialise for ``PUT /schedules`` (the whole week is always sent)."""
        try:
            target = THERMOSTAT_TYPE_IDS[self.target_thermostat_type]
        except KeyError as err:
            raise ValueError(f"unsupported thermostat type {self.target_thermostat_type!r}") from err
        if self.default_schedule_type != "None":
            raise ValueError(
                f"{self.name!r} is a built-in template ({self.default_schedule_type}); refusing to write it"
            )
        if not any(self.days.values()):
            raise ValueError(f"{self.name!r} has no periods; refusing to write an empty schedule")
        groups = []
        for idx in (1, 2, 3, 4, 5, 6, 0):  # the app's order: Monday first
            periods = self.days.get(idx)
            if not periods:
                continue
            groups.append(
                {
                    "Days": [idx],
                    "Schedules": [
                        {
                            "Sequence": n,
                            "Start": p.start,
                            "End": p.end,
                            "Temperature": round(p.temperature, 2),
                            "IsActive": p.active,
                        }
                        for n, p in enumerate(sorted(periods, key=lambda p: p.start), start=1)
                    ],
                }
            )
        return {
            "BaseTemperature": float(self.base_temperature) if self.base_temperature is not None else None,
            "Schedules": groups,
            "ScheduleType": SCHEDULE_TYPE_USER,
            "Id": self.id,
            "Name": self.name,
            "CreationDate": _whole_seconds(self.creation_date),
            "DefaultScheduleType": DEFAULT_SCHEDULE_TYPE_IDS[self.default_schedule_type],
            "TargetThermostatType": target,
        }

    def replace_days(self, new_days: dict[int, list[Period]]) -> None:
        """Replace the given days' periods; other days are left as they are."""
        for idx, periods in new_days.items():
            if not 0 <= idx <= 6:
                raise ValueError(f"invalid day index {idx}")
            for p in periods:
                p.start, p.end = normalize_time(p.start), normalize_time(p.end)
            self.days[idx] = sorted(periods, key=lambda p: p.start)

    def as_dict(self) -> dict[str, Any]:
        """Human-readable form (°C) keyed by lowercase day name."""
        return {
            "id": self.id,
            "name": self.name,
            "days": {
                DAYS[idx].lower(): [
                    {"start": p.start[:5], "end": p.end[:5], "temperature": p.temperature} for p in self.days[idx]
                ]
                for idx in sorted(self.days, key=lambda i: (i - 1) % 7)
            },
        }


def _whole_seconds(timestamp: str | None) -> str | None:
    """``2026-07-06T10:35:34.31373Z`` -> ``2026-07-06T10:35:34Z`` (what the app sends back)."""
    if not timestamp:
        return None
    return timestamp.split(".")[0].rstrip("Z") + "Z"


def heating_settings_payload(
    current: dict[str, Any],
    *,
    floor_load: int | None = None,
    adaptive_heating: bool | None = None,
    open_window_detection: bool | None = None,
) -> dict[str, Any]:
    """Body for ``PUT /thermostats/{id}/settings/heating``.

    The app always sends the whole group, so start from the thermostat's current
    ``thermostatHeatingSettings`` and change only what was asked.
    """
    sensor_type = current.get("floorSensorType")
    if sensor_type not in FLOOR_SENSOR_TYPE_IDS:
        raise ValueError(f"floor sensor type {sensor_type!r} hasn't been seen before; refusing to write settings")
    load = current.get("floorLoad") if floor_load is None else floor_load
    for key in ("floorSensorOffset", "roomSensorOffset"):
        # Written back on every change: a guessed 0 would wipe a sensor calibration.
        if current.get(key) is None:
            raise ValueError(f"{key} missing from the thermostat's settings; refusing to write")
    if load is None or not 0 <= int(load) <= FLOOR_LOAD_MAX_W:
        raise ValueError(f"floor load {load!r} W is outside 0-{FLOOR_LOAD_MAX_W} W")

    def flag(new: bool | None, key: str) -> bool:
        return bool(current.get(key)) if new is None else bool(new)

    return {
        "FloorLoad": int(load),
        "FloorSensorType": FLOOR_SENSOR_TYPE_IDS[sensor_type],
        "FloorSensorOffset": float(current["floorSensorOffset"]),
        "RoomSensorOffset": float(current["roomSensorOffset"]),
        "IsAdaptiveHeatingEnabled": flag(adaptive_heating, "isAdaptiveHeatingEnabled"),
        "IsOpenWindowDetectionEnabled": flag(open_window_detection, "isOpenWindowDetectionEnabled"),
        "ChangeTimestamp": "0001-01-01T00:00:00",
    }


def parse_day(day: str | int) -> int:
    """Map ``monday`` / ``Mon`` / ``1`` to a day index (0 = Sunday)."""
    if isinstance(day, int):
        if 0 <= day <= 6:
            return day
        raise ValueError(f"invalid day {day}")
    key = str(day).strip().lower()
    for name, idx in DAY_INDEX.items():
        if key in (name, name[:3]):
            return idx
    raise ValueError(f"invalid day {day!r}")
