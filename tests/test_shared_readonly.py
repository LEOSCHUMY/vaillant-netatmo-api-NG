"""Ecosystem profiles, optional reads, extended homestatus and conversions."""

import asyncio
import inspect
import json
from datetime import timedelta

import httpx
import pytest
from tenacity import wait_fixed

from vaillant_netatmo_api_ng import (
    ApiException,
    MIGO_PROFILE,
    VAILLANT_PROFILE,
    NetworkException,
    NetworkTimeoutException,
    NonOkResponseException,
    OptionalReadPolicy,
    RequestBackoffException,
    RequestClientException,
    RequestException,
    RequestServerException,
    RequestUnauthorizedException,
    RequestUnsupportedException,
    Device,
    Home,
    HomeSettings,
    ModuleSettings,
    ThermostatClient,
    Token,
    TokenStore,
    heating_curve_from_api,
    heating_curve_to_api,
    hysteresis_from_api,
    hysteresis_to_api,
    profile_for_client_id,
)
from vaillant_netatmo_api_ng.homestatus import HomeStatus, parse_home_status_snapshot

FAST = OptionalReadPolicy(attempts=3, timeout=1.0, max_wait=0)
HOME = {"id": "home", "rooms": [{"id": "room"}], "modules": [{"id": "module", "heating_curve_slope": 8}]}


def make_client(handler, profile=VAILLANT_PROFILE, policy=FAST):
    """Return a client whose requests go to handler(request) -> response or exception."""
    calls = []

    async def transport(request):
        calls.append(request)
        result = handler(request, len(calls))
        if inspect.isawaitable(result):
            result = await result
        if isinstance(result, Exception):
            raise result
        response = result if isinstance(result, httpx.Response) else httpx.Response(200, json=result)
        # MockTransport leaves elapsed unset; the library's error sanitizer reads it.
        response.elapsed = timedelta(0)
        return response

    token = Token({"access_token": "12345", "refresh_token": "abcde", "expires_at": ""})
    store = TokenStore("client", "secret", token, lambda _token: None)
    http = httpx.AsyncClient(transport=httpx.MockTransport(transport))
    client = ThermostatClient(http, store, profile=profile, optional_read_policy=policy)
    return client, calls


def body(request):
    return json.loads(request.content) if request.content else None


# Profiles and compatibility


def test_defaults_keep_vaillant_behaviour():
    client = ThermostatClient(httpx.AsyncClient(), TokenStore("c", "s", None, lambda _t: None))
    assert client.profile is VAILLANT_PROFILE
    assert client.optional_read_policy == OptionalReadPolicy()


@pytest.mark.parametrize("client_id,expected", [
    ("na_client_android_sdbg", MIGO_PROFILE),
    ("NA_CLIENT_ANDROID_SDBG", MIGO_PROFILE),
    ("na_client_android_vaillant", VAILLANT_PROFILE),
    ("", VAILLANT_PROFILE),
    (None, VAILLANT_PROFILE),
])
def test_profile_for_client_id(client_id, expected):
    assert profile_for_client_id(client_id) is expected


@pytest.mark.parametrize("profile", [VAILLANT_PROFILE, MIGO_PROFILE])
async def test_homesdata_uses_profile_app_identifier(profile):
    client, calls = make_client(lambda r, n: {"status": "ok", "body": {"homes": [HOME]}}, profile)
    homes = await client.async_get_homes_data()
    assert [home.id for home in homes] == ["home"]
    sent = body(calls[0])
    assert sent["app_type"] == sent["app_identifier"] == profile.app_identifier


async def test_homestatus_keeps_vaillant_parameters_for_migo():
    status = {"status": "ok", "body": {"home": {"id": "home", "rooms": [], "modules": []}}}
    client, calls = make_client(lambda r, n: status, MIGO_PROFILE)
    await client.async_get_home_status_snapshot("home")
    assert body(calls[0])["app_type"] == "app_thermostat_vaillant"


@pytest.mark.parametrize("kwargs", [{"attempts": 0}, {"timeout": 0}, {"max_wait": -1}])
def test_policy_rejects_invalid_values(kwargs):
    with pytest.raises(ValueError):
        OptionalReadPolicy(**kwargs)


