"""Small, per-process response cache for the read-only API."""
from collections import OrderedDict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from threading import Lock
import time
import xml.etree.ElementTree as ET

from flask import Response, g, request


TTLS = {
    '/api/v1/current': 60,
    '/api/v1/next': 300,
    '/api/v1/distance': 300,
    '/api/v1/rss': 300,
    '/api/v1/eclipses': 3600,
}


def _future_timestamps(value, now, depth=0):
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(child, (dict, list)):
                yield from _future_timestamps(child, now, depth + 1)
            elif key in ('utc_time', 'date', 'moonrise', 'moonset') and depth:
                yield from _future_timestamps(child, now, depth + 1)
    elif isinstance(value, list):
        for child in value:
            yield from _future_timestamps(child, now, depth + 1)
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if dt.tzinfo is not None and dt > now:
                yield dt
        except ValueError:
            pass


class ResponseCache:
    def __init__(self, max_entries=256):
        self.max_entries = max_entries
        self.entries = OrderedDict()
        self.lock = Lock()

    def clear(self):
        with self.lock:
            self.entries.clear()

    def key(self):
        # RSS contains its own URL; include host and proxy scheme in its key.
        return (request.path, request.query_string, request.host,
                request.scheme, request.headers.get('X-Forwarded-Proto', ''))

    def lookup(self):
        if request.method not in ('GET', 'HEAD') or request.path not in TTLS:
            return None
        g.cache_key = self.key()
        g.cache_started = datetime.now(timezone.utc)
        with self.lock:
            entry = self.entries.get(g.cache_key)
            if entry is None:
                return None
            expires, body, headers = entry
            if time.monotonic() >= expires:
                del self.entries[g.cache_key]
                return None
            self.entries.move_to_end(g.cache_key)
        g.cache_hit = True
        response = Response(body, status=200, headers=headers)
        response.headers['X-Cache'] = 'HIT'
        return response

    def store(self, response, local_day_bounds):
        if (not hasattr(g, 'cache_key') or getattr(g, 'cache_hit', False)
                or response.status_code != 200 or request.method != 'GET'):
            return response
        now = datetime.now(timezone.utc)
        ttl = TTLS[request.path]
        candidates = []
        if response.is_json:
            data = response.get_json()
            candidates.extend(_future_timestamps(data, g.cache_started))
            tz_name = data.get('timezone') if isinstance(data, dict) else None
        else:
            tz_name = getattr(g, 'cache_timezone', None)
            try:
                root = ET.fromstring(response.get_data())
                for item in root.findall('./channel/item/pubDate'):
                    dt = parsedate_to_datetime(item.text)
                    if dt.tzinfo is not None and dt > g.cache_started:
                        candidates.append(dt)
            except (ET.ParseError, ValueError, TypeError):
                return response
        if tz_name:
            import pytz
            _, midnight = local_day_bounds(g.cache_started, pytz.timezone(tz_name))
            candidates.append(midnight)
        if any(dt <= now for dt in candidates):
            response.headers['X-Cache'] = 'MISS'
            return response
        if candidates:
            ttl = min(ttl, min((dt - now).total_seconds() for dt in candidates))
        response.headers['X-Cache'] = 'MISS'
        if ttl <= 0:
            return response
        # Save only stable representation headers, not hop-by-hop headers.
        headers = {'Content-Type': response.headers['Content-Type']}
        with self.lock:
            self.entries[g.cache_key] = (time.monotonic() + ttl, response.get_data(), headers)
            self.entries.move_to_end(g.cache_key)
            while len(self.entries) > self.max_entries:
                self.entries.popitem(last=False)
        return response
