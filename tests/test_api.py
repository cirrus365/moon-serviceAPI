from datetime import datetime, timedelta, timezone
import os
import subprocess
import sys
from unittest.mock import patch

import pytest

import locations
import moon_service as service


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv('RAPIDAPI_PROXY_SECRET', raising=False)
    service.response_cache.clear()
    service.app.config.update(TESTING=True)
    with service.app.test_client() as client:
        yield client


@pytest.mark.parametrize('path', ['/api/v1/current', '/api/v1/next', '/api/v1/distance',
                                  '/api/v1/eclipses', '/api/v1/rss'])
@pytest.mark.parametrize('query', ['lat=91&lon=0', 'lat=0&lon=181', 'lat=nan&lon=1',
                                   'lat=0&lon=inf', 'lat=0&lon=0&tz=not-a-zone'])
def test_invalid_location_is_a_json_error(client, path, query):
    response = client.get(f'{path}?{query}')
    assert response.status_code == 400
    assert 'error' in response.get_json()


def test_explicit_utc_is_honored(client):
    response = client.get('/api/v1/current?lat=40.7&lon=-74&tz=UTC')
    assert response.get_json()['timezone'] == 'UTC'


def test_explicit_timezone_is_honored_for_city(client, monkeypatch):
    monkeypatch.setattr(locations, 'geocode_city', lambda city: (51.5, -0.1, 'London'))
    response = client.get('/api/v1/current?city=London&tz=UTC')
    assert response.status_code == 200
    assert response.get_json()['timezone'] == 'UTC'


def test_geocoder_failure_is_not_cached(client, monkeypatch):
    def fail(city):
        raise locations.LocationError('Geocoding service unavailable', 503)
    monkeypatch.setattr(locations, 'geocode_city', fail)
    for _ in range(2):
        response = client.get('/api/v1/current?city=London')
        assert response.status_code == 503
        assert response.headers.get('X-Cache') is None


def test_successful_city_lookup_is_cached(monkeypatch, tmp_path):
    calls = []
    class Geocoder:
        def __init__(self, **kwargs):
            pass

        def geocode(self, city):
            calls.append(city)
            return type('Location', (), {'latitude': 51.5, 'longitude': -0.1, 'address': 'London'})()

    locations.geocode_city.cache_clear()
    monkeypatch.setattr(locations, 'Nominatim', Geocoder)
    monkeypatch.setattr(locations.tempfile, 'gettempdir', lambda: str(tmp_path))
    assert locations.geocode_city('London') == (51.5, -0.1, 'London')
    assert locations.geocode_city('London') == (51.5, -0.1, 'London')
    assert calls == ['London']
    locations.geocode_city.cache_clear()


def test_cache_hits_and_separates_queries(client):
    path = '/api/v1/current?lat=40.7&lon=-74&tz=UTC'
    with patch.object(service, 'get_moon_phase', wraps=service.get_moon_phase) as calculate:
        first = client.get(path)
        second = client.get(path)
        third = client.get('/api/v1/current?lat=40.7&lon=-74&tz=America/New_York')
    assert first.headers['X-Cache'] == 'MISS'
    assert second.headers['X-Cache'] == 'HIT'
    assert first.data == second.data
    assert third.headers['X-Cache'] == 'MISS'
    assert calculate.call_count == 2


def test_cache_entry_expires(client):
    path = '/api/v1/current?lat=40.7&lon=-74&tz=UTC'
    client.get(path)
    key, (_, body, headers) = next(iter(service.response_cache.entries.items()))
    service.response_cache.entries[key] = (0, body, headers)
    assert client.get(path).headers['X-Cache'] == 'MISS'


def test_rss_is_cached(client):
    path = '/api/v1/rss?lat=40.7&lon=-74&tz=UTC'
    first = client.get(path)
    second = client.get(path)
    assert first.status_code == 200
    assert first.headers['X-Cache'] == 'MISS'
    assert second.headers['X-Cache'] == 'HIT'
    assert second.mimetype == 'application/rss+xml'
    assert first.data == second.data


