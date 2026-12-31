"""Regression coverage for real vSMART boiler status response shapes."""

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from vaillant_netatmo_api_ng.homestatus import (
    InvalidHomeStatusResponse,
    parse_home_status_snapshot,
)
from vaillant_netatmo_api_ng.thermostat import ThermostatClient


def response(modules, home_id="home", wrapped=False):
    """Build a response with stable IDs and no actual account information."""
    home = {
        "id": home_id,
        "rooms": [{"id": "room", "therm_measured_temperature": 19.8}],
        "modules": modules,
    }
    body = {"data": {"home": home}} if wrapped else {"home": home}
    return {"status": "ok", "body": body}


@pytest.mark.parametrize("value", [False, True])
def test_concordant_duplicates_are_collapsed(value):
    """Repeated home modules must produce one reading, including False."""
    record = {"id": "thermostat", "boiler_status": value}
    payload = response([{"id": "bridge"}, record, {"id": "bridge"}, record.copy()])
    before = deepcopy(payload)
    result = parse_home_status_snapshot(payload, "home")
    assert result.boiler_statuses == {"thermostat": value}
    assert result.rooms["room"].measured_temperature == 19.8
    assert payload == before


@pytest.mark.parametrize("values", [[False, True, False], [True, False, True]])
def test_conflicting_duplicate_is_never_restored_by_later_record(values):
    """A conflict must stay rejected regardless of record ordering."""
    payload = response([{"id": "thermostat", "boiler_status": v} for v in values])
    result = parse_home_status_snapshot(payload, "home")
    assert result.boiler_statuses == {}
    assert result.rooms["room"].measured_temperature == 19.8


@pytest.mark.parametrize("value", [None, 0, 1, "true", "false", [], {}])
def test_invalid_boolean_does_not_become_idle(value):
    """Only actual booleans are allowed; unknown states remain absent."""
    result = parse_home_status_snapshot(response([
        {"id": "thermostat", "boiler_status": value},
        {"id": "other", "boiler_status": True},
    ]), "home")
    assert result.boiler_statuses == {"other": True}


@pytest.mark.parametrize("bad_record", [
    {"id": "thermostat"},
    {"id": "thermostat", "boiler_status": None},
    {"id": "thermostat", "boiler_status": True, "reachable": False},
])
@pytest.mark.parametrize("reverse", [False, True])
def test_invalid_duplicate_rejects_the_module_in_either_order(bad_record, reverse):
    """An otherwise valid duplicate cannot hide missing or unreachable data."""
    records = [{"id": "thermostat", "boiler_status": True}, bad_record]
    if reverse:
        records.reverse()
    assert parse_home_status_snapshot(response(records), "home").boiler_statuses == {}


@pytest.mark.parametrize("reachable", [False, None, 1, "true"])
def test_unreachable_or_invalid_reachability_is_omitted(reachable):
    """Do not report an unreachable module as an authoritative reading."""
    assert parse_home_status_snapshot(response([
        {"id": "thermostat", "boiler_status": True, "reachable": reachable},
    ]), "home").boiler_statuses == {}


@pytest.mark.parametrize("modules", [None, {}, "invalid", []])
def test_bad_module_collection_preserves_temperatures(modules):
    """Optional module state failures must not discard valid room readings."""
    result = parse_home_status_snapshot(response(modules), "home")
    assert result.boiler_statuses == {}
    assert result.rooms["room"].measured_temperature == 19.8


def test_wrapped_home_and_separate_module_ids():
    """Handle the alternate wrapper and preserve independent module readings."""
    result = parse_home_status_snapshot(response([
        {"id": "a", "boiler_status": True},
        {"id": "b", "boiler_status": False},
        {"id": "", "boiler_status": True},
        None,
    ], wrapped=True), "home")
    assert result.boiler_statuses == {"a": True, "b": False}


def test_wrong_home_is_rejected_without_disclosing_identifiers():
    """Reject accidental cross-home data before consumers can use it."""
    with pytest.raises(InvalidHomeStatusResponse) as error:
        parse_home_status_snapshot(response([], "private-home-id"), "expected-home-id")
    assert "private-home-id" not in str(error.value)
    assert "expected-home-id" not in str(error.value)


def test_snapshot_client_uses_one_request_and_has_no_stale_cache():
    """The next response replaces both readings, and errors cannot return old data."""
    async def check():
        client = object.__new__(ThermostatClient)
        client._post = AsyncMock(side_effect=[
            response([{"id": "thermostat", "boiler_status": True}]),
            response([]),
            ValueError("failed request"),
        ])
        first = await client.async_get_home_status_snapshot("home")
        assert first.boiler_statuses == {"thermostat": True}
        client._post.assert_awaited_once_with(
            "syncapi/v1/homestatus",
            json={"home_id": "home", "app_type": "app_thermostat_vaillant",
                  "app_version": "2.4.5.0"},
        )
        second = await client.async_get_home_status_snapshot("home")
        assert second.boiler_statuses == {}
        assert first.boiler_statuses == {"thermostat": True}
        with pytest.raises(ValueError, match="failed request"):
            await client.async_get_home_status_snapshot("home")
        assert client._post.await_count == 3
    asyncio.run(check())


