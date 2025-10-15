FROM python:3.9-slim

WORKDIR /app

# Copy requirements and install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Pre-download the ephemeris file during build
RUN python -c "from skyfield.api import load; load('de421.bsp')"

# Copy the application
COPY moon_service.py .

# Expose port
EXPOSE 5000

# Run the application
CMD ["python", "moon_service.py"]
