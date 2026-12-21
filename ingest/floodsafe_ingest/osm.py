"""Public buildings from OpenStreetMap via the Overpass API."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "floodsafe-ingest/0.1"

AMENITY_KIND = {
    "school": "school",
    "kindergarten": "kindergarten",
    "university": "higher_education",
    "college": "higher_education",
    "hospital": "hospital",
    "clinic": "clinic",
    "nursing_home": "care_home",
    "fire_station": "fire_station",
}
CARE_SOCIAL_FACILITIES = {"nursing_home", "assisted_living"}
KINDS = sorted(set(AMENITY_KIND.values()))


def classify(tags: dict) -> str | None:
    """Map OSM tags to one of KINDS, or None if not a facility we track."""
    kind = AMENITY_KIND.get(tags.get("amenity", ""))
    if kind:
        return kind
    if tags.get("amenity") == "social_facility" and tags.get("social_facility") in CARE_SOCIAL_FACILITIES:
        return "care_home"
    if tags.get("healthcare") == "hospital":
        return "hospital"
    return None


def build_query(bbox: tuple[float, float, float, float], timeout: int = 300) -> str:
    """bbox = (south, west, north, east) in WGS84."""
    s, w, n, e = bbox
    b = f"{s:.5f},{w:.5f},{n:.5f},{e:.5f}"
    amenities = "|".join(sorted(AMENITY_KIND))
    return (
        f"[out:json][timeout:{timeout}];\n"
        "(\n"
        f'  nwr["amenity"~"^({amenities})$"]({b});\n'
        f'  nwr["amenity"="social_facility"]["social_facility"~"^(nursing_home|assisted_living)$"]({b});\n'
        f'  nwr["healthcare"="hospital"]({b});\n'
        ");\n"
        "out center tags;"
    )


def parse_elements(payload: dict) -> list[dict]:
    """Overpass JSON -> rows {osm_ref, kind, name, tags, lon, lat}. Skips untracked or unlocated items."""
    rows: dict[str, dict] = {}
    for el in payload.get("elements", []):
        tags = el.get("tags") or {}
        kind = classify(tags)
        if not kind:
            continue
        if el.get("type") == "node":
            lat, lon = el.get("lat"), el.get("lon")
        else:
            c = el.get("center") or {}
            lat, lon = c.get("lat"), c.get("lon")
        if lat is None or lon is None:
            continue
        ref = f"{el['type'][0]}{el['id']}"
        name = tags.get("name:el") or tags.get("name") or tags.get("name:en")
        rows[ref] = {
            "osm_ref": ref, "kind": kind, "name": name, "tags": tags,
            "lon": float(lon), "lat": float(lat),
        }
    return list(rows.values())


def fetch(overpass_url: str, query: str, attempts: int = 4) -> dict:
    data = urllib.parse.urlencode({"data": query}).encode()
    delay = 15
    for i in range(1, attempts + 1):
        req = urllib.request.Request(overpass_url, data=data, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=360) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            if e.code not in (429, 502, 503, 504) or i == attempts:
                raise
            print(f"  Overpass busy (HTTP {e.code}), retrying in {delay}s ({i}/{attempts})", flush=True)
        except (urllib.error.URLError, TimeoutError) as e:
            if i == attempts:
                raise
            print(f"  Overpass error ({e}), retrying in {delay}s ({i}/{attempts})", flush=True)
        time.sleep(delay)
        delay *= 2
    raise RuntimeError("unreachable")
