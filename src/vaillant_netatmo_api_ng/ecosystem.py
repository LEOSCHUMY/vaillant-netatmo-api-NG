"""Ecosystem profiles and the retry policy for optional reads."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EcosystemProfile:
    """Request parameters that differ between apps sharing the Netatmo thermostat API.

    app_identifier is sent as app_type and app_identifier on homesdata. sync_get_fallback
    retries the optional sync reads with GET when the POST is answered with HTTP 405.
    Control requests and homestatus keep the Vaillant parameters for every profile.
    """

    name: str
    app_identifier: str
    sync_get_fallback: bool = False


VAILLANT_PROFILE = EcosystemProfile("vaillant", "app_thermostat_vaillant")
MIGO_PROFILE = EcosystemProfile("migo", "app_thermostat_sdbg", sync_get_fallback=True)


def profile_for_client_id(client_id: str | None) -> EcosystemProfile:
    """Return the MiGo profile for a MiGo app client ID, otherwise the Vaillant profile."""

    return MIGO_PROFILE if isinstance(client_id, str) and "sdbg" in client_id.lower() else VAILLANT_PROFILE


@dataclass(frozen=True)
class OptionalReadPolicy:
    """Bounded retry for optional reads, separate from the longer retry of the other methods.

    attempts counts the first one. Only timeouts, network errors and 5xx responses are
    retried, waiting at most max_wait seconds between attempts. HTTP 429, unsupported
    endpoints and redirects are raised at once. HTTP 401/403 is raised after one token
    refresh and one repeat of the request, without further attempts.

    timeout is httpx's timeout in seconds for each phase of a request (connect, write, each
    read, pool), not a limit on the total time. The GET fallback of a profile is an extra
    request within the same attempt.
    """

    attempts: int = 2
    timeout: float = 10.0
    max_wait: float = 2.0

    def __post_init__(self) -> None:
        if self.attempts < 1 or self.timeout <= 0 or self.max_wait < 0:
            raise ValueError("Invalid optional read policy")
