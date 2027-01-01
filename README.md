# vaillant-netatmo-api-ng — Python API for Vaillant vSMART & Saunier Duval MiGo

[![Tests](https://github.com/LEOSCHUMY/vaillant-netatmo-api-NG/actions/workflows/tests.yml/badge.svg)](https://github.com/LEOSCHUMY/vaillant-netatmo-api-NG/actions/workflows/tests.yml)
[![Support development on Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20development-FF5E5B?logo=ko-fi&logoColor=white&style=for-the-badge)](https://ko-fi.com/LEOSCHUMY)

> [!IMPORTANT]
> **Breaking import change in 0.3.0:** use `vaillant_netatmo_api_ng` instead of `vaillant_netatmo_api`. The distribution name remains `vaillant-netatmo-api-ng`. Existing NG integrations built for library 0.2.0 or earlier must update their component imports and library requirement together; do not upgrade their library alone.

Use the same Python client for compatible Vaillant vSMART, eRELAX and Saunier Duval MiGo thermostats. See [API usage](#api-usage) for account profiles and examples.

## About this fork

**vaillant-netatmo-api-ng** (NG means **Next-Gen**) is a community-maintained fork of [Mislav Mandarić's vaillant-netatmo-api](https://github.com/MislavMandaric/vaillant-netatmo-api), a Python library for accessing Vaillant vSMART/eRELAX thermostats through Netatmo-backed APIs.

This fork starts its **own version series at 0.1.0**. Version numbers do **not** track the original project's releases. NG adds read-only room temperatures and, since `0.1.1`, module boiler status from Vaillant's `homestatus` endpoint, while preserving the existing thermostat data and control APIs.

> [!IMPORTANT]
> **Independent, unofficial project — NOT affiliated with, authorized, sponsored, or endorsed by Vaillant or Netatmo.**
> This community fork is not an official Vaillant or Netatmo product, and neither company provides support for it. Their APIs may change or become unavailable without notice.

This fork is also independent of the original project's maintainer. See [LICENSE](LICENSE) for the MIT license and original copyright notice.

## Features

- Since `0.6.0`, the shared client supports vSMART and MiGo profiles and optional heating and hot water settings reads. If a write has an uncertain outcome, check the device state before sending another command.

- Since `0.5.0`, `ThermostatClient.async_set_system_mode(device_id, module_id, system_mode)` switches the boiler between `SystemMode.WINTER` (heating), `SystemMode.SUMMER` (hot water only) and `SystemMode.FROSTGUARD` (standby). Use the module ID of the thermostat paired with the target device.
- Existing authenticated thermostat data access and heating controls from the upstream library.
- `ThermostatClient.async_get_homes_data()` for homes, rooms and `Room.module_ids`.
- `ThermostatClient.async_get_home_status(home_id)` for room status (including measured temperature, target temperature and reachability) keyed by room ID.
- Available since `0.1.1`: `ThermostatClient.async_get_home_status_snapshot(home_id)` returns a `HomeStatus` with `rooms` and `boiler_statuses` from one request. Boiler readings are keyed by module ID, including explicit `False`; missing, invalid, unreachable or conflicting duplicate readings are omitted. Consumers should match module IDs against their home topology and retain a legacy fallback. The room-only method remains compatible.
- Since `0.7.3`, `async_get_home_status_snapshot_once(home_id)` provides a single recovery POST with a two-second timeout, without token refresh, redirects or internal retries. Callers decide when to retry and must handle timeout and cancellation. `HomeStatus.disputed_fields` contains (kind, record ID, field) tuples. Keep identifiers and raw field names out of logs.
- Since `0.7.2`, snapshot diagnostics are fixed category names in `HomeStatus.diagnostics`. A malformed room or a missing room list no longer discards other valid readings. A mismatched home still rejects the entire snapshot. Duplicate fields must agree across all copies, including explicit zero and false. A conflict in room reachability excludes the room. No previous snapshot is reused.
- Defensive validation for malformed responses and duplicate or conflicting room records.
- No fabricated measurement timestamp: the `homestatus` response does not provide a verified temperature acquisition time.

## Installation

Choose a **published version** from [PyPI](https://pypi.org/project/vaillant-netatmo-api-ng/) or [GitHub Releases](https://github.com/LEOSCHUMY/vaillant-netatmo-api-NG/releases), and read the documentation at that release tag. Merging release preparation does not publish the package; the command below requires version 0.7.3 to be available on PyPI.

```bash
python -m pip install 'vaillant-netatmo-api-ng==0.7.3'
```

The **distribution name** is `vaillant-netatmo-api-ng`; version **0.3.0 and later** uses the separate Python **import name** `vaillant_netatmo_api_ng`:

```python
from vaillant_netatmo_api_ng.thermostat import ThermostatClient
```

No alias is installed under upstream `vaillant_netatmo_api`. NG **0.2.0 and earlier** still provides that older import namespace and must not be installed alongside the original distribution; use its [v0.2.0 documentation](https://github.com/LEOSCHUMY/vaillant-netatmo-api-NG/blob/v0.2.0/README.md) for those releases.

Both the new-domain HACS integration and the compatible manual integration use the **same** new NG library release. Existing older NG component code must be updated together with its requirement before using 0.3.0. Two versions of the NG distribution are not separate library installations. This differs from the original `vaillant-netatmo-api==0.13.1`, whose distribution and import namespace are separate from NG 0.3.0.

The built NG package and original 0.13.1 are checked for disjoint installed files and separate classes in both import orders on Python 3.11, 3.12 and 3.14. Initial Home Assistant coexistence was also observed on a secondary HA 2026.11.1 / Python 3.14.10 system with the 0.3.0.dev0 candidate: original integration 0.11.2 and new-domain NG configured together, both climates available, 19 entities and 2 distinct devices each, separate libraries and original files unchanged. The stable version preparation changes no runtime Python files from that candidate.

That observation does not validate sustained polling, every control, a new ON/OFF cycle, a compatible-domain upgrade or rollback. See the integration's [coexistence report](https://github.com/LEOSCHUMY/home-assistant-vaillant-vsmart-NG/blob/hacs/docs/COEXISTENCE_TEST.md) for scope.

Python **3.11+** is required, as in 0.2.0. Release **0.1.1** supports Python 3.8+. The Home Assistant integration minimum remains HA 2024.5; select versions appropriate to your environment.

For development, use Python 3.11+ and run `python -m pip install -r requirements-dev.txt` from the repository root. CI tests Python 3.11, 3.12 and 3.14, including HTTPX 0.27.0 / Tenacity 8.5.0 minimums on Python 3.12. See [dependency maintenance and security](SECURITY.md) for audit scope and update procedures.

## API usage

### Reading room temperatures

With an existing authenticated `ThermostatClient` instance:

```python
homes = await client.async_get_homes_data()
for home in homes:
    statuses = await client.async_get_home_status(home.id)
    for room in home.rooms:
        room_status = statuses.get(room.id)
        if room_status is not None:
            print(room_status.measured_temperature)
```

Use `homesdata` `rooms[].module_ids` to map room readings to the right thermostat module; do not assume the first room represents every thermostat. If `homestatus` cannot provide a valid room reading, applications should retain their previous measured-temperature fallback. This library does not change polling intervals for consumers.

### Reading room temperatures and boiler state together (0.1.1)

In `0.1.1` and later, one request provides both types of reading:

```python
homes = await client.async_get_homes_data()
for home in homes:
    snapshot = await client.async_get_home_status_snapshot(home.id)
    for room in home.rooms:
        room_status = snapshot.rooms.get(room.id)
        if room_status is not None:
            print(room_status.measured_temperature)
        for module_id in room.module_ids:
            boiler_status = snapshot.boiler_statuses.get(module_id)
            if boiler_status is not None:
                # Both True and False are valid readings for this snapshot.
                print(boiler_status)
```

Keep a legacy fallback for absent readings; do not use truthiness to decide
whether a boolean is available. Match module IDs within the requested home's
topology. Each snapshot is uncached, but the API's server-side update latency
is not guaranteed and no measurement timestamp is inferred.

### Ecosystem profiles and optional settings reads (since 0.6.0)

`ThermostatClient(client, token_store, profile=..., optional_read_policy=...)` keeps the Vaillant vSMART behaviour by default. For MiGo accounts pass `profile=profile_for_client_id(client_id)` (or `MIGO_PROFILE`): `homesdata` then uses the MiGo app identifier. Control requests and `homestatus` are unchanged for every profile.

Three optional reads return validated records or raise `NonOkResponseException`; an empty `getreadonlydevicestate` list is a valid result:

```python
home = await client.async_get_detailed_home(home_id)      # advanced heating settings per module
config = await client.async_get_home_config(home_id)      # hot water settings and limits
modules = await client.async_get_readonly_device_states()

home.record                                               # the raw home record, also on config
home.modules[module_id].dhw_control                       # str or None
config.modules[module_id].dhw_always_on                   # bool or None
```

They run under `OptionalReadPolicy` (default: 2 attempts, 10 s timeout, at most 2 s between attempts) instead of the longer retry of the other methods. The timeout is httpx's timeout for each phase of a request, not a limit on the total time. Only timeouts, network errors (server disconnects included) and 5xx responses are retried. `RequestBackoffException` (429), `RequestUnsupportedException` (404/405, a `RequestClientException`) and `RequestException` (3xx) are raised at once. `RequestUnauthorizedException` (401/403) is raised after one token refresh and one repeat of the request, without further attempts.

With the MiGo profile, `getconfigs` and `getreadonlydevicestate` are repeated by GET when the POST is answered with 405. This is an extra request within the same attempt. For `getconfigs` it puts the home ID in the URL, so httpx's INFO logging shows it.

`Home.record` is the raw record of each home returned by `async_get_homes_data`, for fields without a typed attribute such as `therm_mode`, `therm_mode_endtime` and `schedules`. `Home` equality ignores it.

A malformed non-null room reachability flag excludes that room from both snapshot mappings, including humidity and heating power. Missing or null reachability remains unspecified.

`HomeStatus.reachability_conflicts` identifies modules with inconsistent reachability
across copies in the current snapshot, including a boolean paired with a missing flag.
Consumers should report unknown connectivity instead of using a room fallback for those modules.
This set is excluded from the snapshot representation.

`HomeStatus.room_records` and `HomeStatus.module_records` give the raw `homestatus` records by ID for fields without a typed attribute, such as `heating_power_request`, `humidity`, `water_pressure`, `wifi_strength` and `rf_strength`. A missing key means not reported; `0` and `False` are values. `HomeStatus` equality compares the raw records too; `repr` leaves them out.

`heating_curve_from_api` (API/10) and `hysteresis_from_api` ((API+1)/10) convert to the values shown in the official apps and return `None` for invalid input. The heating curve was checked on vSMART and MiGo, the hysteresis on vSMART only.

`dhw_control` and `dhw_always_on` are raw API values, `None` when the read did not report them. `dhw_control` is on `Device` (from `getthermostatsdata`) and on the modules of the detailed read; the two sources can differ for a few minutes after a change. Seen so far: `instantaneous` and `water_tank`. It does not show whether a hot water tank exists. `dhw_always_on` comes from `getconfigs` only, and its meaning is not verified.

### Heating anticipation and room temperature offset (since 0.7.0)

```python
await client.async_set_heating_anticipation(home_id, True)               # or False
await client.async_set_room_temperature_offset(home_id, room_id, 0.1)    # °C, 0 removes it
```

Each call changes only that setting. An HTTP 200 response that reports an application error raises `NonOkResponseException`: a status other than `ok`, or a non-empty `error` or `errors` at the top level or in `body`. The library does not check the range of the offset.

The current values are in the `homesdata` response: `anticipation` on `Home.record`, and `measure_offset_NAVaillant_temperature` on each room of `Home.record["rooms"]`. A read shortly after a write can still show the previous value.

### Existing authentication and thermostat operations

### Getting the token from the OAuth API

All Netatmo APIs are protected and require a bearer token to authenticate. To get this token, Netatmo offers an OAuth API.

Since Vaillant uses Resource Owner Password Credentials Grant, there is only one method in the `AuthClient` API:

* `async_token`: getting a bearer token and storing it in the token store

```python
from vaillant_netatmo_api_ng import auth_client

CLIENT_ID = ""
CLIENT_SECRET = ""

def handle_token_update(token):
    token_string = token.serialize()
    write_to_storage(token_string)

async with auth_client(CLIENT_ID, CLIENT_SECRET, handle_token_update) as client:
    await client.async_token(
        username,
        password,
        user_prefix,
        app_version,
    )
```

### Accessing the Thermostat API

The existing `ThermostatClient` methods include:

* `async_get_thermostats_data`: getting all the devices associated with the user account
* `async_set_system_mode`: changing system mode for a device and module (ie. summer, winter or frostguard)
* `async_set_minor_mode`: changing minor mode for a device and module (ie. manual mode, away mode or hot water boost mode)
* `async_sync_schedule`: updating schedule data for a device and module
* `async_switch_schedule`: changing active schedule for a device and module

```python
from vaillant_netatmo_api_ng import thermostat_client, SystemMode, Token

CLIENT_ID = ""
CLIENT_SECRET = ""

token_string = read_from_storage()
token = Token.deserialize(token_string)

def handle_token_update(token):
    token_string = token.serialize()
    write_to_storage(token_string)

async with thermostat_client(CLIENT_ID, CLIENT_SECRET, token, handle_token_update) as client:
    devices = await client.async_get_thermostats_data()

    d_id = devices[0].id
    m_id = devices[0].modules[0].id

    await client.async_set_system_mode(d_id, m_id, SystemMode.WINTER)
```

### Retries and writes with an unknown outcome (since 0.6.0)

Each request has a 15 s timeout for each of its phases. The existing reads are repeated after a timeout, a network error or a 5xx response, for up to 10 attempts or 5 minutes. A server disconnect (httpx's `RemoteProtocolError`) is raised at once.

The methods that change state (`async_set_*`, `async_sync_schedule`, `async_switch_schedule` and `async_modify_device_params`) are repeated only when the request was never sent (connection failed or timed out, no free connection in the pool). After any other timeout, a lost connection or a 5xx response the server may already have applied the change, so the request is not repeated and the exception is raised: `NetworkTimeoutException`, `NetworkException`, `RemoteProtocolError` or `RequestServerException`. These methods do not follow redirects either, whatever the `follow_redirects` setting of the client, and raise `RequestException`. Read the state back before sending the change again.

An HTTP 200 response can report an application error too. All these methods then raise `NonOkResponseException`: for a status other than `ok`, or for a non-empty `error` or `errors` at the top level or in `body` (since 0.7.1 for the eight methods introduced before 0.7.0). A missing status is an error as well, except for `async_set_heating_anticipation` and `async_set_room_temperature_offset`. `NonOkResponseException` is not an `ApiException`, so catch it separately.

For reads and writes alike, 401/403 leads to one token refresh and one repeat of the request, and 429 is raised at once.

### Using clients as singletons

Even though library offers context manager for using `AuthClient` and `ThermostatClient`, this should only be done during development or in very infrequent usage scenarios.

Both of the clients use `httpx.AsyncClient` as the underlying HTTP communication library, which implements connection pooling and connection reuse. This means doing multiple concurent requests should be done by using the same instance of the `AuthClient` or `ThermostatClient`, which is not possible by using the context manager API since this API will return new instance of the client every time `auth_client` or `thermostat_client` method is called.

To achieve optimal usage, which will utilize connection pooling and connection reuse, both `AuthClient` and `ThermostatClient` should be used by instantiating the clients and providing `httpx.AsyncClient` instance in a constructor. This provided client should be used as singleton, or with some other context management mechanism, with the context wider than one block of code or one inbound request.

Here is an example for usage in Home Assistant.

```python
# When setting up integration with all the devices of one account, instantiate and store the client in a configuration memory store
async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    client = get_async_client(hass)
    token_store = TokenStore(
        entry.data[CONF_CLIENT_ID],
        entry.data[CONF_CLIENT_SECRET],
        token,
        handle_token_update,
    )

    hass.data[DOMAIN][entry.entry_id] = ThermostatClient(client, token_store)
    hass.config_entries.async_setup_platforms(entry, PLATFORMS)

    return True

# When unloading the integration of this same account, read the client and close it manually
async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)

    return unload_ok
```

Similar hooks which represent some kind of application context should be used when integrating this library into a different application (Flask, Django or similar).

## Support development

If this project is useful to you, you can optionally support maintenance of the NG fork with a tip on [Ko-fi](https://ko-fi.com/LEOSCHUMY).

Contributions, testing and bug reports are equally welcome.

## Contributors

Thanks to everyone who develops, tests and documents this NG fork.

<!-- ng-contributors:start -->
<table>
<tr><td align="center"><a href="https://github.com/dwaardenburg"><img src="https://github.com/dwaardenburg.png?size=128" width="60" height="60" alt="dwaardenburg"><br>dwaardenburg</a></td><td align="center"><a href="https://github.com/FabioCamin8"><img src="https://github.com/FabioCamin8.png?size=128" width="60" height="60" alt="FabioCamin8"><br>FabioCamin8</a></td><td align="center"><a href="https://github.com/LeoAlioth"><img src="https://github.com/LeoAlioth.png?size=128" width="60" height="60" alt="LeoAlioth"><br>LeoAlioth</a></td><td align="center"><a href="https://github.com/LEOSCHUMY"><img src="https://github.com/LEOSCHUMY.png?size=128" width="60" height="60" alt="LEOSCHUMY"><br>LEOSCHUMY</a></td></tr>
</table>
<!-- ng-contributors:end -->

GitHub Actions lists authors of merged pull requests in this fork. To credit testers
and other contributors without a pull request, add their GitHub username to
[`.github/contributors.json`](.github/contributors.json).

## Acknowledgements

The original library was created by **Mislav Mandarić**, who retains the original copyright and attribution. This NG fork builds on that work and preserves its MIT license.


This library would not exist if it weren't for previous implementations by the following projects:

* https://github.com/philippelt/netatmo-api-python
* https://github.com/jabesq/netatmo-api-python
* https://github.com/samueldumont/netatmo-api-python
* https://github.com/jabesq/pyatmo
* https://github.com/pjmaenh/pyvaillant

They laid out the foundation by exploring and documenting the APIs.

## Disclaimers

**This is an unofficial, independent community project. It is not affiliated with, authorized, sponsored, or endorsed by Vaillant or Netatmo.** The project is provided without warranties or official support. Changes to either company's APIs, including restrictions on third-party access, may cause some or all features to stop working.
