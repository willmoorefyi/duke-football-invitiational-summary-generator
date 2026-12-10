import pytest
from unittest.mock import Mock, patch
from src.pipeline.aggregate_stage import AggregateStage


class TestStandingsCalculation:
    """Test suite for the new standings calculation functionality."""

    def setup_method(self):
        """Set up test fixtures."""
        self.aggregate_stage = AggregateStage(league_id=12345, dry_run=True)
        self.aggregate_stage.logger = Mock()  # Mock logger to avoid logging during tests

    def test_rank_teams_by_performance_basic_sorting(self):
        """Test basic team ranking by wins, losses, points."""
        teams = [
            {
                'id': 1, 'name': 'Team A', 'wins': 2, 'losses': 1,
                'points_for': 200.0, 'points_against': 150.0
            },
            {
                'id': 2, 'name': 'Team B', 'wins': 3, 'losses': 0,
                'points_for': 180.0, 'points_against': 120.0
            },
            {
                'id': 3, 'name': 'Team C', 'wins': 1, 'losses': 2,
                'points_for': 160.0, 'points_against': 180.0
            }
        ]

        ranked_teams = self.aggregate_stage._rank_teams_by_performance(teams)

        # Team B should be first (3 wins, 0 losses)
        assert ranked_teams[0]['name'] == 'Team B'
        assert ranked_teams[0]['wins'] == 3

        # Team A should be second (2 wins, 1 loss)
        assert ranked_teams[1]['name'] == 'Team A'
        assert ranked_teams[1]['wins'] == 2

        # Team C should be third (1 win, 2 losses)
        assert ranked_teams[2]['name'] == 'Team C'
        assert ranked_teams[2]['wins'] == 1

    def test_rank_teams_by_performance_tiebreaker_rules(self):
        """Test tiebreaker rules: wins > losses > points_for > points_against."""
        teams = [
            {
                'id': 1, 'name': 'Team A', 'wins': 2, 'losses': 1,
                'points_for': 200.0, 'points_against': 150.0
            },
            {
                'id': 2, 'name': 'Team B', 'wins': 2, 'losses': 1,
                'points_for': 220.0, 'points_against': 160.0  # More points for
            },
            {
                'id': 3, 'name': 'Team C', 'wins': 2, 'losses': 1,
                'points_for': 200.0, 'points_against': 140.0  # Fewer points against
            }
        ]

        ranked_teams = self.aggregate_stage._rank_teams_by_performance(teams)

        # Team B should be first (same record, but more points for)
        assert ranked_teams[0]['name'] == 'Team B'
        assert ranked_teams[0]['points_for'] == 220.0

        # Team C should be second (same record and points for as A, but fewer points against)
        assert ranked_teams[1]['name'] == 'Team C'
        assert ranked_teams[1]['points_against'] == 140.0

        # Team A should be third
        assert ranked_teams[2]['name'] == 'Team A'

    def test_calculate_team_standings_single_week(self):
        """Test extracting team standings from ESPN data."""
        week_data = [{
            'week': 1,
            'season': 2024,
            'divisions': [
                {
                    'name': 'East',
                    'teams': [
                        {
                            'id': 1, 'name': 'Team A', 'division': 'East', 'owner': 'Owner A',
                            'abbreviation': 'TA', 'logo': '',
                            # ESPN standings data
                            'wins': 1, 'losses': 0, 'ties': 0,
                            'points_for': 120.5, 'points_against': 95.0,
                            'standing': 1, 'playoff_pct': 100.0
                        },
                        {
                            'id': 2, 'name': 'Team B', 'division': 'East', 'owner': 'Owner B',
                            'abbreviation': 'TB', 'logo': '',
                            # ESPN standings data
                            'wins': 0, 'losses': 1, 'ties': 0,
                            'points_for': 95.0, 'points_against': 120.5,
                            'standing': 2, 'playoff_pct': 0.0
                        }
                    ]
                }
            ],
            'matchups': [
                {
                    'home_team': {'id': 1}, 'away_team': {'id': 2},
                    'home_score': 120.5, 'away_score': 95.0
                }
            ]
        }]

        standings = self.aggregate_stage._calculate_team_standings(week_data, 1)

        # Team 1 standings extracted from ESPN data
        team_1 = standings[1]
        assert team_1['wins'] == 1
        assert team_1['losses'] == 0
        assert team_1['points_for'] == 120.5
        assert team_1['points_against'] == 95.0
        assert team_1['overall_rank'] == 1  # ESPN's standing

        # Team 2 standings extracted from ESPN data
        team_2 = standings[2]
        assert team_2['wins'] == 0
        assert team_2['losses'] == 1
        assert team_2['points_for'] == 95.0
        assert team_2['points_against'] == 120.5
        assert team_2['overall_rank'] == 2  # ESPN's standing

    def test_calculate_team_standings_multi_week(self):
        """Test computing team standings from matchup results across multiple weeks."""
        week_data = [
            # Week 1 data (historical)
            {
                'week': 1,
                'divisions': [
                    {
                        'name': 'East',
                        'teams': [
                            {
                                'id': 1, 'name': 'Team A', 'division': 'East', 'owner': 'Owner A',
                                'abbreviation': 'TA', 'logo': ''
                            },
                            {
                                'id': 2, 'name': 'Team B', 'division': 'East', 'owner': 'Owner B',
                                'abbreviation': 'TB', 'logo': ''
                            }
                        ]
                    }
                ],
                'matchups': [
                    {
                        'home_team': {'id': 1, 'name': 'Team A'},
                        'away_team': {'id': 2, 'name': 'Team B'},
                        'home_score': 120.0,  # Team A wins week 1
                        'away_score': 95.0
                    }
                ]
            },
            # Week 2 data (current week)
            {
                'week': 2,
                'divisions': [
                    {
                        'name': 'East',
                        'teams': [
                            {
                                'id': 1, 'name': 'Team A', 'division': 'East', 'owner': 'Owner A',
                                'abbreviation': 'TA', 'logo': ''
                            },
                            {
                                'id': 2, 'name': 'Team B', 'division': 'East', 'owner': 'Owner B',
                                'abbreviation': 'TB', 'logo': ''
                            }
                        ]
                    }
                ],
                'matchups': [
                    {
                        'home_team': {'id': 2, 'name': 'Team B'},
                        'away_team': {'id': 1, 'name': 'Team A'},
                        'home_score': 130.0,  # Team B wins week 2
                        'away_score': 105.0
                    }
                ]
            }
        ]

        standings = self.aggregate_stage._calculate_team_standings(week_data, 2)

        # Standings computed from matchup results
        # Team A: Week 1 win (120-95), Week 2 loss (105-130) = 1-1, 225 PF, 225 PA
        team_1 = standings[1]
        assert team_1['wins'] == 1
        assert team_1['losses'] == 1
        assert team_1['points_for'] == 225.0  # 120 + 105
        assert team_1['points_against'] == 225.0  # 95 + 130

        # Team B: Week 1 loss (95-120), Week 2 win (130-105) = 1-1, 225 PF, 225 PA
        team_2 = standings[2]
        assert team_2['wins'] == 1
        assert team_2['losses'] == 1
        assert team_2['points_for'] == 225.0  # 95 + 130
        assert team_2['points_against'] == 225.0  # 120 + 105

        # Both teams have identical records and points, so ranking uses original order
        # Team A has slightly higher points_for in week 1, but same cumulative
        # With identical stats, rank 1 and 2 are assigned in the order they appear
        assert team_1['overall_rank'] in [1, 2]
        assert team_2['overall_rank'] in [1, 2]

    def test_calculate_team_standings_with_ties(self):
        """Test extracting team standings with tie games from ESPN data."""
        week_data = [{
            'week': 1,
            'divisions': [
                {
                    'name': 'East',
                    'teams': [
                        {
                            'id': 1, 'name': 'Team A', 'division': 'East', 'owner': 'Owner A',
                            'abbreviation': 'TA', 'logo': '',
                            # ESPN standings with tie
                            'wins': 0, 'losses': 0, 'ties': 1,
                            'points_for': 100.0, 'points_against': 100.0,
                            'standing': 1, 'playoff_pct': 50.0
                        },
                        {
                            'id': 2, 'name': 'Team B', 'division': 'East', 'owner': 'Owner B',
                            'abbreviation': 'TB', 'logo': '',
                            # ESPN standings with tie
                            'wins': 0, 'losses': 0, 'ties': 1,
                            'points_for': 100.0, 'points_against': 100.0,
                            'standing': 2, 'playoff_pct': 50.0
                        }
                    ]
                }
            ],
            'matchups': [
                {
                    'home_team': {'id': 1}, 'away_team': {'id': 2},
                    'home_score': 100.0, 'away_score': 100.0  # Tie game
                }
            ]
        }]

        standings = self.aggregate_stage._calculate_team_standings(week_data, 1)

        # Standings extracted from ESPN data showing ties
        team_1 = standings[1]
        assert team_1['wins'] == 0
        assert team_1['losses'] == 0
        assert team_1['ties'] == 1
        assert team_1['points_for'] == 100.0
        assert team_1['points_against'] == 100.0

        team_2 = standings[2]
        assert team_2['wins'] == 0
        assert team_2['losses'] == 0
        assert team_2['ties'] == 1
        assert team_2['points_for'] == 100.0
        assert team_2['points_against'] == 100.0


