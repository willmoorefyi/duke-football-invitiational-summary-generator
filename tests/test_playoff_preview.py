"""Tests for the final-regular-season-week playoff preview and the 2026 playoff page."""

from unittest.mock import Mock, patch

import pytest

from src.generators.templated_html_generator import (
    LEGACY_THEME,
    REDESIGN_2026_THEME,
    TemplatedFantasyHTMLGenerator,
)
from src.pipeline.aggregate_stage import AggregateStage

NAMES = {
    1: 'Team Team', 2: 'Auckland Kiwi McKiwiface', 3: 'The Williams Football Team',
    4: 'Darnold Schwarzenegger', 5: 'Dipperless Fondue', 6: 'Bad JuJu',
    7: 'Opportune Play Odunze', 8: 'Atlanta Faldone',
}


def _team(seed):
    # team id == seed keeps the fixtures readable
    return {'id': seed, 'name': NAMES[seed], 'standing': seed, 'logo': '',
            'wins': 12 - seed, 'losses': seed + 2}


def _week(week, games):
    """Week data with divisions (for seeds) and completed matchups between seeds."""
    matchups = []
    for home, away, home_score, away_score in games:
        h, a = _team(home), _team(away)
        matchups.append({
            'home_team': h, 'away_team': a,
            'home_score': home_score, 'away_score': away_score, 'is_complete': True,
            'winner_id': h['id'] if home_score > away_score else a['id'],
        })
    return {'week': week, 'divisions': [{'teams': [_team(s) for s in NAMES]}], 'matchups': matchups}


SETTINGS = {'regular_season_weeks': 14, 'playoff_team_count': 6}


def _source(env, name):
    """(template source, file path) as the env's loader resolves it."""
    loader = env.loader
    assert loader is not None
    source, path, _ = loader.get_source(env, name)
    assert path is not None
    return source, path


@pytest.fixture
def stage():
    with patch('src.pipeline.base.get_config') as mock_get_config:
        mock_config = Mock()
        mock_config.pipeline.aws.dynamodb_table = 'test-table'
        mock_config.pipeline.aws.region = 'us-east-1'
        mock_config.pipeline.aws.profile = None
        mock_get_config.return_value = mock_config
        return AggregateStage(league_id=123456, dry_run=True)


class TestBracketPreviewData:
    def test_preview_flag_only_in_final_regular_week(self, stage):
        flags = {w: stage._create_playoff_context(_week(w, []), SETTINGS, [_week(w, [])])['is_preview_week']
                 for w in (13, 14, 15)}
        assert flags == {13: False, 14: True, 15: False}

    def test_regular_season_game_between_qf_seeds_is_not_a_qf_result(self, stage):
        # Seeds 3 and 6 (and 4 and 5) meet in week 14: that's a regular-season game,
        # so the quarterfinals must stay unplayed in the preview bracket.
        w14 = _week(14, [(3, 6, 120.0, 100.0), (4, 5, 90.0, 110.0), (1, 2, 100.0, 99.0)])
        rounds = stage._create_playoff_context(w14, SETTINGS, [w14])['bracket_structure']['rounds']
        for slot in rounds['quarterfinals'] + rounds['semifinals'] + rounds['finals']:
            assert slot['is_complete'] is False
            assert slot['winner'] is None
        assert [rounds['quarterfinals'][0]['team1']['seed'], rounds['quarterfinals'][0]['team2']['seed']] == [3, 6]

    def test_playoff_week_still_records_current_results(self, stage):
        w14 = _week(14, [])
        w15 = _week(15, [(3, 6, 120.0, 100.0), (4, 5, 90.0, 110.0)])
        rounds = stage._create_playoff_context(w15, SETTINGS, [w14, w15])['bracket_structure']['rounds']
        assert rounds['quarterfinals'][0]['winner']['seed'] == 3
        assert rounds['quarterfinals'][1]['winner']['seed'] == 5
        assert rounds['semifinals'][0]['team2']['seed'] == 3
        assert rounds['semifinals'][1]['team2']['seed'] == 5


