"""Writes are repeated only when they were never sent; reads keep their retry."""

import inspect
import json
from datetime import datetime
from urllib.parse import parse_qsl

import httpx
import pytest
from tenacity import wait_none

from test_shared_readonly import FAST, make_client
from vaillant_netatmo_api_ng import (
    AuthClient,
    MeasurementScale,
    MeasurementType,
    NetworkException,
    NetworkTimeoutException,
    RequestBackoffException,
    RequestException,
    RequestServerException,
    SystemMode,
    ThermostatClient,
    TimeSlot,
    TokenStore,
    Zone,
)
from vaillant_netatmo_api_ng.base import BaseClient
from vaillant_netatmo_api_ng.home import TemperatureControlMode, ThermMode, ThermSetpointMode

OLD_HOST = "https://api.netatmo.com/"
HOST = "https://app.netatmo.net/"
END = datetime(2100, 1, 1)
APP = {"app_identifier": "app_thermostat_vaillant"}
DEVICE = {"device_id": "device", "module_id": "module"}

# Every method that changes state: arguments, URL and payload.
WRITES = {
    "async_set_system_mode": (
        ("device", "module", SystemMode.SUMMER), OLD_HOST + "api/setsystemmode", {**DEVICE, "system_mode": "summer"},
    ),
    "async_sync_schedule": (
        ("device", "module", "schedule", "name", [Zone(id=0, temp=20, hw=True)], [TimeSlot(id=0, m_offset=0)]),
        OLD_HOST + "api/syncschedule",
        {
            **DEVICE, "schedule_id": "schedule", "name": "name",
            "zones": '[{"id": 0, "temp": 20, "hw": true}]', "timetable": '[{"id": 0, "m_offset": 0}]',
        },
    ),
    "async_switch_schedule": (
        ("device", "module", "schedule"), OLD_HOST + "api/switchschedule", {**DEVICE, "schedule_id": "schedule"},
    ),
    "async_modify_device_params": (
        ("device", 90), OLD_HOST + "api/modifydeviceparam", {"device_id": "device", "setpoint_default_duration": "90"},
    ),
    "async_set_hot_water_temperature": (
        ("device", 50), OLD_HOST + "api/sethotwatertemperature", {"device_id": "device", "dhw": "50"},
    ),
    "async_set_home_data": (
        ("home", TemperatureControlMode.HEATING, ThermMode.AWAY), HOST + "api/sethomedata",
        {"home": {"id": "home", "temperature_control_mode": "heating", "therm_mode": "away"}, **APP},
    ),
    "async_set_heating_anticipation": (
        ("home", False), HOST + "api/sethomedata", {"home": {"id": "home", "anticipation": False}},
    ),
    "async_set_room_temperature_offset": (
        ("home", "room", 0), HOST + "api/setroommeasureoffset",
        {"home_id": "home", "room_id": "room", "data_type": "temperature", "device_type": "NAVaillant", "offset": 0},
    ),
    "async_set_state_for_room": (
        ("home", "room", ThermSetpointMode.MANUAL, 21.5, END), HOST + "syncapi/v1/setstate",
        {
            "home": {"id": "home", "rooms": [{
                "id": "room", "therm_setpoint_mode": "manual",
                "therm_setpoint_end_time": round(END.timestamp()), "therm_setpoint_temperature": 21.5,
            }]},
            **APP,
        },
    ),
    "async_set_state_for_module": (
        ("home", "module", True), HOST + "syncapi/v1/setstate",
        {"home": {"id": "home", "modules": [{"id": "module", "dhw_enabled": True}]}, **APP},
    ),
}
ESSENTIAL_READS = {
    "async_get_thermostats_data": (),
    "async_get_measure": ("device", "module", MeasurementType.TEMPERATURE, MeasurementScale.MAX, datetime(2022, 1, 1)),
    "async_get_homes_data": (),
    "async_get_home_status": ("home",),
    "async_get_home_status_snapshot": ("home",),
}
OPTIONAL_READS = {
    "async_get_detailed_home": ("home",),
    "async_get_home_config": ("home",),
    "async_get_readonly_device_states": (),
}

