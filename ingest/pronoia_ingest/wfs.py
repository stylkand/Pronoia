"""Talks to the Environment Ministry's flood GeoServer (WFS 2.0)."""
from __future__ import annotations

import re
import urllib.parse
import urllib.request

WORKSPACE = "floods_rev1"
SCENARIOS = (50, 100, 1000)
USER_AGENT = "pronoia-ingest/0.1 (+https://github.com/)"

_NAME_RE = re.compile(r"<(?:wfs:)?Name>\s*([^<\s]+)\s*</(?:wfs:)?Name>")


def zone_layer(rbd: str, scenario: int) -> str:
    """Flood hazard zone for a return period, e.g. floods_rev1:el06_friv_0100_rev1."""
    return f"{WORKSPACE}:{rbd.lower()}_friv_{scenario:04d}_rev1"


def basins_layer(rbd: str) -> str:
    return f"{WORKSPACE}:{rbd.lower()}_basins"


def historical_layer(rbd: str) -> str:
    """Recorded past floods (points). Note the upper-case district code in this layer name."""
    return f"{WORKSPACE}:v_hyd_poi_all_floods_v1_{rbd.upper()}"


MUNICIPALITIES_LAYER = f"{WORKSPACE}:adm_pol_kall_dimoi"
REGIONS_LAYER = f"{WORKSPACE}:adm_pol_periferies"


def parse_layer_names(capabilities_xml: str) -> set[str]:
    """Feature type names from a GetCapabilities document."""
    return set(_NAME_RE.findall(capabilities_xml))


def _get(url: str, timeout: int = 120) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def list_layers(wfs_url: str) -> set[str]:
    qs = urllib.parse.urlencode({"service": "WFS", "request": "GetCapabilities", "version": "2.0.0"})
    return parse_layer_names(_get(f"{wfs_url}?{qs}"))


def count_features(wfs_url: str, layer: str) -> int | None:
    qs = urllib.parse.urlencode({
        "service": "WFS", "version": "2.0.0", "request": "GetFeature",
        "typeNames": layer, "resultType": "hits",
    })
    m = re.search(r'numberMatched="(\d+)"', _get(f"{wfs_url}?{qs}", timeout=60))
    return int(m.group(1)) if m else None
