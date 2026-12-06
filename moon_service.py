# moon_service.py
from flask import Flask, request, jsonify, Response, g
from skyfield.api import load, load_file, wgs84
from skyfield import almanac, eclipselib
from skyfield.searchlib import find_maxima, find_minima
from datetime import datetime, timedelta, timezone
import pytz
from feedgen.feed import FeedGenerator
from zoneinfo import ZoneInfo
from locations import LocationError, resolve_location_params
from response_cache import ResponseCache
import logging
import hmac
import os
import sys
from pathlib import Path

# Configure logging for production
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stdout
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
response_cache = ResponseCache()

if os.environ.get('RAPIDAPI_AUTH_REQUIRED', '').lower() in ('1', 'true', 'yes') and not os.environ.get('RAPIDAPI_PROXY_SECRET'):
    raise RuntimeError('RAPIDAPI_AUTH_REQUIRED requires RAPIDAPI_PROXY_SECRET')


@app.before_request
def authenticate_and_check_cache():
    if request.path == '/health':
        return None
    secret = os.environ.get('RAPIDAPI_PROXY_SECRET', '')
    if secret and not hmac.compare_digest(
            secret.encode(), request.headers.get('X-RapidAPI-Proxy-Secret', '').encode()):
        return jsonify({'error': 'Forbidden'}), 403
    return response_cache.lookup()


@app.after_request
def cache_response(response):
    response = response_cache.store(response, local_day_bounds)
    if request.path.startswith('/api/v1/'):
        # CORS headers are applied after cache lookup/store, so one origin's
        # headers are never reused for a different origin on a cache hit.
        response.vary.add('Origin')
        allowed_origins = {
            origin.strip() for origin in os.environ.get(
                'CORS_ALLOWED_ORIGINS', 'https://cirrus365.github.io').split(',')
            if origin.strip()
        }
        origin = request.headers.get('Origin')
        if origin in allowed_origins:
            response.headers['Access-Control-Allow-Origin'] = origin
            if request.method == 'OPTIONS':
                response.headers['Access-Control-Allow-Methods'] = 'GET, HEAD, OPTIONS'
    return response

# Configure Flask to handle proxy headers for HTTPS
app.config['PREFERRED_URL_SCHEME'] = 'https'

# Initialize ephemeris and timescale
logger.info("Loading ephemeris data...")
ephemeris_path = os.environ.get('EPHEMERIS_PATH', str(Path(__file__).resolve().parent / 'de421.bsp'))
eph = load_file(ephemeris_path)
earth = eph['earth']
moon = eph['moon']
sun = eph['sun']
ts = load.timescale()
logger.info("Ephemeris data loaded successfully")

def get_moon_distance(t):
    """Geometric centre-to-centre distance at the same instant, in km."""
    return (moon - earth).at(t).distance().km

def find_moon_apsis(start_time, end_time, find_perigee=True):
    """Find the next perigee or apogee within the given time range."""
    def distance(t):
        return get_moon_distance(t)

    distance.step_days = 2.0
    search = find_minima if find_perigee else find_maxima
    # Padding lets the search bracket extrema close to either boundary.
    times, distances = search(ts.utc(start_time - timedelta(days=3)),
                              ts.utc(end_time + timedelta(days=3)), distance)
    for event_time, event_distance in zip(times, distances):
        dt = event_time.utc_datetime()
        if start_time <= dt <= end_time:
            return dt, float(event_distance)
    return None, None

def is_supermoon(t, phase_data):
    """
    Determine if the current moon qualifies as a supermoon.
    This API uses >= 98% illumination and a distance below 360,000 km.
    """
    # Check if it's near a full moon (within 98% illumination)
    if phase_data['illumination'] < 98:
        return False, None
    
    # Get current distance
    current_distance = get_moon_distance(t)
    
    # Typical perigee is around 356,500 km, apogee around 406,700 km
    # Supermoon threshold is typically < 360,000 km
    supermoon_threshold = 360000
    
    if current_distance < supermoon_threshold:
        return True, current_distance
    
    return False, current_distance

