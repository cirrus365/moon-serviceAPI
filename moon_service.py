# moon_service.py
from flask import Flask, request, jsonify, Response
from skyfield.api import load, wgs84
from skyfield import almanac, eclipselib
from datetime import datetime, timedelta, timezone
import pytz
import math
from feedgen.feed import FeedGenerator
from timezonefinder import TimezoneFinder
from geopy.geocoders import Nominatim
import numpy as np
import logging
import sys

# Configure logging for production
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stdout
)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# Configure Flask to handle proxy headers for HTTPS
app.config['PREFERRED_URL_SCHEME'] = 'https'

# Initialize ephemeris and timescale
logger.info("Loading ephemeris data...")
eph = load('de421.bsp')
earth = eph['earth']
moon = eph['moon']
sun = eph['sun']
ts = load.timescale()
logger.info("Ephemeris data loaded successfully")

def resolve_location_params(request_args):
    """
    Resolve location from either city name or lat/lon coordinates.
    Returns: (lat, lon, tz_name, location_description)
    """
    city = request_args.get('city')
    lat = request_args.get('lat')
    lon = request_args.get('lon')
    tz_name = request_args.get('tz', 'UTC')
    
    # Priority 1: Use city name if provided
    if city:
        try:
            geolocator = Nominatim(user_agent="moon-service")
            location = geolocator.geocode(city)
            if location:
                lat = location.latitude
                lon = location.longitude
                # Auto-detect timezone from coordinates
                tf = TimezoneFinder()
                detected_tz = tf.timezone_at(lat=lat, lng=lon)
                if detected_tz:
                    tz_name = detected_tz
                location_desc = location.address
            else:
                return None, None, None, f"City '{city}' not found"
        except Exception as e:
            logger.error(f"Geocoding error for city '{city}': {e}")
            return None, None, None, f"Error geocoding city '{city}'"
    
    # Priority 2: Use lat/lon if provided
    elif lat and lon:
        try:
            lat = float(lat)
            lon = float(lon)
            # Auto-detect timezone if not provided
            if tz_name == 'UTC':
                tf = TimezoneFinder()
                detected_tz = tf.timezone_at(lat=lat, lng=lon)
                if detected_tz:
                    tz_name = detected_tz
            location_desc = f"{lat:.2f}, {lon:.2f}"
        except (TypeError, ValueError):
            return None, None, None, "Invalid lat/lon values"
    else:
        return None, None, None, "Missing location: provide either 'city' or 'lat'+'lon'"
    
    # Validate timezone
    try:
        tz = pytz.timezone(tz_name)
    except:
        tz = pytz.UTC
        tz_name = 'UTC'
    
    return lat, lon, tz_name, location_desc

def get_moon_distance(t):
    """Calculate the distance from Earth to Moon in kilometers."""
    e = earth.at(t)
    m = e.observe(moon)
    distance_au = m.distance().au
    distance_km = distance_au * 149597870.7  # Convert AU to km
    return distance_km

def find_moon_apsis(start_time, end_time, find_perigee=True):
    """Find the next perigee or apogee within the given time range."""
    # Sample every 6 hours to find extrema
    num_samples = int((end_time - start_time).total_seconds() / (6 * 3600))
    times = []
    distances = []
    
    for i in range(num_samples):
        sample_time = start_time + timedelta(hours=i * 6)
        t = ts.utc(sample_time)
        distance = get_moon_distance(t)
        times.append(sample_time)
        distances.append(distance)
    
    # Find local minima (perigee) or maxima (apogee)
    extrema = []
    for i in range(1, len(distances) - 1):
        if find_perigee:
            if distances[i] < distances[i-1] and distances[i] < distances[i+1]:
                extrema.append((times[i], distances[i]))
        else:
            if distances[i] > distances[i-1] and distances[i] > distances[i+1]:
                extrema.append((times[i], distances[i]))
    
    if extrema:
        # Return the first extremum found
        return extrema[0]
    return None, None