def _enhanced(week, playoff_context):
    return {'current_week': {'week': week}, 'season_context': {'playoff_context': playoff_context}}


def _full_bracket():
    return {'playoff_teams': [{'seed': s} for s in range(1, 7)]}


class TestPreviewDetection:
    @pytest.mark.parametrize('context, week, expected', [
        ({'is_playoff_week': False, 'is_preview_week': True, 'bracket_structure': _full_bracket()}, 14, True),
        ({'is_playoff_week': False, 'is_preview_week': False, 'bracket_structure': _full_bracket()}, 13, False),
        # Enhanced JSON from before the flag: fall back to week == regular_season_weeks
        ({'is_playoff_week': False, 'regular_season_weeks': 14, 'bracket_structure': _full_bracket()}, 14, True),
        ({'is_playoff_week': False, 'regular_season_weeks': 14, 'bracket_structure': _full_bracket()}, 13, False),
        # Playoff weeks get the playoff page, not the preview
        ({'is_playoff_week': True, 'is_preview_week': False, 'bracket_structure': _full_bracket()}, 15, False),
        # Seeds missing (e.g. ESPN gave no standings) -> no half-empty preview
        ({'is_playoff_week': False, 'is_preview_week': True,
          'bracket_structure': {'playoff_teams': [{'seed': 1}]}}, 14, False),
    ])
    def test_is_playoff_preview_week(self, context, week, expected):
        generator = TemplatedFantasyHTMLGenerator()
        assert generator._is_playoff_preview_week(_enhanced(week, context)) is expected

    def test_no_playoff_context_means_no_preview(self):
        assert TemplatedFantasyHTMLGenerator()._is_playoff_preview_week({'current_week': {'week': 14}}) is False


class TestBracketTemplate2026:
    def _render(self, stage, *weeks):
        generator = TemplatedFantasyHTMLGenerator()
        context = stage._create_playoff_context(weeks[-1], SETTINGS, list(weeks))
        template = generator._env_for(REDESIGN_2026_THEME).get_template('playoff_bracket_svg.html')
        return template.render(playoff_context=context,
                               get_team_theme_colors=lambda _name: ['#123456', '#ffffff'])

    def test_undecided_slots_render_as_tbd_not_none(self, stage):
        html = self._render(stage, _week(14, []))
        assert '#None' not in html
        assert html.count('bracket-team-tbd') == 4  # two SF opponents + both finalists
        assert 'Winner of #3/#6' in html

    def test_long_names_are_not_truncated(self, stage):
        html = self._render(stage, _week(14, []))
        assert 'The Williams Football Team<' in html
        assert 'Auckland Kiwi McKiwiface<' in html
        assert '…' not in html

    def test_records_and_winner_marks(self, stage):
        w14 = _week(14, [])
        w15 = _week(15, [(3, 6, 120.0, 100.0), (4, 5, 90.0, 110.0)])
        html = self._render(stage, w14, w15)
        assert '#3<tspan font-weight="normal" opacity="0.8"> · 9-5</tspan> 🏆' in html
        assert '120.0' in html and '100.0' in html

    def test_2026_overrides_bracket_and_playoff_page_but_legacy_does_not(self):
        generator = TemplatedFantasyHTMLGenerator()
        for name in ('playoff_main.html', 'playoff_bracket_svg.html', 'consolation_results.html'):
            path_2026 = _source(generator._env_for(REDESIGN_2026_THEME), name)[1]
            path_legacy = _source(generator._env_for(LEGACY_THEME), name)[1]
            assert '/themes/2026/' in path_2026, name
            assert '/themes/' not in path_legacy, name

    def test_2026_playoff_page_section_order(self):
        generator = TemplatedFantasyHTMLGenerator()
        env = generator._env_for(REDESIGN_2026_THEME)
        source = _source(env, 'playoff_main.html')[0]
        order = [source.index(f'id="{sid}"') for sid in
                 ('championship-bracket', 'box-scores', 'consolation', 'week-results',
                  'weekly-awards', 'season-stats')]
        assert order == sorted(order)

    def test_preview_section_leads_2026_weekly_report(self):
        generator = TemplatedFantasyHTMLGenerator()
        env = generator._env_for(REDESIGN_2026_THEME)
        source = _source(env, 'main.html')[0]
        assert '{% if playoff_preview %}' in source
        assert source.index('id="playoff-picture"') < source.index('id="week-results"')