# Optional reads: success shapes


async def test_detailed_home_returns_the_requested_home():
    other = {"id": "other", "modules": []}
    client, calls = make_client(lambda r, n: {"status": "ok", "body": {"homes": [other, HOME]}})
    assert (await client.async_get_detailed_home("home")).record == HOME
    assert calls[0].url.path == "/api/homesdata"
    assert body(calls[0]) == {"home_id": "home", "detailed_config": True}


async def test_home_config_and_readonly_states():
    def handler(request, n):
        if request.url.path.endswith("getconfigs"):
            return {"status": "ok", "body": {"home": {"id": "home", "modules": [{"dhw_always_on": False}]}}}
        return {"status": "ok", "body": {"data": {"modules": [{"id": "gateway"}, "noise"]}}}

    client, calls = make_client(handler)
    assert (await client.async_get_home_config("home")).record["modules"] == [{"dhw_always_on": False}]
    assert await client.async_get_readonly_device_states() == [{"id": "gateway"}]
    assert body(calls[0]) == {"home_id": "home"}
    assert body(calls[1]) == {}


@pytest.mark.parametrize("payload", [
    {"status": "ok", "body": {"modules": []}},
    {"status": "ok", "body": {"errors": [], "modules": []}},  # the shape a MiGo account returns
    {"status": "ok", "body": {}},
    {"status": "ok", "body": []},
])
async def test_readonly_empty_results_are_valid(payload):
    client, _ = make_client(lambda r, n: payload)
    assert await client.async_get_readonly_device_states() == []


async def test_home_config_without_id_is_accepted():
    client, _ = make_client(lambda r, n: {"status": "ok", "body": {"home": {"modules": []}}})
    assert (await client.async_get_home_config("home")).record == {"modules": []}


# Optional reads: invalid responses


@pytest.mark.parametrize("payload", [
    {"status": "error", "error": {"code": 2}},
    {"status": "ok", "error": {"code": 2}, "body": {"homes": [HOME]}},
    {"status": "ok", "body": {"errors": [{"code": 2}], "homes": [HOME]}},
    {"status": "ok", "body": {"homes": {}}},
    {"status": "ok", "body": {"homes": []}},
    {"status": "ok", "body": {"homes": [HOME, HOME]}},
    {"status": "ok", "body": {"homes": [{"id": "home", "modules": {}}]}},
    {"status": "ok"},
    [],
])
async def test_detailed_home_rejects_invalid_responses(payload):
    client, _ = make_client(lambda r, n: payload)
    with pytest.raises(NonOkResponseException):
        await client.async_get_detailed_home("home")


@pytest.mark.parametrize("payload", [
    {"status": "ok", "body": {"home": {"id": "other"}}},
    {"status": "ok", "body": {"home": {}}},
    {"status": "ok", "body": {"home": {"id": "home", "rooms": "x"}}},
    {"status": "failed", "body": {"home": {"id": "home"}}},
])
async def test_home_config_rejects_invalid_responses(payload):
    client, _ = make_client(lambda r, n: payload)
    with pytest.raises(NonOkResponseException):
        await client.async_get_home_config("home")


@pytest.mark.parametrize("payload", [
    {"status": "error", "body": {"modules": [{"id": "x"}]}},
    {"status": "ok", "errors": [{"code": 2}], "body": {"modules": []}},
    {"status": "ok", "body": {"modules": {}}},
    {"status": "ok", "body": {"data": {"modules": "x"}}},
    {"status": "ok", "body": {"foo": 1}},
    {"status": "ok", "body": {"data": None}},
    {"status": "ok", "body": {"data": {}}},
    {"status": "ok", "body": {"home": {"id": "home", "modules": [{"id": "x"}]}}},
    {"status": "ok"},
])
async def test_readonly_rejects_invalid_responses(payload):
    client, _ = make_client(lambda r, n: payload)
    with pytest.raises(NonOkResponseException):
        await client.async_get_readonly_device_states()


