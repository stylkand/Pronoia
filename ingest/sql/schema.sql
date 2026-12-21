-- Pronoia schema. Idempotent: safe to run on every ingest.
-- All geometry is stored in EPSG:2100 (GGRS87 / Greek Grid) so distances are in metres.

CREATE EXTENSION IF NOT EXISTS postgis;
CREATE SCHEMA IF NOT EXISTS raw;   -- staging tables written by ogr2ogr

-- Lower-case and strip Greek accents/final sigma so "Σχολείο" matches "σχολειο".
CREATE OR REPLACE FUNCTION fs_fold(t text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT translate(lower(coalesce(t, '')), 'άέήίόύώϊϋΐΰς', 'αεηιουωιυιυσ')
$$;

-- River basin district outline (union of its basins).
CREATE TABLE IF NOT EXISTS rbd (
  code  text PRIMARY KEY,
  geom  geometry(MultiPolygon, 2100) NOT NULL
);

-- Flood hazard zones, subdivided into small polygons for fast spatial joins and tiles.
CREATE TABLE IF NOT EXISTS flood_zone (
  id        bigserial PRIMARY KEY,
  rbd       text NOT NULL,
  scenario  int  NOT NULL CHECK (scenario IN (50, 100, 1000)),  -- return period in years
  geom      geometry(Polygon, 2100) NOT NULL
);
CREATE INDEX IF NOT EXISTS flood_zone_geom_idx ON flood_zone USING gist (geom);
CREATE INDEX IF NOT EXISTS flood_zone_rbd_idx  ON flood_zone (rbd, scenario);

-- Recorded past flood events (points). Original attributes kept as JSON.
CREATE TABLE IF NOT EXISTS historical_flood (
  id     bigserial PRIMARY KEY,
  rbd    text NOT NULL,
  props  jsonb NOT NULL DEFAULT '{}'::jsonb,
  geom   geometry(Point, 2100) NOT NULL
);
CREATE INDEX IF NOT EXISTS historical_flood_geom_idx ON historical_flood USING gist (geom);

CREATE TABLE IF NOT EXISTS region (
  id    serial PRIMARY KEY,
  name  text NOT NULL,
  geom  geometry(MultiPolygon, 2100) NOT NULL
);
CREATE INDEX IF NOT EXISTS region_geom_idx ON region USING gist (geom);

CREATE TABLE IF NOT EXISTS municipality (
  id    serial PRIMARY KEY,
  name  text NOT NULL,
  geom  geometry(MultiPolygon, 2100) NOT NULL
);
CREATE INDEX IF NOT EXISTS municipality_geom_idx ON municipality USING gist (geom);
ALTER TABLE municipality ADD COLUMN IF NOT EXISTS region_id int;

-- Public buildings (from OpenStreetMap).
CREATE TABLE IF NOT EXISTS building (
  id         bigserial PRIMARY KEY,
  osm_ref    text UNIQUE NOT NULL,          -- e.g. n123, w456, r789
  kind       text NOT NULL,
  name       text,
  name_norm  text GENERATED ALWAYS AS (fs_fold(name)) STORED,
  tags       jsonb NOT NULL DEFAULT '{}'::jsonb,
  geom       geometry(Point, 2100) NOT NULL
);
CREATE INDEX IF NOT EXISTS building_geom_idx ON building USING gist (geom);

CREATE TABLE IF NOT EXISTS ingest_run (
  id           serial PRIMARY KEY,
  started_at   timestamptz NOT NULL DEFAULT now(),
  finished_at  timestamptz,
  rbds         text[] NOT NULL,
  counts       jsonb
);
