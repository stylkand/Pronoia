"""All SQL used by the API. Each function takes a Database and returns plain Python data."""
from __future__ import annotations

from .filters import Filters

EXPOSURE_COLUMNS = """
  e.id, e.osm_ref, e.kind, e.name, e.municipality_id, e.municipality, e.region_id, e.region,
  e.risk, e.risk_rank, e.in_50, e.in_100, e.in_1000, e.dist_m, e.hist_500m
"""


def is_ready(db) -> bool:
    return bool(db.value("SELECT to_regclass('public.building_exposure') IS NOT NULL AS ready"))


def last_run(db) -> dict | None:
    return db.one(
        "SELECT id, rbds, started_at::text AS started_at, finished_at::text AS finished_at "
        "FROM ingest_run WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1"
    )


def meta(db) -> dict:
    return {
        "last_run": last_run(db),
        "regions": db.all(
            "SELECT r.id, r.name, count(e.id)::int AS facilities "
            "FROM region r JOIN building_exposure e ON e.region_id = r.id "
            "GROUP BY r.id, r.name ORDER BY r.name"
        ),
        "municipalities": db.all(
            "SELECT m.id, m.name, m.region_id, count(e.id)::int AS facilities "
            "FROM municipality m JOIN building_exposure e ON e.municipality_id = m.id "
            "GROUP BY m.id, m.name, m.region_id ORDER BY m.name"
        ),
        "bounds": db.one(
            "SELECT ST_XMin(b) AS west, ST_YMin(b) AS south, ST_XMax(b) AS east, ST_YMax(b) AS north "
            "FROM (SELECT ST_Extent(ST_Transform(geom, 4326))::geometry AS b FROM rbd) x"
        ),
        "historical_floods": db.value("SELECT count(*)::int AS n FROM historical_flood"),
    }


def summary(db, f: Filters) -> dict:
    where, params = f.where()
    rows = db.all(
        f"SELECT e.kind, e.risk, count(*)::int AS n FROM building_exposure e {where} "
        "GROUP BY e.kind, e.risk",
        params,
    )
    by_risk: dict[str, int] = {}
    by_kind: dict[str, dict[str, int]] = {}
    for r in rows:
        by_risk[r["risk"]] = by_risk.get(r["risk"], 0) + r["n"]
        by_kind.setdefault(r["kind"], {})[r["risk"]] = r["n"]
    total = sum(by_risk.values())
    in_zone = sum(by_risk.get(k, 0) for k in ("high", "medium", "low"))
    return {"total": total, "in_zone": in_zone, "by_risk": by_risk, "by_kind": by_kind}


def municipality_ranking(db, f: Filters, limit: int = 100) -> list[dict]:
    # Ranking compares municipalities, so it keeps the region filter but ignores the municipality one.
    g = Filters(region_id=f.region_id, kinds=f.kinds)
    where, params = g.where()
    params["limit"] = limit
    return db.all(
        f"""
        SELECT e.municipality_id AS id, e.municipality AS name, e.region AS region,
               count(*)::int AS total,
               count(*) FILTER (WHERE e.risk = 'high')::int   AS high,
               count(*) FILTER (WHERE e.risk = 'medium')::int AS medium,
               count(*) FILTER (WHERE e.risk = 'low')::int    AS low,
               count(*) FILTER (WHERE e.risk_rank >= 2)::int  AS in_zone,
               round(100.0 * count(*) FILTER (WHERE e.risk_rank >= 2) / count(*), 1) AS pct_in_zone
        FROM building_exposure e
        {where} {"AND" if where else "WHERE"} e.municipality_id IS NOT NULL
        GROUP BY e.municipality_id, e.municipality, e.region
        HAVING count(*) FILTER (WHERE e.risk_rank >= 2) > 0
        ORDER BY in_zone DESC, pct_in_zone DESC, name
        LIMIT %(limit)s
        """,
        params,
    )