def find_lunar_eclipses(start_time, end_time, observer_location=None):
    """Find lunar eclipses in the given time range."""
    t0 = ts.utc(start_time)
    t1 = ts.utc(end_time)
    
    # Find lunar eclipses
    t, y, details = eclipselib.lunar_eclipses(t0, t1, eph)
    
    eclipses = []
    for time, eclipse_type in zip(t, y):
        eclipse_datetime = time.utc_datetime().replace(tzinfo=timezone.utc)
        
        # Determine eclipse type
        if eclipse_type == 0:
            type_name = "Penumbral"
        elif eclipse_type == 1:
            type_name = "Partial"
        else:
            type_name = "Total"
        
        # Check visibility from observer location if provided
        visible = True
        if observer_location:
            # Check if moon is above horizon at eclipse time
            location = earth + observer_location
            astro = location.at(time).observe(moon)
            alt, _, _ = astro.apparent().altaz()
            visible = alt.degrees > 0
        
        eclipses.append({
            'time': eclipse_datetime,
            'type': type_name,
            'visible': visible
        })
    
    return eclipses

def get_moon_phase(t):
    """Calculate the moon phase for a given time."""
    phase_angle = float(almanac.moon_phase(eph, t).degrees)
    
    # Determine phase name
    if phase_angle < 11.25:
        phase_name = "New Moon"
    elif phase_angle < 78.75:
        phase_name = "Waxing Crescent"
    elif phase_angle < 101.25:
        phase_name = "First Quarter"
    elif phase_angle < 168.75:
        phase_name = "Waxing Gibbous"
    elif phase_angle < 191.25:
        phase_name = "Full Moon"
    elif phase_angle < 258.75:
        phase_name = "Waning Gibbous"
    elif phase_angle < 281.25:
        phase_name = "Last Quarter"
    elif phase_angle < 348.75:
        phase_name = "Waning Crescent"
    else:
        phase_name = "New Moon"
    
    # Calculate illumination percentage (0-100)
    illumination = float(earth.at(t).observe(moon).fraction_illuminated(sun) * 100)
    
    return {
        'phase': phase_name,
        'illumination': illumination,
        'angle': phase_angle
    }

def local_day_bounds(now_utc, tz):
    """Return UTC bounds of the local calendar day, including DST changes."""
    zone = ZoneInfo(tz.zone)
    day = now_utc.astimezone(zone).date()
    start = datetime.combine(day, datetime.min.time(), tzinfo=zone)
    end = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=zone)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def moon_rise_set_events(start, end, observer):
    """Return actual horizon crossings, excluding polar transit substitutes."""
    location = earth + observer
    events = []
    for search, is_rise in ((almanac.find_risings, True), (almanac.find_settings, False)):
        times, crossings = search(location, moon, ts.utc(start), ts.utc(end))
        events.extend((t, is_rise) for t, crossed in zip(times, crossings) if crossed)
    return sorted(events, key=lambda event: event[0].tt)


def get_todays_moon_events(ts, observer, tz, now_utc=None):
    """Get today's moonrise and moonset times in the given timezone."""
    # Get current time properly
    now_utc = now_utc or datetime.now(timezone.utc)
    utc_start, utc_end = local_day_bounds(now_utc, tz)
    
    moonrise = None
    moonset = None
    
    for t, is_rise in moon_rise_set_events(utc_start, utc_end, observer):
        utc_time = t.utc_datetime()
        local_time = utc_time.replace(tzinfo=timezone.utc).astimezone(tz)
        if is_rise and moonrise is None:
            moonrise = local_time
        elif not is_rise and moonset is None:
            moonset = local_time
    
    return moonrise, moonset

def format_datetime_with_tz(dt, tz):
    """Format datetime with timezone abbreviation."""
    # Get timezone abbreviation
    tz_abbr = dt.strftime('%Z')
    # Format with ISO format plus timezone abbreviation
    return {
        'iso': dt.isoformat(),
        'formatted': dt.strftime('%Y-%m-%d %H:%M:%S %Z'),
        'timezone_abbr': tz_abbr
    }

