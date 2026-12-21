import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pronoia_ingest import osm, wfs  # noqa: E402
from pronoia_ingest.columns import choose_name_column  # noqa: E402
from pronoia_ingest.config import ogr_dsn, parse_rbds  # noqa: E402


# ---- config ----

def test_parse_rbds_normalises_and_dedupes():
    assert parse_rbds(" el06, EL07 ,el06") == ["EL06", "EL07"]


@pytest.mark.parametrize("bad", ["", "EL15", "EL6", "XX01", "EL00"])
def test_parse_rbds_rejects_unknown(bad):
    with pytest.raises(ValueError):
        parse_rbds(bad)


def test_ogr_dsn_quotes_values():
    dsn = ogr_dsn("postgresql://pronoia:p%40ss'w@db:5432/pronoia")
    assert dsn == "PG:host='db' port='5432' dbname='pronoia' user='pronoia' password='p@ss\\'w'"


def test_ogr_dsn_rejects_other_schemes():
    with pytest.raises(ValueError):
        ogr_dsn("mysql://x@y/z")


# ---- WFS layer names (match the names the server lists) ----

def test_layer_names():
    assert wfs.zone_layer("EL06", 50) == "floods_rev1:el06_friv_0050_rev1"
    assert wfs.zone_layer("el06", 1000) == "floods_rev1:el06_friv_1000_rev1"
    assert wfs.basins_layer("EL06") == "floods_rev1:el06_basins"
    assert wfs.historical_layer("el14") == "floods_rev1:v_hyd_poi_all_floods_v1_EL14"


def test_parse_capabilities():
    xml = """<wfs:WFS_Capabilities><FeatureTypeList>
      <FeatureType><Name>floods_rev1:el06_basins</Name><Title>x</Title></FeatureType>
      <FeatureType><wfs:Name>floods_rev1:el06_friv_0100_rev1</wfs:Name></FeatureType>
    </FeatureTypeList></wfs:WFS_Capabilities>"""
    assert wfs.parse_layer_names(xml) == {"floods_rev1:el06_basins", "floods_rev1:el06_friv_0100_rev1"}


# ---- OSM ----

@pytest.mark.parametrize("tags,kind", [
    ({"amenity": "school"}, "school"),
    ({"amenity": "kindergarten"}, "kindergarten"),
    ({"amenity": "university"}, "higher_education"),
    ({"amenity": "hospital"}, "hospital"),
    ({"healthcare": "hospital"}, "hospital"),
    ({"amenity": "nursing_home"}, "care_home"),
    ({"amenity": "social_facility", "social_facility": "nursing_home"}, "care_home"),
    ({"amenity": "social_facility", "social_facility": "food_bank"}, None),
    ({"amenity": "cafe"}, None),
    ({}, None),
])
def test_classify(tags, kind):
    assert osm.classify(tags) == kind


def test_build_query_has_bbox_and_center_output():
    q = osm.build_query((37.5, 23.3, 38.4, 24.2))
    assert "(37.50000,23.30000,38.40000,24.20000)" in q
    assert "out center tags;" in q
    assert '"amenity"~"^(' in q and "school" in q


def test_parse_elements_handles_nodes_ways_and_skips_junk():
    payload = {"elements": [
        {"type": "node", "id": 1, "lat": 37.98, "lon": 23.72,
         "tags": {"amenity": "school", "name": "1ο Γυμνάσιο", "name:el": "1ο Γυμνάσιο Αθηνών"}},
        {"type": "way", "id": 2, "center": {"lat": 37.9, "lon": 23.7},
         "tags": {"amenity": "hospital", "name": "Νοσοκομείο"}},
        {"type": "way", "id": 3, "tags": {"amenity": "school"}},            # no centre -> skipped
        {"type": "node", "id": 4, "lat": 1, "lon": 2, "tags": {"amenity": "cafe"}},  # not tracked
        {"type": "node", "id": 1, "lat": 37.98, "lon": 23.72,               # duplicate -> one row
         "tags": {"amenity": "school", "name": "dup"}},
    ]}
    rows = {r["osm_ref"]: r for r in osm.parse_elements(payload)}
    assert set(rows) == {"n1", "w2"}
    assert rows["w2"] == {"osm_ref": "w2", "kind": "hospital", "name": "Νοσοκομείο",
                          "tags": {"amenity": "hospital", "name": "Νοσοκομείο"}, "lon": 23.7, "lat": 37.9}
    assert rows["n1"]["kind"] == "school"


def test_parse_elements_prefers_greek_name():
    rows = osm.parse_elements({"elements": [{"type": "node", "id": 9, "lat": 1, "lon": 2,
        "tags": {"amenity": "clinic", "name": "Clinic", "name:el": "Κλινική"}}]})
    assert rows[0]["name"] == "Κλινική"


# ---- municipality name column ----

def test_choose_name_column_prefers_greek_names_over_codes():
    samples = {
        "kodikos": ["9186", "9187", "9188", "9189"],
        "name_gr": ["ΔΗΜΟΣ ΑΘΗΝΑΙΩΝ", "ΔΗΜΟΣ ΠΕΙΡΑΙΩΣ", "ΔΗΜΟΣ ΓΛΥΦΑΔΑΣ", "ΔΗΜΟΣ ΒΥΡΩΝΟΣ"],
        "type": ["Δ", "Δ", "Δ", "Δ"],
        "region": ["ΑΤΤΙΚΗ", "ΑΤΤΙΚΗ", "ΑΤΤΙΚΗ", "ΑΤΤΙΚΗ"],
    }
    assert choose_name_column(samples) == "name_gr"


def test_choose_name_column_without_hint_in_name():
    samples = {
        "col_a": ["1", "2", "3"],
        "col_b": ["Αθηναίων", "Πειραιώς", "Καλλιθέας"],
    }
    assert choose_name_column(samples) == "col_b"


def test_choose_name_column_override():
    assert choose_name_column({"a": ["x"], "b": ["y"]}, override="a") == "a"
    with pytest.raises(ValueError):
        choose_name_column({"a": ["x"]}, override="zzz")


def test_parse_rbds_all():
    assert parse_rbds("all") == [f"EL{i:02d}" for i in range(1, 15)]
    assert parse_rbds(" ALL ") == parse_rbds("*")


def test_choose_name_column_ignores_literal_null_strings():
    samples = {
        "name_a": ["null", "null", "null", "Αθηναίων"],
        "name_b": ["Αθηναίων", "Πειραιώς", "Καλλιθέας", "Βύρωνος"],
    }
    assert choose_name_column(samples) == "name_b"