if __name__ == "__main__":
    pytest.main([__file__])

class TestHeadToHeadTiebreak:
    """Ties in record are broken by head-to-head (ESPN rule H2H_RECORD) before points for."""

    def setup_method(self):
        self.stage = AggregateStage(league_id=12345, dry_run=True)
        self.stage.logger = Mock()

    @staticmethod
    def _week(week, matchups, divisions=None):
        divisions = divisions or [{'name': 'East', 'teams': [
            {'id': i, 'name': f'Team {i}'} for i in range(1, 5)]}]
        return {
            'week': week,
            'divisions': divisions,
            'matchups': [
                {'home_team': {'id': h}, 'away_team': {'id': a},
                 'home_score': hs, 'away_score': as_}
                for h, a, hs, as_ in matchups
            ],
        }

    def test_two_way_tie_uses_head_to_head_over_points_for(self):
        # Team 1 beats Team 2 head-to-head, but Team 2 scores far more overall.
        weeks = [
            self._week(1, [(1, 2, 101, 100), (3, 4, 90, 80)]),
            self._week(2, [(1, 3, 80, 90), (2, 4, 200, 80)]),
        ]
        standings = self.stage._calculate_team_standings(weeks, 2)

        assert standings[1]['wins'] == standings[2]['wins'] == 1
        assert standings[2]['points_for'] > standings[1]['points_for']
        assert standings[1]['overall_rank'] < standings[2]['overall_rank']
        assert standings[1]['division_rank'] < standings[2]['division_rank']

    def test_tied_teams_that_never_met_fall_back_to_points_for(self):
        weeks = [self._week(1, [(1, 3, 120, 100), (2, 4, 110, 100)])]
        standings = self.stage._calculate_team_standings(weeks, 1)

        assert standings[1]['overall_rank'] == 1
        assert standings[2]['overall_rank'] == 2

    def test_three_way_tie_uses_record_among_tied_teams(self):
        # Teams 1, 2, 3 all finish 2-2. Among themselves: 1 is 2-0, 2 is 1-1, 3 is 0-2.
        # Team 3 has the most points for, Team 1 the fewest.
        divisions = [{'name': 'East', 'teams': [{'id': i, 'name': f'Team {i}'} for i in range(1, 7)]}]
        weeks = [
            self._week(1, [(1, 2, 90, 89), (3, 4, 200, 10), (5, 6, 100, 90)], divisions),
            self._week(2, [(1, 3, 90, 89), (2, 4, 150, 10), (5, 6, 100, 90)], divisions),
            self._week(3, [(2, 3, 100, 99), (1, 4, 10, 20), (5, 6, 100, 90)], divisions),
            self._week(4, [(1, 5, 10, 20), (2, 6, 80, 150), (3, 4, 200, 10)], divisions),
        ]
        standings = self.stage._calculate_team_standings(weeks, 4)

        for tid in (1, 2, 3):
            assert (standings[tid]['wins'], standings[tid]['losses']) == (2, 2)
        assert standings[3]['points_for'] > standings[2]['points_for'] > standings[1]['points_for']
        assert [standings[t]['overall_rank'] for t in (1, 2, 3)] == [2, 3, 4]

    def test_head_to_head_tie_game_counts_half(self):
        # 1 and 2 tie each other, then split results elsewhere; H2H is even -> points for decides.
        weeks = [
            self._week(1, [(1, 2, 100, 100), (3, 4, 90, 80)]),
            self._week(2, [(1, 3, 150, 90), (2, 4, 120, 80)]),
        ]
        standings = self.stage._calculate_team_standings(weeks, 2)

        assert standings[1]['overall_rank'] < standings[2]['overall_rank']

    def test_head_to_head_ledger_not_added_to_stored_standings(self):
        weeks = [self._week(1, [(1, 2, 101, 100), (3, 4, 90, 80)])]
        standings = self.stage._calculate_team_standings(weeks, 1)

        assert set(standings[1].keys()) == {
            'id', 'name', 'division', 'owner', 'abbreviation', 'logo', 'wins', 'losses',
            'ties', 'points_for', 'points_against', 'overall_rank', 'division_rank'}
