"""
Draft Room page (drafts.html): auction results, nomination order, keeper values and
the next-season keeper forecast.

Teams are identified by ESPN team id. Each season's label is the name the team had
that season; colours and logos resolve through the team's *latest* name (config
aliases handle older names), so a renamed team keeps its look.
"""

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from ..keepers.engine import KeeperConfig, KeeperEngine, load_keeper_config, team_budget

DEFAULT_LOGO = "https://will.moore.fyi/duke-football-invitational/static/duke-football-invitational-logo-v2.png"


def _money(v) -> int:
    return int(round(float(v or 0)))


class DraftPageBuilder:
    def __init__(self, generator, seasons: Dict[int, Dict[str, Any]],
                 config: Optional[KeeperConfig] = None,
                 team_logos: Optional[Dict[str, str]] = None):
        """
        Args:
            generator: TemplatedFantasyHTMLGenerator (template env + team colour helpers)
            seasons: {year: stored SeasonDraft dict}
            config: keeper rules / budget trades / overrides
            team_logos: optional latest-name -> logo URL map (from the current week)
        """
        self.gen = generator
        self.seasons = {int(y): s for y, s in (seasons or {}).items()}
        self.config = config or load_keeper_config()
        self.rules = self.config.rules
        self.engine = KeeperEngine(self.seasons, self.config)
        self.team_logos = team_logos or {}
        latest = max(self.seasons) if self.seasons else None
        self.latest_names: Dict[int, str] = {}
        for year in sorted(self.seasons):
            for t in self.seasons[year].get('teams', []):
                self.latest_names[int(t['team_id'])] = t['name']
        self.latest_year: int = latest if latest is not None else datetime.now().year
        self._style_cache: Dict[Any, Dict[str, Any]] = {}

    # ---- teams ----------------------------------------------------------------
    def _season_team(self, year: int, team_id: int, week: int = 99) -> Dict[str, Any]:
        """Team identity in ``year`` as of ``week`` (0 = draft day, 99 = season end)."""
        team = None
        for t in self.seasons.get(year, {}).get('teams', []):
            if int(t['team_id']) == int(team_id):
                team = dict(t)
                break
        if team is None:
            team = {'team_id': team_id, 'name': self.latest_names.get(team_id, f"Team {team_id}"), 'owner': ''}
        predecessor = self.config.team_identity_override(team_id, year, week)
        if predecessor:
            team.update({k: v for k, v in predecessor.items() if k in ('name', 'owner')})
        return team

    def _style_name(self, team_id: int, season_name: str = '') -> str:
        """The season's own name if it has its own logo entry (e.g. Topless Fondue vs its
        successor Dipperless Fondue), else the team's latest name (older names inherit)."""
        try:
            from ..utils.config import get_config
            if season_name and season_name in get_config().team_logos.teams:
                return season_name
        except Exception:
            pass
        return self.latest_names.get(team_id, season_name)

    def _team_style(self, team_id: int, season_name: str = '') -> Dict[str, Any]:
        latest = self._style_name(team_id, season_name)
        key = (team_id, latest)
        if key in self._style_cache:
            return self._style_cache[key]
        style = {'logo': '', 'bg_css': '', 'font_color': '#0f172a', 'swatch_css': ''}
        try:
            style.update(self.gen._survivor_team_style(latest, self.team_logos))
            bg, _ = self.gen._get_team_theme_colors(latest)
            style['swatch_css'] = self.gen._get_background_css(bg)
        except Exception:
            pass
        if not style.get('logo'):
            for year in sorted(self.seasons, reverse=True):
                logo = self._season_team(year, team_id).get('logo_url')
                if logo:
                    style['logo'] = logo
                    break
        self._style_cache[key] = style
        return style

    def _team_header(self, year: int, team_id: int, week: int = 99) -> Dict[str, Any]:
        t = self._season_team(year, team_id, week)
        return {'team_id': int(team_id), 'name': t.get('name', ''), 'owner': t.get('owner', ''),
                **self._team_style(int(team_id), t.get('name', ''))}

    def _team_ids(self, year: int) -> List[int]:
        return [int(t['team_id']) for t in self.seasons.get(year, {}).get('teams', [])]

    # ---- draft results --------------------------------------------------------
    def build_results(self, year: int) -> Dict[str, Any]:
        season = self.seasons[year]
        picks = season.get('picks', []) or []
        by_team: Dict[int, List[Dict[str, Any]]] = {tid: [] for tid in self._team_ids(year)}
        for p in picks:
            tid = int(p.get('drafting_team_id') or 0)
            pid = int(p.get('player_id') or 0)
            by_team.setdefault(tid, []).append({
                'name': p.get('name', ''), 'position': p.get('position', ''),
                'bid': _money(p.get('bid_amount')), 'is_keeper': bool(p.get('is_keeper')),
                'keeper_year': self.engine.keeper_year(pid, year) if p.get('is_keeper') else 0,
                'overall_pick': p.get('overall_pick'),
            })
        teams = []
        for tid, rows in by_team.items():
            rows.sort(key=lambda r: (-r['bid'], r['name']))
            teams.append({**self._team_header(year, tid, 0), 'picks': rows,
                          'spent': sum(r['bid'] for r in rows), 'count': len(rows),
                          'keepers': sum(1 for r in rows if r['is_keeper'])})
        teams.sort(key=lambda t: t['name'].lower())

        non_keepers = [p for p in picks if not p.get('is_keeper')]
        top = max(non_keepers, key=lambda p: float(p.get('bid_amount') or 0), default=None)
        name_of = {tid: self._season_team(year, tid, 0).get('name', '') for tid in by_team}

        nom_rows, keeper_rows = [], []
        stats: Dict[int, Dict[str, Any]] = {tid: {'noms': 0, 'own': 0, 'nom_total': 0, 'won': 0}
                                             for tid in by_team}
        for p in picks:
            won = int(p.get('drafting_team_id') or 0)
            base = {'player': p.get('name', ''), 'position': p.get('position', ''),
                    'bid': _money(p.get('bid_amount')), 'won_team_id': won,
                    'won_team': name_of.get(won, ''), 'pick': p.get('overall_pick')}
            if p.get('is_keeper'):
                keeper_rows.append(base)
                continue
            nom = p.get('nominating_team_id')
            nom = int(nom) if nom else None
            row = {**base, 'nom_team_id': nom, 'nom_team': name_of.get(nom, '') if nom else '',
                   'own': nom is not None and nom == won}
            nom_rows.append(row)
            stats.setdefault(won, {'noms': 0, 'own': 0, 'nom_total': 0, 'won': 0})['won'] += 1
            if nom is not None:
                st = stats.setdefault(nom, {'noms': 0, 'own': 0, 'nom_total': 0, 'won': 0})
                st['noms'] += 1
                st['nom_total'] += row['bid']
                st['own'] += 1 if row['own'] else 0
        for n, row in enumerate(nom_rows, start=1):
            row['n'] = n
        team_stats = []
        for tid, st in stats.items():
            team_stats.append({**self._team_header(year, tid, 0), **st,
                               'avg_nom': round(st['nom_total'] / st['noms'], 1) if st['noms'] else 0})
        team_stats.sort(key=lambda t: t['name'].lower())

        return {
            'year': year,
            'teams': teams,
            'summary': {
                'spent': sum(_money(p.get('bid_amount')) for p in picks),
                'keepers': sum(1 for p in picks if p.get('is_keeper')),
                'picks': len(picks),
                'top_buy': {'name': top.get('name', ''), 'bid': _money(top.get('bid_amount')),
                            'team': name_of.get(int(top.get('drafting_team_id') or 0), '')} if top else None,
            },
            'nominations': {
                'available': bool(season.get('nomination_data_available')),
                'rows': nom_rows,
                'keepers': keeper_rows,
                'team_stats': team_stats,
            },
        }

    # ---- keepers ----------------------------------------------------------------
    def build_keepers(self, for_season: int, rosters: Optional[Iterable[Dict[str, Any]]] = None,
                      as_of_week: Optional[int] = None) -> Dict[str, Any]:
        prior = for_season - 1
        rows = self.engine.incoming_values(for_season, rosters=rosters)
        is_forecast = for_season not in self.seasons
        adjustments = self.config.budget_adjustments(for_season)

        # Group by the team holding the player at the end of the prior season.
        team_ids = self._team_ids(prior) or self._team_ids(self.latest_year)
        grouped: Dict[int, List[Dict[str, Any]]] = {tid: [] for tid in team_ids}
        for r in rows:
            grouped.setdefault(r['team_id'], []).append(r)

        name_year = prior if prior in self.seasons else self.latest_year
        teams = []
        for tid, trows in grouped.items():
            trows.sort(key=lambda r: (not r.get('kept'), -(r['cost'] or 0), r['name']))
            adj = adjustments.get(tid, {'received': 0, 'sent': 0, 'notes': []})
            kept_total = sum(r['paid'] or 0 for r in trows if r.get('kept'))
            teams.append({
                **self._team_header(name_year, tid),
                'rows': trows,
                'kept_count': sum(1 for r in trows if r.get('kept')),
                'kept_total': kept_total,
                'received': adj['received'], 'sent': adj['sent'], 'budget_notes': adj['notes'],
                'budget': team_budget(kept_total, adj['received'], adj['sent'], self.rules),
            })
        teams.sort(key=lambda t: t['name'].lower())
        name_of = {t['team_id']: t['name'] for t in teams}
        all_rows = sorted(({**r, 'team_name': name_of.get(r['team_id'], '')} for r in rows),
                          key=lambda r: (-(r['cost'] or 0), r['name']))
        return {
            'year': for_season,
            'is_forecast': is_forecast,
            'as_of_week': as_of_week,
            'teams': teams,
            'all_rows': all_rows,
            'flag_count': sum(1 for r in rows if r.get('prior_rules_cost') is not None
                              or (r.get('kept') and r.get('cost') is not None and r['paid'] != r['cost'])
                              or r.get('inferred')),
        }

    # ---- page -----------------------------------------------------------------
    def build(self, latest_roster: Optional[List[Dict[str, Any]]] = None,
              latest_roster_season: Optional[int] = None,
              latest_roster_week: Optional[int] = None,
              league_name: str = "Duke Football Invitational") -> Dict[str, Any]:
        years = sorted(self.seasons, reverse=True)
        results = [self.build_results(y) for y in years]

        forecast_year = self.latest_year + 1
        rosters = None
        as_of = None
        if latest_roster and (latest_roster_season is None or int(latest_roster_season) == forecast_year - 1):
            rosters, as_of = latest_roster, latest_roster_week
        elif self.latest_year in self.seasons:
            as_of = self.seasons[self.latest_year].get('rosters_as_of_week')
        keepers = [self.build_keepers(forecast_year, rosters=rosters, as_of_week=as_of)]
        for y in years:
            if y >= self.rules.rules_effective_from and (y - 1) in self.seasons:
                keepers.append(self.build_keepers(y))

        return {
            'league_name': league_name,
            'league_logo_url': DEFAULT_LOGO,
            'generated_date': datetime.now().strftime("%B %d, %Y"),
            'results': results,
            'keepers': keepers,
            'forecast_year': forecast_year,
            'rules': {
                'max_keepers': self.rules.max_keepers, 'budget': self.rules.budget,
                'fa_cost': self.rules.fa_cost, 'increments': list(self.rules.increments),
            },
        }