def test_empty_home_id_is_rejected_before_network():
    """Validate the new API's arguments before making a request."""
    async def check():
        client = object.__new__(ThermostatClient)
        client._post = AsyncMock()
        with pytest.raises(ValueError):
            await client.async_get_home_status_snapshot("")
        client._post.assert_not_awaited()
    asyncio.run(check())


def test_snapshot_isolates_bad_rooms_and_retains_current_modules():
    data = response([{"id": "gateway", "ebus_error": False}])
    home = data["body"]["home"]
    home["rooms"].extend([None, {"id": "private", "therm_measured_temperature": "bad"}])
    snapshot = parse_home_status_snapshot(data, "home")
    assert set(snapshot.rooms) == {"room"}
    assert snapshot.module_records["gateway"]["ebus_error"] is False
    assert snapshot.diagnostics == ("invalid_room_reading", "invalid_room_record")
    del home["rooms"]
    partial = parse_home_status_snapshot(data, "home")
    assert partial.rooms == {}
    assert partial.module_records == snapshot.module_records
    assert partial.diagnostics == ("missing_room_list",)


@pytest.mark.parametrize("reverse", [False, True])
def test_snapshot_retains_only_consensus_across_all_copies(reverse):
    original = {"id": "gateway", "ebus_error": False, "water_pressure": 1.4,
                "wifi_strength": 49, "boiler_error": [], "extra": False}
    changed = {**original, "wifi_strength": 50, "extra": 0}
    records = [original, changed, changed]
    data = response(records[::-1] if reverse else records)
    rooms = data["body"]["home"]["rooms"]
    rooms[0]["reachable"] = True
    rooms.append({**rooms[0], "therm_measured_temperature": 21})
    result = parse_home_status_snapshot(data, "home")
    assert result.module_records["gateway"] == {
        "id": "gateway", "ebus_error": False, "water_pressure": 1.4, "boiler_error": [],
    }
    assert original["wifi_strength"] == 49
    assert result.rooms["room"].measured_temperature is None
    assert result.diagnostics == ("conflicting_module_records", "conflicting_room_records")


def test_conflicting_reachability_does_not_make_a_room_usable():
    data = response([{"id": "gateway", "water_pressure": 1.4}])
    rooms = data["body"]["home"]["rooms"]
    rooms[0]["reachable"] = True
    rooms.append({**rooms[0], "reachable": False})
    snapshot = parse_home_status_snapshot(data, "home")
    assert not snapshot.rooms
    assert snapshot.module_records["gateway"]["water_pressure"] == 1.4


def test_conflicting_fault_lists_and_missing_flags_cannot_report_ok():
    data = response([{"id": "gateway", "boiler_error": [], "ebus_error": False, "wifi_strength": 0},
                     {"id": "gateway", "boiler_error": [1], "wifi_strength": 0}])
    assert parse_home_status_snapshot(data, "home").module_records == {"gateway": {"id": "gateway", "wifi_strength": 0}}


@pytest.mark.parametrize("flag", [0, 1, "false", [], {}])
def test_bad_reachability_excludes_raw_room_but_keeps_modules(flag):
    data = response([{"id": "gateway", "ebus_error": False}])
    rooms = data["body"]["home"]["rooms"]
    rooms.append({"id": "bad", "reachable": flag, "humidity": 42, "heating_power_request": 30})
    snapshot = parse_home_status_snapshot(data, "home")
    assert set(snapshot.rooms) == set(snapshot.room_records) == {"room"}
    assert snapshot.module_records["gateway"]["ebus_error"] is False
    assert snapshot.diagnostics == ("invalid_room_reading",)
    assert rooms[1]["humidity"] == 42


@pytest.mark.parametrize("flag", [False, True, None])
def test_valid_or_unspecified_reachability_preserves_room_record(flag):
    data = response([])
    data["body"]["home"]["rooms"][0].update(reachable=flag, humidity=42)
    snapshot = parse_home_status_snapshot(data, "home")
    assert snapshot.rooms["room"].reachable is flag
    assert snapshot.room_records["room"]["humidity"] == 42
    assert not snapshot.diagnostics


@pytest.mark.parametrize("flags", [(True, False), (False, True), (True, None, False),
                                   (True, True, False), (False, True, True), (True, 1)])
def test_disputed_module_reachability_survives_record_intersection(flags):
    records = [{"id": "private-module", "reachable": flag} for flag in flags]
    snapshot = parse_home_status_snapshot(response(records), "home")
    assert snapshot.reachability_conflicts == {"private-module"}
    assert "private-module" not in repr(snapshot)
    assert "private-module" not in snapshot.module_records
    assert snapshot.diagnostics == ("conflicting_module_records",)


def test_disputed_module_flag_is_scoped_to_one_module_and_refresh():
    one = {"id": "a", "battery_state": "high"}
    two = {"id": "b", "reachable": False}
    snapshot = parse_home_status_snapshot(response([one, two, {**one, "reachable": True}, two]), "home")
    assert snapshot.reachability_conflicts == {"a"}
    assert snapshot.module_records["a"] == one
    assert snapshot.module_records["b"] == two
    assert not parse_home_status_snapshot(response([one, one, two]), "home").reachability_conflicts
