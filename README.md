# Moon Service API

A Flask API for Moon phases, position, rise and set times, apsides and lunar eclipses. Calculations use [Skyfield](https://rhodesmill.org/skyfield/) and the JPL DE421 ephemeris; no astronomy API or database is needed at runtime.

## Endpoints

All `/api/v1` endpoints accept `lat` and `lon`, or a `city`. Latitude must be between -90 and 90, longitude between -180 and 180. Coordinates must be finite numbers. If supplied, `tz` must be a valid IANA timezone such as `America/New_York` or `UTC`. Otherwise the timezone is detected from the coordinates, with UTC as a fallback. Explicit `tz` is honored for both city and coordinate requests. If both city and coordinates are supplied, city takes precedence.

| Endpoint | Response |
| --- | --- |
| `/api/v1/current` | Current phase, illumination, distance, position, today's rise/set and next full Moon |
| `/api/v1/next` | Upcoming phases, rise/set, perigee, apogee and nearby eclipses |
| `/api/v1/distance` | Current geocentric distance and next perigee/apogee |
| `/api/v1/eclipses` | Lunar eclipses in the next 730 days |
| `/api/v1/rss` | RSS feed of current status and upcoming events |
| `/health` | Lightweight JSON readiness check; no location or authentication required |

Example: `/api/v1/current?lat=40.7&lon=-74&tz=America/New_York`. All location errors return JSON with HTTP 400. A geocoding outage returns HTTP 503. Calls with invalid coordinates or timezones that previously fell back or failed internally now return 400.

### Interpretation

* `is_visible` means the Moon's centre has a geometric altitude above 0° at the given moment. It does not consider daylight, clouds, terrain or atmospheric refraction. Eclipse visibility is evaluated **at maximum eclipse**; some other part of the eclipse might be visible even if maximum is below the horizon.
* Rise/set predictions use Skyfield's standard Moon definition including average refraction and the Moon's apparent radius. Therefore a rise or set can occur when the centre's geometric altitude is below 0°. A missing rise or set is returned as `null`; this can occur at high latitudes or simply when no crossing occurs during the local day.
* Phase and illumination are geocentric. Phase labels cover ranges around the primary phases; the primary phase events in `/next` are specific instants. Distance is the geometric Earth-centre to Moon-centre distance, in km, miles or mean Earth radii as labeled. Perigee and apogee are refined numerical extrema.
* This service's supermoon rule is **at least 98% illuminated and distance below 360,000 km**. Other definitions exist.
* Times in machine-readable fields are ISO 8601 with UTC offsets. Formatted minute fields truncate seconds. DE421 covers roughly 1900–2050; searches also need ephemeris coverage for their full future window.

## Caching

Each process keeps up to 256 successful responses in memory. Exact request paths and query strings are cached separately (as are RSS host and scheme); errors aren't cached. `X-Cache` indicates `HIT` or `MISS`. Cached responses retain their original calculation timestamp. Default maximum ages:

| Endpoint | Maximum age |
| --- | --- |
| `/current` | 60 seconds |
| `/next`, `/distance`, `/rss` | 5 minutes |
| `/eclipses` | 1 hour |

Entries expire earlier at local midnight or when a returned future event passes. They also disappear on restart, sleep, or eviction. Gunicorn workers and separate containers do **not** share cache entries; the default is one worker. A cache in front of the container would be needed to serve a hit without waking a sleeping instance.

City lookups use a bounded process-local cache. The default geocoder is [Nominatim](https://operations.osmfoundation.org/policies/nominatim/), with a shared on-host lock spacing upstream calls by at least 1.1 seconds. The public service's policy limits the entire application to one request per second, requires application identification and attribution, and restricts bulk and systematic use. This lock does **not** coordinate independent containers or servers, including overlapping deployments; use a suitably licensed provider or a coordinated service if running multiple instances. Configure `GEOCODER_DOMAIN` to a compatible Nominatim provider and `GEOCODER_USER_AGENT` to identify your application. Default city data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).

## Running locally

Python 3.12 is used by the container. From this directory:

```sh
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# One-time download; the ephemeris is not checked into Git.
python -c "from skyfield.api import load; load('de421.bsp')"
gunicorn -c gunicorn.conf.py moon_service:app
```

Alternatively, `docker build -t moon-service .` and `docker run --rm -p 8000:8000 moon-service`. The Docker build downloads DE421 once and includes it in the image. The application uses the file relative to its own module, not the working directory, and fails clearly at startup if it is missing. Set `EPHEMERIS_PATH` to use another local copy of DE421.

For tests, install `pytest` in the environment and run `python -m pytest tests`. Tests use the local ephemeris and mock geocoding; they do not call a live geocoder.

## Configuration and deployment

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `PORT` | `8000` | HTTP listen port, supplied by hosts such as Railway |
| `WEB_CONCURRENCY` | `1` | Gunicorn workers; more workers use more memory and have separate caches |
| `GUNICORN_TIMEOUT` | `120` | Worker timeout in seconds |
| `EPHEMERIS_PATH` | `de421.bsp` next to the app | Local ephemeris path |
| `RAPIDAPI_PROXY_SECRET` | unset | Validate `X-RapidAPI-Proxy-Secret` when set |
| `RAPIDAPI_AUTH_REQUIRED` | unset | Set to `true` to fail startup if the secret is missing |
| `GEOCODER_DOMAIN` | `nominatim.openstreetmap.org` | Nominatim-compatible service hostname |
| `GEOCODER_USER_AGENT` | `moon-service` | Geocoder identification |
| `CORS_ALLOWED_ORIGINS` | `https://cirrus365.github.io` | Comma-separated browser origins allowed to read `/api/v1/` responses; set to an empty string to disable |

The Dockerfile works with container platforms that supply a `PORT`. On Railway, set a healthcheck path of `/health`, configure the variables above, and start with a single worker. Test cold-start latency, the expensive endpoints, and peak memory against the free plan before switching live traffic. The healthcheck is unauthenticated and does not call the geocoder. Keep secrets in the platform's environment configuration, never in Git. The supplied `docker-compose.yml` references a published image; rebuilding this repository doesn't automatically update that image.

### GitHub Pages dashboard

The static dashboard in `docs/` queries the Moon Service at `https://moon-api.noip.at`. It offers city or coordinate searches for current conditions, upcoming events, distance, eclipses and RSS. To publish it:

1. Push the changes to GitHub. In the repository's **Settings → Pages**, select **Deploy from a branch**, branch `main`, and folder `/docs`, then save. The expected address is `https://cirrus365.github.io/moon-serviceAPI/`.
2. Deploy the updated API backend as well. If using the supplied Compose setup, build and publish the updated `cmos333/moon-service` image (or configure Compose to use your updated image), then pull and restart the service. Deploying the static page alone does not add CORS to the running backend.
3. The default `CORS_ALLOWED_ORIGINS` allows `https://cirrus365.github.io`. For a different Pages account, a custom domain, or local development, configure the exact origins, including scheme and port, as a comma-separated list. For example: `CORS_ALLOWED_ORIGINS=https://cirrus365.github.io,http://localhost:8080`. The API sends `Vary: Origin` and applies the policy to both cached responses and errors. CORS only controls browser access; it is not authentication.
4. To test locally, run `python -m http.server 8080 --directory docs` and visit `http://localhost:8080`. By default the page still calls the deployed API; add the local origin to the deployed API's CORS configuration, or edit `API_BASE` in `docs/app.js` to point at a local backend and configure that backend to allow the local origin.

The dashboard calls the API directly without credentials. If `RAPIDAPI_PROXY_SECRET` is enabled, these requests will receive 403; use an appropriately authorized server-side gateway instead of putting the secret in the page. CORS does not bypass authentication.

### RapidAPI origin protection

By default, authentication is disabled for local development and existing deployments. For production, copy your API's proxy secret from the RapidAPI dashboard into `RAPIDAPI_PROXY_SECRET` and set `RAPIDAPI_AUTH_REQUIRED=true`. Every path other than `/health` then requires a matching `X-RapidAPI-Proxy-Secret`; verification happens before cache lookup. Use HTTPS between RapidAPI and your host. Verify that a request through RapidAPI succeeds and a direct request without the secret returns 403 before directing production traffic to the new deployment. The secret does not itself configure RapidAPI, network firewalls, or the separate iCal service in Compose.