REFRESHED = httpx.Response(200, json={"access_token": "67890", "refresh_token": "fghij", "expires_in": 10800})

every_write = pytest.mark.parametrize("name", WRITES)
# One write through _old_post and one through _post.
both_paths = pytest.mark.parametrize("name", ["async_set_hot_water_temperature", "async_set_state_for_room"])


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    for helper in (BaseClient._post, BaseClient._old_post):
        monkeypatch.setattr(helper.retry, "wait", wait_none())


def scripted(*results):
    """Answer with each result in turn, then keep repeating the last one."""
    def handler(request, n):
        result = results[min(n, len(results)) - 1]
        if isinstance(result, type):
            return result("failed", request=request)
        return httpx.Response(result, json={"status": "ok"}) if isinstance(result, int) else result
    return make_client(handler)


async def write(client, name):
    await getattr(client, name)(*WRITES[name][0])


def payload(request):
    """Return the payload without the access token, which form requests carry in the body."""
    if request.headers["content-type"] == "application/json":
        return json.loads(request.content)
    form = dict(parse_qsl(request.content.decode(), strict_parsing=True))
    del form["access_token"]
    return form


# Classification: a new public method must be added to a table above, and a write to _write_paths


def test_every_public_method_is_classified():
    public = {
        name for name, _ in inspect.getmembers(ThermostatClient, inspect.iscoroutinefunction)
        if not name.startswith("_")
    }
    assert public == {"async_get_home_status_snapshot_once", *WRITES, *ESSENTIAL_READS, *OPTIONAL_READS}
    assert {name for name in public if not name.startswith("async_get_")} == set(WRITES)


# Writes: unknown outcome, one submission


@every_write
async def test_write_is_not_repeated_after_a_read_timeout(name):
    client, calls = scripted(httpx.ReadTimeout)
    with pytest.raises(NetworkTimeoutException):
        await write(client, name)
    assert [str(call.url) for call in calls] == [WRITES[name][1]]


@both_paths
@pytest.mark.parametrize("failure,exception", [
    (httpx.WriteTimeout, NetworkTimeoutException),
    (httpx.ReadError, NetworkException),
    (httpx.WriteError, NetworkException),
    (httpx.CloseError, NetworkException),
    (httpx.RemoteProtocolError, httpx.RemoteProtocolError),
    (302, RequestException),
    (500, RequestServerException),
    (502, RequestServerException),
    (503, RequestServerException),
    (504, RequestServerException),
    (429, RequestBackoffException),
])
async def test_write_is_sent_once(name, failure, exception):
    client, calls = scripted(failure)
    with pytest.raises(exception) as error:
        await write(client, name)
    assert type(error.value) is exception
    assert len(calls) == 1


# Writes: still repeated


@both_paths
@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout])
async def test_write_that_was_never_sent_is_repeated(name, failure):
    client, calls = scripted(failure, failure, 200)
    await write(client, name)
    assert len(calls) == 3


@both_paths
@pytest.mark.parametrize("final,exception", [
    (httpx.ReadTimeout, NetworkTimeoutException),
    (503, RequestServerException),
])
async def test_repeated_write_stops_at_an_unknown_outcome(name, final, exception):
    client, calls = scripted(httpx.ConnectError, final, 200)
    with pytest.raises(exception):
        await write(client, name)
    assert len(calls) == 2


# Redirects, with a client that follows them


def redirecting(status):
    """Redirect every request to /moved, which answers with success."""
    def handler(request, n):
        if request.url.path == "/moved":
            return {"status": "ok"}
        return httpx.Response(status, headers={"location": "/moved"})
    client, calls = make_client(handler)
    client._client.follow_redirects = True
    return client, calls


@every_write
@pytest.mark.parametrize("status", [307, 308])
async def test_write_does_not_follow_a_redirect(name, status):
    client, calls = redirecting(status)
    with pytest.raises(RequestException) as error:
        await write(client, name)
    assert type(error.value) is RequestException
    assert [(call.method, str(call.url)) for call in calls] == [("POST", WRITES[name][1])]
    assert client._client.follow_redirects is True


