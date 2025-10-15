FROM python:3.14-slim

WORKDIR /app

# Copy requirements first for better caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application files
COPY moon_service.py .

# Download the DE421 ephemeris file from NASA JPL
RUN python -c "from skyfield.api import load; load('de421.bsp')"

# Expose port 8000 (standard gunicorn port)
EXPOSE 8000

# Run gunicorn with production settings
# - 4 workers (adjust based on your server's CPU cores)
# - Bind to all interfaces on port 8000
# - Set timeout to 120 seconds for longer calculations
# - Enable access logging
CMD ["gunicorn", "--workers=2", "--bind=0.0.0.0:8000", "--timeout=120", "--access-logfile=-", "--error-logfile=-", "moon_service:app"]