# --- Playoff race (final regular-season week) --------------------------------------

RACE_SETTINGS = {'regular_season_weeks': 2, 'playoff_team_count': 6}


def _race_weeks():
    """Two-week, eight-team season built so every outcome category appears.

    After week 1 the seeds are 1..8 (winners 1-4 by points, then losers 5-8).
    Week 2: 8 beats 1, 2 beats 7, 3 beats 6, 5 beats 4. Final seeds:
    2, 3 (byes), 5, 8, 1, 4, then 6, 7.
    """
    w1 = _week(1, [(1, 8, 150.0, 80.0), (2, 7, 140.0, 90.0), (3, 6, 130.0, 100.0), (4, 5, 120.0, 110.0)])
    w2 = _week(2, [(1, 8, 80.0, 151.0), (2, 7, 100.0, 90.0), (3, 6, 100.0, 90.0), (4, 5, 100.0, 130.0)])
    return w1, w2


class TestPlayoffRace:
    def _race(self, stage):
        w1, w2 = _race_weeks()
        all_weeks = [w1, w2]
        standings = stage._calculate_team_standings(all_weeks, 2, 2)
        return stage._calculate_playoff_race(all_weeks, standings, 2, 6)

    def test_seed_movement_and_outcomes(self, stage):
        race = self._race(stage)
        teams = {t['team']: t for t in race['teams']}
        expected = {
            # team: (seed entering, final seed, outcome)
            NAMES[1]: (1, 5, 'blew_it'),          # lost the bye
            NAMES[2]: (2, 1, 'held'),
            NAMES[3]: (3, 2, 'seized'),           # earned a bye
            NAMES[4]: (4, 6, 'backed_in'),        # lost, still in
            NAMES[5]: (5, 3, 'held'),
            NAMES[6]: (6, 7, 'blew_it'),          # fell out
            NAMES[7]: (7, 8, 'missed_chance'),    # in the hunt, lost
            NAMES[8]: (8, 4, 'seized'),           # into the playoffs
        }
        got = {name: (t['seed_entering_week'], t['final_seed'], t['outcome']) for name, t in teams.items()}
        assert got == expected
        assert [t['final_seed'] for t in race['teams']] == list(range(1, 9))
        assert race['playoff_line_entering_week'] == {'seed': 6, 'team': NAMES[6], 'record': '0-1'}
        assert race['bye_line_entering_week'] == {'seed': 2, 'team': NAMES[2], 'record': '1-0'}

    def test_team_summaries_spell_out_stakes(self, stage):
        teams = {t['team']: t['summary'] for t in self._race(stage)['teams']}
        assert teams[NAMES[1]] == (f"{NAMES[1]} entered the final week at #1 (1-0), holding a first-round bye; "
                                   f"lost to {NAMES[8]} 80.0-151.0; fell from #1 to #5 (1-1) and dropped to "
                                   "a playoff spot without a bye.")
        assert teams[NAMES[8]].endswith("rose from #8 to #4 (1-1) and earned a playoff spot without a bye.")
        assert "one win from the last playoff spot" in teams[NAMES[7]]
        assert teams[NAMES[7]].endswith("and missed the playoffs.")
        assert "holding a playoff spot and one win from a bye" in teams[NAMES[3]]
        assert teams[NAMES[2]].endswith("rose from #2 to #1 (2-0) and kept a first-round bye.")

    def test_deciding_games_quote_consequences(self, stage):
        race = self._race(stage)
        game = next(g for g in race['deciding_games'] if g['winner'] == NAMES[8])
        assert game['loser'] == NAMES[1]
        assert (game['winner_score'], game['loser_score']) == (151.0, 80.0)
        assert f"{NAMES[8]} went from the #8 seed to #4" in game['consequences']
        assert f"{NAMES[8]} moved up to a playoff spot" in game['consequences']
        assert f"{NAMES[1]} fell to no bye" in game['consequences']

    def test_shame_candidates(self, stage):
        shame = {s['team']: s['reasons'] for s in self._race(stage)['shame_candidates']}
        assert 'lowest score of the final week' in shame[NAMES[1]]
        assert 'fell a tier in the final week' in shame[NAMES[6]]
        assert shame[NAMES[7]] == ['was within a win of the playoffs and lost the final game',
                                   'finished last in the league']

    def test_only_in_final_regular_week(self, stage):
        w1, w2 = _race_weeks()
        standings = stage._calculate_team_standings([w1], 1, 2)
        assert stage._calculate_playoff_race([w1], standings, 2, 6) is None


