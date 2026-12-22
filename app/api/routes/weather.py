from datetime import date
import logging

from fastapi import APIRouter, Query
from fastapi.exceptions import RequestValidationError
from openmeteo_requests.Client import OpenMeteoRequestsError

from app.core.errors.base import AppError
from app.services.external_apis.weather_api import ALL_HOURLY_FIELDS, WeatherAPI

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/weather", tags=["weather"])


@router.get("/forecast")
def get_weather_forecast(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    start_date: date = Query(...),
    end_date: date = Query(...),
    fields: str | None = None,
):
    """
    Fetch hourly weather forecast data for the given coordinates and date range.

    Coordinates must be supplied as **decimal degrees** — not degree/minute/second notation. E.g. -122.4194, 37.7749.
    Dates must use the **YYYY-MM-DD** format (ISO 8601).
    """
    if end_date < start_date:
        raise RequestValidationError(
            errors=[
                {
                    "loc": ("query", "end_date"),
                    "msg": "end_date must not be before start_date",
                    "input": end_date.isoformat(),
                    "type": "value_error",
                }
            ]
        )

    requested = [f.strip() for f in fields.split(",") if f.strip()] if fields else []
    invalid_fields = [f for f in requested if f not in ALL_HOURLY_FIELDS]
    if invalid_fields:
        raise RequestValidationError(
            errors=[
                {
                    "loc": ("query", "fields"),
                    "msg": f"Unsupported field(s): {', '.join(invalid_fields)}",
                    "input": fields,
                    "type": "value_error",
                }
            ]
        )

    weather_api = WeatherAPI()
    try:
        weather_data = weather_api.get_weather(
            latitude,
            longitude,
            start_date.isoformat(),
            end_date.isoformat(),
            hourly_fields=requested,
        )
        return weather_data
    except OpenMeteoRequestsError as e:
        # Open-Meteo failed or was unreachable: the failure is upstream, not ours
        raise AppError(str(e), status_code=502, error_code="WEATHER_FETCH_FAILED")
    except Exception:
        logger.exception("Unexpected error while fetching weather forecast")
        raise AppError(
            "An unexpected error occurred while fetching weather data.",
            status_code=500,
        )