"""Schedule conversion and state mapping. Fixtures mirror real app traffic (ids and names made up)."""

import pytest
from mynuheat.model import (
    Period,
    Schedule,
    ThermostatState,
    heating_settings_payload,
    normalize_time,
    parse_day,
    state_from,
)

META = {
    "id": "11111111-2222-3333-4444-555555555555",
    "name": "Winter",
    "creationDate": "2026-07-06T10:35:34.31373Z",
    "defaultScheduleType": "None",
    "targetThermostatType": "Signature",
}
DETAIL = {
    "baseTemperature": 18,
    "schedules": [
        {
            "days": ["Monday"],
            "schedules": [
                {"sequence": 0, "start": "09:30:00", "end": "22:30:00", "temperature": 23.33, "isActive": True},
                {"sequence": 0, "start": "07:30:00", "end": "09:30:00", "temperature": 32.2, "isActive": True},
            ],
        },
        {
            "days": ["Sunday"],
            "schedules": [
                {"sequence": 0, "start": "08:30:00", "end": "09:30:00", "temperature": 32.18, "isActive": True}
            ],
        },
    ],
}


def test_from_api_sorts_and_indexes_days():
    s = Schedule.from_api(META, DETAIL)
    assert set(s.days) == {0, 1}
    assert [p.start for p in s.days[1]] == ["07:30:00", "09:30:00"]
    assert s.base_temperature == 18.0


def test_to_api_matches_app_write_format():
    payload = Schedule.from_api(META, DETAIL).to_api()
    assert payload["Id"] == META["id"] and payload["Name"] == "Winter"
    assert payload["ScheduleType"] == 3
    assert payload["TargetThermostatType"] == 2
    assert payload["DefaultScheduleType"] == 0
    assert payload["CreationDate"] == "2026-07-06T10:35:34Z"
    # Monday first (app order), Sunday last; sequences renumbered from 1
    assert [g["Days"] for g in payload["Schedules"]] == [[1], [0]]
    monday = payload["Schedules"][0]["Schedules"]
    assert monday[0] == {"Sequence": 1, "Start": "07:30:00", "End": "09:30:00", "Temperature": 32.2, "IsActive": True}
    assert monday[1]["Sequence"] == 2


def test_replace_days_only_touches_given_days():
    s = Schedule.from_api(META, DETAIL)
    s.replace_days({1: [Period("6:00", "10:00", 23.33)]})
    assert s.days[1] == [Period("06:00:00", "10:00:00", 23.33)]
    assert len(s.days[0]) == 1  # Sunday unchanged


def test_unsupported_thermostat_type_refuses_to_write():
    s = Schedule.from_api({**META, "targetThermostatType": "Conductor"}, DETAIL)
    with pytest.raises(ValueError):
        s.to_api()


@pytest.mark.parametrize(("value", "expected"), [("6:00", "06:00:00"), ("06:00", "06:00:00"), ("23:30:00", "23:30:00")])
def test_normalize_time(value, expected):
    assert normalize_time(value) == expected


@pytest.mark.parametrize("bad", ["24:00", "7", "07:60", "noon"])
def test_normalize_time_rejects(bad):
    with pytest.raises(ValueError):
        normalize_time(bad)


@pytest.mark.parametrize(("day", "idx"), [("sunday", 0), ("Mon", 1), ("saturday", 6), (3, 3)])
def test_parse_day(day, idx):
    assert parse_day(day) == idx


@pytest.mark.parametrize("bad", ["monxyz", "funday", 7])
def test_parse_day_rejects(bad):
    with pytest.raises(ValueError):
        parse_day(bad)


@pytest.mark.parametrize(
    ("status", "mode", "expected"),
    [
        ("OnSchedule", {"isInStandby": False}, ThermostatState.SCHEDULE),
        ("Timer", {"holdUntilEndTime": "2026-12-02T00:49:00Z"}, ThermostatState.TEMPORARY_HOLD),
        ("Infinity", {"holdIsPermanent": True}, ThermostatState.PERMANENT_HOLD),
        ("Standby", {"isInStandby": True}, ThermostatState.STANDBY),
        # off the schedule at a fixed temperature (live diagnostics, 2026-12-03)
        ("Manual", {"isInStandby": False, "fallbackMode": "Manual", "manualSetpoint": 29.44}, ThermostatState.MANUAL),
        ("OnSchedule", {"fallbackMode": "Manual"}, ThermostatState.MANUAL),
        ("Manual", {}, ThermostatState.MANUAL),
        ("Standby", {"isInStandby": True, "fallbackMode": "Manual"}, ThermostatState.STANDBY),
        ("OnSchedule", {"isInStandby": False, "fallbackMode": "Auto"}, ThermostatState.SCHEDULE),
        # status lags a write by a few seconds; mode flags win
        ("OnSchedule", {"holdIsPermanent": True}, ThermostatState.PERMANENT_HOLD),
        ("SomethingNew", {}, ThermostatState.UNKNOWN),
        (None, None, ThermostatState.SCHEDULE),
    ],
)
def test_state_from(status, mode, expected):
    assert state_from(status, mode) is expected


def test_template_schedule_is_never_written():
    s = Schedule.from_api({**META, "defaultScheduleType": "Signature"}, DETAIL)
    with pytest.raises(ValueError, match="template"):
        s.to_api()


def test_empty_schedule_is_never_written():
    s = Schedule.from_api(META, {"baseTemperature": None, "schedules": []})
    with pytest.raises(ValueError, match="no periods"):
        s.to_api()


HEATING = {
    "floorLoad": 100,
    "floorSensorType": "Type10KOhm",
    "floorSensorOffset": 0,
    "roomSensorOffset": 0,
    "isAdaptiveHeatingEnabled": True,
    "isOpenWindowDetectionEnabled": False,
    "changeTimestamp": "2026-12-02T00:32:01Z",
}


def test_heating_settings_payload_matches_app_write_format():
    # Captured from the app changing floor load 100 -> 400 W.
    assert heating_settings_payload(HEATING, floor_load=400) == {
        "FloorLoad": 400,
        "FloorSensorType": 0,
        "FloorSensorOffset": 0.0,
        "RoomSensorOffset": 0.0,
        "IsAdaptiveHeatingEnabled": True,
        "IsOpenWindowDetectionEnabled": False,
        "ChangeTimestamp": "0001-01-01T00:00:00",
    }


def test_heating_settings_payload_changes_only_what_was_asked():
    body = heating_settings_payload(HEATING, open_window_detection=True)
    assert body["FloorLoad"] == 100 and body["IsAdaptiveHeatingEnabled"] is True
    assert body["IsOpenWindowDetectionEnabled"] is True


@pytest.mark.parametrize(
    "current, changes",
    [
        ({**HEATING, "floorSensorType": "Type12KOhm"}, {"floor_load": 400}),  # unseen enum: don't guess
        (HEATING, {"floor_load": -1}),
        (HEATING, {"floor_load": 99999}),
        ({**HEATING, "floorLoad": None}, {}),
        ({**HEATING, "floorSensorOffset": None}, {"adaptive_heating": False}),  # don't wipe a calibration
    ],
)
def test_heating_settings_payload_refuses(current, changes):
    with pytest.raises(ValueError):
        heating_settings_payload(current, **changes)
