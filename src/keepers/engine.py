"""
Keeper cost engine (pure functions over stored draft seasons, no I/O beyond config).

Inputs are season dicts as stored under ``DRAFT#{league_id}`` / ``SEASON#{year}``::

    {year: {"picks": [DraftPick dicts], "final_rosters": [RosterEntry dicts]}}

Rules (see config/keepers.yaml):

* A player's keeper cost for season S+1 comes from his end-of-season-S roster entry.
* ADD (free agent / waiver, including a drop + re-add by the same team) -> ``fa_cost``,
  keeper year 1. This resets the keeper chain.
* DRAFT / TRADE -> the price actually paid in the season-S draft (bid, or keeper price)
  plus the increment for the next keeper year. A traded player keeps his chain.
* TRADE with no season-S draft record (an FA pickup who was later traded) -> ``fa_cost``,
  keeper year 1, flagged as an inferred basis.
* Keeper years beyond the listed increments keep doubling (+80, +160, ...).

The basis is the price *actually paid*, so a keeper who was undercharged (e.g. a sheet
error) is not retroactively charged; the gap is reported as ``prior_rules_cost`` so the
page can flag it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "keepers.yaml"


@dataclass
class KeeperRules:
    max_keepers: int = 3
    budget: int = 200
    fa_cost: int = 10
    increments: Tuple[int, ...] = (5, 10, 20, 40)
    rules_effective_from: int = 2019

    def increment(self, keeper_year: int) -> int:
        """Cost added for the given keeper year (1-based); doubles past the table."""
        if keeper_year < 1:
            return 0
        n = len(self.increments)
        if keeper_year <= n:
            return int(self.increments[keeper_year - 1])
        return int(self.increments[-1]) * (2 ** (keeper_year - n))


@dataclass
class KeeperConfig:
    rules: KeeperRules = field(default_factory=KeeperRules)
    budget_trades: List[Dict[str, Any]] = field(default_factory=list)
    overrides: List[Dict[str, Any]] = field(default_factory=list)
    team_successions: List[Dict[str, Any]] = field(default_factory=list)

    def team_identity_override(self, team_id: int, season: int, week: int) -> Optional[Dict[str, str]]:
        """Predecessor {name, owner} if ``team_id`` changed hands later in ``season``."""
        for s in self.team_successions:
            if (int(s.get("team_id", -1)) == int(team_id) and int(s.get("season", 0)) == int(season)
                    and int(week) < int(s.get("week", 0))):
                return dict(s.get("predecessor") or {})
        return None

    def budget_adjustments(self, season: int) -> Dict[int, Dict[str, Any]]:
        """Per-team received/sent keeper budget for ``season``."""
        out: Dict[int, Dict[str, Any]] = {}

        def slot(team_id: int) -> Dict[str, Any]:
            return out.setdefault(int(team_id), {"received": 0, "sent": 0, "notes": []})

        for t in self.budget_trades:
            if int(t.get("season", 0)) != int(season):
                continue
            amount = int(t.get("amount", 0) or 0)
            note = t.get("note") or ""
            if t.get("to_team_id") is not None:
                s = slot(t["to_team_id"])
                s["received"] += amount
                s["notes"].append(f"+${amount} received" + (f" ({note})" if note else ""))
            if t.get("from_team_id") is not None:
                s = slot(t["from_team_id"])
                s["sent"] += amount
                s["notes"].append(f"-${amount} sent" + (f" ({note})" if note else ""))
        return out


def load_keeper_config(path: Optional[Path] = None) -> KeeperConfig:
    """Load config/keepers.yaml (resolved from the project root, not the CWD)."""
    p = Path(path) if path else DEFAULT_CONFIG_PATH
    if not p.exists():
        return KeeperConfig()
    data = yaml.safe_load(p.read_text()) or {}
    r = data.get("rules") or {}
    rules = KeeperRules(
        max_keepers=int(r.get("max_keepers", 3)),
        budget=int(r.get("budget", 200)),
        fa_cost=int(r.get("fa_cost", 10)),
        increments=tuple(int(x) for x in (r.get("increments") or (5, 10, 20, 40))),
        rules_effective_from=int(r.get("rules_effective_from", 2019)),
    )
    return KeeperConfig(
        rules=rules,
        budget_trades=list(data.get("budget_trades") or []),
        overrides=list(data.get("overrides") or []),
        team_successions=list(data.get("team_successions") or []),
    )


def team_budget(keeper_cost: float, received: float = 0, sent: float = 0,
                rules: Optional[KeeperRules] = None) -> float:
    """Draft budget: budget - max(0, keepers - received) - sent."""
    rules = rules or KeeperRules()
    return rules.budget - max(0, keeper_cost - received) - sent


class KeeperEngine:
    """Computes keeper years and incoming keeper costs from stored draft seasons."""

    def __init__(self, seasons: Dict[int, Dict[str, Any]], config: Optional[KeeperConfig] = None):
        self.config = config or KeeperConfig()
        self.rules = self.config.rules
        self.picks: Dict[int, Dict[int, Dict[str, Any]]] = {}
        self.rosters: Dict[int, Dict[int, Dict[str, Any]]] = {}
        for year, season in (seasons or {}).items():
            y = int(year)
            self.picks[y] = {int(p["player_id"]): p for p in season.get("picks", []) or []
                             if p.get("player_id")}
            self.rosters[y] = {int(e["player_id"]): e for e in season.get("final_rosters", []) or []
                               if e.get("player_id")}
        self._overrides = {(int(o["season"]), int(o["player_id"])): o
                           for o in self.config.overrides
                           if o.get("season") is not None and o.get("player_id") is not None}
        self._kyear_cache: Dict[Tuple[int, int], int] = {}

    # ---- chain -----------------------------------------------------------------
    def kept_in(self, player_id: int, season: int) -> bool:
        pick = self.picks.get(season, {}).get(player_id)
        return bool(pick and pick.get("is_keeper"))

    def keeper_year(self, player_id: int, season: int) -> int:
        """Keeper year of the player's season-``season`` keep (0 if not kept that season).

        The chain continues from the previous season only if he was kept then too and
        did not end that season as a free-agent pickup (ADD resets the chain).
        """
        key = (player_id, season)
        if key in self._kyear_cache:
            return self._kyear_cache[key]
        if not self.kept_in(player_id, season):
            result = 0
        else:
            prev = season - 1
            prev_entry = self.rosters.get(prev, {}).get(player_id)
            if (self.kept_in(player_id, prev) and prev_entry is not None
                    and (prev_entry.get("acquisition_type") or "").upper() != "ADD"):
                result = self.keeper_year(player_id, prev) + 1
            else:
                result = 1
        self._kyear_cache[key] = result
        return result

    # ---- costs -----------------------------------------------------------------
    def incoming_cost(self, entry: Dict[str, Any], for_season: int) -> Dict[str, Any]:
        """Keeper cost entering ``for_season`` for a player on an end-of-season roster."""
        prior = for_season - 1
        pid = int(entry.get("player_id") or 0)
        acq = (entry.get("acquisition_type") or "").upper()
        fa = self.rules.fa_cost
        inferred = False
        prior_rules_cost = None
        pick = self.picks.get(prior, {}).get(pid)

        if acq == "ADD":
            cost, kyear = fa, 1
            basis = f"Free-agent pickup in {prior}"
        elif not pick:
            cost, kyear, inferred = fa, 1, True
            basis = f"No {prior} draft record (acquired by trade); treated as a free-agent pickup"
        else:
            paid = int(round(float(pick.get("bid_amount") or 0)))
            n = self.keeper_year(pid, prior)
            kyear = n + 1
            inc = self.rules.increment(kyear)
            cost = paid + inc
            how = f"kept in {prior} (year {n})" if n else f"drafted in {prior}"
            basis = f"${paid} {how} + ${inc}"
            if n:
                expected = self.expected_cost(pid, prior)
                if expected is not None and expected != paid:
                    prior_rules_cost = expected

        override = self._overrides.get((for_season, pid))
        if override:
            cost = int(override["cost"])
            basis = f"Commissioner ruling: ${cost}" + (f" ({override['note']})" if override.get("note") else "")

        return {
            "player_id": pid,
            "name": entry.get("name", ""),
            "position": entry.get("position", ""),
            "team_id": int(entry.get("team_id") or 0),
            "total_points": float(entry.get("total_points") or 0),
            "acquisition_type": acq,
            "cost": int(cost),
            "keeper_year": kyear,
            "basis": basis,
            "inferred": inferred,
            "prior_paid": int(round(float(pick.get("bid_amount") or 0))) if pick and kyear > 1 else None,
            "prior_rules_cost": prior_rules_cost,
            "overridden": bool(override),
        }

    def expected_cost(self, player_id: int, season: int) -> Optional[int]:
        """Rules cost for the player entering ``season`` (from his end-of-prior roster)."""
        entry = self.rosters.get(season - 1, {}).get(player_id)
        if entry is None or (season - 1) not in self.picks:
            return None
        return self.incoming_cost(entry, season)["cost"]

    def incoming_values(self, for_season: int,
                        rosters: Optional[Iterable[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        """Incoming keeper values for every rostered player entering ``for_season``.

        ``rosters`` defaults to the stored end-of-(for_season-1) rosters; pass the
        latest weekly rosters for the in-progress season's forecast. For seasons that
        have a draft, each row also carries whether he was kept and the price paid.
        """
        prior = for_season - 1
        entries = list(rosters) if rosters is not None else list(self.rosters.get(prior, {}).values())
        drafted = self.picks.get(for_season)
        rows = []
        seen = set()
        for e in entries:
            row = self.incoming_cost(e, for_season)
            seen.add(row["player_id"])
            self._attach_actual(row, drafted)
            rows.append(row)
        # Keepers with no prior-season roster entry (data gaps) still get listed.
        for pid, pick in (drafted or {}).items():
            if pick.get("is_keeper") and pid not in seen:
                rows.append({
                    "player_id": pid, "name": pick.get("name", ""), "position": pick.get("position", ""),
                    "team_id": int(pick.get("drafting_team_id") or 0), "total_points": 0.0,
                    "acquisition_type": "", "cost": None, "keeper_year": self.keeper_year(pid, for_season),
                    "basis": f"Not on a {prior} final roster", "inferred": True, "prior_paid": None,
                    "prior_rules_cost": None, "overridden": False,
                    "kept": True, "paid": int(round(float(pick.get("bid_amount") or 0))),
                    "kept_by_team_id": int(pick.get("drafting_team_id") or 0),
                })
        return rows

    def _attach_actual(self, row: Dict[str, Any], drafted: Optional[Dict[int, Dict[str, Any]]]) -> None:
        if drafted is None:
            row.update(kept=None, paid=None, kept_by_team_id=None)
            return
        pick = drafted.get(row["player_id"])
        if pick and pick.get("is_keeper"):
            row.update(kept=True, paid=int(round(float(pick.get("bid_amount") or 0))),
                       kept_by_team_id=int(pick.get("drafting_team_id") or 0))
        else:
            row.update(kept=False, paid=None, kept_by_team_id=None)
