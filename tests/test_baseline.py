"""API contract and astronomical reference checks."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import moon_service as service


@pytest.fixture
def client():
    service.app.config.update(TESTING=True)
    service.response_cache.clear()
    with service.app.test_client() as client:
        yield client


def test_current_contract(client):
    response = client.get('/api/v1/current?lat=40.7&lon=-74&tz=America/New_York')
    assert response.status_code == 200
    data = response.get_json()
    assert {'utc_time', 'local_time', 'timezone', 'location', 'phase',
            'illumination', 'distance', 'is_visible', 'today',
            'next_full_moon'} <= data.keys()
    assert isinstance(data['is_visible'], bool)
    assert 0 <= data['illumination'] <= 100
    assert 300000 < data['distance']['kilometers'] < 450000


def test_missing_location_returns_json_error(client):
    response = client.get('/api/v1/current')
    assert response.status_code == 400
    assert 'error' in response.get_json()


def test_next_full_moon_matches_us_naval_observatory():
    # USNO primary phases for 2024, published to the nearest minute:
    # https://aa.usno.navy.mil/calculated/moon/phases?year=2024
    now = datetime(2024, 4, 20, tzinfo=timezone.utc)
    with patch.object(service.ts, 'now', return_value=service.ts.utc(now)):
        event = service.next_lunar_event(service.ts, None, 'full')
    expected = datetime(2024, 4, 23, 23, 49, tzinfo=timezone.utc)
    assert abs(event.utc_datetime() - expected) < timedelta(minutes=1)


def test_rss_is_xml(client):
    response = client.get('/api/v1/rss?lat=40.7&lon=-74&tz=America/New_York')
    assert response.status_code == 200
    assert response.mimetype == 'application/rss+xml'
    assert b'<rss' in response.data
