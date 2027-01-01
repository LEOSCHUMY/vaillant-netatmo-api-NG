"""Models and validation for Vaillant's home status endpoint.

The sync API can return duplicate room entries. Records are deduplicated by
stable room ID; disagreement between duplicates is treated as an error rather
than silently selecting an arbitrary temperature.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite


@dataclass(frozen=True)
class RoomStatus:
    """Current reading for one logical Vaillant room.

    The endpoint does not supply a measurement timestamp for this temperature.

    setpoint_mode is the room's raw therm_setpoint_mode (for example "home"
    for the schedule or "manual"), and setpoint_end_time the raw Unix time at
    which a manual setpoint ends. These are the values reported by homestatus;
    how quickly the cloud reflects a command is not guaranteed.
    Missing or malformed values are None.
    """

    room_id: str
    measured_temperature: float | None
    setpoint_temperature: float | None
    reachable: bool | None
    setpoint_mode: str | None = None
    setpoint_end_time: int | None = None


class InvalidHomeStatusResponse(ValueError):
    """Raised when home status cannot be mapped unambiguously."""


@dataclass(frozen=True)
class HomeStatus:
    """Room and module readings from one homestatus response, without caching.

    room_records and module_records hold the raw records by stable ID, for fields
    without a typed attribute (for example heating_power_request, humidity,
    water_pressure, wifi_strength, rf_strength). A field absent from a record was
    not reported; 0 and False are reported values. Duplicate records retain only fields present and equal in every copy.
    Diagnostics contain fixed categories only. Equality compares the raw records too; repr leaves them out.
    """

    rooms: dict[str, RoomStatus]
    boiler_statuses: dict[str, bool]
    room_records: dict[str, dict] = field(default_factory=dict, repr=False)
    module_records: dict[str, dict] = field(default_factory=dict, repr=False)
    diagnostics: tuple[str, ...] = field(default=(), compare=False)
    # Distinguish disputed flags from absent ones without exposing IDs in logs.
    disputed_fields: frozenset[tuple[str, str, str]] = field(default_factory=frozenset, repr=False, kw_only=True)
    reachability_conflicts: frozenset[str] = field(default_factory=frozenset, repr=False)


def parse_home_status_snapshot(response: dict, expected_home_id: str) -> HomeStatus:
    """Parse a home snapshot, retaining valid module boiler booleans by stable ID.

    Bad module data is omitted independently of room temperatures. Identical
    boiler readings for a repeated ID are collapsed. A conflicting, missing,
    invalid or unreachable duplicate rejects that ID for this response.
    """
    home = _validated_home(response)
    if (
        not isinstance(expected_home_id, str)
        or not expected_home_id
        or home.get("id") != expected_home_id
    ):
        raise InvalidHomeStatusResponse("Home status does not match requested home")

    diagnostics: set[str] = set()
    disputed_fields = set()
    raw_rooms = home.get("rooms")
    room_records = {}
    rooms = {}
    for room_id, record in _snapshot_records(raw_rooms, "room", diagnostics, disputed_fields).items():
        # Raw humidity and power consumers also rely on reachability.
        if record.get("reachable") is not None and not isinstance(record["reachable"], bool):
            diagnostics.add("invalid_room_reading")
            continue
        room_records[room_id] = record
        try:
            rooms[room_id] = _parse_room(record)
        except InvalidHomeStatusResponse:
            diagnostics.add("invalid_room_reading")

    modules = home.get("modules")
    module_records = _snapshot_records(modules, "module", diagnostics, disputed_fields)
    if not isinstance(modules, list):
        modules = []
    readings: dict[str, bool] = {}
    rejected: set[str] = set()
    first_flags: dict[str, object] = {}
    conflicts: set[str] = set()
    for record in modules:
        if not isinstance(record, dict):
            continue
        module_id = record.get("id")
        if not isinstance(module_id, str) or not module_id:
            continue
        # Check every copy, even when boiler_status was already rejected.
        flag = record.get("reachable")
        if not _same_value(first_flags.setdefault(module_id, flag), flag):
            conflicts.add(module_id)
        if module_id in rejected:
            continue
        value = record.get("boiler_status")
        if (
            type(value) is not bool
            or record.get("reachable", True) is not True
            or (module_id in readings and readings[module_id] != value)
        ):
            readings.pop(module_id, None)
            rejected.add(module_id)
            continue
        readings[module_id] = value
    return HomeStatus(
        rooms, readings, room_records, module_records, tuple(sorted(diagnostics)),
        reachability_conflicts=frozenset(conflicts), disputed_fields=frozenset(disputed_fields),
    )


def _records_by_id(records: object) -> dict[str, dict]:
    """Index records by ID, collapsing identical duplicates and dropping conflicting ones."""
    result: dict[str, dict] = {}
    rejected: set[str] = set()
    for record in records if isinstance(records, list) else []:
        if not isinstance(record, dict):
            continue
        record_id = record.get("id")
        if not isinstance(record_id, str) or not record_id or record_id in rejected:
            continue
        if record_id in result and result[record_id] != record:
            del result[record_id]
            rejected.add(record_id)
            continue
        result[record_id] = dict(record)
    return result


def _same_value(left: object, right: object) -> bool:
    """Compare JSON fields without equating a boolean with a numeric fault code."""
    if type(left) in (float, int) and type(right) in (float, int):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same_value(v, right[k]) for k, v in left.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(_same_value(a, b) for a, b in zip(left, right))
    return left == right


def _snapshot_records(records: object, kind: str, diagnostics: set[str], disputed_fields: set) -> dict[str, dict]:
    """Intersect all copies. A later duplicate cannot restore a disputed value."""
    result: dict[str, dict] = {}
    if not isinstance(records, list):
        diagnostics.add(f"missing_{kind}_list")
        return result
    disputed: set[str] = set()
    for record in records:
        key = record.get("id") if isinstance(record, dict) else None
        if not isinstance(key, str) or not key:
            diagnostics.add(f"invalid_{kind}_record")
            continue
        if key not in result:
            result[key] = dict(record)
            continue
        common = result[key]
        if _same_value(common, record):
            continue
        diagnostics.add(f"conflicting_{kind}_records")
        disputed.add(key)
        for name in common.keys() | record.keys():
            if not _same_value(common.get(name), record.get(name)):
                disputed_fields.add((kind, key, name))
        # A disputed reachability flag must not become an implicitly reachable room.
        if kind == "room" and ("reachable" in common or "reachable" in record) and not _same_value(
            common.get("reachable"), record.get("reachable")
        ):
            common.clear()
            continue
        for field_name in list(common):
            if field_name not in record or not _same_value(common[field_name], record[field_name]):
                del common[field_name]
    return {key: record for key, record in result.items() if key not in disputed or len(record) > 1}


def _validated_home(response: dict) -> dict:
    if not isinstance(response, dict) or response.get("status") != "ok":
        raise InvalidHomeStatusResponse("Home status request was not successful")

    body = response.get("body")
    if not isinstance(body, dict):
        raise InvalidHomeStatusResponse("Missing home status body")
    home = body.get("home")
    if not isinstance(home, dict):
        # Some API response wrappers expose the home under body.data.home.
        data = body.get("data")
        if isinstance(data, dict):
            home = data.get("home")
    if not isinstance(home, dict):
        raise InvalidHomeStatusResponse("Missing home status home object")

    return home


def _parse_room(raw_room: dict) -> RoomStatus:
    room_id = raw_room.get("id")
    if not isinstance(room_id, str) or not room_id:
        raise InvalidHomeStatusResponse("Room record has no valid ID")

    temp = _temperature(raw_room.get("therm_measured_temperature"))
    setpoint = _temperature(raw_room.get("therm_setpoint_temperature"))
    reachable = raw_room.get("reachable")
    if reachable is not None and not isinstance(reachable, bool):
        raise InvalidHomeStatusResponse("Invalid room reachability")

    return RoomStatus(
        room_id,
        temp,
        setpoint,
        reachable,
        _setpoint_mode(raw_room.get("therm_setpoint_mode")),
        _end_time(raw_room.get("therm_setpoint_end_time")),
    )


def parse_home_status(response: dict) -> dict[str, RoomStatus]:
    """Keep strict validation for the original room-only API."""
    home = _validated_home(response)
    rooms = home.get("rooms")
    if not isinstance(rooms, list):
        raise InvalidHomeStatusResponse("Missing home status rooms list")

    result: dict[str, RoomStatus] = {}
    for raw_room in rooms:
        if not isinstance(raw_room, dict):
            raise InvalidHomeStatusResponse("Invalid room record")
        status = _parse_room(raw_room)
        room_id = status.room_id
        previous = result.get(room_id)
        if previous is not None and previous != status:
            raise InvalidHomeStatusResponse("Conflicting duplicate room records")
        result[room_id] = status

    return result


def _setpoint_mode(value: object) -> str | None:
    # Additive field: an unexpected value must not reject the room's readings.
    return value if isinstance(value, str) and value else None


def _end_time(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _temperature(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidHomeStatusResponse("Invalid temperature type")
    try:
        result = float(value)
    except OverflowError:
        raise InvalidHomeStatusResponse("Non-finite temperature") from None
    if not isfinite(result):
        raise InvalidHomeStatusResponse("Non-finite temperature")
    return result