@both_paths
@pytest.mark.parametrize("status", [301, 302, 303])
async def test_write_does_not_become_a_get(name, status):
    """httpx turns a POST into a GET when it follows these."""
    client, calls = redirecting(status)
    with pytest.raises(RequestException):
        await write(client, name)
    assert [call.method for call in calls] == ["POST"]


@both_paths
async def test_write_does_not_follow_a_redirect_after_a_token_refresh(name):
    client, calls = scripted(401, REFRESHED, httpx.Response(307, headers={"location": "/moved"}), 200)
    client._client.follow_redirects = True
    with pytest.raises(RequestException):
        await write(client, name)
    assert len(calls) == 3


@pytest.mark.parametrize("helper", ["_post", "_old_post"])
@pytest.mark.parametrize("follow", [True, False])
async def test_reads_keep_the_redirect_setting_of_the_client(helper, follow):
    client, calls = redirecting(307)
    client._client.follow_redirects = follow
    if follow:
        assert await getattr(client, helper)("api/read", json={}) == {"status": "ok"}
    else:
        with pytest.raises(RequestException):
            await getattr(client, helper)("api/read", json={})
    assert calls[-1].url.path == ("/moved" if follow else "/api/read")


# Writes: token refresh and payload


@both_paths
@pytest.mark.parametrize("status", [401, 403])
async def test_write_succeeds_after_a_token_refresh(name, status):
    client, calls = scripted(status, REFRESHED, 200)
    await write(client, name)
    url = WRITES[name][1]
    assert [str(call.url) for call in calls] == [url, httpx.URL(url).join("/oauth2/token"), url]
    assert payload(calls[2]) == payload(calls[0]) == WRITES[name][2]


@both_paths
@pytest.mark.parametrize("final,exception", [
    (httpx.ReadTimeout, NetworkTimeoutException),
    (503, RequestServerException),
])
async def test_write_failure_after_a_token_refresh_is_final(name, final, exception):
    client, calls = scripted(401, REFRESHED, final)
    with pytest.raises(exception):
        await write(client, name)
    assert len(calls) == 3


@every_write
async def test_write_payload(name):
    client, calls = scripted(200)
    await write(client, name)
    assert [(str(call.url), payload(call)) for call in calls] == [WRITES[name][1:]]


# Reads and the token request keep their retry


@pytest.mark.parametrize("name", ESSENTIAL_READS)
@pytest.mark.parametrize("failure,exception", [
    (httpx.ReadTimeout, NetworkTimeoutException),
    (httpx.ReadError, NetworkException),
    (503, RequestServerException),
])
async def test_essential_reads_keep_their_retry(name, failure, exception):
    client, calls = scripted(failure)
    with pytest.raises(exception):
        await getattr(client, name)(*ESSENTIAL_READS[name])
    assert len(calls) == 10


@pytest.mark.parametrize("name", OPTIONAL_READS)
@pytest.mark.parametrize("failure,exception", [
    (httpx.ReadTimeout, NetworkTimeoutException),
    (503, RequestServerException),
])
async def test_optional_reads_follow_their_policy(name, failure, exception):
    client, calls = scripted(failure)
    with pytest.raises(exception):
        await getattr(client, name)(*OPTIONAL_READS[name])
    assert len(calls) == FAST.attempts


async def test_token_request_keeps_its_retry():
    calls = []

    def transport(request):
        calls.append(request)
        raise httpx.ReadTimeout("slow", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as http:
        with pytest.raises(NetworkTimeoutException):
            await AuthClient(http, TokenStore("client", "secret")).async_token("user", "password", "prefix", "1")
    assert len(calls) == 10


async def test_custom_path_of_a_subclass_keeps_the_default_retry():
    client, calls = scripted(httpx.ReadTimeout, 200)
    assert await client._post(path="api/custom", json={}) == {"status": "ok"}
    assert len(calls) == 2