async def test_invalid_json_is_an_invalid_response():
    client, _ = make_client(lambda r, n: httpx.Response(200, content=b"<html>"))
    with pytest.raises(NonOkResponseException):
        await client.async_get_home_config("home")


async def test_empty_home_id_is_rejected_without_request():
    client, calls = make_client(lambda r, n: {})
    with pytest.raises(ValueError):
        await client.async_get_home_config("")
    assert calls == []


# Optional reads: error distinction and bounded retry


@pytest.mark.parametrize("status,exception", [
    (401, RequestUnauthorizedException),
    (403, RequestUnauthorizedException),
    (429, RequestBackoffException),
    (404, RequestUnsupportedException),
    (405, RequestUnsupportedException),
    (400, RequestClientException),
])
async def test_non_retryable_errors_are_raised_at_once(status, exception):
    client, calls = make_client(lambda r, n: httpx.Response(status))
    with pytest.raises(exception):
        await client.async_get_readonly_device_states()
    # 401/403 go through the existing token refresh once; nothing is retried by the policy.
    reads = [c for c in calls if c.url.path.endswith("getreadonlydevicestate")]
    assert len(reads) == (2 if status in (401, 403) else 1)


def test_unsupported_is_still_a_client_error():
    assert issubclass(RequestUnsupportedException, RequestClientException)


async def test_temporary_errors_are_retried_within_the_policy():
    client, calls = make_client(lambda r, n: httpx.Response(503))
    with pytest.raises(RequestServerException):
        await client.async_get_readonly_device_states()
    assert len(calls) == FAST.attempts


async def test_timeout_then_success():
    def handler(request, n):
        if n == 1:
            return httpx.ReadTimeout("slow", request=request)
        return {"status": "ok", "body": {"modules": []}}

    client, calls = make_client(handler)
    assert await client.async_get_readonly_device_states() == []
    assert len(calls) == 2


async def test_single_attempt_policy_does_not_retry():
    client, calls = make_client(
        lambda r, n: httpx.ReadTimeout("slow", request=r), policy=OptionalReadPolicy(attempts=1)
    )
    with pytest.raises(NetworkTimeoutException):
        await client.async_get_readonly_device_states()
    assert len(calls) == 1


async def test_server_disconnect_is_a_retried_network_error():
    client, calls = make_client(lambda r, n: httpx.RemoteProtocolError("Server disconnected", request=r))
    with pytest.raises(NetworkException):
        await client.async_get_readonly_device_states()
    assert len(calls) == FAST.attempts


async def test_server_disconnect_then_success():
    def handler(request, n):
        if n == 1:
            return httpx.RemoteProtocolError("Server disconnected", request=request)
        return {"status": "ok", "body": {"modules": []}}

    client, calls = make_client(handler)
    assert await client.async_get_readonly_device_states() == []
    assert len(calls) == 2


@pytest.mark.parametrize("call", [
    lambda client: client.async_get_home_status_snapshot("home"),
    lambda client: client.async_set_hot_water_temperature("device", 50),
], ids=["read", "write"])
async def test_server_disconnect_is_not_retried_by_existing_methods(call):
    client, calls = make_client(lambda r, n: httpx.RemoteProtocolError("Server disconnected", request=r))
    with pytest.raises(httpx.RemoteProtocolError):
        await call(client)
    assert len(calls) == 1


async def test_redirect_is_raised_at_once():
    client, calls = make_client(lambda r, n: httpx.Response(302, headers={"location": "https://example.invalid/"}))
    with pytest.raises(RequestException):
        await client.async_get_readonly_device_states()
    assert len(calls) == 1


async def test_permanent_403_refreshes_once_and_repeats_once():
    def handler(request, n):
        if request.url.path == "/oauth2/token":
            return {"access_token": "67890", "refresh_token": "fghij", "expires_in": 10800}
        return httpx.Response(403)

    client, calls = make_client(handler)
    with pytest.raises(RequestUnauthorizedException):
        await client.async_get_readonly_device_states()
    read = "/syncapi/v1/getreadonlydevicestate"
    assert [c.url.path for c in calls] == [read, "/oauth2/token", read]
    assert calls[2].headers["authorization"] == "Bearer 67890"