def buildings_geojson(db, f: Filters) -> dict:
    where, params = f.where()
    rows = db.all(
        f"""
        SELECT e.id, e.name, e.kind, e.risk, e.risk_rank,
               ST_X(ST_Transform(e.geom, 4326)) AS lon, ST_Y(ST_Transform(e.geom, 4326)) AS lat
        FROM building_exposure e {where}
        ORDER BY e.risk_rank, e.id
        """,
        params,
    )
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": r["id"],
                "geometry": {"type": "Point", "coordinates": [round(r["lon"], 6), round(r["lat"], 6)]},
                "properties": {k: r[k] for k in ("id", "name", "kind", "risk", "risk_rank")},
            }
            for r in rows
        ],
    }


def building_detail(db, building_id: int) -> dict | None:
    row = db.one(
        f"""
        SELECT {EXPOSURE_COLUMNS},
               ST_X(ST_Transform(e.geom, 4326)) AS lon, ST_Y(ST_Transform(e.geom, 4326)) AS lat,
               b.tags
        FROM building_exposure e JOIN building b ON b.id = e.id
        WHERE e.id = %(id)s
        """,
        {"id": building_id},
    )
    if not row:
        return None
    row["nearby_floods"] = db.all(
        """
        SELECT f.id, round(ST_Distance(f.geom, e.geom)::numeric) AS dist_m, f.props
        FROM historical_flood f, building_exposure e
        WHERE e.id = %(id)s AND ST_DWithin(f.geom, e.geom, 500)
        ORDER BY ST_Distance(f.geom, e.geom)
        LIMIT 10
        """,
        {"id": building_id},
    )
    return row


def search(db, q: str, limit: int = 12) -> list[dict]:
    return db.all(
        """
        SELECT e.id, e.name, e.kind, e.risk, e.municipality, e.region
        FROM building_exposure e
        WHERE e.name_norm LIKE '%%' || fs_fold(%(q)s) || '%%'
        ORDER BY (e.name_norm LIKE fs_fold(%(q)s) || '%%') DESC, e.risk_rank DESC, e.name
        LIMIT %(limit)s
        """,
        {"q": q, "limit": limit},
    )


def export_rows(db, f: Filters) -> list[dict]:
    where, params = f.where()
    return db.all(
        f"""
        SELECT {EXPOSURE_COLUMNS},
               round(ST_X(ST_Transform(e.geom, 4326))::numeric, 6) AS lon,
               round(ST_Y(ST_Transform(e.geom, 4326))::numeric, 6) AS lat
        FROM building_exposure e {where}
        ORDER BY e.risk_rank DESC, e.municipality, e.name
        """,
        params,
    )


def historical_geojson(db) -> dict:
    rows = db.all(
        "SELECT id, ST_X(ST_Transform(geom, 4326)) AS lon, ST_Y(ST_Transform(geom, 4326)) AS lat "
        "FROM historical_flood"
    )
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "id": r["id"], "properties": {"id": r["id"]},
             "geometry": {"type": "Point", "coordinates": [round(r["lon"], 6), round(r["lat"], 6)]}}
            for r in rows
        ],
    }


def tolerance_for_zoom(z: int) -> float:
    """Simplification tolerance in metres: about half a screen pixel; none when zoomed in."""
    if z >= 14:
        return 0.0
    return 156543.03 / (2 ** z) / 2


def zone_tile(db, z: int, x: int, y: int) -> bytes:
    row = db.one(
        """
        WITH env AS (SELECT ST_TileEnvelope(%(z)s, %(x)s, %(y)s) AS e),
        env2100 AS (SELECT ST_Transform(e, 2100) AS e FROM env),
        feats AS (
          SELECT z.scenario,
                 ST_AsMVTGeom(
                   ST_Transform(
                     CASE WHEN %(tol)s > 0 THEN ST_SimplifyPreserveTopology(z.geom, %(tol)s) ELSE z.geom END,
                     3857),
                   env.e, 4096, 64, true) AS geom
          FROM flood_zone z, env, env2100
          WHERE z.geom && env2100.e
        )
        SELECT ST_AsMVT(feats, 'zones', 4096, 'geom') AS tile FROM feats WHERE geom IS NOT NULL
        """,
        {"z": z, "x": x, "y": y, "tol": tolerance_for_zoom(z)},
    )
    tile = row["tile"] if row else None
    return bytes(tile) if tile else b""