def next_lunar_event(ts, observer, event_type='full'):
    """Find the next lunar event (new, first quarter, full, last quarter)."""
    return next_lunar_events(ts.now().utc_datetime()).get(event_type)


def next_lunar_events(now_utc):
    """Find each next primary phase with one almanac search."""
    names = ('new', 'first_quarter', 'full', 'last_quarter')
    times, phases = almanac.find_discrete(ts.utc(now_utc),
                                          ts.utc(now_utc + timedelta(days=35)),
                                          almanac.moon_phases(eph))
    result = {}
    for t, phase in zip(times, phases):
        result.setdefault(names[int(phase)], t)
    return result

def get_days_to_next_full_moon(ts, observer, now_utc=None, phases=None):
    """Calculate the number of days until the next full moon."""
    now_utc = now_utc or datetime.now(timezone.utc)
    t = (phases if phases is not None else next_lunar_events(now_utc)).get('full')
    if t is not None:
        full_moon_utc = t.utc_datetime().replace(tzinfo=timezone.utc)
        delta = full_moon_utc - now_utc
        # Return fractional days
        days = delta.total_seconds() / 86400
        return days, full_moon_utc
    return None, None

def get_request_url():
    """Get the correct request URL, handling proxy headers for HTTPS."""
    # Check for X-Forwarded-Proto header to determine if behind HTTPS proxy
    if request.headers.get('X-Forwarded-Proto') == 'https':
        url = request.url.replace('http://', 'https://')
    else:
        url = request.url
    return url

@app.route('/')
def index():
    return """
    <h1>Moon Service API</h1>
    <p>Available endpoints:</p>
    <ul>
        <li><code>/api/v1/current?city=CITY_NAME</code> - Get current moon data using city name</li>
        <li><code>/api/v1/current?lat=LAT&lon=LON&tz=TIMEZONE</code> - Get current moon data with precise coordinates</li>
        <li><code>/api/v1/next?city=CITY_NAME</code> - Get next lunar events using city name</li>
        <li><code>/api/v1/next?lat=LAT&lon=LON&tz=TIMEZONE</code> - Get next lunar events with precise coordinates</li>
        <li><code>/api/v1/distance?city=CITY_NAME</code> - Get moon distance info using city name</li>
        <li><code>/api/v1/distance?lat=LAT&lon=LON&tz=TIMEZONE</code> - Get moon distance with precise coordinates</li>
        <li><code>/api/v1/eclipses?city=CITY_NAME</code> - Get upcoming lunar eclipses using city name</li>
        <li><code>/api/v1/eclipses?lat=LAT&lon=LON&tz=TIMEZONE</code> - Get eclipses with precise coordinates</li>
        <li><code>/api/v1/rss?lat=LAT&lon=LON&tz=TIMEZONE</code> - RSS feed of lunar events</li>
    </ul>
    <p>Examples:</p>
    <ul>
        <li><a href="/api/v1/next?city=London">/api/v1/next?city=London</a> - Using city name</li>
        <li><a href="/api/v1/next?city=New York">/api/v1/next?city=New York</a> - Multi-word city</li>
        <li><a href="/api/v1/next?city=Tokyo">/api/v1/next?city=Tokyo</a> - Asian city with automatic timezone</li>
        <li><a href="/api/v1/current?city=Paris">/api/v1/current?city=Paris</a> - Current moon in Paris</li>
        <li><a href="/api/v1/next?lat=40.7&lon=-74.0&tz=America/New_York">/api/v1/next?lat=40.7&lon=-74.0&tz=America/New_York</a> - Using coordinates</li>
    </ul>
    <p>Note: City names automatically detect timezone and handle daylight saving time.</p>
    <p>City lookup uses <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a> when using the default geocoder.</p>
    """


@app.route('/health')
def health():
    return jsonify({'status': 'ok'})

