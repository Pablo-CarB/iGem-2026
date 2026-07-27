"""open-meteo api client. minimal wrapper around the forecast endpoint;
designed so that adding more variables later is one line.
"""

from __future__ import annotations

from typing import Optional, Sequence

import requests


OPENMETEO_FORECAST_URL: str = "https://api.open-meteo.com/v1/forecast"


SOIL_TEMPERATURE_VARIABLES: tuple[str, ...] = (
    "soil_temperature_0cm",
    "soil_temperature_6cm",
    "soil_temperature_18cm",
    "soil_temperature_54cm",
)

CURRENT_WEATHER_VARIABLES: tuple[str, ...] = (
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "weather_code",
    "cloud_cover",
    "wind_speed_10m",
    "wind_direction_10m",
    "surface_pressure",
    "soil_moisture_0_to_1cm",
    "soil_moisture_1_to_3cm",
    "soil_moisture_3_to_9cm",
    "soil_moisture_9_to_27cm",
    "soil_moisture_27_to_81cm",
)

DAILY_HISTORY_VARIABLES: tuple[str, ...] = (
    "temperature_2m_max",
    "temperature_2m_min",
    "temperature_2m_mean",
    "precipitation_sum",
    "et0_fao_evapotranspiration",
)

# WMO weather interpretation codes, per open-meteo's docs. Collapsed to the
# common buckets; exact codes within a bucket differ mainly by intensity.
WEATHER_CODE_LABELS: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snow fall",
    73: "Moderate snow fall",
    75: "Heavy snow fall",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


def _coerce_floats(
    current: dict,
    variables: Sequence[str],
) -> dict[str, Optional[float]]:
    """coerce the requested variables from a raw open-meteo dict to floats,
    mapping missing/unparseable values to None."""
    out: dict[str, Optional[float]] = {}
    for v in variables:
        val = current.get(v)
        try:
            out[v] = float(val) if val is not None else None
        except (TypeError, ValueError):
            out[v] = None
    return out


def fetch_current(
    lat: float,
    lon: float,
    variables: Sequence[str],
    timezone: str = "auto",
    timeout: int = 15,
) -> dict:
    """fetch current values for the given open-meteo variables at (lat, lon).

    returns the raw 'current' object from open-meteo's response, mapping
    each requested variable to its value (or missing if open-meteo didn't
    return it).
    """
    if not variables:
        return {}
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": ",".join(variables),
        "timezone": timezone,
    }
    r = requests.get(OPENMETEO_FORECAST_URL, params=params, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    return data.get("current") or {}


def fetch_soil_temperature(
    lat: float,
    lon: float,
    timeout: int = 15,
) -> dict[str, Optional[float]]:
    """current soil temperature in degrees celsius at open-meteo's standard
    depths (0, 6, 18, 54 cm). returns {variable_name: temp_or_None}.
    """
    current = fetch_current(lat, lon, SOIL_TEMPERATURE_VARIABLES,
                              timeout=timeout)
    return _coerce_floats(current, SOIL_TEMPERATURE_VARIABLES)


def fetch_current_weather(
    lat: float,
    lon: float,
    timeout: int = 15,
) -> dict[str, Optional[float]]:
    """current atmospheric conditions and land-surface soil moisture at
    (lat, lon). returns {variable_name: value_or_None}; weather_code is a
    WMO code, look it up in WEATHER_CODE_LABELS for a human label.
    """
    current = fetch_current(lat, lon, CURRENT_WEATHER_VARIABLES,
                              timeout=timeout)
    return _coerce_floats(current, CURRENT_WEATHER_VARIABLES)


def fetch_daily(
    lat: float,
    lon: float,
    variables: Sequence[str],
    past_days: int = 14,
    forecast_days: int = 1,
    timezone: str = "auto",
    timeout: int = 15,
) -> dict:
    """fetch daily aggregates for the given open-meteo variables at
    (lat, lon), covering the last `past_days` days (open-meteo supports up
    to 92) plus `forecast_days` days ahead, all off the forecast endpoint
    (no separate archive API call needed for recent history).

    returns the raw 'daily' object: a 'time' list of ISO dates plus one
    parallel list per requested variable.
    """
    if not variables:
        return {}
    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": ",".join(variables),
        "past_days": past_days,
        "forecast_days": forecast_days,
        "timezone": timezone,
    }
    r = requests.get(OPENMETEO_FORECAST_URL, params=params, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    return data.get("daily") or {}


def fetch_recent_history(
    lat: float,
    lon: float,
    past_days: int = 14,
    timeout: int = 15,
) -> dict:
    """trailing daily temperature/precipitation/ET0 history for the last
    `past_days` days at (lat, lon). returns the raw 'daily' dict (a 'time'
    list of ISO dates plus one parallel list per DAILY_HISTORY_VARIABLES
    entry).
    """
    return fetch_daily(lat, lon, DAILY_HISTORY_VARIABLES,
                        past_days=past_days, forecast_days=1,
                        timeout=timeout)
