"""Application errors in the HTTP 200 responses of the writes that require status "ok"."""

import json

import httpx
import pytest

from test_settings_writes import FAILURES
from test_shared_readonly import make_client
from test_write_retry import WRITES, payload, write
from vaillant_netatmo_api_ng import NonOkResponseException

# These accept a response without a status. test_settings_writes.py covers them.
STATUS_OPTIONAL = {"async_set_heating_anticipation", "async_set_room_temperature_offset"}

SUCCESSES = [
    {"status": "ok"},
    {"status": "ok", "time_server": 1},
    {"status": "ok", "body": {}},
    {"status": "ok", "body": None},
    {"status": "ok", "error": None, "errors": []},
    {"status": "ok", "error": {}, "body": {"error": {}, "errors": []}},
]
WITHOUT_STATUS = [
    {},
    {"body": {}},
    {"time_server": 1},
    {"error": None, "errors": []},
    {"body": {"status": "ok"}},
    {"status": None},
    None,
]

every_strict_write = pytest.mark.parametrize("name", [name for name in WRITES if name not in STATUS_OPTIONAL])


def answering(response):
    # content, because httpx turns json=None into an empty body.
    return make_client(lambda request, n: httpx.Response(200, content=json.dumps(response)))


def test_the_eight_older_writes_are_covered():
    assert STATUS_OPTIONAL < set(WRITES)
    assert len(WRITES) - len(STATUS_OPTIONAL) == 8


@every_strict_write
@pytest.mark.parametrize("response", SUCCESSES, ids=json.dumps)
async def test_status_ok_without_errors_is_accepted(name, response):
    client, calls = answering(response)
    await write(client, name)
    assert [(str(call.url), payload(call)) for call in calls] == [WRITES[name][1:]]


@every_strict_write
@pytest.mark.parametrize("response", FAILURES, ids=json.dumps)
async def test_application_error_is_raised_after_one_request(name, response):
    client, calls = answering(response)
    with pytest.raises(NonOkResponseException):
        await write(client, name)
    assert [(str(call.url), payload(call)) for call in calls] == [WRITES[name][1:]]


@every_strict_write
@pytest.mark.parametrize("response", WITHOUT_STATUS, ids=json.dumps)
async def test_missing_status_is_raised_after_one_request(name, response):
    client, calls = answering(response)
    with pytest.raises(NonOkResponseException):
        await write(client, name)
    assert len(calls) == 1
