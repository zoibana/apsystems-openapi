# APsystems OpenAPI for Home Assistant

Community integration for reading solar generation from APsystems EMA's official OpenAPI.
This fork of [emlynmac/apsystems-openapi](https://github.com/emlynmac/apsystems-openapi)
(which itself originated from [the earlier OpenAPI integration](https://blackhole.nmrc.org/solar/apsystems-openapi))
adds Marketplace packaging, four-channel QS2 telemetry and more frequent system energy polling.
The original GPL-3.0 license and history are retained.

**Status:** experimental; the API contract, Marketplace manifest and offline regression tests against Home Assistant 2026.11 have been checked,
but compatibility with an actual QS2/shared ECU account must be verified after installation.

## Installation (Home Assistant 2026.11+)

1. Back up Home Assistant.
2. Open **Settings → Marketplace → Add from link**.
3. Enter `https://github.com/zoibana/apsystems-openapi`. If asked for the type, select **Integration**.
4. Connect GitHub if prompted and install APsystems OpenAPI.
5. Restart Home Assistant if requested.
6. In **Settings → Devices & Services → Add integration**, select **APsystems OpenAPI**.

Alternatively, copy `custom_components/apsystems_openapi` into HA's configuration
directory under `custom_components/` and restart HA.

In the configuration form use the App ID, App Secret and System ID (SID) from
your own EMA account (Settings → OpenAPI Service → Developer Authorization).
Keep the default API base URL `https://api.apsystemsema.com:9282` and automatic
poll interval enabled. Never publish your credentials or send them in an issue.
Credentials are stored in the local HA configuration, not this repository.

## Energy dashboard

Use the **Total Energy** (kWh) entity under **Settings → Dashboards → Energy →
Solar production**. The integration uses the official SID-scoped lifetime
counter (state class `total_increasing`), not an integration of instantaneous
power. It retains the previous value if EMA returns a missing, invalid or
decreasing counter. If a genuine meter reset occurs, remove/recreate the entry
and review the historical statistics before relying on its readings.

**Today Energy** is useful on a dashboard card but is not the recommended
source for the Energy dashboard. Don't add individual inverter telemetry
as a second source of generation; that would double-count generation.

The Energy Dashboard attributes increments to the time Home Assistant receives
them. This integration does not import historical EMA statistics or guarantee
that the time recorded for each increment is the exact generation hour.
Delayed data from EMA can shift increments.

## Polling and monthly LV0 quota

The default configuration polls the system summary during daylight approximately
once per hour (or less often for larger installations), and once after the
configured sunset grace period. A startup summary is also retrieved, including
at night. Optional hourly history is refreshed about every four hours and at
the end of the solar window; per-inverter telemetry is fetched once daily after
noon. The manual refresh buttons can request newer telemetry.
The hourly series is an attribute, not the source of the lifetime sensor.

The automatic estimate uses the maximum daylight length, the number of
inverters, the configured solar offsets and a 15% safety margin. For one
inverter in Amsterdam at the default offsets, the estimate is 837 calls in a
31-day summer month. This is **an estimate**, not a hard cap: restarts, manual
refreshes, other API clients, and retries can add requests. If the estimated
budget exceeds 1000, increase the interval or obtain a suitable API plan.
A rate-limit response pauses further requests in the current client for an hour
(or 24 hours for the monthly quota), keeping the last available data.

## QS2 and shared ECU installations

The integration queries the system by SID and discovers the inverters belonging
to that SID. It does not access the local ECU or query the shared ECU for
neighboring installations. Confirm after setup that only your own inverter
is discovered, and compare its system lifetime total and the daily increment
against EMA before adding the energy sensor.

QS2/QS/QT quad models expose power (W), voltage (V) and current (A) for all
four DC inputs using the documented `dc_p1–4`, `dc_v1–4`, `dc_i1–4` fields;
two-input inverter models retain their original entities. Unsupported/missing
telemetry stays unknown rather than being fabricated. Inverter AC power uses
the documented `ac_p` field (with a fallback for older `ac_p1` payloads).
Telemetry is a dated snapshot, not live power. It is not suitable for
real-time battery control or zero-export automation.

## Tests

```sh
python -m unittest discover -s tests -v
python apsystems_test_apps/test_json_mimetype.py  # requires aiohttp
python -m compileall -q custom_components
```

See [API_REFERENCE.md](API_REFERENCE.md) for the documented endpoints and
response fields. This is not an official APsystems or Home Assistant integration.