@app.route('/api/v1/current')
def api_current():
    lat, lon, tz_name, location_desc = resolve_location_params(request.args)
    tz = pytz.timezone(tz_name)
    
    # Get current time properly
    now_utc = datetime.now(timezone.utc)
    t = ts.utc(now_utc)
    observer = wgs84.latlon(lat, lon)
    
    # Get current moon phase
    phase_data = get_moon_phase(t)
    
    # Get moon distance
    distance_km = get_moon_distance(t)
    
    # Check for supermoon
    is_super, _ = is_supermoon(t, phase_data)
    
    # Calculate moon position from observer's location
    location = earth + observer
    astro = location.at(t).observe(moon)
    alt, az, _ = astro.apparent().altaz()
    
    # Determine visibility - ensure it's a native Python bool
    is_visible = bool(alt.degrees > 0)
    visibility_description = f"visible at {alt.degrees:.1f}° altitude" if is_visible else "below horizon"
    
    # Convert to local time
    local_time = now_utc.astimezone(tz)
    
    # Get today's moonrise and moonset
    moonrise, moonset = get_todays_moon_events(ts, observer, tz, now_utc)
    
    # Get days to next full moon
    days_to_full, next_full_moon_utc = get_days_to_next_full_moon(ts, observer, now_utc)
    
    response = {
        'utc_time': now_utc.isoformat(),
        'local_time': local_time.isoformat(),
        'local_time_formatted': local_time.strftime('%Y-%m-%d %H:%M:%S %Z'),
        'timezone': tz_name,
        'timezone_abbr': local_time.strftime('%Z'),
        'location': {'lat': lat, 'lon': lon, 'description': location_desc},
        'phase': phase_data['phase'],
        'illumination': round(phase_data['illumination'], 1),
        'distance': {
            'kilometers': round(distance_km, 0),
            'miles': round(distance_km * 0.621371, 0),
            'earth_radii': round(distance_km / 6371, 2)
        },
        'is_supermoon': bool(is_super),  # Ensure native Python bool
        'is_visible': is_visible,
        'visibility': visibility_description,
        'altitude': float(alt.degrees),  # Ensure native Python float
        'azimuth': float(az.degrees),    # Ensure native Python float
        'today': {
            'moonrise': moonrise.isoformat() if moonrise else None,
            'moonset': moonset.isoformat() if moonset else None,
            'moonrise_formatted': moonrise.strftime('%H:%M %Z') if moonrise else None,
            'moonset_formatted': moonset.strftime('%H:%M %Z') if moonset else None
        },
        'next_full_moon': {
            'days': round(days_to_full, 1) if days_to_full is not None else None,
            'date': next_full_moon_utc.isoformat() if next_full_moon_utc else None,
            'date_local': next_full_moon_utc.astimezone(tz).isoformat() if next_full_moon_utc else None,
            'date_formatted': next_full_moon_utc.astimezone(tz).strftime('%Y-%m-%d %H:%M %Z') if next_full_moon_utc else None
        }
    }
    
    return jsonify(response)

@app.route('/api/v1/distance')
def api_distance():
    lat, lon, tz_name, location_desc = resolve_location_params(request.args)
    tz = pytz.timezone(tz_name)
    
    # Get current time and distance
    now_utc = datetime.now(timezone.utc)
    t = ts.utc(now_utc)
    current_distance = get_moon_distance(t)
    
    # Calculate moon position to determine visibility
    observer = wgs84.latlon(lat, lon)
    location = earth + observer
    astro = location.at(t).observe(moon)
    alt, az, _ = astro.apparent().altaz()
    is_visible = bool(alt.degrees > 0)  # Ensure native Python bool
    visibility_description = f"visible at {alt.degrees:.1f}° altitude" if is_visible else "below horizon"
    
    # Find next perigee and apogee
    search_end = now_utc + timedelta(days=30)
    next_perigee_time, next_perigee_distance = find_moon_apsis(now_utc, search_end, find_perigee=True)
    next_apogee_time, next_apogee_distance = find_moon_apsis(now_utc, search_end, find_perigee=False)
    
    response = {
        'location': {'lat': lat, 'lon': lon, 'description': location_desc},
        'timezone': tz_name,
        'current': {
            'distance_km': round(current_distance, 0),
            'distance_miles': round(current_distance * 0.621371, 0),
            'earth_radii': round(current_distance / 6371, 2),
            'is_visible': is_visible,
            'visibility': visibility_description,
            'altitude': float(alt.degrees),  # Ensure native Python float
            'azimuth': float(az.degrees)     # Ensure native Python float
        },
        'next_perigee': None,
        'next_apogee': None
    }
    
    if next_perigee_time:
        local_perigee = next_perigee_time.astimezone(tz)
        response['next_perigee'] = {
            'utc_time': next_perigee_time.isoformat(),
            'local_time': local_perigee.isoformat(),
            'local_time_formatted': local_perigee.strftime('%Y-%m-%d %H:%M %Z'),
            'distance_km': round(next_perigee_distance, 0),
            'distance_miles': round(next_perigee_distance * 0.621371, 0)
        }
    
    if next_apogee_time:
        local_apogee = next_apogee_time.astimezone(tz)
        response['next_apogee'] = {
            'utc_time': next_apogee_time.isoformat(),
            'local_time': local_apogee.isoformat(),
            'local_time_formatted': local_apogee.strftime('%Y-%m-%d %H:%M %Z'),
            'distance_km': round(next_apogee_distance, 0),
            'distance_miles': round(next_apogee_distance * 0.621371, 0)
        }
    
    return jsonify(response)

