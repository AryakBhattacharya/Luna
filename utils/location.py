import httpx


_cached_location = None


def get_current_location() -> dict:
    """
    Detects approximate city, region, country, and timezone via IP geolocation
    (cached per session). Returns empty dict on failure.
    """
    global _cached_location
    if _cached_location is not None:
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
            return _cached_location
    except Exception:
        pass

    _cached_location = {}
    return _cached_location
