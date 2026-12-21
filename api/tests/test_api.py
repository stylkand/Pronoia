import sys
from pathlib import Path

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import queries  # noqa: E402
from app.filters import BadRequest, Filters  # noqa: E402
from app.main import create_app  # noqa: E402


class RecordingDb:
    """Fake database: records SQL + params and returns canned rows."""

    def __init__(self, ready=True, rows=None):
        self.ready = ready
        self.rows = rows or []
        self.calls = []

    def all(self, query, params=None):
        self.calls.append((query, params))
        if "to_regclass" in query:
            return [{"ready": self.ready}]
        return list(self.rows)

    def one(self, query, params=None):
        r = self.all(query, params)
        return r[0] if r else None

    def value(self, query, params=None):
        r = self.one(query, params)
        return next(iter(r.values())) if r else None


def client(db):
    return TestClient(create_app(db))


# ---- filters ----

def test_filters_build_parameterised_where():
    f = Filters.from_query({"municipality_id": "7", "kind": "school,hospital", "min_risk": "low"})
    where, params = f.where()
    assert where == ("WHERE e.municipality_id = %(municipality_id)s AND e.kind = ANY(%(kinds)s) "
                     "AND e.risk_rank >= %(min_rank)s")
    assert params == {"municipality_id": 7, "kinds": ["school", "hospital"], "min_rank": 2}


def test_filters_empty():
    assert Filters.from_query({}).where() == ("", {})


@pytest.mark.parametrize("q", [
    {"kind": "school;DROP TABLE x"}, {"risk": "extreme"}, {"municipality_id": "abc"},
    {"municipality_id": "-1"}, {"min_risk": "huge"},
])
def test_filters_reject_bad_input(q):
    with pytest.raises(BadRequest):
        Filters.from_query(q)


# ---- endpoints ----

def test_health_reports_data_state():
    assert client(RecordingDb(ready=False)).get("/api/health").json() == {"ok": True, "data_loaded": False}


def test_endpoints_return_503_before_ingest():
    c = client(RecordingDb(ready=False))
    for path in ["/api/meta", "/api/summary", "/api/buildings", "/api/buildings/1", "/api/search?q=ab"]:
        r = c.get(path)
        assert r.status_code == 503, path
        assert "make ingest" in r.json()["error"]


def test_bad_filter_is_400_and_never_reaches_sql():
    db = RecordingDb()
    r = client(db).get("/api/buildings?kind=bunker")
    assert r.status_code == 400
    assert "unknown kind" in r.json()["error"]
    assert all("building_exposure e" not in q for q, _ in db.calls)


def test_summary_aggregates():
    db = RecordingDb(rows=[
        {"kind": "school", "risk": "high", "n": 2},
        {"kind": "school", "risk": "none", "n": 10},
        {"kind": "hospital", "risk": "low", "n": 1},
        {"kind": "hospital", "risk": "nearby", "n": 3},
    ])
    body = client(db).get("/api/summary?kind=school,hospital").json()
    assert body == {
        "total": 16, "in_zone": 3,
        "by_risk": {"high": 2, "none": 10, "low": 1, "nearby": 3},
        "by_kind": {"school": {"high": 2, "none": 10}, "hospital": {"low": 1, "nearby": 3}},
    }
    sql, params = db.calls[-1]
    assert "e.kind = ANY(%(kinds)s)" in sql and params == {"kinds": ["school", "hospital"]}


def test_buildings_geojson_shape():
    db = RecordingDb(rows=[{"id": 5, "name": "Σχολείο", "kind": "school", "risk": "high",
                            "risk_rank": 4, "lon": 23.7123456789, "lat": 37.98}])
    fc = client(db).get("/api/buildings").json()
    assert fc["type"] == "FeatureCollection"
    feat = fc["features"][0]
    assert feat["geometry"] == {"type": "Point", "coordinates": [23.712346, 37.98]}
    assert feat["properties"] == {"id": 5, "name": "Σχολείο", "kind": "school", "risk": "high", "risk_rank": 4}


def test_building_detail_404_and_bad_id():
    c = client(RecordingDb(rows=[]))
    assert c.get("/api/buildings/999").status_code == 404
    assert c.get("/api/buildings/abc").status_code == 400


def test_search_short_query_skips_db():
    db = RecordingDb()
    assert client(db).get("/api/search?q=a").json() == []
    assert all("fs_fold" not in q for q, _ in db.calls)


def test_search_uses_accent_folding():
    db = RecordingDb(rows=[{"id": 1, "name": "Λύκειο", "kind": "school", "risk": "none", "municipality": "Χ"}])
    assert client(db).get("/api/search?q=λυκειο").json()[0]["id"] == 1
    sql, params = db.calls[-1]
    assert "fs_fold(%(q)s)" in sql and params["q"] == "λυκειο"


def test_export_csv_has_bom_header_and_greek():
    db = RecordingDb(rows=[{"id": 1, "name": "Νηπιαγωγείο", "kind": "kindergarten", "municipality": "Αθηναίων",
                            "risk": "medium", "in_50": False, "in_100": True, "in_1000": True,
                            "dist_m": 0.0, "hist_500m": 2, "lat": 37.9, "lon": 23.7, "osm_ref": "n1",
                            "risk_rank": 3, "municipality_id": 4, "osm_extra": "ignored"}])
    r = client(db).get("/api/export.csv?min_risk=low")
    assert r.headers["content-type"].startswith("text/csv")
    text = r.content.decode("utf-8")
    assert text.startswith("\ufeffid,name,kind,municipality,region,risk")
    assert "Νηπιαγωγείο" in text and "ignored" not in text


def test_tile_bounds_checked():
    c = client(RecordingDb())
    assert c.get("/tiles/zones/3/8/0.pbf").status_code == 400   # x >= 2^z
    assert c.get("/tiles/zones/23/0/0.pbf").status_code == 400


def test_tile_empty_before_ingest():
    r = client(RecordingDb(ready=False)).get("/tiles/zones/5/17/12.pbf")
    assert r.status_code == 200 and r.content == b""


def test_tile_passes_simplification_tolerance():
    db = RecordingDb(rows=[{"tile": b"\x1a\x02xx"}])
    r = client(db).get("/tiles/zones/8/146/99.pbf")
    assert r.content == b"\x1a\x02xx"
    _, params = db.calls[-1]
    assert params["z"] == 8 and params["tol"] == pytest.approx(305.7, rel=0.01)


def test_tolerance_none_when_zoomed_in():
    assert queries.tolerance_for_zoom(14) == 0.0
    assert queries.tolerance_for_zoom(10) > queries.tolerance_for_zoom(12) > 0


def test_ranking_ignores_municipality_filter_but_keeps_region():
    db = RecordingDb(rows=[])
    client(db).get("/api/municipalities?municipality_id=3&region_id=2&kind=school")
    sql, params = db.calls[-1]
    assert "municipality_id = %(municipality_id)s" not in sql
    assert "e.region_id = %(region_id)s" in sql
    assert params["kinds"] == ["school"] and params["region_id"] == 2


def test_region_filter():
    where, params = Filters.from_query({"region_id": "4"}).where()
    assert where == "WHERE e.region_id = %(region_id)s" and params == {"region_id": 4}
    with pytest.raises(BadRequest):
        Filters.from_query({"region_id": "x"})