@app.route('/api/v1/eclipses')
def api_eclipses():
    lat, lon, tz_name, location_desc = resolve_location_params(request.args)
    tz = pytz.timezone(tz_name)
    
    observer = wgs84.latlon(lat, lon)
    
    # Search for eclipses in the next 2 years
    now_utc = datetime.now(timezone.utc)
    search_end = now_utc + timedelta(days=730)
    
    eclipses = find_lunar_eclipses(now_utc, search_end, observer)
    
    eclipse_list = []
    for eclipse in eclipses[:10]:  # Limit to next 10 eclipses
        local_time = eclipse['time'].astimezone(tz)
        eclipse_list.append({
            'type': eclipse['type'],
            'utc_time': eclipse['time'].isoformat(),
            'local_time': local_time.isoformat(),
            'local_time_formatted': local_time.strftime('%Y-%m-%d %H:%M %Z'),
            'visible_from_location': bool(eclipse['visible'])  # Ensure native Python bool
        })
    
    return jsonify({
        'location': {'lat': lat, 'lon': lon, 'description': location_desc},
        'timezone': tz_name,
        'eclipses': eclipse_list
    })

@app.route('/api/v1/next')
def api_next():
    lat, lon, tz_name, location_desc = resolve_location_params(request.args)
    tz = pytz.timezone(tz_name)
    
    observer = wgs84.latlon(lat, lon)
    
    # Get current local time for timezone info
    now_utc = datetime.now(timezone.utc)
    local_now = now_utc.astimezone(tz)
    
    events = []
    
    # Find next moon phases
    phases = next_lunar_events(now_utc)
    for phase_type, phase_name in [('new', 'New Moon'), 
                                   ('first_quarter', 'First Quarter'),
                                   ('full', 'Full Moon'),
                                   ('last_quarter', 'Last Quarter')]:
        t = phases.get(phase_type)
        if t is not None:
            utc_time = t.utc_datetime()
            local_time = utc_time.replace(tzinfo=timezone.utc).astimezone(tz)
            
            # Check if moon will be visible at this time
            location = earth + observer
            astro = location.at(t).observe(moon)
            alt, _, _ = astro.apparent().altaz()
            is_visible = bool(alt.degrees > 0)  # Ensure native Python bool
            
            # Check if this full moon is a supermoon
            extra_info = ""
            if phase_name == 'Full Moon':
                phase_data = get_moon_phase(t)
                is_super, distance = is_supermoon(t, phase_data)
                if is_super:
                    extra_info = f" (Supermoon - {round(distance, 0)} km)"
            
            events.append({
                'event': phase_name + extra_info,
                'utc_time': utc_time.isoformat(),
                'local_time': local_time.isoformat(),
                'local_time_formatted': local_time.strftime('%Y-%m-%d %H:%M %Z'),
                'timezone': tz_name,
                'is_visible': is_visible,
                'altitude': float(alt.degrees) if is_visible else None  # Ensure native Python float
            })
    
    # Find next moonrise and moonset
    for t, is_rise in moon_rise_set_events(now_utc, now_utc + timedelta(days=2), observer):
        utc_time = t.utc_datetime()
        local_time = utc_time.replace(tzinfo=timezone.utc).astimezone(tz)
        is_rise_bool = bool(is_rise)  # Ensure native Python bool
        event_type = "Moonrise" if is_rise_bool else "Moonset"
        events.append({
            'event': event_type,
            'utc_time': utc_time.isoformat(),
            'local_time': local_time.isoformat(),
            'local_time_formatted': local_time.strftime('%Y-%m-%d %H:%M %Z'),
            'timezone': tz_name,
            'is_visible': None,  # Not applicable for rise/set events
            'altitude': None
        })
    
    # Add next perigee and apogee
    search_end = now_utc + timedelta(days=30)
    next_perigee_time, next_perigee_distance = find_moon_apsis(now_utc, search_end, find_perigee=True)
    next_apogee_time, next_apogee_distance = find_moon_apsis(now_utc, search_end, find_perigee=False)
    
    if next_perigee_time:
        local_time = next_perigee_time.astimezone(tz)
        # Check visibility at perigee time
        t_perigee = ts.utc(next_perigee_time)
        location = earth + observer
        astro = location.at(t_perigee).observe(moon)
        alt, _, _ = astro.apparent().altaz()
        is_visible = bool(alt.degrees > 0)  # Ensure native Python bool
        
        events.append({
            'event': f'Perigee ({round(next_perigee_distance, 0)} km)',
            'utc_time': next_perigee_time.isoformat(),
            'local_time': local_time.isoformat(),
            'local_time_formatted': local_time.strftime('%Y-%m-%d %H:%M %Z'),
            'timezone': tz_name,
            'is_visible': is_visible,
            'altitude': float(alt.degrees) if is_visible else None  # Ensure native Python float
        })
    
    if next_apogee_time:
        local_time = next_apogee_time.astimezone(tz)
        # Check visibility at apogee time
        t_apogee = ts.utc(next_apogee_time)
        location = earth + observer
        astro = location.at(t_apogee).observe(moon)
        alt, _, _ = astro.apparent().altaz()
        is_visible = bool(alt.degrees > 0)  # Ensure native Python bool
        
        events.append({
            'event': f'Apogee ({round(next_apogee_distance, 0)} km)',
            'utc_time': next_apogee_time.isoformat(),
            'local_time': local_time.isoformat(),
            'local_time_formatted': local_time.strftime('%Y-%m-%d %H:%M %Z'),
            'timezone': tz_name,
            'is_visible': is_visible,
            'altitude': float(alt.degrees) if is_visible else None  # Ensure native Python float
        })
    
    # Add next lunar eclipse if within 60 days
    eclipses = find_lunar_eclipses(now_utc, now_utc + timedelta(days=60), observer)
    for eclipse in eclipses[:2]:  # Add up to 2 upcoming eclipses
        local_time = eclipse['time'].astimezone(tz)
        visibility = " (visible)" if eclipse['visible'] else " (not visible from location)"
        events.append({
            'event': f"{eclipse['type']} Lunar Eclipse{visibility}",
            'utc_time': eclipse['time'].isoformat(),
            'local_time': local_time.isoformat(),
            'local_time_formatted': local_time.strftime('%Y-%m-%d %H:%M %Z'),
            'timezone': tz_name,
            'is_visible': bool(eclipse['visible']),  # Ensure native Python bool
            'altitude': None  # Could calculate if needed
        })
    
    # Sort all events by time
    events.sort(key=lambda x: x['utc_time'])
    
    return jsonify({
        'location': {'lat': lat, 'lon': lon, 'description': location_desc},
        'timezone': tz_name,
        'timezone_abbr': local_now.strftime('%Z'),
        'events': events[:15]  # Return next 15 events
    })

