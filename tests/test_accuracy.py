from datetime import datetime, timedelta, timezone

import pytest
import pytz
from skyfield.api import wgs84

import moon_service as service


@pytest.mark.parametrize('date, hours', [
    (datetime(2024, 3, 10, 16, tzinfo=timezone.utc), 23),
    (datetime(2024, 11, 3, 16, tzinfo=timezone.utc), 25),
])
def test_local_day_includes_dst_transition(date, hours):
    start, end = service.local_day_bounds(date, pytz.timezone('America/New_York'))
    assert end - start == timedelta(hours=hours)
    assert start <= date < end


def test_perigee_near_search_boundary():
    # Reference: https://www.astropixels.com/ephemeris/moon/moon2024.html
    expected = datetime(2024, 4, 7, 17, 54, tzinfo=timezone.utc)
    start = expected - timedelta(minutes=15)
    when, distance = service.find_moon_apsis(start, start + timedelta(days=30))
    assert abs(when - expected) < timedelta(minutes=5)
    assert abs(distance - 358850) < 20


def test_illumination_and_distance_against_ephemeris():
    # https://www.astropixels.com/ephemeris/moon/moon2024.html (00:00 UTC)
    t = service.ts.utc(datetime(2024, 4, 7, tzinfo=timezone.utc))
    assert abs(service.get_moon_phase(t)['illumination'] - 4.7) < 0.15
    assert abs(service.get_moon_distance(t) - 359335) < 20


def test_eclipse_against_skyfield_almanac_example():
    # https://rhodesmill.org/skyfield/almanac.html#lunar-eclipses
    start = datetime(2019, 1, 1, tzinfo=timezone.utc)
    end = datetime(2020, 1, 1, tzinfo=timezone.utc)
    eclipses = service.find_lunar_eclipses(start, end)
    assert [e['type'] for e in eclipses] == ['Total', 'Partial']
    assert abs(eclipses[0]['time'] - datetime(2019, 1, 21, 5, 12, tzinfo=timezone.utc)) < timedelta(minutes=1)


def test_skyfield_moonrise_reference():
    # https://rhodesmill.org/skyfield/almanac.html#moonrise-and-moonset
    observer = wgs84.latlon(40.8939, -83.8917)
    start = datetime(2023, 12, 27, tzinfo=timezone.utc)
    events = service.moon_rise_set_events(start, start + timedelta(days=2), observer)
    rises = [t.utc_datetime() for t, is_rise in events if is_rise]
    sets = [t.utc_datetime() for t, is_rise in events if not is_rise]
    assert abs(rises[0] - datetime(2023, 12, 27, 22, 40, 11, tzinfo=timezone.utc)) < timedelta(seconds=2)
    assert abs(sets[0] - datetime(2023, 12, 27, 13, 54, 47, tzinfo=timezone.utc)) < timedelta(seconds=2)


def test_polar_non_crossing_is_not_a_rise_or_set(monkeypatch):
    t = service.ts.utc(datetime(2024, 1, 1, tzinfo=timezone.utc))
    monkeypatch.setattr(service.almanac, 'find_risings', lambda *args: ([t], [False]))
    monkeypatch.setattr(service.almanac, 'find_settings', lambda *args: ([t], [False]))
    now = datetime(2024, 1, 1, tzinfo=timezone.utc)
    assert service.moon_rise_set_events(now, now + timedelta(days=1), wgs84.latlon(90, 0)) == []
