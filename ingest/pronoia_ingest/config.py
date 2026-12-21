"""Settings read from environment variables."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlparse

RBD_RE = re.compile(r"^EL(0[1-9]|1[0-4])$")
ALL_RBDS = [f"EL{i:02d}" for i in range(1, 15)]


def parse_rbds(value: str) -> list[str]:
    """'el06, EL07' -> ['EL06', 'EL07']; 'all' -> EL01..EL14. Rejects anything else."""
    if value.strip().lower() in ("all", "*"):
        return ALL_RBDS[:]
    codes = [c.strip().upper() for c in value.split(",") if c.strip()]
    if not codes:
        raise ValueError("RBDS is empty; set it to e.g. EL06")
    bad = [c for c in codes if not RBD_RE.match(c)]
    if bad:
        raise ValueError(f"Unknown river basin district(s): {', '.join(bad)} (expected EL01..EL14)")
    return list(dict.fromkeys(codes))  # dedupe, keep order


def ogr_dsn(database_url: str) -> str:
    """postgresql://u:p@h:5432/db -> 'PG:host=h port=5432 dbname=db user=u password=p' for ogr2ogr."""
    u = urlparse(database_url)
    if u.scheme not in ("postgresql", "postgres"):
        raise ValueError("DATABASE_URL must start with postgresql://")
    parts = {
        "host": u.hostname or "localhost",
        "port": str(u.port or 5432),
        "dbname": u.path.lstrip("/") or "postgres",
        "user": unquote(u.username or ""),
        "password": unquote(u.password or ""),
    }
    def q(v: str) -> str:
        return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"
    return "PG:" + " ".join(f"{k}={q(v)}" for k, v in parts.items() if v)


@dataclass(frozen=True)
class Settings:
    database_url: str
    rbds: list[str]
    wfs_url: str
    overpass_url: str

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ["DATABASE_URL"],
            rbds=parse_rbds(os.environ.get("RBDS", "all")),
            wfs_url=os.environ.get(
                "FLOODS_WFS_URL", "https://gis.floods.ypeka.gr/geoserver/floods_rev1/wfs"
            ),
            overpass_url=os.environ.get("OVERPASS_URL", "https://overpass-api.de/api/interpreter"),
        )
