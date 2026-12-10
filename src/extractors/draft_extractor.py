"""
Draft extractor: one ``SeasonDraft`` per season from the ESPN API.

Reads the raw ``mDraftDetail`` payload (``espn_api``'s ``BasePick`` drops
``overallPickNumber`` and turns a keeper's nominator id 0 into ``None``), plus each
team's roster with ESPN's ``acquisitionType`` (DRAFT / ADD / TRADE). For a completed
season the roster is the final roster; for the in-progress season it is the current one.
"""

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.models.data_models import DraftPick, RosterEntry
from src.models.draft_models import SeasonDraft, SeasonTeam

logger = logging.getLogger(__name__)


def owner_name(owners: Any) -> str:
    if not owners:
        return ""
    o = owners[0]
    if isinstance(o, dict):
        return f"{o.get('firstName', '')} {o.get('lastName', '')}".strip()
    return str(o)


def build_roster_entries(league: Any) -> List[RosterEntry]:
    """Every rostered player with his acquisition type (used for keeper values)."""
    entries: List[RosterEntry] = []
    for team in getattr(league, 'teams', []) or []:
        for p in getattr(team, 'roster', []) or []:
            pid = getattr(p, 'playerId', None)
            if pid is None:
                continue
            entries.append(RosterEntry(
                team_id=int(team.team_id),
                player_id=int(pid),
                name=getattr(p, 'name', '') or '',
                position=str(getattr(p, 'position', '') or ''),
                acquisition_type=str(getattr(p, 'acquisitionType', '') or '').upper(),
                total_points=float(getattr(p, 'total_points', 0) or 0),
            ))
    return entries


def build_draft_picks(league: Any, positions: Optional[Dict[int, str]] = None) -> List[DraftPick]:
    """Draft picks from the raw ESPN payload, ordered by purchase order."""
    raw = league.espn_request.get_league_draft() or {}
    detail = raw.get('draftDetail', {}) or {}
    if not detail.get('drafted'):
        return []
    names = {t.team_id: t.team_name for t in getattr(league, 'teams', []) or []}
    player_map = getattr(league, 'player_map', {}) or {}
    positions = positions or {}
    picks: List[DraftPick] = []
    for p in detail.get('picks', []) or []:
        pid = int(p.get('playerId') or 0)
        team_id = int(p.get('teamId') or 0)
        keeper = bool(p.get('keeper'))
        nominator = p.get('nominatingTeamId')
        name = player_map.get(pid, '') if isinstance(player_map.get(pid, ''), str) else ''
        picks.append(DraftPick(
            player_id=pid,
            name=name,
            position=positions.get(pid, '') or ('D/ST' if name.endswith('D/ST') else ''),
            bid_amount=float(p.get('bidAmount') or 0),
            drafting_team_id=team_id,
            drafting_team_name=names.get(team_id, ''),
            overall_pick=int(p['overallPickNumber']) if p.get('overallPickNumber') else None,
            is_keeper=keeper,
            # Keepers are never nominated; 0/absent on a non-keeper means unknown.
            nominating_team_id=(int(nominator) if (nominator and not keeper) else None),
        ))
    picks.sort(key=lambda d: (d.overall_pick is None, d.overall_pick or 0))
    return picks


class DraftExtractor:
    """Extract draft seasons from ESPN."""

    def __init__(self, league_id: int, espn_s2: Optional[str] = None, swid: Optional[str] = None,
                 league_factory=None):
        self.league_id = league_id
        self.espn_s2 = espn_s2
        self.swid = swid
        self._league_factory = league_factory

    def _league(self, year: int):
        if self._league_factory:
            return self._league_factory(year)
        from espn_api.football import League
        if self.espn_s2 and self.swid:
            return League(league_id=self.league_id, year=year, espn_s2=self.espn_s2, swid=self.swid)
        return League(league_id=self.league_id, year=year)

    def _lookup_positions(self, league: Any, player_ids: List[int]) -> Dict[int, str]:
        """Best-effort positions for drafted players no longer on any roster."""
        out: Dict[int, str] = {}
        for i in range(0, len(player_ids), 50):
            chunk = player_ids[i:i + 50]
            try:
                info = league.player_info(playerId=chunk)
                for pl in (info if isinstance(info, list) else [info] if info else []):
                    out[int(pl.playerId)] = str(getattr(pl, 'position', '') or '')
            except Exception as e:
                logger.warning(f"Position lookup failed for {len(chunk)} players: {e}")
        return out

    def extract_season(self, year: int, complete: Optional[bool] = None) -> SeasonDraft:
        league = self._league(year)
        rosters = build_roster_entries(league)
        positions = {r.player_id: r.position for r in rosters}
        picks = build_draft_picks(league, positions)
        missing = [p.player_id for p in picks if not p.position]
        if missing:
            found = self._lookup_positions(league, missing)
            for p in picks:
                if not p.position:
                    p.position = found.get(p.player_id, '')
        non_keepers = [p for p in picks if not p.is_keeper]
        teams = [SeasonTeam(team_id=int(t.team_id), name=t.team_name,
                            owner=owner_name(getattr(t, 'owners', None)),
                            logo_url=getattr(t, 'logo_url', '') or '')
                 for t in league.teams]
        if complete is None:
            complete = year < datetime.now().year
        return SeasonDraft(
            league_id=self.league_id,
            year=year,
            teams=teams,
            picks=picks,
            final_rosters=rosters,
            rosters_as_of_week=None if complete else int(getattr(league, 'current_week', 0) or 0),
            nomination_data_available=bool(non_keepers) and all(p.nominating_team_id for p in non_keepers),
        )

    def extract_range(self, start_year: int, end_year: int) -> List[SeasonDraft]:
        seasons = []
        for year in range(start_year, end_year + 1):
            try:
                season = self.extract_season(year)
                logger.info(f"{year}: {len(season.picks)} picks, {len(season.final_rosters)} rostered")
                seasons.append(season)
            except Exception as e:
                logger.error(f"Failed to extract {year} draft: {e}")
        return seasons

    @staticmethod
    def save_json(seasons: List[SeasonDraft], output_dir: str = "output/drafts") -> str:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        years = [s.year for s in seasons]
        path = out / f"drafts_{min(years)}-{max(years)}_{datetime.now():%Y%m%d_%H%M%S}.json"
        path.write_text(json.dumps([s.model_dump(mode='json') for s in seasons], indent=2))
        return str(path)
