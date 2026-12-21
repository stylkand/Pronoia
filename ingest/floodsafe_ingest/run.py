"""Ingest pipeline: flood zones + historical floods + municipalities + buildings -> exposure table.

Run inside the ingest container:  python -m floodsafe_ingest.run
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from . import osm, wfs
from .columns import choose_name_column
from .config import Settings, ogr_dsn

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def log(msg: str) -> None:
    print(msg, flush=True)


def run_sql_file(conn: psycopg.Connection, name: str) -> None:
    conn.execute((SQL_DIR / name).read_text(encoding="utf-8"))


def ogr_load(settings: Settings, layer: str, table: str) -> None:
    """Copy a WFS layer into raw.<table>, reprojected to EPSG:2100."""
    cmd = [
        "ogr2ogr", "-f", "PostgreSQL", ogr_dsn(settings.database_url),
        f"WFS:{settings.wfs_url}", layer,
        "-nln", f"raw.{table}", "-overwrite",
        "-lco", "GEOMETRY_NAME=geom", "-lco", "SPATIAL_INDEX=NONE",
        "-t_srs", "EPSG:2100", "-nlt", "GEOMETRY",
        "--config", "OGR_WFS_PAGING_ALLOWED", "ON",
        "--config", "OGR_WFS_PAGE_SIZE", "1000",
        "--config", "PG_USE_COPY", "YES",
    ]
    t0 = time.time()
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ogr2ogr failed for {layer}:\n{res.stderr.strip()[-2000:]}")
    log(f"    loaded {layer} in {time.time() - t0:.0f}s")


def raw(table: str) -> sql.Composed:
    return sql.SQL("raw.{}").format(sql.Identifier(table))


def load_rbd(conn: psycopg.Connection, s: Settings, rbd: str, layers: set[str]) -> dict:
    counts: dict[str, int] = {}
    tag = rbd.lower()

    # 1. District outline from its basins
    layer = wfs.basins_layer(rbd)
    if layer not in layers:
        raise RuntimeError(f"{layer} is not on the WFS server; is {rbd} a valid district?")
    ogr_load(s, layer, f"{tag}_basins")
    conn.execute("DELETE FROM rbd WHERE code = %s", (rbd,))
    conn.execute(sql.SQL(
        "INSERT INTO rbd (code, geom) "
        "SELECT %s, ST_Multi(ST_CollectionExtract(ST_Union(ST_MakeValid(ST_Force2D(ST_CurveToLine(geom)))), 3)) FROM {}"
    ).format(raw(f"{tag}_basins")), (rbd,))

    # 2. Flood zones per return period
    conn.execute("DELETE FROM flood_zone WHERE rbd = %s", (rbd,))
    for scenario in wfs.SCENARIOS:
        layer = wfs.zone_layer(rbd, scenario)
        if layer not in layers:
            log(f"    (no {scenario}-year layer for {rbd}, skipping)")
            continue
        table = f"{tag}_zone_{scenario}"
        ogr_load(s, layer, table)
        cur = conn.execute(sql.SQL(
            """
            INSERT INTO flood_zone (rbd, scenario, geom)
            SELECT %s, %s, d.geom
            FROM {} r,
                 LATERAL ST_Dump(ST_CollectionExtract(ST_MakeValid(ST_Force2D(ST_CurveToLine(r.geom))), 3)) AS p,
                 LATERAL ST_Subdivide(p.geom, 255) AS sub(geom),
                 LATERAL ST_Dump(sub.geom) AS d
            WHERE r.geom IS NOT NULL AND NOT ST_IsEmpty(d.geom)
            """
        ).format(raw(table)), (rbd, scenario))
        counts[f"zones_{scenario}"] = cur.rowcount

    # 3. Historical floods (optional layer)
    conn.execute("DELETE FROM historical_flood WHERE rbd = %s", (rbd,))
    layer = wfs.historical_layer(rbd)
    if layer in layers:
        table = f"{tag}_historical"
        ogr_load(s, layer, table)
        cur = conn.execute(sql.SQL(
            """
            INSERT INTO historical_flood (rbd, props, geom)
            SELECT %s, to_jsonb(r) - 'geom' - 'ogc_fid', ST_PointOnSurface(ST_Force2D(r.geom))
            FROM {} r
            WHERE r.geom IS NOT NULL AND NOT ST_IsEmpty(r.geom)
            """
        ).format(raw(table)), (rbd,))
        counts["historical_floods"] = cur.rowcount
    else:
        log(f"    (no historical floods layer for {rbd})")
    return counts


def load_municipalities(conn: psycopg.Connection, s: Settings) -> int:
    ogr_load(s, wfs.MUNICIPALITIES_LAYER, "municipalities")
    cols = [r[0] for r in conn.execute(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'raw' AND table_name = 'municipalities'
          AND data_type IN ('character varying', 'text', 'character')
        """
    ).fetchall()]
    samples = {}
    for c in cols:
        rows = conn.execute(
            sql.SQL("SELECT {}::text FROM raw.municipalities LIMIT 60").format(sql.Identifier(c))
        ).fetchall()
        samples[c] = [r[0] for r in rows]
    name_col = choose_name_column(samples, os.environ.get("MUNICIPALITY_NAME_COLUMN") or None)
    log(f"    municipality name column: {name_col!r} (e.g. {samples[name_col][:3]})")

    conn.execute("TRUNCATE municipality RESTART IDENTITY")
    cur = conn.execute(sql.SQL(
        """
        INSERT INTO municipality (name, geom)
        SELECT m.{name}, ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_Force2D(ST_CurveToLine(m.geom))), 3))
        FROM raw.municipalities m
        WHERE m.geom IS NOT NULL AND nullif(trim(m.{name}::text), '') IS NOT NULL
          AND EXISTS (SELECT 1 FROM rbd WHERE ST_Intersects(rbd.geom, m.geom))
        """
    ).format(name=sql.Identifier(name_col)))
    return cur.rowcount