@pytest.mark.parametrize('endpoint,field', [('next', 'events'), ('distance', 'current'),
                                             ('eclipses', 'eclipses')])
def test_other_endpoint_contracts(client, endpoint, field):
    response = client.get(f'/api/v1/{endpoint}?lat=40.7&lon=-74&tz=UTC')
    assert response.status_code == 200
    assert {'location', 'timezone', field} <= response.get_json().keys()


def test_next_events_are_sorted(client):
    response = client.get('/api/v1/next?lat=40.7&lon=-74&tz=UTC')
    times = [event['utc_time'] for event in response.get_json()['events']]
    assert times == sorted(times)


def test_polar_location_responds(client):
    response = client.get('/api/v1/current?lat=78.2232&lon=15.6469&tz=Arctic/Longyearbyen')
    assert response.status_code == 200
    assert {'moonrise', 'moonset'} <= response.get_json()['today'].keys()


def test_cache_expires_before_future_event():
    cache = service.ResponseCache()
    now = datetime.now(timezone.utc)
    with service.app.test_request_context('/api/v1/next?lat=0&lon=0&tz=UTC'):
        cache.lookup()
        response = service.jsonify({'events': [{'utc_time': (now + timedelta(seconds=3)).isoformat()}]})
        with patch('response_cache.time.monotonic', return_value=100):
            cache.store(response, service.local_day_bounds)
        expires = next(iter(cache.entries.values()))[0]
        assert 100 < expires <= 103


def test_cache_expires_at_local_midnight():
    cache = service.ResponseCache()
    with service.app.test_request_context('/api/v1/current?lat=0&lon=0&tz=UTC'):
        cache.lookup()
        response = service.jsonify({'timezone': 'UTC'})
        def near_midnight(now, tz):
            return now - timedelta(hours=23), now + timedelta(seconds=2)
        with patch('response_cache.time.monotonic', return_value=100):
            cache.store(response, near_midnight)
        expires = next(iter(cache.entries.values()))[0]
        assert 100 < expires <= 102


def test_event_that_passes_during_calculation_is_not_cached():
    cache = service.ResponseCache()
    now = datetime.now(timezone.utc)
    with service.app.test_request_context('/api/v1/next?lat=0&lon=0&tz=UTC'):
        cache.lookup()
        service.g.cache_started = now - timedelta(seconds=5)
        response = service.jsonify({'events': [{'utc_time': (now - timedelta(seconds=1)).isoformat()}]})
        cache.store(response, service.local_day_bounds)
        assert not cache.entries


def test_secret_checked_even_for_cached_response(client, monkeypatch):
    path = '/api/v1/current?lat=0&lon=0&tz=UTC'
    monkeypatch.setenv('RAPIDAPI_PROXY_SECRET', 'test-secret')
    assert client.get('/health').status_code == 200
    assert client.get(path).status_code == 403
    assert client.get(path, headers={'X-RapidAPI-Proxy-Secret': 'wrong'}).status_code == 403
    assert client.get(path, headers={'X-RapidAPI-Proxy-Secret': 'test-secret'}).status_code == 200
    assert client.get(path).status_code == 403
    assert client.get(path, headers={'X-RapidAPI-Proxy-Secret': 'test-secret'}).headers['X-Cache'] == 'HIT'


def test_required_secret_fails_closed_at_startup():
    env = os.environ.copy()
    env.pop('RAPIDAPI_PROXY_SECRET', None)
    env['RAPIDAPI_AUTH_REQUIRED'] = 'true'
    result = subprocess.run([sys.executable, '-c', 'import moon_service'], env=env,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode != 0
    assert 'RAPIDAPI_AUTH_REQUIRED requires RAPIDAPI_PROXY_SECRET' in result.stderr
