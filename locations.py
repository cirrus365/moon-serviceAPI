"""Location resolution shared by every endpoint."""
import fcntl
import logging
import math
import os
import tempfile
import time
from functools import lru_cache
from threading import Lock

import pytz
from geopy.exc import GeopyError
from geopy.geocoders import Nominatim
from timezonefinder import TimezoneFinder

logger = logging.getLogger(__name__)
_geocode_lock = Lock()


class LocationError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


@lru_cache(maxsize=1)
def timezone_finder():
    return TimezoneFinder()


@lru_cache(maxsize=512)
def geocode_city(city):
    """Rate-limit requests across workers on this host and cache successes.

    The lock file is shared by workers, not by separate hosts/containers.
    """
    domain = os.environ.get('GEOCODER_DOMAIN', 'nominatim.openstreetmap.org')
    agent = os.environ.get('GEOCODER_USER_AGENT', 'moon-service')
    geolocator = Nominatim(user_agent=agent, domain=domain, timeout=5)
    lock_path = os.path.join(tempfile.gettempdir(), 'moon-service-geocode.lock')
    try:
        with _geocode_lock, open(lock_path, 'a+', encoding='ascii') as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            lock_file.seek(0)
            last = lock_file.read().strip()
            delay = 1.1 - (time.time() - float(last)) if last else 0
            if delay > 0:
                time.sleep(delay)
            # Record even failed requests so retries also observe the limit.
            lock_file.seek(0)
            lock_file.truncate()
            lock_file.write(str(time.time()))
            lock_file.flush()
            location = geolocator.geocode(city)
    except (GeopyError, OSError, ValueError) as exc:
        logger.warning('Geocoding unavailable: %s', exc)
        raise LocationError('Geocoding service unavailable', 503) from exc
    if location is None:
        raise LocationError(f"City '{city}' not found")
    return location.latitude, location.longitude, location.address


def resolve_location_params(args):
    city = args.get('city', '').strip()
    tz_name = args.get('tz')
    if tz_name is not None:
        try:
            pytz.timezone(tz_name)
        except (pytz.UnknownTimeZoneError, AttributeError):
            raise LocationError('Invalid timezone; use an IANA timezone name')

    if city:
        if len(city) > 200:
            raise LocationError('City name is too long')
        lat, lon, description = geocode_city(city)
    else:
        try:
            lat = float(args.get('lat'))
            lon = float(args.get('lon'))
        except (TypeError, ValueError):
            raise LocationError("Missing or invalid location: provide 'city' or 'lat' and 'lon'")
        if not (math.isfinite(lat) and math.isfinite(lon)
                and -90 <= lat <= 90 and -180 <= lon <= 180):
            raise LocationError('Latitude must be -90 to 90 and longitude -180 to 180')
        description = f'{lat:.2f}, {lon:.2f}'

    if tz_name is None:
        tz_name = timezone_finder().timezone_at(lat=lat, lng=lon) or 'UTC'
    return lat, lon, tz_name, description
