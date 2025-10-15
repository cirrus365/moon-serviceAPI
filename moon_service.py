# moon_service.py
from flask import Flask, request, jsonify, Response
from skyfield.api import load, wgs84
from skyfield import almanac
from datetime import datetime, timedelta, timezone
import pytz
import math
from feedgen.feed import FeedGenerator
from timezonefinder import TimezoneFinder

app = Flask(__name__)

# Configure Flask to handle proxy headers for HTTPS
app.config['PREFERRED_URL_SCHEME'] = 'https'

# Initialize ephemeris and timescale
eph = load('de421.bsp')
earth = eph['earth']
moon = eph['moon']
sun = eph['sun']
ts = load.timescale()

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
        <li><code>/api/v1/current?lat=LAT&lon=LON&tz=TIMEZONE</code> - Get current moon data</li>
        <li><code>/api/v1/next?lat=LAT&lon=LON&tz=TIMEZONE</code> - Get next lunar events</li>
        <li><code>/api/v1/rss?lat=LAT&lon=LON&tz=TIMEZONE</code> - RSS feed of lunar events</li>
    </ul>
    <p>Example: <a href="/api/v1/next?lat=40.7&lon=-74.0&tz=America/New_York">/api/v1/next?lat=40.7&lon=-74.0&tz=America/New_York</a></p>
    """

@app.route('/api/v1/current')
def api_current():
    try:
        lat = float(request.args.get('lat'))
        lon = float(request.args.get('lon'))
    except (TypeError, ValueError):
        return jsonify({'error': 'Missing or invalid lat/lon'}), 400
    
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
    
    # Get current time properly
    now_utc = datetime.now(timezone.utc)
    t = ts.utc(now_utc)
    observer = wgs84.latlon(lat, lon)
    
    # Get current moon phase
    phase_data = get_moon_phase(t)
    
    # Calculate moon position from observer's location
    location = earth + observer
    astro = location.at(t).observe(moon)
    alt, az, _ = astro.apparent().altaz()
    
    # Convert to local time
    local_time = now_utc.astimezone(tz)
    
    # Get today's moonrise and moonset
    moonrise, moonset = get_todays_moon_events(ts, observer, tz)
    
    response = {
        'utc_time': now_utc.isoformat(),
        'local_time': local_time.isoformat(),
        'local_time_formatted': local_time.strftime('%Y-%m-%d %H:%M:%S %Z'),
        'timezone': tz_name,
        'timezone_abbr': local_time.strftime('%Z'),
        'location': {'lat': lat, 'lon': lon},
        'phase': phase_data['phase'],
        'illumination': round(phase_data['illumination'], 1),
        'altitude': alt.degrees,
        'azimuth': az.degrees,
        'today': {
            'moonrise': moonrise.isoformat() if moonrise else None,
            'moonset': moonset.isoformat() if moonset else None,
            'moonrise_formatted': moonrise.strftime('%H:%M %Z') if moonrise else None,
            'moonset_formatted': moonset.strftime('%H:%M %Z') if moonset else None
        }
    }
    
    return jsonify(response)

@app.route('/api/v1/next')
def api_next():
    try:
        lat = float(request.args.get('lat'))
        lon = float(request.args.get('lon'))
    except (TypeError, ValueError):
        return jsonify({'error': 'Missing or invalid lat/lon'}), 400
    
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
            # utc_time is already timezone-aware, just convert to target timezone
            local_time = utc_time.replace(tzinfo=timezone.utc).astimezone(tz)
            events.append({
                'event': phase_name,
                'utc_time': utc_time.isoformat(),
                'local_time': local_time.isoformat(),
                'local_time_formatted': local_time.strftime('%Y-%m-%d %H:%M %Z'),
                'timezone': tz_name
            })
    
    # Find next moonrise and moonset
    now = ts.now()
    t0 = ts.utc(now.utc_datetime())
    t1 = ts.utc(now.utc_datetime() + timedelta(days=2))
    
    f = almanac.risings_and_settings(eph, moon, observer)
    times, rises = almanac.find_discrete(t0, t1, f)
    
    for t, is_rise in zip(times, rises):
        utc_time = t.utc_datetime()
        # utc_time is already timezone-aware, just convert to target timezone
        local_time = utc_time.replace(tzinfo=timezone.utc).astimezone(tz)
        event_type = "Moonrise" if is_rise else "Moonset"
        events.append({
            'event': event_type,
            'utc_time': utc_time.isoformat(),
            'local_time': local_time.isoformat(),
            'local_time_formatted': local_time.strftime('%Y-%m-%d %H:%M %Z'),
            'timezone': tz_name
        })
    
    # Sort all events by time
    events.sort(key=lambda x: x['utc_time'])
    
    return jsonify({
        'location': {'lat': lat, 'lon': lon},
        'timezone': tz_name,
        'timezone_abbr': local_now.strftime('%Z'),
        'events': events[:10]  # Return next 10 events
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
    
    # Calculate moon position from observer's location
    location = earth + observer
    astro = location.at(t_now).observe(moon)
    alt, az, _ = astro.apparent().altaz()
    
    # Convert to local time
    local_time_now = now_utc.astimezone(tz)
    
    # Get today's moonrise and moonset
    moonrise, moonset = get_todays_moon_events(ts, observer, tz)
    
    # Add current moon status as first item
    fe_current = fg.add_entry()
    fe_current.title(f'Current: {phase_data["phase"]} ({round(phase_data["illumination"], 1)}% illuminated)')
    
    moon_visibility = "below horizon" if alt.degrees < 0 else f"visible at {alt.degrees:.1f}° altitude"
    
    description_parts = [
        f'Current moon phase: {phase_data["phase"]}',
        f'Illumination: {round(phase_data["illumination"], 1)}%',
        f'Position: Altitude {alt.degrees:.1f}°, Azimuth {az.degrees:.1f}°',
        f'Moon is currently {moon_visibility}',
    ]
    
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
            # utc_time is already timezone-aware, just convert to target timezone
            local_time = utc_time.replace(tzinfo=timezone.utc).astimezone(tz)
            events.append({
                'event': phase_name,
                'utc_time': utc_time,
                'local_time': local_time,
                'description': f'{phase_name} occurs at {local_time.strftime("%Y-%m-%d %H:%M %Z")}'
            })
    
    # Find next moonrise and moonset
    now = ts.now()
    t0 = ts.utc(now.utc_datetime())
    t1 = ts.utc(now.utc_datetime() + timedelta(days=7))  # Extended to 7 days for RSS
    
    f = almanac.risings_and_settings(eph, moon, observer)
    times, rises = almanac.find_discrete(t0, t1, f)
    
    for t, is_rise in zip(times, rises):
        utc_time = t.utc_datetime()
        # utc_time is already timezone-aware, just convert to target timezone
        local_time = utc_time.replace(tzinfo=timezone.utc).astimezone(tz)
        event_type = "Moonrise" if is_rise else "Moonset"
        events.append({
            'event': event_type,
            'utc_time': utc_time,
            'local_time': local_time,
            'description': f'{event_type} at {local_time.strftime("%Y-%m-%d %H:%M %Z")}'
        })
    
    # Sort and add upcoming events to feed
    events.sort(key=lambda x: x['utc_time'])
    
    for event in events[:20]:
        fe = fg.add_entry()
        fe.title(event['event'])
        fe.description(event['description'])
        fe.published(event['utc_time'].replace(tzinfo=timezone.utc))
        fe.link(href=feed_url)
        fe.guid(f"{event['event']}_{event['utc_time'].isoformat()}", permalink=False)
    
    return Response(fg.rss_str(pretty=True), mimetype='application/rss+xml')

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5001, debug=False)