async def test_cancellation_during_the_request():
    started = asyncio.Event()

    async def never_answers():
        started.set()
        await asyncio.Event().wait()

    client, calls = make_client(
        lambda r, n: never_answers(), policy=OptionalReadPolicy(attempts=2, max_wait=0)
    )
    task = asyncio.create_task(client.async_get_readonly_device_states())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert len(calls) == 1


async def test_cancellation_during_the_wait(monkeypatch):
    monkeypatch.setattr(
        "vaillant_netatmo_api_ng.thermostat.wait_random_exponential", lambda **_kwargs: wait_fixed(60)
    )
    client, calls = make_client(lambda r, n: httpx.Response(503))
    task = asyncio.create_task(client.async_get_readonly_device_states())
    await asyncio.sleep(0.05)
    assert len(calls) == 1 and not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert len(calls) == 1


async def test_policy_timeout_is_used():
    client, calls = make_client(lambda r, n: {"status": "ok", "body": {}},
                                policy=OptionalReadPolicy(timeout=4.0))
    await client.async_get_readonly_device_states()
    assert calls[0].extensions["timeout"]["read"] == 4.0


async def test_essential_requests_keep_their_timeout():
    status = {"status": "ok", "body": {"home": {"id": "home", "rooms": [], "modules": []}}}
    client, calls = make_client(lambda r, n: status)
    await client.async_get_home_status_snapshot("home")
    assert calls[0].extensions["timeout"]["read"] == 15.0


# GET fallback


async def test_migo_retries_sync_reads_with_get_on_405():
    def handler(request, n):
        if request.method == "POST":
            return httpx.Response(405)
        return {"status": "ok", "body": {"home": {"id": "home"}}}

    client, calls = make_client(handler, MIGO_PROFILE)
    assert (await client.async_get_home_config("home")).record == {"id": "home"}
    assert [c.method for c in calls] == ["POST", "GET"]
    assert calls[1].url.params["home_id"] == "home"
    assert calls[1].headers["authorization"] == "Bearer 12345"


async def test_get_fallback_429_is_rate_limited():
    client, _ = make_client(
        lambda r, n: httpx.Response(405 if r.method == "POST" else 429), MIGO_PROFILE
    )
    with pytest.raises(RequestBackoffException):
        await client.async_get_readonly_device_states()


async def test_get_fallback_server_disconnect_is_a_retried_network_error():
    def handler(request, n):
        if request.method == "POST":
            return httpx.Response(405)
        return httpx.RemoteProtocolError("Server disconnected", request=request)

    client, calls = make_client(handler, MIGO_PROFILE)
    with pytest.raises(NetworkException):
        await client.async_get_readonly_device_states()
    assert [c.method for c in calls] == ["POST", "GET"] * FAST.attempts


async def test_get_fallback_server_disconnect_then_success():
    def handler(request, n):
        if request.method == "POST":
            return httpx.Response(405)
        if n == 2:
            return httpx.RemoteProtocolError("Server disconnected", request=request)
        return {"status": "ok", "body": {"modules": []}}

    client, calls = make_client(handler, MIGO_PROFILE)
    assert await client.async_get_readonly_device_states() == []
    assert [c.method for c in calls] == ["POST", "GET", "POST", "GET"]


async def test_vaillant_and_detailed_homesdata_never_fall_back_to_get():
    client, calls = make_client(lambda r, n: httpx.Response(405))
    with pytest.raises(RequestUnsupportedException):
        await client.async_get_home_config("home")
    migo, migo_calls = make_client(lambda r, n: httpx.Response(405), MIGO_PROFILE)
    with pytest.raises(RequestUnsupportedException):
        await migo.async_get_detailed_home("home")
    assert [c.method for c in calls + migo_calls] == ["POST", "POST"]


# Extended homestatus


def status(rooms, modules):
    return {"status": "ok", "body": {"home": {"id": "home", "rooms": rooms, "modules": modules}}}


