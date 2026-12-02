"""API client: auth flow, token refresh, retries and request shapes, against a fake Nuheat server."""

from datetime import UTC, datetime

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from mynuheat.api import NuheatApiError, NuheatAppClient, NuheatAuthError
from mynuheat.const import CLIENT_ID

OK = {"status": {"code": "OK", "traceId": "x"}}


class FakeNuheat:
    """Records every request; token and API responses are scripted per test."""

    def __init__(self) -> None:
        self.token_forms: list[dict] = []
        self.token_replies: list[tuple[int, dict]] = []
        self.requests: list[tuple[str, str, str | None, object]] = []  # method, path, bearer, json
        self.api_replies: dict[tuple[str, str], list[tuple[int, object]]] = {}

    def reply(self, method: str, path: str, status: int, body: object = None) -> None:
        self.api_replies.setdefault((method, path), []).append((status, body))

    async def token(self, request: web.Request) -> web.Response:
        self.token_forms.append(dict(await request.post()))
        status, body = self.token_replies.pop(0)
        if isinstance(body, str):
            return web.Response(status=status, text=body, content_type="text/html")
        return web.json_response(body, status=status)

    async def api(self, request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else None
        bearer = request.headers.get("Authorization", "").removeprefix("Bearer ") or None
        path = request.path_qs
        self.requests.append((request.method, path, bearer, body))
        queue = self.api_replies.get((request.method, path)) or [(200, OK)]
        status, reply = queue.pop(0) if len(queue) > 1 else queue[0]
        return web.json_response(reply, status=status) if reply is not None else web.Response(status=status)


def tok(access="a1", refresh="r1"):
    return 200, {"access_token": access, "refresh_token": refresh, "expires_in": 3600, "token_type": "Bearer"}


@pytest.fixture
async def fake():
    f = FakeNuheat()
    app = web.Application()
    app.router.add_post("/connect/token", f.token)
    app.router.add_route("*", "/{tail:.*}", f.api)
    server = TestServer(app)
    await server.start_server()
    async with aiohttp.ClientSession() as session:
        f.client = lambda **kw: NuheatAppClient(  # type: ignore[attr-defined]
            session,
            "me@example.com",
            kw.pop("password", "pw"),
            api_url=str(server.make_url("")),
            identity_url=str(server.make_url("")),
            **kw,
        )
        yield f
    await server.close()


async def test_password_login_then_request(fake):
    fake.token_replies.append(tok())
    fake.reply("GET", "/user", 200, {"data": {"userId": "u1"}, **OK})
    seen: list[str] = []
    assert (await fake.client(on_refresh_token=seen.append).get_user())["userId"] == "u1"
    form = fake.token_forms[0]
    assert form["grant_type"] == "password" and form["username"] == "me@example.com"
    assert form["client_id"] == CLIENT_ID and "ugw.schedules" in form["scope"]
    assert fake.requests[0][2] == "a1"
    assert seen == ["r1"]


async def test_refresh_token_used_before_password(fake):
    fake.token_replies.append(tok("a2", "r2"))
    fake.reply("GET", "/schedules", 200, {"data": [], **OK})
    await fake.client(refresh_token="r1").list_schedules()
    assert fake.token_forms[0]["grant_type"] == "refresh_token"
    assert fake.token_forms[0]["refresh_token"] == "r1"


async def test_rejected_refresh_falls_back_to_password(fake):
    fake.token_replies += [(400, {"error": "invalid_grant"}), tok()]
    fake.reply("GET", "/schedules", 200, {"data": [], **OK})
    assert await fake.client(refresh_token="stale").list_schedules() == []
    assert [f["grant_type"] for f in fake.token_forms] == ["refresh_token", "password"]


async def test_bad_password_raises_auth_error(fake):
    fake.token_replies.append((400, {"error": "invalid_grant"}))
    with pytest.raises(NuheatAuthError):
        await fake.client(password="wrong").login()


async def test_no_password_and_no_refresh_token_needs_reauth(fake):
    with pytest.raises(NuheatAuthError):
        await fake.client(password=None).get_user()


async def test_401_triggers_one_token_refresh_and_retry(fake):
    fake.token_replies += [tok("a1", "r1"), tok("a2", "r2")]
    fake.reply("GET", "/user", 401)
    fake.reply("GET", "/user", 200, {"data": {"userId": "u1"}, **OK})
    assert (await fake.client().get_user())["userId"] == "u1"
    assert [r[2] for r in fake.requests] == ["a1", "a2"]
    assert fake.token_forms[1]["grant_type"] == "refresh_token"


async def test_second_401_is_an_auth_error(fake):
    fake.token_replies += [tok("a1", "r1"), tok("a2", "r2")]
    fake.reply("GET", "/user", 401)
    with pytest.raises(NuheatAuthError):
        await fake.client().get_user()


async def test_non_ok_status_code_is_an_error(fake):
    fake.token_replies.append(tok())
    fake.reply("GET", "/user", 200, {"status": {"code": "Forbidden"}})
    with pytest.raises(NuheatApiError):
        await fake.client().get_user()


async def test_hold_and_resume_payloads(fake):
    fake.token_replies.append(tok())
    client = fake.client()
    await client.set_hold("t1", 27.777, until=datetime(2026, 12, 2, 2, 11, 35, 999, tzinfo=UTC))
    await client.set_hold("t1", 28, permanent=True)
    await client.resume_schedule("t1")
    bodies = [r[3] for r in fake.requests if r[1] == "/thermostats/t1/mode"]
    assert bodies[0] == {
        "ModeAction": 3,
        "Setpoint": 27.78,
        "HoldUntilEndTime": "2026-12-02T02:11:35Z",
        "HoldIsPermanent": False,
        "ChangeTimestamp": "0001-01-01T00:00:00",
    }
    assert bodies[1]["HoldIsPermanent"] is True and bodies[1]["HoldUntilEndTime"] is None
    assert bodies[2]["ModeAction"] == 4 and bodies[2]["Setpoint"] is None


async def test_standby_assign_and_create(fake):
    fake.token_replies.append(tok())
    fake.reply("POST", "/schedules", 200, {"data": {"scheduleId": "s9"}, **OK})
    client = fake.client()
    await client.set_standby("t1", True)
    await client.set_standby("t1", False)
    await client.assign_schedule("s1", "t1")
    assert await client.create_schedule("Winter") == "s9"
    paths = [(r[0], r[1]) for r in fake.requests]
    assert paths == [
        ("PUT", "/thermostats/t1/standby/True"),
        ("PUT", "/thermostats/t1/standby/False"),
        ("PUT", "/schedules/s1/thermostat/t1"),
        ("POST", "/schedules"),
    ]
    assert fake.requests[3][3] == {
        "Name": "Winter",
        "ScheduleType": 3,
        "TargetThermostatType": 2,
        "UsePreset": False,
        "BaseTemperature": None,
    }


async def test_token_error_other_than_bad_grant_is_not_a_reauth(fake):
    fake.token_replies.append((400, {"error": "invalid_scope"}))
    with pytest.raises(NuheatApiError):
        await fake.client().login()


async def test_token_endpoint_html_error_page_is_an_api_error(fake):
    fake.token_replies.append((502, "<html>Bad gateway</html>"))
    with pytest.raises(NuheatApiError, match="502"):
        await fake.client().login()


async def test_heating_settings_and_delete_schedule(fake):
    fake.token_replies.append(tok())
    client = fake.client()
    current = {
        "floorLoad": 100,
        "floorSensorType": "Type10KOhm",
        "floorSensorOffset": 0,
        "roomSensorOffset": 0,
        "isAdaptiveHeatingEnabled": True,
    }
    await client.set_heating_settings("t1", current, floor_load=400)
    await client.delete_schedule("s2")
    assert [(r[0], r[1]) for r in fake.requests] == [
        ("PUT", "/thermostats/t1/settings/heating"),
        ("DELETE", "/schedules/s2"),
    ]
    assert fake.requests[0][3]["FloorLoad"] == 400 and fake.requests[0][3]["FloorSensorType"] == 0


async def test_heating_settings_with_unknown_sensor_type_sends_nothing(fake):
    fake.token_replies.append(tok())
    client = fake.client()
    with pytest.raises(NuheatApiError):
        await client.set_heating_settings("t1", {"floorLoad": 100, "floorSensorType": "Mystery"}, floor_load=400)
    assert fake.requests == []