def is_supermoon(t, phase_data):
    """
    Determine if the current moon qualifies as a supermoon.
    A supermoon occurs when a full moon coincides with the moon being 
    within 90% of its closest approach to Earth.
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
    e = earth.at(t)
    s = e.observe(sun).apparent()
    m = e.observe(moon).apparent()
    
    _, slon, _ = s.ecliptic_latlon()
    _, mlon, _ = m.ecliptic_latlon()
    
    phase_angle = (mlon.degrees - slon.degrees) % 360
    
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
    illumination = (1 - math.cos(math.radians(phase_angle))) / 2 * 100
    
    return {
        'phase': phase_name,
        'illumination': illumination,
        'angle': phase_angle
    }

def get_todays_moon_events(ts, observer, tz):
    """Get today's moonrise and moonset times in the given timezone."""
    # Get current time properly
    now_utc = datetime.now(timezone.utc)
    local_now = now_utc.astimezone(tz)
    
    # Get start and end of today in local timezone
    local_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    local_next_midnight = local_midnight + timedelta(days=1)
    
    # Convert back to UTC for calculations
    utc_start = local_midnight.astimezone(timezone.utc)
    utc_end = local_next_midnight.astimezone(timezone.utc)
    
    t0 = ts.utc(utc_start)
    t1 = ts.utc(utc_end)
    
    f = almanac.risings_and_settings(eph, moon, observer)
    times, rises = almanac.find_discrete(t0, t1, f)
    
    moonrise = None
    moonset = None
    
    for t, is_rise in zip(times, rises):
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
    now = ts.now()
    t0 = ts.utc(now.utc_datetime())
    t1 = ts.utc(now.utc_datetime() + timedelta(days=60))
    
    if event_type == 'new':
        target_phase = 0
    elif event_type == 'first_quarter':
        target_phase = 1
    elif event_type == 'full':
        target_phase = 2
    elif event_type == 'last_quarter':
        target_phase = 3
    else:
        return None
    
    f = almanac.moon_phases(eph)
    times, phases = almanac.find_discrete(t0, t1, f)
    
    for t, phase in zip(times, phases):
        if phase == target_phase:
            return t
    
    return None

def get_days_to_next_full_moon(ts, observer):
    """Calculate the number of days until the next full moon."""
    t = next_lunar_event(ts, observer, 'full')
    if t is not None:
        now_utc = datetime.now(timezone.utc)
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
    """

@app.route('/api/v1/current')
def api_current():
    lat, lon, tz_name, location_desc = resolve_location_params(request.args)
    
    if lat is None or lon is None:
        return jsonify({'error': location_desc}), 400
    
    try:
        tz = pytz.timezone(tz_name)
    except:
        tz = pytz.UTC
        tz_name = 'UTC'
    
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
    moonrise, moonset = get_todays_moon_events(ts, observer, tz)
    
    # Get days to next full moon
    days_to_full, next_full_moon_utc = get_days_to_next_full_moon(ts, observer)
    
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
    
    if lat is None or lon is None:
        return jsonify({'error': location_desc}), 400
    
    try:
        tz = pytz.timezone(tz_name)
    except:
        tz = pytz.UTC
        tz_name = 'UTC'
    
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
    
    if lat is None or lon is None:
        return jsonify({'error': location_desc}), 400
    
    try:
        tz = pytz.timezone(tz_name)
    except:
        tz = pytz.UTC
        tz_name = 'UTC'
    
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
    
    if lat is None or lon is None:
        return jsonify({'error': location_desc}), 400
    
    try:
        tz = pytz.timezone(tz_name)
    except:
        tz = pytz.UTC
        tz_name = 'UTC'
    
    observer = wgs84.latlon(lat, lon)
    
    # Get current local time for timezone info
    now_utc = datetime.now(timezone.utc)
    local_now = now_utc.astimezone(tz)
    
    events = []
    
    # Find next moon phases
    for phase_type, phase_name in [('new', 'New Moon'), 
                                   ('first_quarter', 'First Quarter'),
                                   ('full', 'Full Moon'),
                                   ('last_quarter', 'Last Quarter')]:
        t = next_lunar_event(ts, observer, phase_type)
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
    now = ts.now()
    t0 = ts.utc(now.utc_datetime())
    t1 = ts.utc(now.utc_datetime() + timedelta(days=2))
    
    f = almanac.risings_and_settings(eph, moon, observer)
    times, rises = almanac.find_discrete(t0, t1, f)
    
    for t, is_rise in zip(times, rises):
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
    try:
        lat = float(request.args.get('lat'))
        lon = float(request.args.get('lon'))
    except (TypeError, ValueError):
        return "Missing or invalid lat/lon", 400
    
    tz_name = request.args.get('tz', 'UTC')
    
    # Auto-detect timezone if not provided
    if tz_name == 'UTC':
        tf = TimezoneFinder()
        detected_tz = tf.timezone_at(lat=lat, lng=lon)
        if detected_tz:
            tz_name = detected_tz
    
    try:
        tz = pytz.timezone(tz_name)
    except:
        tz = pytz.UTC
        tz_name = 'UTC'
    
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
    moonrise, moonset = get_todays_moon_events(ts, observer, tz)
    
    # Get days to next full moon
    days_to_full, next_full_moon_utc = get_days_to_next_full_moon(ts, observer)
    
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
        t = next_lunar_event(ts, observer, phase_type)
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
    now = ts.now()
    t0 = ts.utc(now.utc_datetime())
    t1 = ts.utc(now.utc_datetime() + timedelta(days=7))
    
    f = almanac.risings_and_settings(eph, moon, observer)
    times, rises = almanac.find_discrete(t0, t1, f)
    
    for t, is_rise in zip(times, rises):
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
