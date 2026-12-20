"""Integration constants and conservative API quota estimates."""
import math

DOMAIN = "apsystems_openapi"
DEFAULT_BASE_URL = "https://api.apsystemsema.com:9282"
PLATFORMS = ["sensor", "button"]
DEFAULT_SCAN_INTERVAL = 3600
MIN_SCAN_INTERVAL = 3600
MAX_SCAN_INTERVAL = 7200
SCAN_INTERVAL_STEP = 300
HOURLY_HISTORY_INTERVAL = 4 * 3600
MONTHLY_API_QUOTA = 1000
API_QUOTA_SAFETY = 0.85
DAYS_PER_MONTH = 31

API_LIMIT_CODES = {2005, 7001, 7002, 7003}
API_LIMIT_CODE_MESSAGES = {
    2005: "monthly account access limit exceeded",
    7001: "server access limit exceeded",
    7002: "too many requests, please retry later",
    7003: "the system is busy, please retry later",
}


def max_daylight_hours(latitude: float) -> float:
    """Longest astronomical day at the given latitude in either hemisphere."""
    decl = math.radians(23.44)
    lat = math.radians(abs(latitude))
    cos_h = -math.tan(lat) * math.tan(decl)
    return 2 * math.degrees(math.acos(max(-1.0, min(1.0, cos_h)))) / 15


def _window_hours(latitude, sunrise_offset_min, sunset_offset_min):
    return min(24, max(0, max_daylight_hours(latitude)
                       - sunrise_offset_min / 60 + sunset_offset_min / 60))


def estimate_monthly_calls(
    interval_s: int, latitude: float, num_inverters: int,
    num_ecus: int = 1, sunrise_offset_min: int = 0,
    sunset_offset_min: int = 30,
) -> int:
    """Conservative estimate: regular summary, periodic history, daily final
    snapshot and one telemetry request per inverter. No ECU-level calls.
    One extra discovery allowance per day accounts for ordinary restarts.
    """
    window = _window_hours(latitude, sunrise_offset_min, sunset_offset_min)
    summary = math.ceil(window * 3600 / interval_s) + 1
    history = math.ceil(window * 3600 / HOURLY_HISTORY_INTERVAL) + 1
    return DAYS_PER_MONTH * (summary + history + num_inverters + 1)


def recommended_scan_interval(
    latitude: float, num_inverters: int, num_ecus: int = 1,
    sunrise_offset_min: int = 0, sunset_offset_min: int = 30,
    quota: int = MONTHLY_API_QUOTA, safety: float = API_QUOTA_SAFETY,
) -> int:
    """Return shortest hourly-or-slower interval within the target budget."""
    for interval in range(MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL + 1, SCAN_INTERVAL_STEP):
        if estimate_monthly_calls(interval, latitude, num_inverters, num_ecus,
                                  sunrise_offset_min, sunset_offset_min) <= quota * safety:
            return interval
    return MAX_SCAN_INTERVAL
