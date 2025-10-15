FROM python:3.14-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY moon_service.py .

# Pre-download ephemeris
RUN python -c "from skyfield.api import load; load('de421.bsp')"

EXPOSE 5000

CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "2", "--timeout", "30", "moon_service:app"]