class TestPlayoffPreviewData:
    def test_byes_quarterfinals_and_series(self, stage):
        w1, w2 = _race_weeks()
        context = stage._create_playoff_context(w2, RACE_SETTINGS, [w1, w2])
        standings = [{'name': NAMES[s], 'wins': 2, 'losses': 0, 'points_for': 250.123,
                      'points_against': 170.0} for s in range(1, 7)]
        by_week = {
            NAMES[3]: [{'week': 1, 'opponent_name': NAMES[6], 'result': 'W', 'team_score': 130.0, 'opponent_score': 100.0},
                       {'week': 2, 'opponent_name': NAMES[6], 'result': 'W', 'team_score': 100.0, 'opponent_score': 90.0}],
        }
        insights = {'season_top_scorers': {'team_leaders': {NAMES[3]: {'player_name': 'Josh Allen', 'points': 50.0}}}}
        preview = stage._build_playoff_preview(context, standings, by_week, insights)

        assert (preview['quarterfinal_week'], preview['championship_week']) == (3, 5)
        qf1 = preview['quarterfinals'][0]
        assert (qf1['higher_seed']['seed'], qf1['lower_seed']['seed']) == (3, 6)
        assert qf1['season_series_summary'] == f"{NAMES[3]} 2-0"
        assert qf1['winner_faces_in_semifinal'] == {'seed': 2, 'team': NAMES[2]}
        assert qf1['higher_seed']['top_scorer'] == {'player': 'Josh Allen', 'season_points': 50.0}
        assert qf1['higher_seed']['points_per_game'] == 115.0
        assert qf1['higher_seed']['points_for'] == 250.1
        assert preview['quarterfinals'][1]['season_series_summary'] == 'did not play each other this season'
        assert [(b['seed'], b['awaits_winner_of']) for b in preview['byes']] == [
            (1, f"#4 {NAMES[4]} vs #5 {NAMES[5]}"), (2, f"#3 {NAMES[3]} vs #6 {NAMES[6]}")]

    def test_none_outside_preview_week(self, stage):
        w1, _ = _race_weeks()
        context = stage._create_playoff_context(w1, RACE_SETTINGS, [w1])
        assert stage._build_playoff_preview(context, [], {}, {}) is None


def test_playoff_race_is_not_stored_in_the_weekly_item():
    from src.pipeline.upload_stage import strip_unstored_fields
    assert 'playoff_race' not in strip_unstored_fields({'playoff_race': {'teams': []}, 'season_context': {}})


def test_condensed_json_carries_race_and_preview(stage):
    w1, w2 = _race_weeks()
    context = stage._create_playoff_context(w2, RACE_SETTINGS, [w1, w2])
    enhanced = {
        'current_week': {**w2, 'league_name': 'DFI', 'awards': {}},
        'metadata': {'season': 2026},
        'season_context': {'playoff_context': context, 'team_standings': {}, 'team_week_by_week': {}},
        'playoff_race': {'teams': []},
    }
    condensed = stage._create_condensed_data(enhanced)
    assert condensed['playoff_race'] == {'teams': []}
    assert condensed['playoff_preview']['quarterfinal_week'] == 3