def load_buildings(conn: psycopg.Connection, s: Settings) -> int:
    s_, w, n, e = conn.execute(
        "SELECT ST_YMin(b), ST_XMin(b), ST_YMax(b), ST_XMax(b) "
        "FROM (SELECT ST_Extent(ST_Transform(geom, 4326))::geometry AS b FROM rbd) x"
    ).fetchone()
    log(f"    Overpass bbox: {s_:.3f},{w:.3f},{n:.3f},{e:.3f}")
    rows = osm.parse_elements(osm.fetch(s.overpass_url, osm.build_query((s_, w, n, e))))
    log(f"    {len(rows)} facilities returned")

    conn.execute("TRUNCATE building RESTART IDENTITY")
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO building (osm_ref, kind, name, tags, geom)
            VALUES (%s, %s, %s, %s, ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), 2100))
            """,
            [(r["osm_ref"], r["kind"], r["name"], Jsonb(r["tags"]),
              r["lon"], r["lat"]) for r in rows],
        )
    # Keep only buildings inside the loaded districts (the bbox is wider than the outline).
    conn.execute(
        "DELETE FROM building b WHERE NOT EXISTS (SELECT 1 FROM rbd WHERE ST_Intersects(rbd.geom, b.geom))"
    )
    return conn.execute("SELECT count(*) FROM building").fetchone()[0]


def main() -> int:
    s = Settings.from_env()
    log(f"Floodsafe ingest for {', '.join(s.rbds)}")
    with psycopg.connect(s.database_url, autocommit=True) as conn:
        run_sql_file(conn, "schema.sql")
        run_id = conn.execute(
            "INSERT INTO ingest_run (rbds) VALUES (%s) RETURNING id", (s.rbds,)
        ).fetchone()[0]

        log("[1/5] Listing flood layers")
        layers = wfs.list_layers(s.wfs_url)
        log(f"    {len(layers)} layers available")

        counts: dict[str, object] = {}
        # Districts we are not loading this time are removed so the map matches RBDS.
        conn.execute("DELETE FROM rbd WHERE NOT (code = ANY(%s))", (s.rbds,))
        conn.execute("DELETE FROM flood_zone WHERE NOT (rbd = ANY(%s))", (s.rbds,))
        conn.execute("DELETE FROM historical_flood WHERE NOT (rbd = ANY(%s))", (s.rbds,))

        log("[2/5] Flood zones and historical floods")
        for rbd in s.rbds:
            log(f"  {rbd}")
            counts[rbd] = load_rbd(conn, s, rbd, layers)

        log("[3/5] Municipalities")
        counts["municipalities"] = load_municipalities(conn, s)

        log("[4/5] Buildings from OpenStreetMap")
        counts["buildings"] = load_buildings(conn, s)

        log("[5/5] Computing exposure")
        run_sql_file(conn, "analysis.sql")
        summary = dict(conn.execute(
            "SELECT risk, count(*) FROM building_exposure GROUP BY risk ORDER BY max(risk_rank) DESC"
        ).fetchall())
        counts["exposure"] = summary
        conn.execute(
            "UPDATE ingest_run SET finished_at = now(), counts = %s WHERE id = %s",
            (Jsonb(counts), run_id),
        )

    log("Done.")
    log(json.dumps(counts, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # show a clean message instead of a long traceback
        print(f"\nIngest failed: {exc}", file=sys.stderr)
        sys.exit(1)
