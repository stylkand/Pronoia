FROM python:3.12-slim

# gdal-bin provides ogr2ogr (WFS -> PostGIS)
RUN apt-get update \
 && apt-get install -y --no-install-recommends gdal-bin ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY floodsafe_ingest ./floodsafe_ingest
COPY sql ./sql

CMD ["python", "-m", "floodsafe_ingest.run"]
