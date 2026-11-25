FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1

COPY requirements.txt .
# Some architectures need to compile timezonefinder's C extension.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libffi-dev \
    && pip install --no-cache-dir -r requirements.txt \
    && apt-get purge -y build-essential libffi-dev \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

# Bundle the ephemeris at build time; requests and cold starts need no download.
RUN python -c "from skyfield.api import load; load('de421.bsp')"
COPY moon_service.py locations.py response_cache.py gunicorn.conf.py ./

EXPOSE 8000
CMD ["gunicorn", "-c", "gunicorn.conf.py", "moon_service:app"]
