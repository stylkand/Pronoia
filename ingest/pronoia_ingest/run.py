"""Ingest pipeline: flood zones + historical floods + regions/municipalities + buildings -> exposure table.

Run inside the ingest container:  python -m pronoia_ingest.run
"""
from __future__ import annotations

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

# Shapes from the ministry can be curved, 3D or invalid: make them plain, valid 2D polygons.
CLEAN_POLYGONS = "ST_CollectionExtract(ST_MakeValid(ST_Force2D(ST_CurveToLine({g}))), 3)"


def log(msg: str) -> None:
    print(msg, flush=True)


def run_sql_file(conn: psycopg.Connection, name: str) -> None:
    conn.execute((SQL_DIR / name).read_text(encoding="utf-8"))


def ogr_load(settings: Settings, layer: str, table: str) -> None:
    """Copy a WFS layer into raw.<table>, reprojected to EPSG:2100.

    The geometry column is generic: the server labels polygons as MultiSurface,
    and the SQL that reads raw.* normalises every shape anyway.
    """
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
        raise RuntimeError(f"{layer} is not on the WFS server")
    ogr_load(s, layer, f"{tag}_basins")
    conn.execute("DELETE FROM rbd WHERE code = %s", (rbd,))
    conn.execute(sql.SQL(
        "INSERT INTO rbd (code, geom) "
        "SELECT %s, ST_Multi(ST_CollectionExtract(ST_Union(" + CLEAN_POLYGONS.format(g="geom") + "), 3)) FROM {}"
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
                 LATERAL ST_Dump(""" + CLEAN_POLYGONS.format(g="r.geom") + """) AS p,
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
            SELECT %s, to_jsonb(r) - 'geom' - 'ogc_fid', ST_PointOnSurface(ST_Force2D(ST_CurveToLine(r.geom)))
            FROM {} r
            WHERE r.geom IS NOT NULL AND NOT ST_IsEmpty(r.geom)
            """
        ).format(raw(table)), (rbd,))
        counts["historical_floods"] = cur.rowcount
    else:
        log(f"    (no historical floods layer for {rbd})")
    return counts


def pick_name_column(conn: psycopg.Connection, table: str, env_override: str) -> str:
    """Find the column holding names in a raw.<table> whose schema we don't control."""
    cols = [r[0] for r in conn.execute(
        """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'raw' AND table_name = %s
          AND data_type IN ('character varying', 'text', 'character')
        """, (table,)
    ).fetchall()]
    samples = {}
    for c in cols:
        rows = conn.execute(
            sql.SQL("SELECT {}::text FROM {} LIMIT 80").format(sql.Identifier(c), raw(table))
        ).fetchall()
        samples[c] = [r[0] for r in rows]
    name_col = choose_name_column(samples, os.environ.get(env_override) or None)
    log(f"    name column for {table}: {name_col!r}, e.g. {[v for v in samples[name_col] if v][:4]}")
    log(f"    (all text columns: {sorted(samples)}; override with {env_override})")
    return name_col


def name_expr(col: str) -> sql.Composed:
    """Trimmed name, with blank or literal 'null' treated as missing."""
    return sql.SQL("nullif(nullif(trim({c}::text), ''), 'null')").format(c=sql.Identifier(col))


def load_regions(conn: psycopg.Connection, s: Settings) -> int:
    ogr_load(s, wfs.REGIONS_LAYER, "regions")
    col = pick_name_column(conn, "regions", "REGION_NAME_COLUMN")
    conn.execute("TRUNCATE region RESTART IDENTITY")
    cur = conn.execute(sql.SQL(
        """
        INSERT INTO region (name, geom)
        SELECT {name}, ST_Multi(""" + CLEAN_POLYGONS.format(g="r.geom") + """)
        FROM raw.regions r
        WHERE r.geom IS NOT NULL AND {name} IS NOT NULL
          AND EXISTS (SELECT 1 FROM rbd WHERE ST_Intersects(rbd.geom, r.geom))
        """
    ).format(name=name_expr(col)))
    return cur.rowcount


def load_municipalities(conn: psycopg.Connection, s: Settings) -> int:
    ogr_load(s, wfs.MUNICIPALITIES_LAYER, "municipalities")
    col = pick_name_column(conn, "municipalities", "MUNICIPALITY_NAME_COLUMN")
    conn.execute("TRUNCATE municipality RESTART IDENTITY")
    cur = conn.execute(sql.SQL(
        """
        INSERT INTO municipality (name, geom)
        SELECT {name}, ST_Multi(""" + CLEAN_POLYGONS.format(g="m.geom") + """)
        FROM raw.municipalities m
        WHERE m.geom IS NOT NULL AND {name} IS NOT NULL
          AND EXISTS (SELECT 1 FROM rbd WHERE ST_Intersects(rbd.geom, m.geom))
        """
    ).format(name=name_expr(col)))
    # Each municipality belongs to the region containing its interior point.
    conn.execute(
        """
        UPDATE municipality m SET region_id = (
          SELECT r.id FROM region r
          WHERE ST_Intersects(r.geom, ST_PointOnSurface(m.geom))
          ORDER BY r.id LIMIT 1
        )
        """
    )
    return cur.rowcount


def load_buildings(conn: psycopg.Connection, s: Settings) -> int:
    """One Overpass query per district (smaller, friendlier requests), merged by OSM id."""
    conn.execute("TRUNCATE building RESTART IDENTITY")
    boxes = conn.execute(
        "SELECT code, ST_YMin(b), ST_XMin(b), ST_YMax(b), ST_XMax(b) FROM ("
        "  SELECT code, ST_Extent(ST_Transform(geom, 4326))::geometry AS b FROM rbd GROUP BY code"
        ") x ORDER BY code"
    ).fetchall()
    for i, (code, s_, w, n, e) in enumerate(boxes):
        if i:
            time.sleep(5)  # be polite to the public Overpass server
        rows = osm.parse_elements(osm.fetch(s.overpass_url, osm.build_query((s_, w, n, e))))
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO building (osm_ref, kind, name, tags, geom)
                VALUES (%s, %s, %s, %s, ST_Transform(ST_SetSRID(ST_MakePoint(%s, %s), 4326), 2100))
                ON CONFLICT (osm_ref) DO NOTHING
                """,
                [(r["osm_ref"], r["kind"], r["name"], Jsonb(r["tags"]), r["lon"], r["lat"]) for r in rows],
            )
        log(f"    {code}: {len(rows)} facilities")
    # Keep only buildings inside the loaded districts (boxes are wider than the outlines).
    conn.execute(
        "DELETE FROM building b WHERE NOT EXISTS (SELECT 1 FROM rbd WHERE ST_Intersects(rbd.geom, b.geom))"
    )
    return conn.execute("SELECT count(*) FROM building").fetchone()[0]


def main() -> int:
    s = Settings.from_env()
    log(f"Pronoia ingest for {', '.join(s.rbds)}")
    with psycopg.connect(s.database_url, autocommit=True) as conn:
        run_sql_file(conn, "schema.sql")
        run_id = conn.execute(
            "INSERT INTO ingest_run (rbds) VALUES (%s) RETURNING id", (s.rbds,)
        ).fetchone()[0]

        log("[1/6] Listing flood layers")
        layers = wfs.list_layers(s.wfs_url)
        log(f"    {len(layers)} layers available")

        counts: dict[str, object] = {}
        # Districts not requested this time are removed so the map matches RBDS.
        conn.execute("DELETE FROM rbd WHERE NOT (code = ANY(%s))", (s.rbds,))
        conn.execute("DELETE FROM flood_zone WHERE NOT (rbd = ANY(%s))", (s.rbds,))
        conn.execute("DELETE FROM historical_flood WHERE NOT (rbd = ANY(%s))", (s.rbds,))

        log("[2/6] Flood zones and historical floods")
        failed: dict[str, str] = {}
        for rbd in s.rbds:
            log(f"  {rbd}")
            try:
                counts[rbd] = load_rbd(conn, s, rbd, layers)
            except Exception as exc:  # keep going: one bad district shouldn't sink the run
                failed[rbd] = str(exc).splitlines()[0][:300]
                log(f"    FAILED: {failed[rbd]}")
                for t in ("rbd", "flood_zone", "historical_flood"):
                    col = "code" if t == "rbd" else "rbd"
                    conn.execute(sql.SQL("DELETE FROM {} WHERE {} = %s").format(
                        sql.Identifier(t), sql.Identifier(col)), (rbd,))
        if len(failed) == len(s.rbds):
            raise RuntimeError("every district failed; see messages above")

        log("[3/6] Regions")
        counts["regions"] = load_regions(conn, s)

        log("[4/6] Municipalities")
        counts["municipalities"] = load_municipalities(conn, s)

        log("[5/6] Buildings from OpenStreetMap")
        counts["buildings"] = load_buildings(conn, s)

        log("[6/6] Computing exposure")
        run_sql_file(conn, "analysis.sql")
        counts["exposure"] = dict(conn.execute(
            "SELECT risk, count(*) FROM building_exposure GROUP BY risk ORDER BY max(risk_rank) DESC"
        ).fetchall())
        if failed:
            counts["failed_districts"] = failed
        loaded = [r for r in s.rbds if r not in failed]
        conn.execute(
            "UPDATE ingest_run SET finished_at = now(), rbds = %s, counts = %s WHERE id = %s",
            (loaded, Jsonb(counts), run_id),
        )

    log("Done.")
    for k, v in counts.items():
        log(f"  {k}: {v}")
    if failed:
        log(f"\nWARNING: {len(failed)} district(s) failed and were skipped: {', '.join(failed)}. "
            "Run make ingest again later to retry; it reloads every district in RBDS.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # show a clean message instead of a long traceback
        print(f"\nIngest failed: {exc}", file=sys.stderr)
        sys.exit(1)
