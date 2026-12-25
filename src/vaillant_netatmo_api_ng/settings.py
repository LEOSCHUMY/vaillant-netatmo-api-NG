"""Models and validation of the optional settings and read-only state responses.

Each valid_* function returns the validated part of a response or raises NonOkResponseException,
so a failed read is never mistaken for an empty one. Exceptions carry no response body.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import NonOkResponseException
from .homestatus import _records_by_id


@dataclass(frozen=True)
class ModuleSettings:
    """Raw hot water settings of one module, as reported by one settings read.

    A field is None when that read did not report it or reported another type.

    dhw_control has been seen as "instantaneous" and "water_tank". It does not show
    whether a hot water tank exists. The detailed homesdata read reports it.
    dhw_always_on is reported by getconfigs only. Its meaning is not verified.
    """

    module_id: str
    dhw_control: str | None = None
    dhw_always_on: bool | None = None


@dataclass(frozen=True)
class HomeSettings:
    """One home from a settings read: typed modules by stable ID and the raw home record.

    record holds every field the API returned, including those without a typed attribute.
    modules leaves out records without an ID and conflicting duplicates. Equality compares
    the raw record too; repr leaves it out.
    """

    modules: dict[str, ModuleSettings]
    record: dict = field(repr=False)


def parse_home_settings(record: dict) -> HomeSettings:
    """Build the typed form of a validated home record."""

    modules = {}
    for module_id, module in _records_by_id(record.get("modules")).items():
        control = module.get("dhw_control")
        always_on = module.get("dhw_always_on")
        modules[module_id] = ModuleSettings(
            module_id,
            control if isinstance(control, str) else None,
            always_on if isinstance(always_on, bool) else None,
        )
    return HomeSettings(modules, record)


def _has_error(record: Any) -> bool:
    return isinstance(record, dict) and bool(record.get("error") or record.get("errors"))


def _body(response: Any, path: str) -> Any:
    if (
        not isinstance(response, dict)
        or response.get("status", "ok") != "ok"
        or _has_error(response)
        or _has_error(response.get("body"))
    ):
        raise NonOkResponseException("API reported an error", path=path)
    return response.get("body")


def _valid_collections(record: dict, path: str) -> dict:
    for key in ("rooms", "modules"):
        if key in record and not isinstance(record[key], list):
            raise NonOkResponseException(f"Invalid {key} collection", path=path)
    return record


def valid_detailed_home(response: Any, home_id: str, path: str) -> dict:
    """Return the one detailed homesdata record for home_id."""

    body = _body(response, path)
    homes = body.get("homes") if isinstance(body, dict) else None
    if not isinstance(homes, list):
        raise NonOkResponseException("Missing homes list", path=path)
    matches = [home for home in homes if isinstance(home, dict) and home.get("id") == home_id]
    if len(matches) != 1:
        raise NonOkResponseException("Requested home not found exactly once", path=path)
    return _valid_collections(matches[0], path)


def valid_home_config(response: Any, home_id: str, path: str) -> dict:
    """Return the getconfigs home record, which must not describe another home.

    A record without an id is accepted, as the official app does.
    """

    body = _body(response, path)
    home = body.get("home") if isinstance(body, dict) else None
    if not isinstance(home, dict) or not home:
        raise NonOkResponseException("Missing home record", path=path)
    if home.get("id", home_id) != home_id:
        raise NonOkResponseException("Response describes another home", path=path)
    return _valid_collections(home, path)


def valid_readonly_modules(response: Any, path: str) -> list[dict]:
    """Return the getreadonlydevicestate module records.

    Accepts body.modules, body.data.modules or a list body; non-dict module entries
    are dropped. An empty body ({}) is a valid empty result. Any other dict body
    without modules is an unexpected shape and raises NonOkResponseException.
    """

    body = _body(response, path)
    if isinstance(body, list):
        modules = body
    elif isinstance(body, dict):
        data = body.get("data")
        source = data if isinstance(data, dict) and "modules" in data else body
        modules = source.get("modules") if body else []
    else:
        raise NonOkResponseException("Missing body", path=path)
    if not isinstance(modules, list):
        raise NonOkResponseException("Invalid modules collection", path=path)
    return [module for module in modules if isinstance(module, dict)]
