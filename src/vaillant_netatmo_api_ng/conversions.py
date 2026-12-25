"""Conversions between raw API values and the values shown by the official apps.

The heating curve was checked against the vSMART and MiGo apps. The hysteresis was
checked on vSMART only, because the MiGo account tested did not report the field.

The *_from_api functions return None for a missing, boolean, non-numeric or non-finite
value; 0 is a valid value. The *_to_api functions expect a number and do not validate it.
"""

from __future__ import annotations

from math import isfinite


def api_number(value: object) -> float | None:
    """Return a finite number from an API value, or None."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if isfinite(number) else None


def heating_curve_from_api(value: object) -> float | None:
    """heating_curve_slope (for example 8) to the app's heating curve (0.8)."""

    number = api_number(value)
    return None if number is None else number / 10


def heating_curve_to_api(value: float) -> int:
    """App heating curve (0.8) to heating_curve_slope (8)."""

    return round(value * 10)


def hysteresis_from_api(value: object) -> float | None:
    """simple_heating_algo_deadband (for example 0) to the app's hysteresis in °C (0.1)."""

    number = api_number(value)
    return None if number is None else (number + 1) / 10


def hysteresis_to_api(value: float) -> int:
    """App hysteresis in °C (0.1) to simple_heating_algo_deadband (0)."""

    return round(value * 10) - 1
