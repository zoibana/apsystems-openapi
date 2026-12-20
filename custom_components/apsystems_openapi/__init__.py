"""Cloud polling for APsystems EMA."""
from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.sun import get_astral_event_date
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.dt import now

from .api import APSClient, APSRateLimitError
from .const import (
    API_LIMIT_CODE_MESSAGES, DEFAULT_BASE_URL, DEFAULT_SCAN_INTERVAL, DOMAIN,
    HOURLY_HISTORY_INTERVAL, MAX_SCAN_INTERVAL, MIN_SCAN_INTERVAL, MONTHLY_API_QUOTA,
    PLATFORMS, estimate_monthly_calls, recommended_scan_interval,
)
from .polling import summary_due

_LOGGER = logging.getLogger(__name__)


def _notify_api_limit(hass, err):
    persistent_notification.async_create(
        hass, title="APsystems: API limit",
        message=f"APsystems reported {API_LIMIT_CODE_MESSAGES.get(err.code, err.code)}. "
                "Cached values will be retained. Reduce polling or manual refreshes.",
        notification_id=f"{DOMAIN}_api_limit",
    )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry):
    data = {**entry.data, **entry.options}
    client = APSClient(data["app_id"], data["app_secret"], data["sid"],
                       data.get("base_url", DEFAULT_BASE_URL),
                       async_get_clientsession(hass))
    sunrise_offset = data.get("sunrise_offset", 0)
    sunset_offset = data.get("sunset_offset", 30)
    latitude = hass.config.latitude
    scan_interval = max(MIN_SCAN_INTERVAL, min(MAX_SCAN_INTERVAL,
                        int(data.get("scan_interval", DEFAULT_SCAN_INTERVAL))))
    cache = {
        "summary": None, "summary_date": None, "hourly": None, "hourly_date": None,
        "date": None, "solar_active": False, "inverters": [],
        "inverter_energy": {}, "inverter_energy_date": None,
    }
    last_summary = None
    final_date = None
    last_history = None
    discovered = False

    def solar_window(current):
        sunrise = get_astral_event_date(hass, "sunrise", current.date())
        sunset = get_astral_event_date(hass, "sunset", current.date())
        # Fall back to an extended window when astronomical events are unavailable.
        start = (sunrise + timedelta(minutes=sunrise_offset) if sunrise
                 else current.replace(hour=0, minute=0, second=0, microsecond=0))
        end = (sunset + timedelta(minutes=sunset_offset) if sunset
               else current.replace(hour=23, minute=59, second=59))
        return start <= current <= end, current > end

    async def refresh_inverter_list():
        nonlocal discovered, scan_interval
        response = await client.get_inverters()
        if response.get("code") != 0 or not isinstance(response.get("data"), list):
            raise UpdateFailed(f"APsystems inverter discovery failed: code {response.get('code')}")
        # The SID-scoped API only returns the user's assigned inverters. Never
        # query an ECU directly: in shared installations that could include neighbors.
        inverters = []
        seen = set()
        for ecu in response["data"]:
            for inverter in ecu.get("inverter", []):
                uid = inverter.get("uid")
                if not uid or uid in seen:
                    continue
                seen.add(uid)
                inverters.append({"uid": uid, "type": inverter.get("type"),
                                  "eid": ecu.get("eid")})
        cache["inverters"] = inverters
        discovered = True
        if data.get("auto_scan_interval", True):
            scan_interval = recommended_scan_interval(
                latitude, len(inverters), sunrise_offset_min=sunrise_offset,
                sunset_offset_min=sunset_offset)
            coordinator.update_interval = timedelta(seconds=scan_interval)
        estimate = estimate_monthly_calls(
            scan_interval, latitude, len(inverters), sunrise_offset_min=sunrise_offset,
            sunset_offset_min=sunset_offset)
        _LOGGER.info("APsystems interval %s seconds; estimated %s/%s calls per month",
                     scan_interval, estimate, MONTHLY_API_QUOTA)
        if estimate > MONTHLY_API_QUOTA:
            _LOGGER.warning("Estimated API usage exceeds monthly allowance; increase interval")
        return inverters

    async def refresh_inverter_energy():
        date_str = now().date().isoformat()
        energy = {}
        for inverter in cache["inverters"]:
            uid = inverter["uid"]
            try:
                response = await client.get_inverter_energy(uid, date_str, energy_level="minutely")
                if response.get("code") == 0 and isinstance(response.get("data"), dict):
                    energy[uid] = response["data"]
                else:
                    _LOGGER.debug("No inverter telemetry: code %s", response.get("code"))
            except APSRateLimitError:
                raise
            except Exception:
                _LOGGER.warning("Could not retrieve inverter telemetry")
        # Only mix values from the same day. Preserve last valid snapshot if
        # the API returns no telemetry (e.g. at night).
        if energy:
            existing = (cache["inverter_energy"] if cache["inverter_energy_date"] == date_str else {})
            cache["inverter_energy"] = {**existing, **energy}
            cache["inverter_energy_date"] = date_str
        return energy

    async def _async_update():
        nonlocal last_summary, last_history, final_date
        current = now()
        date_str = current.date().isoformat()
        active, finished = solar_window(current)
        cache.update(date=date_str, solar_active=active)
        final_due = finished and final_date != current.date()
        try:
            if not summary_due(current, active, finished, last_summary, final_date):
                return dict(cache)

            # Prioritize the lifetime counter; this is the Energy Dashboard input.
            response = await client.get_system_summary()
            if response.get("code") != 0 or not isinstance(response.get("data"), dict):
                raise UpdateFailed(f"APsystems summary failed: code {response.get('code')}")
            cache.update(summary=response, summary_date=date_str)
            last_summary = current
            persistent_notification.async_dismiss(hass, f"{DOMAIN}_api_limit")

            if not discovered:
                try:
                    await refresh_inverter_list()
                except APSRateLimitError:
                    raise
                except Exception:
                    _LOGGER.warning("Inverter discovery failed; system energy remains available")

            # Hourly history is an optional attribute, not the lifetime sensor
            # input. Refresh at most every four hours and after sunset.
            history_due = (last_history is None or
                           (current - last_history).total_seconds() >= HOURLY_HISTORY_INTERVAL
                           or final_due)
            if history_due:
                last_history = current  # throttle even for a failed history request
                try:
                    hourly = await client.get_system_energy_hourly(date_str)
                    if hourly.get("code") == 0 and isinstance(hourly.get("data"), list):
                        cache.update(hourly=hourly, hourly_date=date_str)
                except APSRateLimitError:
                    raise
                except Exception:
                    _LOGGER.warning("Could not retrieve hourly history")

            # Fetch the daily inverter snapshot at/after noon, including on an
            # evening install. The manual button can request a newer snapshot.
            if current.hour >= 12 and cache.get("inverter_attempt_date") != date_str:
                cache["inverter_attempt_date"] = date_str
                await refresh_inverter_energy()
            if final_due:
                final_date = current.date()
            return dict(cache)
        except APSRateLimitError as exc:
            _notify_api_limit(hass, exc)
            if cache["summary"] is not None:
                return dict(cache)
            raise UpdateFailed(str(exc)) from exc
        except Exception as exc:
            raise UpdateFailed(str(exc)) from exc

    coordinator = DataUpdateCoordinator(
        hass, _LOGGER, name=f"{DOMAIN}_coordinator", update_method=_async_update,
        update_interval=timedelta(seconds=scan_interval),
    )
    await coordinator.async_config_entry_first_refresh()

    async def manual_scan():
        try:
            await refresh_inverter_list()
        except APSRateLimitError as exc:
            _notify_api_limit(hass, exc)
            raise
        # Reload to instantiate sensors for newly discovered devices.
        await hass.config_entries.async_reload(entry.entry_id)

    async def manual_energy():
        try:
            await refresh_inverter_energy()
        except APSRateLimitError as exc:
            _notify_api_limit(hass, exc)
            raise
        coordinator.async_set_updated_data(dict(cache))

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "client": client, "coordinator": coordinator,
        "refresh_inverter_list": manual_scan,
        "refresh_inverter_energy": manual_energy,
    }
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry):
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unloaded


async def async_remove_config_entry_device(hass, entry, device: dr.DeviceEntry):
    store = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if not store:
        return False
    live = {entry.data["sid"]}
    live.update(i["uid"] for i in store["coordinator"].data.get("inverters", []))
    return all(domain != DOMAIN or identifier not in live
               for domain, identifier in device.identifiers)