@app.route('/api/v1/rss')
def api_rss():
    lat, lon, tz_name, location_desc = resolve_location_params(request.args)
    g.cache_timezone = tz_name
    tz = pytz.timezone(tz_name)
    
    observer = wgs84.latlon(lat, lon)
    
    # Get correct URL for RSS feed links
    feed_url = get_request_url()
    
    # Create RSS feed
    fg = FeedGenerator()
    fg.title(f'Lunar Events for {lat:.2f}, {lon:.2f}')
    fg.link(href=feed_url, rel='self')
    fg.description(f'Upcoming lunar events for location {lat:.2f}, {lon:.2f} in {tz_name}')
    
    # Get current moon data with proper current time
    now_utc = datetime.now(timezone.utc)
    t_now = ts.utc(now_utc)
    phase_data = get_moon_phase(t_now)
    
    # Get moon distance
    distance_km = get_moon_distance(t_now)
    
    # Check for supermoon
    is_super, _ = is_supermoon(t_now, phase_data)
    
    # Calculate moon position from observer's location
    location = earth + observer
    astro = location.at(t_now).observe(moon)
    alt, az, _ = astro.apparent().altaz()
    
    # Convert to local time
    local_time_now = now_utc.astimezone(tz)
    
    # Get today's moonrise and moonset
    moonrise, moonset = get_todays_moon_events(ts, observer, tz, now_utc)
    
    # Get days to next full moon
    phases = next_lunar_events(now_utc)
    days_to_full, next_full_moon_utc = get_days_to_next_full_moon(ts, observer, now_utc, phases)
    
    # Add current moon status as first item
    fe_current = fg.add_entry()
    title = f'Current: {phase_data["phase"]} ({round(phase_data["illumination"], 1)}% illuminated)'
    if is_super:
        title += ' - SUPERMOON'
    fe_current.title(title)
    
    moon_visibility = "below horizon" if alt.degrees < 0 else f"visible at {alt.degrees:.1f}° altitude"
    
    description_parts = [
        f'Current moon phase: {phase_data["phase"]}',
        f'Illumination: {round(phase_data["illumination"], 1)}%',
        f'Distance: {round(distance_km, 0)} km ({round(distance_km * 0.621371, 0)} miles)',
        f'Position: Altitude {alt.degrees:.1f}°, Azimuth {az.degrees:.1f}°',
        f'Moon is currently {moon_visibility}',
    ]
    
    if is_super:
        description_parts.append('This is a SUPERMOON!')
    
    # Add days to next full moon
    if days_to_full is not None:
        if days_to_full < 1:
            hours_to_full = days_to_full * 24
            description_parts.append(f'Next full moon: in {hours_to_full:.1f} hours ({next_full_moon_utc.astimezone(tz).strftime("%Y-%m-%d %H:%M %Z")})')
        else:
            description_parts.append(f'Next full moon: in {days_to_full:.1f} days ({next_full_moon_utc.astimezone(tz).strftime("%Y-%m-%d %H:%M %Z")})')
    
    if moonrise:
        description_parts.append(f'Today\'s moonrise: {moonrise.strftime("%H:%M %Z")}')
    if moonset:
        description_parts.append(f'Today\'s moonset: {moonset.strftime("%H:%M %Z")}')
    
    description_parts.append(f'Time: {local_time_now.strftime("%Y-%m-%d %H:%M %Z")}')
    
    fe_current.description('<br/>'.join(description_parts))
    fe_current.published(now_utc)
    fe_current.link(href=feed_url)
    fe_current.guid(f"current_{now_utc.isoformat()}", permalink=False)
    
    # Get upcoming events
    events = []
    
    # Find next moon phases
    for phase_type, phase_name in [('new', 'New Moon'), 
                                   ('first_quarter', 'First Quarter'),
                                   ('full', 'Full Moon'),
                                   ('last_quarter', 'Last Quarter')]:
        t = phases.get(phase_type)
        if t is not None:
            utc_time = t.utc_datetime()
            local_time = utc_time.replace(tzinfo=timezone.utc).astimezone(tz)
            
            # Check if this full moon is a supermoon
            description = f'{phase_name} occurs at {local_time.strftime("%Y-%m-%d %H:%M %Z")}'
            if phase_name == 'Full Moon':
                phase_data_future = get_moon_phase(t)
                is_super_future, distance_future = is_supermoon(t, phase_data_future)
                if is_super_future:
                    phase_name = f'{phase_name} (SUPERMOON)'
                    description = f'SUPERMOON! Full Moon at {local_time.strftime("%Y-%m-%d %H:%M %Z")} - Distance: {round(distance_future, 0)} km'
            
            events.append({
                'event': phase_name,
                'utc_time': utc_time,
                'local_time': local_time,
                'description': description
            })
    
    # Find next moonrise and moonset
    for t, is_rise in moon_rise_set_events(now_utc, now_utc + timedelta(days=7), observer):
        utc_time = t.utc_datetime()
        local_time = utc_time.replace(tzinfo=timezone.utc).astimezone(tz)
        is_rise_bool = bool(is_rise)  # Ensure native Python bool
        event_type = "Moonrise" if is_rise_bool else "Moonset"
        events.append({
            'event': event_type,
            'utc_time': utc_time,
            'local_time': local_time,
            'description': f'{event_type} at {local_time.strftime("%Y-%m-%d %H:%M %Z")}'
        })
    
    # Add perigee and apogee events
    search_end = now_utc + timedelta(days=30)
    next_perigee_time, next_perigee_distance = find_moon_apsis(now_utc, search_end, find_perigee=True)
    next_apogee_time, next_apogee_distance = find_moon_apsis(now_utc, search_end, find_perigee=False)
    
    if next_perigee_time:
        local_time = next_perigee_time.astimezone(tz)
        events.append({
            'event': 'Moon at Perigee',
            'utc_time': next_perigee_time,
            'local_time': local_time,
            'description': f'Moon at closest approach: {round(next_perigee_distance, 0)} km at {local_time.strftime("%Y-%m-%d %H:%M %Z")}'
        })
    
    if next_apogee_time:
        local_time = next_apogee_time.astimezone(tz)
        events.append({
            'event': 'Moon at Apogee',
            'utc_time': next_apogee_time,
            'local_time': local_time,
            'description': f'Moon at farthest distance: {round(next_apogee_distance, 0)} km at {local_time.strftime("%Y-%m-%d %H:%M %Z")}'
        })
    
    # Add lunar eclipses
    eclipses = find_lunar_eclipses(now_utc, now_utc + timedelta(days=365), observer)
    for eclipse in eclipses[:3]:  # Add up to 3 upcoming eclipses
        local_time = eclipse['time'].astimezone(tz)
        visibility = "visible from your location" if eclipse['visible'] else "not visible from your location"
        events.append({
            'event': f'{eclipse["type"]} Lunar Eclipse',
            'utc_time': eclipse['time'],
            'local_time': local_time,
            'description': f'{eclipse["type"]} Lunar Eclipse at {local_time.strftime("%Y-%m-%d %H:%M %Z")} - {visibility}'
        })
    
    # Sort and add upcoming events to feed
    events.sort(key=lambda x: x['utc_time'])
    
    for event in events[:25]:
        fe = fg.add_entry()
        fe.title(event['event'])
        fe.description(event['description'])
        fe.published(event['utc_time'].replace(tzinfo=timezone.utc))
        fe.link(href=feed_url)
        fe.guid(f"{event['event']}_{event['utc_time'].isoformat()}", permalink=False)
    
    return Response(fg.rss_str(pretty=True), mimetype='application/rss+xml')

# Error handlers for production
@app.errorhandler(LocationError)
def location_error(error):
    return jsonify({'error': str(error)}), error.status


@app.errorhandler(404)
def not_found(error):
    return jsonify({'error': 'Not found'}), 404

@app.errorhandler(500)
def internal_error(error):
    logger.error(f"Internal server error: {error}")
    return jsonify({'error': 'Internal server error'}), 500

if __name__ == '__main__':
    # This block is only for development testing
    # In production, gunicorn will import the app object directly
    app.run(debug=False, host='0.0.0.0', port=5000)
