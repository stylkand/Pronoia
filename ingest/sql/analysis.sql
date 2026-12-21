-- Builds building_exposure: one row per building with its flood risk.
--
-- Risk levels (highest that applies):
--   high    inside the 50-year flood zone
--   medium  inside the 100-year flood zone
--   low     inside the 1000-year flood zone
--   nearby  within 100 m of any flood zone
--   none    otherwise

DROP TABLE IF EXISTS building_exposure_next;

CREATE TABLE building_exposure_next AS
WITH hits AS (
  SELECT b.id,
         bool_or(z.scenario = 50)   AS in_50,
         bool_or(z.scenario = 100)  AS in_100,
         bool_or(z.scenario = 1000) AS in_1000
  FROM building b
  JOIN flood_zone z ON ST_Intersects(z.geom, b.geom)
  GROUP BY b.id
),
base AS (
  SELECT b.id, b.osm_ref, b.kind, b.name, b.name_norm, b.geom,
         coalesce(h.in_50, false)   AS in_50,
         coalesce(h.in_100, false)  AS in_100,
         coalesce(h.in_1000, false) AS in_1000,
         near.dist_m,
         coalesce(hist.cnt, 0)      AS hist_500m,
         mun.id                     AS municipality_id,
         mun.name                   AS municipality,
         reg.id                     AS region_id,
         reg.name                   AS region
  FROM building b
  LEFT JOIN hits h ON h.id = b.id
  LEFT JOIN LATERAL (
    SELECT round(ST_Distance(z.geom, b.geom)::numeric, 1) AS dist_m
    FROM flood_zone z
    ORDER BY z.geom <-> b.geom
    LIMIT 1
  ) near ON true
  LEFT JOIN LATERAL (
    SELECT count(*)::int AS cnt
    FROM historical_flood f
    WHERE ST_DWithin(f.geom, b.geom, 500)
  ) hist ON true
  LEFT JOIN LATERAL (
    SELECT m.id, m.name, m.region_id
    FROM municipality m
    WHERE ST_Intersects(m.geom, b.geom)
    ORDER BY m.id
    LIMIT 1
  ) mun ON true
  LEFT JOIN region reg ON reg.id = mun.region_id
)
SELECT base.*,
       CASE
         WHEN in_50   THEN 'high'
         WHEN in_100  THEN 'medium'
         WHEN in_1000 THEN 'low'
         WHEN dist_m <= 100 THEN 'nearby'
         ELSE 'none'
       END AS risk,
       CASE
         WHEN in_50   THEN 4
         WHEN in_100  THEN 3
         WHEN in_1000 THEN 2
         WHEN dist_m <= 100 THEN 1
         ELSE 0
       END AS risk_rank
FROM base;

ALTER TABLE building_exposure_next ADD PRIMARY KEY (id);
CREATE INDEX ON building_exposure_next USING gist (geom);
CREATE INDEX ON building_exposure_next (municipality_id);
CREATE INDEX ON building_exposure_next (region_id);
CREATE INDEX ON building_exposure_next (risk_rank);

-- Swap in atomically so the API never sees a half-built table.
BEGIN;
DROP TABLE IF EXISTS building_exposure;
ALTER TABLE building_exposure_next RENAME TO building_exposure;
COMMIT;

ANALYZE building_exposure;
