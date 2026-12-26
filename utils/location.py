import httpx

from utils.cache_manager import get_cache
from utils.logger import get_logger

_log = get_logger("location")
_cached_location = None
_LOCATION_TTL_SECONDS = 6 * 3600


def get_current_location() -> dict:
    """
    Detects approximate city, region, country, and timezone via IP geolocation
    (cached in memory and on disk for 6 hours). Returns empty dict on failure.
    """
    global _cached_location
    if _cached_location is not None:
        return _cached_location

    cache = get_cache()
    disk_hit = cache.get("location", "current")
    if isinstance(disk_hit, dict) and disk_hit:
        _cached_location = disk_hit
        return _cached_location

    try:
        resp = httpx.get("http://ip-api.com/json/", timeout=4)
        data = resp.json()
        if data.get("status") == "success":
            _cached_location = {
                "city": data.get("city", ""),
                "region": data.get("regionName", ""),
                "country": data.get("country", ""),
                "timezone": data.get("timezone", ""),
            }
            cache.set("location", "current", _cached_location, ttl_seconds=_LOCATION_TTL_SECONDS)
            return _cached_location
    except Exception as exc:
        _log.warning("IP geolocation lookup failed: %s", exc)

    _cached_location = {}
    return _cached_location
