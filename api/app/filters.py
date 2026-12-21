"""Turns query-string filters into a safe SQL WHERE clause (values always passed as parameters)."""
from __future__ import annotations

from dataclasses import dataclass, field

KINDS = ("care_home", "clinic", "fire_station", "higher_education", "hospital", "kindergarten", "school")
RISKS = ("high", "medium", "low", "nearby", "none")
RISK_RANK = {"high": 4, "medium": 3, "low": 2, "nearby": 1, "none": 0}


class BadRequest(ValueError):
    pass


def _csv_list(raw: str | None, allowed: tuple[str, ...], name: str) -> list[str]:
    if not raw:
        return []
    items = [x.strip() for x in raw.split(",") if x.strip()]
    bad = [x for x in items if x not in allowed]
    if bad:
        raise BadRequest(f"unknown {name}: {', '.join(bad)} (allowed: {', '.join(allowed)})")
    return list(dict.fromkeys(items))


def _int(raw: str | None, name: str) -> int | None:
    if raw in (None, ""):
        return None
    try:
        v = int(raw)
    except ValueError:
        raise BadRequest(f"{name} must be an integer") from None
    if v < 0:
        raise BadRequest(f"{name} must be positive")
    return v


@dataclass
class Filters:
    municipality_id: int | None = None
    region_id: int | None = None
    kinds: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    min_risk: str | None = None

    @classmethod
    def from_query(cls, q) -> "Filters":
        min_risk = q.get("min_risk") or None
        if min_risk is not None and min_risk not in RISKS:
            raise BadRequest(f"unknown min_risk: {min_risk}")
        return cls(
            municipality_id=_int(q.get("municipality_id"), "municipality_id"),
            region_id=_int(q.get("region_id"), "region_id"),
            kinds=_csv_list(q.get("kind"), KINDS, "kind"),
            risks=_csv_list(q.get("risk"), RISKS, "risk"),
            min_risk=min_risk,
        )

    def where(self, alias: str = "e") -> tuple[str, dict]:
        """Returns ('WHERE ...' or '', params)."""
        clauses, params = [], {}
        if self.municipality_id is not None:
            clauses.append(f"{alias}.municipality_id = %(municipality_id)s")
            params["municipality_id"] = self.municipality_id
        if self.region_id is not None:
            clauses.append(f"{alias}.region_id = %(region_id)s")
            params["region_id"] = self.region_id
        if self.kinds:
            clauses.append(f"{alias}.kind = ANY(%(kinds)s)")
            params["kinds"] = self.kinds
        if self.risks:
            clauses.append(f"{alias}.risk = ANY(%(risks)s)")
            params["risks"] = self.risks
        if self.min_risk:
            clauses.append(f"{alias}.risk_rank >= %(min_rank)s")
            params["min_rank"] = RISK_RANK[self.min_risk]
        return ("WHERE " + " AND ".join(clauses)) if clauses else "", params