def test_homestatus_exposes_raw_records_with_zero_and_false():
    room = {"id": "room", "therm_measured_temperature": 19.5, "heating_power_request": 0, "humidity": 48}
    module = {"id": "gateway", "water_pressure": 1.4, "boiler_status": False, "wifi_strength": 0}
    result = parse_home_status_snapshot(status([room, dict(room)], [module, {"id": "x"}, "noise"]), "home")
    assert result.room_records == {"room": room}
    assert result.module_records["gateway"] == module
    assert result.module_records["gateway"]["wifi_strength"] == 0
    assert result.boiler_statuses == {"gateway": False}


def test_homestatus_drops_conflicting_duplicate_records():
    modules = [{"id": "m", "water_pressure": 1.4}, {"id": "m", "water_pressure": 1.9}, {"id": "m", "water_pressure": 1.4}]
    result = parse_home_status_snapshot(status([], modules), "home")
    assert result.module_records == {}


def test_homestatus_positional_construction_still_works():
    snapshot = HomeStatus({}, {})
    assert snapshot.room_records == {} and snapshot.module_records == {}


def test_homestatus_repr_leaves_out_raw_records():
    result = parse_home_status_snapshot(
        status([{"id": "room", "name": "raw-room"}], [{"id": "gateway", "name": "raw-module"}]), "home"
    )
    assert result.room_records and result.module_records
    assert "raw-room" not in repr(result) and "raw-module" not in repr(result)
    assert "_records" not in repr(result)


# Hot water fields


@pytest.mark.parametrize("raw,expected", [
    ({"dhw_control": "water_tank"}, "water_tank"),
    ({"dhw_control": "instantaneous"}, "instantaneous"),
    ({"dhw_control": "something_new"}, "something_new"),
    ({}, None),
    ({"dhw_control": None}, None),
    ({"dhw_control": True}, None),
    ({"dhw_control": 1}, None),
])
async def test_device_dhw_control(raw, expected):
    device = {"_id": "device", "system_mode": "winter", "modules": [], **raw}
    client, _ = make_client(lambda r, n: {"status": "ok", "body": {"devices": [device]}})
    devices = await client.async_get_thermostats_data()
    assert devices[0].dhw_control == expected


def test_device_keeps_the_0_5_0_positional_arguments():
    device = Device(
        "device", "NAVaillant", "Boiler", 1, 2, 50.0, 65.0, 35.0, 90, {"te": 5}, "winter",
        {"setpoint_activate": True}, [{"_id": "module"}],
    )
    assert (device.id, device.dhw, device.setpoint_default_duration) == ("device", 50.0, 90)
    assert device.setpoint_hwb.setpoint_activate is True
    assert [module.id for module in device.modules] == ["module"]
    assert device.dhw_control is None


def test_device_equality_and_repr_ignore_dhw_control():
    first, second = (
        Device("device", system_mode="winter", dhw=dhw, dhw_control=control)
        for dhw, control in ((50, "water_tank"), (55, "instantaneous"))
    )
    assert first == second
    assert "water_tank" not in repr(first)


async def read_settings(read, modules):
    """Return the HomeSettings of the detailed read or of getconfigs for these modules."""
    home = {"id": "home", "modules": modules}
    payload = {"homes": [home]} if read == "detailed" else {"home": home}
    client, _ = make_client(lambda r, n: {"status": "ok", "body": payload})
    if read == "detailed":
        return await client.async_get_detailed_home("home")
    return await client.async_get_home_config("home")


@pytest.mark.parametrize("read,raw,control,always_on", [
    ("config", {"dhw_always_on": True}, None, True),
    ("config", {"dhw_always_on": False}, None, False),
    ("config", {"dhw_always_on": 0}, None, None),
    ("config", {"dhw_always_on": "false"}, None, None),
    ("config", {}, None, None),
    ("detailed", {"dhw_control": "water_tank"}, "water_tank", None),
    ("detailed", {"dhw_control": "something_new"}, "something_new", None),
    ("detailed", {"dhw_control": False}, None, None),
    ("detailed", {}, None, None),
])
async def test_module_settings(read, raw, control, always_on):
    module = {"id": "gateway", "dhw_setpoint_temperature": 55, **raw}
    settings = await read_settings(read, [module])
    assert settings.modules["gateway"].dhw_control == control
    assert settings.modules["gateway"].dhw_always_on is always_on
    assert settings.record == {"id": "home", "modules": [module]}


