"""Pronoia HTTP API (Starlette)."""
from __future__ import annotations

import csv
import io
import os
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import queries
from .filters import BadRequest, Filters

CSV_COLUMNS = [
    "id", "name", "kind", "municipality", "region", "risk", "in_50", "in_100", "in_1000",
    "dist_m", "hist_500m", "lat", "lon", "osm_ref",
]


def error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def create_app(db) -> Starlette:
    def ready_or_503():
        if not queries.is_ready(db):
            return error(503, "No data yet. Run the ingest job: make ingest")
        return None

    def with_filters(handler):
        def wrapped(request: Request):
            if (resp := ready_or_503()) is not None:
                return resp
            try:
                f = Filters.from_query(request.query_params)
            except BadRequest as e:
                return error(400, str(e))
            return handler(request, f)
        return wrapped

    def health(request: Request):
        try:
            ready = queries.is_ready(db)
        except Exception as e:  # database down
            return error(503, f"database unavailable: {e.__class__.__name__}")
        return JSONResponse({"ok": True, "data_loaded": ready})

    def meta(request: Request):
        if (resp := ready_or_503()) is not None:
            return resp
        return JSONResponse(queries.meta(db))

    def summary(request: Request, f: Filters):
        return JSONResponse(queries.summary(db, f))

    def municipalities(request: Request, f: Filters):
        return JSONResponse(queries.municipality_ranking(db, f))

    def buildings(request: Request, f: Filters):
        return JSONResponse(queries.buildings_geojson(db, f))

    def building(request: Request):
        if (resp := ready_or_503()) is not None:
            return resp
        try:
            bid = int(request.path_params["id"])
        except ValueError:
            return error(400, "id must be an integer")
        row = queries.building_detail(db, bid)
        return JSONResponse(row) if row else error(404, "building not found")

    def search(request: Request):
        if (resp := ready_or_503()) is not None:
            return resp
        q = (request.query_params.get("q") or "").strip()
        if len(q) < 2:
            return JSONResponse([])
        return JSONResponse(queries.search(db, q[:80]))

    def export_csv(request: Request, f: Filters):
        rows = queries.export_rows(db, f)
        buf = io.StringIO()
        buf.write("\ufeff")  # BOM so Excel opens Greek text correctly
        w = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
        return Response(
            buf.getvalue(), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="pronoia-exposure.csv"'},
        )

    def historical(request: Request):
        if (resp := ready_or_503()) is not None:
            return resp
        return JSONResponse(queries.historical_geojson(db))

    def zone_tile(request: Request):
        try:
            z, x, y = (int(request.path_params[k]) for k in ("z", "x", "y"))
        except ValueError:
            return error(400, "bad tile coordinates")
        if not (0 <= z <= 22 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
            return error(400, "tile out of range")
        if not queries.is_ready(db):
            return Response(b"", media_type="application/vnd.mapbox-vector-tile")
        tile = queries.zone_tile(db, z, x, y)
        return Response(
            tile, media_type="application/vnd.mapbox-vector-tile",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @asynccontextmanager
    async def lifespan(app):
        if hasattr(db, "open"):
            db.open()
        yield
        if hasattr(db, "close"):
            db.close()

    routes = [
        Route("/api/health", health),
        Route("/api/meta", meta),
        Route("/api/summary", with_filters(summary)),
        Route("/api/municipalities", with_filters(municipalities)),
        Route("/api/buildings", with_filters(buildings)),
        Route("/api/buildings/{id}", building),
        Route("/api/search", search),
        Route("/api/export.csv", with_filters(export_csv)),
        Route("/api/historical", historical),
        Route("/tiles/zones/{z}/{x}/{y}.pbf", zone_tile),
    ]
    return Starlette(routes=routes, lifespan=lifespan)


def build_app() -> Starlette:
    """Factory used by uvicorn: `uvicorn --factory app.main:build_app`."""
    from .db import PgDatabase
    return create_app(PgDatabase(os.environ["DATABASE_URL"]))