def _collapse_whitespace(html: str) -> str:
    """Drop template indentation between tags (outside <script>/<style>): the page
    pre-renders every season, so whitespace is over half its size."""
    import re
    parts = re.split(r'(<script\b.*?</script>|<style\b.*?</style>)', html, flags=re.S)
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r'>\s+<', '> <', parts[i])
    return ''.join(parts)


def generate_drafts_page(generator, drafts_data: Dict[str, Any], output_path: str) -> None:
    template = generator.env.get_template('drafts.html')
    html = _collapse_whitespace(template.render(d=drafts_data))
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(html)


def render_drafts_from_enhanced(generator, seasons: Dict[int, Dict[str, Any]],
                                enhanced: Optional[Dict[str, Any]], output_path: str,
                                config: Optional[KeeperConfig] = None) -> Dict[str, Any]:
    """Build + write drafts.html from stored seasons and (optionally) the latest enhanced JSON.

    The enhanced JSON supplies the current rosters (top-level ``keeper_roster``), the
    season/week they were taken in, and team logos.
    """
    current = (enhanced or {}).get('current_week', enhanced or {}) or {}
    team_logos: Dict[str, str] = {}
    if current:
        try:
            team_logos = generator._create_team_logo_lookup(current)
        except Exception:
            team_logos = {}
    builder = DraftPageBuilder(generator, seasons, config=config, team_logos=team_logos)
    data = builder.build(
        latest_roster=(enhanced or {}).get('keeper_roster') or None,
        latest_roster_season=current.get('season'),
        latest_roster_week=current.get('week'),
        league_name=current.get('league_name') or "Duke Football Invitational",
    )
    generate_drafts_page(generator, data, output_path)
    return data
