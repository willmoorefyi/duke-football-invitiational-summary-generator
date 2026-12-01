"""Survivor pool computation (build_survivor_data)."""

from src.generators.templated_html_generator import TemplatedFantasyHTMLGenerator


def _week(scores):
    """Build one week's matchups from [(team_id, name, score), ...] pairs."""
    matchups = []
    for i in range(0, len(scores), 2):
        (hid, hname, hs), (aid, aname, as_) = scores[i], scores[i + 1]
        matchups.append({
            'home_team': {'id': hid, 'name': hname}, 'home_score': hs,
            'away_team': {'id': aid, 'name': aname}, 'away_score': as_,
        })
    return matchups


def _build(weekly_results):
    gen = TemplatedFantasyHTMLGenerator()
    gen._survivor_team_style = lambda team_name, team_logos=None: {}  # no config/colour lookups
    return gen.build_survivor_data(weekly_results)


def test_four_teams_eliminate_then_final():
    teams = [(1, 'A'), (2, 'B'), (3, 'C'), (4, 'D')]
    wr = {
        '1': _week([(1, 'A', 100), (2, 'B', 90), (3, 'C', 80), (4, 'D', 70)]),   # D out
        '2': _week([(1, 'A', 100), (2, 'B', 90), (3, 'C', 80), (4, 'D', 200)]),  # C out
        '3': _week([(1, 'A', 100), (2, 'B', 110), (3, 'C', 80), (4, 'D', 70)]),  # final: B wins
    }
    s = _build(wr)
    assert s['total_teams'] == len(teams)
    assert [e['team_name'] for e in s['eliminations']] == ['D', 'C']
    assert s['champion']['team_name'] == 'B'
    assert s['champion']['week'] == 3
    assert s['finalists'][1]['team_name'] == 'A'


def test_mid_season_rename_is_same_team():
    """A rename must not create a phantom extra team that skips elimination.

    Regression: team 11 renamed "Topless Fondue" -> "Dipperless Fondue" in week 12
    of 2026, which made 13 "teams", pushed the final to week 12 and crowned the
    renamed team even though it had been eliminated in week 6.
    """
    wr = {
        # Team 4 is eliminated in week 1 under its old name...
        '1': _week([(1, 'A', 100), (2, 'B', 90), (3, 'C', 80), (4, 'Old D', 70)]),
        '2': _week([(1, 'A', 100), (2, 'B', 90), (3, 'C', 80), (4, 'Old D', 200)]),  # C out
        '3': _week([(1, 'A', 120), (2, 'B', 110), (3, 'C', 80), (4, 'Old D', 70)]),  # final: A
        # ...then renamed after the pool is decided, with a huge score.
        '4': _week([(1, 'A', 50), (2, 'B', 60), (3, 'C', 70), (4, 'New D', 300)]),
    }
    s = _build(wr)
    assert s['total_teams'] == 4
    assert s['is_complete'] is True
    assert s['champion']['team_name'] == 'A'
    assert s['champion']['week'] == 3
    # The renamed team is shown under its latest name, eliminated first.
    assert s['eliminations'][0]['team_name'] == 'New D'
    assert s['eliminations'][0]['week'] == 1
    assert all(t['team_name'] != 'Old D' for t in s['field'])


def test_falls_back_to_name_without_ids():
    wr = {
        '1': [{'home_team': {'name': 'A'}, 'home_score': 100,
               'away_team': {'name': 'B'}, 'away_score': 90},
              {'home_team': {'name': 'C'}, 'home_score': 80,
               'away_team': {'name': 'D'}, 'away_score': 70}],
    }
    s = _build(wr)
    assert s['total_teams'] == 4
    assert s['eliminations'][0]['team_name'] == 'D'