async def test_module_settings_leave_out_ambiguous_modules():
    modules = [
        {"id": "same", "dhw_always_on": False}, {"id": "same", "dhw_always_on": False},
        {"id": "conflict", "dhw_always_on": False}, {"id": "conflict", "dhw_always_on": True},
        {"dhw_always_on": True}, "noise",
    ]
    settings = await read_settings("config", modules)
    assert settings.modules == {"same": ModuleSettings("same", dhw_always_on=False)}
    assert settings.record["modules"] == modules


async def test_home_settings_without_modules():
    client, _ = make_client(lambda r, n: {"status": "ok", "body": {"home": {"id": "home"}}})
    assert (await client.async_get_home_config("home")).modules == {}


def test_home_settings_repr_leaves_out_the_raw_record():
    settings = HomeSettings({}, {"name": "raw-home"})
    assert "raw-home" not in repr(settings)
    assert settings != HomeSettings({}, {"name": "other"})


# Conversions


@pytest.mark.parametrize("raw,app", [(8, 0.8), (15, 1.5), (0, 0.0)])
def test_heating_curve(raw, app):
    assert heating_curve_from_api(raw) == pytest.approx(app)
    assert heating_curve_to_api(app) == raw


@pytest.mark.parametrize("raw,app", [(0, 0.1), (4, 0.5), (9, 1.0)])
def test_hysteresis(raw, app):
    assert hysteresis_from_api(raw) == pytest.approx(app)
    assert hysteresis_to_api(app) == raw


@pytest.mark.parametrize("value", [None, True, "8", float("nan"), float("inf"), []])
def test_conversions_reject_non_numbers(value):
    assert heating_curve_from_api(value) is None
    assert hysteresis_from_api(value) is None


def test_home_record_keeps_untyped_fields():
    raw = {"id": "home", "name": "Home", "rooms": [{"id": "room"}], "therm_mode": "away", "schedules": []}
    home = Home(**raw)

    assert home.record == raw
    assert home.record is not raw
    assert home == Home(id="home", rooms=[{"id": "room"}])
    assert Home().record == {"id": None, "name": "", "rooms": []}


@pytest.mark.parametrize("code", [401, 403, 429, 503, 307])
async def test_recovery_never_replays(code):
    client, calls = make_client(lambda r, n: httpx.Response(code, headers={"Location": "/other"}, json={}))
    with pytest.raises(ApiException):
        await client.async_get_home_status_snapshot_once("home")
    assert len(calls) == 1


async def test_recovery_has_normal_payload_and_short_timeout():
    client, calls = make_client(lambda r, n: {"status": "ok", "body": {"home": HOME}}, MIGO_PROFILE)
    expected = await client.async_get_home_status_snapshot("home")
    assert await client.async_get_home_status_snapshot_once("home") == expected
    assert len(calls) == 2
    assert body(calls[0]) == body(calls[1])
    assert calls[0].headers["authorization"] == calls[1].headers["authorization"]
    assert calls[1].extensions["timeout"]["read"] == 2.0


async def test_recovery_total_timeout():
    client, calls = make_client(lambda r, n: asyncio.sleep(4))
    with pytest.raises(TimeoutError):
        await client.async_get_home_status_snapshot_once("home")
    assert len(calls) == 1


def test_disputed_fields_are_scoped_and_private():
    home = {"id": "home", "rooms": [], "modules": [
        {"id": "private", "rf_strength": 55, "reachable": True},
        {"id": "private", "rf_strength": 56, "reachable": True},
    ]}
    status = parse_home_status_snapshot({"status": "ok", "body": {"home": home}}, "home")
    assert status.disputed_fields == {("module", "private", "rf_strength")}
    assert "private" not in repr(status)
