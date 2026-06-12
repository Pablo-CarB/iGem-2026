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
    out: dict[str, Optional[float]] = {}
    for v in SOIL_TEMPERATURE_VARIABLES:
        val = current.get(v)
        try:
            out[v] = float(val) if val is not None else None
        except (TypeError, ValueError):
            out[v] = None
    return out
