from __future__ import annotations
from datetime import date as dt_date, datetime as dt_datetime
from homeassistant.components.sensor import SensorEntity, SensorDeviceClass
from homeassistant.components.sensor.const import SensorStateClass
from homeassistant.const import (
    UnitOfEnergy,
    UnitOfPower,
    UnitOfElectricPotential,
    UnitOfElectricCurrent,
    UnitOfTemperature,
    UnitOfFrequency,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.typing import StateType
from homeassistant.util.dt import now as dt_now
import logging

from .const import DOMAIN
from .polling import ac_power_series, dc_channels, last_number, lifetime_value, numeric

_LOGGER = logging.getLogger(__name__)

async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback):
    store = hass.data[DOMAIN][entry.entry_id]
    coordinator = store["coordinator"]
    sid = entry.data["sid"]

    entities = [
        APSLifetimeEnergySensor(coordinator, sid),
        APSTodayEnergySensor(coordinator, sid),
    ]

    # Create per-inverter sensors from discovered inverter list
    for inv in coordinator.data.get("inverters", []):
        entities.append(APSInverterPowerSensor(coordinator, sid, inv))
        for channel in dc_channels(inv.get("type")):
            entities.extend([
                APSInverterDCSensor(coordinator, sid, inv, channel, "power"),
                APSInverterDCSensor(coordinator, sid, inv, channel, "voltage"),
                APSInverterDCSensor(coordinator, sid, inv, channel, "current"),
            ])
        entities.append(APSInverterACVoltageSensor(coordinator, sid, inv))
        entities.append(APSInverterFrequencySensor(coordinator, sid, inv))
        entities.append(APSInverterTemperatureSensor(coordinator, sid, inv))

    async_add_entities(entities)

class APSBaseEntity(CoordinatorEntity, SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, sid: str, name_suffix: str):
        super().__init__(coordinator)
        self._sid = sid
        self._attr_unique_id = f"{sid}_{name_suffix}"

    @property
    def device_info(self):
        # Ensures a device tile appears in the UI
        return {
            "identifiers": {(DOMAIN, self._sid)},
            "manufacturer": "APsystems",
            "name": f"APsystems {self._sid}",
        }

class APSLifetimeEnergySensor(APSBaseEntity, RestoreEntity):
    """Monotonic lifetime kWh for Energy dashboard."""

    _attr_name = "Total Energy"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR

    def __init__(self, coordinator, sid: str):
        super().__init__(coordinator, sid, "total_energy")
        self._last_valid_value: float | None = None

    async def async_added_to_hass(self) -> None:
        """Restore last known value on HA restart."""
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is not None:
            self._last_valid_value = lifetime_value(None, last_state.state)

    @property
    def native_value(self) -> StateType:
        summary = self.coordinator.data.get("summary") or {}
        if summary.get("code") == 0:
            self._last_valid_value = lifetime_value(
                self._last_valid_value, (summary.get("data") or {}).get("lifetime"))
        return self._last_valid_value

    @property
    def extra_state_attributes(self):
        summary = (self.coordinator.data.get("summary") or {}).get("data") or {}
        hourly = self.coordinator.data.get("hourly", {}) or {}
        solar_active = self.coordinator.data.get("solar_active", True)

        return {
            "today_kwh": _safe_float(summary.get("today")),
            "month_kwh": _safe_float(summary.get("month")),
            "year_kwh": _safe_float(summary.get("year")),
            "hourly_kwh": hourly.get("data"),
            "hourly_date": self.coordinator.data.get("hourly_date"),
            "source": "APsystems OpenAPI",
            "solar_hours_active": solar_active,
            "status": "Solar hours" if solar_active else "Night hours (cached data)"
        }

class APSTodayEnergySensor(APSBaseEntity, RestoreEntity):
    """Non-monotonic daily energy (kWh); resets each day at midnight."""

    _attr_name = "Today Energy"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR

    def __init__(self, coordinator, sid: str):
        super().__init__(coordinator, sid, "today_energy")
        self._last_valid_value: float | None = None
        self._last_date: str | None = None

    async def async_added_to_hass(self) -> None:
        """Restore last known value on HA restart."""
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is not None:
            try:
                self._last_valid_value = float(last_state.state)
            except (TypeError, ValueError):
                pass
            if last_state.attributes:
                self._last_date = last_state.attributes.get("data_date", last_state.attributes.get("hourly_date"))

    @property
    def last_reset(self) -> dt_datetime | None:
        """Return start of today as the last reset point."""
        local = dt_now()
        return local.replace(hour=0, minute=0, second=0, microsecond=0)

    @property
    def native_value(self) -> StateType:
        today = dt_now().date().isoformat()

        # Reset at midnight when the real date moves past our cached date
        if self._last_date and self._last_date != today:
            self._last_valid_value = 0.0
            self._last_date = today

        # Always prefer the current day's official summary, which is polled
        # more frequently than the optional hourly history.
        if self.coordinator.data.get("summary_date") == today:
            summary = self.coordinator.data.get("summary") or {}
            value = numeric((summary.get("data") or {}).get("today"))
            if summary.get("code") == 0 and value is not None and value >= 0:
                self._last_valid_value = value
                self._last_date = today
                return value
        if self._last_date is None:
            self._last_date = today
        return self._last_valid_value if self._last_valid_value is not None else 0.0

    @property
    def extra_state_attributes(self):
        hourly = self.coordinator.data.get("hourly", {}) or {}
        solar_active = self.coordinator.data.get("solar_active", True)

        return {
            "hourly_kwh": hourly.get("data"),
            "hourly_date": self.coordinator.data.get("hourly_date"),
            "data_date": self._last_date,
            "solar_hours_active": solar_active,
            "status": "Solar hours" if solar_active else "Night hours (cached data)"
        }

