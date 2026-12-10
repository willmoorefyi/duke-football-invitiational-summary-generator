"""Mid-season team renames: logos and per-team season aggregates follow the team id."""

from src.generators.annual_recap_generator import AnnualRecapGenerator
from src.generators.templated_html_generator import TemplatedFantasyHTMLGenerator


def _report(week, name_2, logo_2="espn-logo-2.png", mvp_team=None):
    return {
        "week": week, "season": 2030, "league_name": "Test League",
        "divisions": [{"name": "A", "teams": [
            {"id": 1, "name": "Team Alpha", "owner": "O1", "logo": "logo1.png"},
            {"id": 2, "name": name_2, "owner": "O2", "logo": logo_2},
        ]}],
        "matchups": [{"week": week, "home_team": {"id": 1, "name": "Team Alpha", "logo": "logo1.png"},
                      "away_team": {"id": 2, "name": name_2, "logo": logo_2},
                      "home_score": 100.0, "away_score": 120.0 + week, "winner_id": 2}],
        "awards": {"mvp": {"player_name": "P", "team_name": mvp_team or name_2, "score": 30.0}},
    }


class TestWeeklyTotalsLogoLookup:
    def test_old_name_resolves_to_team_logo_by_id(self):
        gen = TemplatedFantasyHTMLGenerator()
        current = {"divisions": [{"teams": [{"id": 2, "name": "New Name", "logo": "new.png"}]}], "matchups": []}
        gen.full_data = {"current_week": current, "season_context": {"matchup_history": {"weekly_results": {
            "1": [{"home_team": {"id": "2", "name": "Old Name"}, "away_team": {"id": "1", "name": "Team Alpha"}}],
        }}}}
        lookup = gen._create_team_logo_lookup(current)
        assert lookup["New Name"] == "new.png"
        assert lookup["Old Name"] == "new.png"  # no config entry for the old name -> current logo

    def test_configured_old_name_keeps_its_own_logo(self):
        gen = TemplatedFantasyHTMLGenerator()
        current = {"divisions": [{"teams": [{"id": 11, "name": "Dipperless Fondue", "logo": "espn.png"}]}],
                   "matchups": []}
        gen.full_data = {"current_week": current, "season_context": {"matchup_history": {"weekly_results": {
            "2": [{"home_team": {"id": "11", "name": "Topless Fondue"}, "away_team": {"id": "1", "name": "X"}}],
        }}}}
        lookup = gen._create_team_logo_lookup(current)
        assert lookup["Topless Fondue"].endswith("ToplessFondueAll.png")
        assert lookup["Dipperless Fondue"].endswith("DipperlessFondueAll.png")

    def test_stale_season_context_is_ignored(self):
        gen = TemplatedFantasyHTMLGenerator()
        gen.full_data = {"current_week": {"other": True}, "season_context": {"matchup_history": {"weekly_results": {
            "1": [{"home_team": {"id": "2", "name": "Old Name"}, "away_team": {"id": "1", "name": "A"}}]}}}}
        current = {"divisions": [{"teams": [{"id": 2, "name": "New Name", "logo": "new.png"}]}], "matchups": []}
        assert "Old Name" not in gen._create_team_logo_lookup(current)


class TestAnnualRecapRenames:
    def reports(self):
        return [_report(1, "Old Name"), _report(2, "Old Name"), _report(3, "New Name", logo_2="new.png")]

    def test_team_list_uses_latest_name(self):
        teams = AnnualRecapGenerator()._aggregate_team_data(self.reports())["teams"]
        assert {t["id"]: t["name"] for t in teams} == {1: "Team Alpha", 2: "New Name"}

    def test_awards_merge_across_rename(self):
        awards = AnnualRecapGenerator()._aggregate_awards_data(self.reports())["awards"]
        mvp = next(a for a in awards if a["id"] == "mvp")
        assert len(mvp["winners"]) == 1
        winner = mvp["winners"][0]
        assert winner["teamName"] == "New Name" and winner["count"] == 3 and winner["logo"] == "new.png"

    def test_weekly_highlights_keep_name_of_the_week_with_current_logo(self):
        weeks = AnnualRecapGenerator()._aggregate_weekly_highlights(self.reports())["weeks"]
        assert weeks[0]["highestScorer"]["teamName"] == "Old Name"
        assert weeks[0]["highestScorer"]["logo"] == "new.png"

    def test_season_recap_and_team_stats_use_latest_name(self):
        gen = AnnualRecapGenerator()
        stats = gen._aggregate_team_stats(self.reports())["teams"]
        assert {t["teamId"]: t["teamName"] for t in stats}[2] == "New Name"
