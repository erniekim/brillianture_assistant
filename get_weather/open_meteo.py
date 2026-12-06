"""
Get Weather Tool
Weather lookup tool callable by the LLM
- Primary: wttr.in (free, no API key required)
- Fallback: Open-Meteo (free, no API key required)
"""

import sys
from .open_meteo import OpenMeteoProvider
from .wttr import WttrProvider

wttr_provider = WttrProvider()
open_meteo_provider = OpenMeteoProvider()


def get_weather(city: str = "Seoul") -> dict:
    """
    Look up the current weather for the specified city.
    Tries wttr.in first, and falls back to Open-Meteo on failure.

    Args:
        city: Name of the city to look up (e.g. "Seoul", "Tokyo", "New York")

    Returns:
        Weather info dictionary:
        {
            "city": str,
            "temperature": str,
            "feels_like": str,
            "humidity": str,
            "wind": str,
            "condition": str,
            "source": str,   # "wttr" or "open_meteo"
            "raw": str
        }
    """
    # Step 1: Try Open-Meteo
    weather = open_meteo_provider.get_weather(city)
    if "error" not in weather:
        weather["source"] = "open_meteo"
        return weather
    
    # Step 2: Fallback: Try wttr.in
    open_meteo_error = weather.get("error", "Unknown error")
    weather = wttr_provider.get_weather(city)
    if "error" not in weather:
        weather["source"] = "wttr"
        return weather

    # Step 3: Both failed
    weather["source"] = "none"
    weather["open_meteo_error"] = open_meteo_error
    return weather

def get_weekly_weather(city: str = "Seoul") -> dict:
    """
    Look up weather info for the specified city.
    Can choose current weather (current) or weekly forecast (weekly).
    Tries wttr.in first; uses Open-Meteo on failure or when a weekly forecast is requested.

    Args:
        city: Name of the city to look up (e.g. "Seoul", "Tokyo", "New York")
        forecast_type: Lookup type ("current" or "weekly")

    Returns:
        Weather info dictionary:
        {
            "city": str,
            "temperature": str, (current only)
            "condition": str,
            "forecast": list, (weekly only: [{date, max_temp, min_temp, condition, precipitation}, ...])
            "source": str,
            "message": str (status message)
        }
    """
    # 1. For weekly forecast requests, use Open-Meteo directly (more accurate time-series data)
    # Step 1: Try Open-Meteo
    weather = open_meteo_provider.get_weekly_forecast(city)
    if "error" not in weather:
        weather["source"] = "open_meteo"
        return weather
    
    # Step 2: Fallback: Try wttr.in
    open_meteo_error = weather.get("error", "Unknown error")
    weather = wttr_provider.get_weather(city)
    if "error" not in weather:
        weather["source"] = "wttr"
        return weather

    # Step 3: Both failed
    weather["source"] = "none"
    weather["open_meteo_error"] = open_meteo_error
    return weather
"""
filePath">
/Users/younghokim/brillianture_assistant_for_release/get_weather/get_weather.py