def _safe_float(v):
    try:
        return float(v)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Per-inverter power sensor
# ---------------------------------------------------------------------------

class APSInverterPowerSensor(APSBaseEntity):
    """AC output power of a single micro-inverter (latest reading)."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coordinator, sid: str, inverter_info: dict):
        self._uid = inverter_info["uid"]
        self._inv_type = inverter_info.get("type", "Unknown")
        self._eid = inverter_info.get("eid", "")
        super().__init__(coordinator, sid, f"inverter_{self._uid}_power")
        self._attr_name = "Power"

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self._uid)},
            "manufacturer": "APsystems",
            "name": f"Inverter {self._uid}",
            "model": self._inv_type,
            "via_device": (DOMAIN, self._sid),
        }

    # -- helpers --

    @staticmethod
    def _peak(series):
        vals = [n for x in series or [] if (n := numeric(x)) is not None]
        return round(max(vals), 1) if vals else None

    # -- HA properties --

    @property
    def native_value(self) -> StateType:
        energy = self.coordinator.data.get("inverter_energy", {}).get(self._uid, {})
        return last_number(ac_power_series(energy))

    @property
    def extra_state_attributes(self):
        energy = self.coordinator.data.get("inverter_energy", {}).get(self._uid, {})

        ac_p = ac_power_series(energy)
        attrs = {
            "inverter_uid": self._uid,
            "inverter_type": self._inv_type,
            "ecu_id": self._eid,
            "ac_power_peak_w": self._peak(ac_p),
            "hourly_ac_power": ac_p,
            "hourly_times": energy.get("t", []),
            "data_date": self.coordinator.data.get("inverter_energy_date"),
        }
        for channel in dc_channels(self._inv_type):
            series = energy.get(f"dc_p{channel}", [])
            attrs[f"dc_channel{channel}_power_w"] = last_number(series)
            attrs[f"dc_channel{channel}_peak_w"] = self._peak(series)
            attrs[f"hourly_dc_p{channel}"] = series
        return attrs


# ---------------------------------------------------------------------------
# Per-inverter base for single-field sensors
# ---------------------------------------------------------------------------

class _APSInverterFieldSensor(APSBaseEntity):
    """Base for inverter sensors that read a single minutely field."""

    _field_key: str = ""  # API data key, e.g. "dc_v1"

    def __init__(self, coordinator, sid: str, inverter_info: dict, suffix: str, name: str):
        self._uid = inverter_info["uid"]
        self._inv_type = inverter_info.get("type", "Unknown")
        self._eid = inverter_info.get("eid", "")
        super().__init__(coordinator, sid, f"inverter_{self._uid}_{suffix}")
        self._attr_name = name

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self._uid)},
            "manufacturer": "APsystems",
            "name": f"Inverter {self._uid}",
            "model": self._inv_type,
            "via_device": (DOMAIN, self._sid),
        }

    @property
    def native_value(self) -> StateType:
        energy = self.coordinator.data.get("inverter_energy", {}).get(self._uid, {})
        series = energy.get(self._field_key, [])
        return last_number(series)

    @property
    def extra_state_attributes(self):
        return {"data_date": self.coordinator.data.get("inverter_energy_date")}


class APSInverterDCSensor(_APSInverterFieldSensor):
    """Power, voltage or current for one independently monitored PV input."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, sid, inv, channel, kind):
        field, device_class, unit = {
            "power": ("p", SensorDeviceClass.POWER, UnitOfPower.WATT),
            "voltage": ("v", SensorDeviceClass.VOLTAGE, UnitOfElectricPotential.VOLT),
            "current": ("i", SensorDeviceClass.CURRENT, UnitOfElectricCurrent.AMPERE),
        }[kind]
        self._field_key = f"dc_{field}{channel}"
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        super().__init__(coordinator, sid, inv, f"dc_{kind}_ch{channel}",
                         f"DC {kind.title()} Ch{channel}")


class APSInverterACVoltageSensor(_APSInverterFieldSensor):
    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
    _field_key = "ac_v1"

    def __init__(self, coordinator, sid, inv):
        super().__init__(coordinator, sid, inv, "ac_voltage", "AC Voltage")


class APSInverterFrequencySensor(_APSInverterFieldSensor):
    _attr_device_class = SensorDeviceClass.FREQUENCY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfFrequency.HERTZ
    _field_key = "ac_f"

    def __init__(self, coordinator, sid, inv):
        super().__init__(coordinator, sid, inv, "frequency", "Frequency")


class APSInverterTemperatureSensor(_APSInverterFieldSensor):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _field_key = "ac_t"

    def __init__(self, coordinator, sid, inv):
        super().__init__(coordinator, sid, inv, "temperature", "Temperature")
