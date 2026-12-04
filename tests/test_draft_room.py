"""Draft Room: extraction, storage, page rendering, hub link and pipeline wiring."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from src.extractors.draft_extractor import DraftExtractor, build_draft_picks, build_roster_entries
from src.generators.draft_page_generator import DraftPageBuilder, generate_drafts_page
from src.generators.templated_html_generator import TemplatedFantasyHTMLGenerator
from src.models.data_models import DraftPick, RosterEntry
from src.models.draft_models import SeasonDraft, SeasonTeam
from src.pipeline.upload_stage import strip_unstored_fields
from src.uploaders.draft_uploader import DraftUploader


# ---------------------------------------------------------------- fake ESPN league
def fake_league(picks, rosters, drafted=True, year=2025, current_week=17):
    teams = []
    for tid in (1, 2):
        roster = [SimpleNamespace(playerId=pid, name=f"P{pid}", position=pos, acquisitionType=acq, total_points=pts)
                  for (t, pid, pos, acq, pts) in rosters if t == tid]
        teams.append(SimpleNamespace(team_id=tid, team_name=f"Team {tid}", roster=roster,
                                     owners=[{"firstName": "Own", "lastName": str(tid)}], logo_url=""))
    raw = {"draftDetail": {"drafted": drafted, "picks": picks}}
    league = SimpleNamespace(teams=teams, year=year, current_week=current_week,
                             player_map={p["playerId"]: f"P{p['playerId']}" for p in picks},
                             espn_request=SimpleNamespace(get_league_draft=lambda: raw))
    league.player_info = MagicMock(return_value=[])
    return league


RAW_PICKS = [
    {"overallPickNumber": 2, "playerId": 11, "teamId": 2, "bidAmount": 30, "keeper": False, "nominatingTeamId": 1},
    {"overallPickNumber": 1, "playerId": 10, "teamId": 1, "bidAmount": 15, "keeper": True, "nominatingTeamId": 0},
    {"overallPickNumber": 3, "playerId": 12, "teamId": 1, "bidAmount": 1, "keeper": False, "nominatingTeamId": 1},
]
ROSTERS = [(1, 10, "RB", "DRAFT", 150.0), (2, 11, "WR", "DRAFT", 120.5), (1, 13, "TE", "ADD", 40.0)]


class TestExtraction:
    def test_picks_from_raw_payload(self):
        picks = build_draft_picks(fake_league(RAW_PICKS, ROSTERS), positions={10: "RB"})
        assert [p.overall_pick for p in picks] == [1, 2, 3]
        keeper = picks[0]
        assert keeper.is_keeper and keeper.nominating_team_id is None and keeper.position == "RB"
        assert picks[1].nominating_team_id == 1 and picks[1].bid_amount == 30

    def test_undrafted_league_has_no_picks(self):
        assert build_draft_picks(fake_league(RAW_PICKS, ROSTERS, drafted=False)) == []

    def test_rosters_carry_acquisition_type(self):
        entries = build_roster_entries(fake_league(RAW_PICKS, ROSTERS))
        assert {(e.player_id, e.acquisition_type) for e in entries} == {(10, "DRAFT"), (11, "DRAFT"), (13, "ADD")}

    def test_extract_season(self):
        ex = DraftExtractor(1, league_factory=lambda y: fake_league(RAW_PICKS, ROSTERS, year=y))
        season = ex.extract_season(2025, complete=True)
        assert season.nomination_data_available is True
        assert season.rosters_as_of_week is None
        assert [t.owner for t in season.teams] == ["Own 1", "Own 2"]
        live = ex.extract_season(2026, complete=False)
        assert live.rosters_as_of_week == 17

    def test_missing_nominator_marks_unavailable(self):
        picks = [dict(p, nominatingTeamId=0) for p in RAW_PICKS]
        ex = DraftExtractor(1, league_factory=lambda y: fake_league(picks, ROSTERS))
        assert ex.extract_season(2025, complete=True).nomination_data_available is False


class TestStorage:
    def _big_season(self):
        picks = [DraftPick(player_id=4_000_000 + i, name=f"Player Number {i} Jr.", position="WR",
                           bid_amount=float(i % 70), drafting_team_id=i % 12 + 1,
                           drafting_team_name="The Williams Football Team", overall_pick=i + 1,
                           is_keeper=i < 30, nominating_team_id=None if i < 30 else i % 12 + 1)
                 for i in range(216)]
        rosters = [RosterEntry(team_id=i % 12 + 1, player_id=4_000_000 + i, name=f"Player Number {i} Jr.",
                               position="WR", acquisition_type="DRAFT", total_points=123.45)
                   for i in range(240)]
        teams = [SeasonTeam(team_id=t, name="Opportune Play Odunze", owner="First Last",
                            logo_url="https://mystique-api.fantasy.espn.com/apis/v1/domains/lm/images/" + "x" * 36)
                 for t in range(1, 13)]
        return SeasonDraft(league_id=380491, year=2026, teams=teams, picks=picks, final_rosters=rosters)

    def test_item_well_under_dynamodb_limit(self):
        up = DraftUploader(dynamodb_resource=MagicMock())
        item = up.build_item(self._big_season())
        assert item["season_week"] == "DRAFT#380491" and item["data_type_id"] == "SEASON#2026"
        assert len(json.dumps(item, default=str).encode()) < 350_000

    def test_round_trip_restores_numbers(self):
        resource = MagicMock()
        up = DraftUploader(dynamodb_resource=resource)
        item = up.build_item(self._big_season())
        resource.Table.return_value.query.return_value = {"Items": [item]}
        seasons = up.fetch_all_seasons(380491)
        s = seasons[2026]
        assert isinstance(s["final_rosters"][0]["total_points"], float)
        assert isinstance(s["picks"][5]["bid_amount"], int)
        assert "nominating_team_id" not in s["picks"][0]  # None dropped; reads back as missing

    def test_dry_run_does_not_write(self):
        resource = MagicMock()
        DraftUploader(dynamodb_resource=resource).upload_season(self._big_season(), dry_run=True)
        resource.Table.return_value.put_item.assert_not_called()


# ---------------------------------------------------------------- page
def stored_seasons():
    def team(tid, name):
        return {"team_id": tid, "name": name, "owner": f"Owner {tid}", "logo_url": ""}

    def p(pid, bid, team_id, n, keeper=False, nom=None):
        return {"player_id": pid, "name": f"P{pid}", "position": "RB", "bid_amount": bid,
                "drafting_team_id": team_id, "overall_pick": n, "is_keeper": keeper,
                **({"nominating_team_id": nom} if nom else {})}

    return {
        2025: {"year": 2025, "teams": [team(1, "Old Name"), team(2, "Moore's Law")],
               "nomination_data_available": False,
               "picks": [p(10, 8, 2, 1), p(11, 30, 1, 2)],
               "final_rosters": [{"team_id": 2, "player_id": 10, "name": "P10", "position": "QB",
                                  "acquisition_type": "DRAFT", "total_points": 200.0},
                                 {"team_id": 1, "player_id": 11, "name": "P11", "position": "RB",
                                  "acquisition_type": "ADD", "total_points": 50.0}]},
        2026: {"year": 2026, "teams": [team(1, "New Name"), team(2, "Moore's Law")],
               "nomination_data_available": True, "rosters_as_of_week": 13,
               "picks": [p(10, 11, 2, 1, keeper=True), p(12, 40, 1, 2, nom=2), p(13, 5, 2, 3, nom=2)],
               "final_rosters": [{"team_id": 2, "player_id": 10, "name": "P10", "position": "QB",
                                  "acquisition_type": "DRAFT", "total_points": 180.0},
                                 {"team_id": 1, "player_id": 12, "name": "P12", "position": "WR",
                                  "acquisition_type": "DRAFT", "total_points": 90.0}]},
    }


@pytest.fixture
def page(tmp_path):
    gen = TemplatedFantasyHTMLGenerator()
    data = DraftPageBuilder(gen, stored_seasons()).build()
    out = tmp_path / "drafts.html"
    generate_drafts_page(gen, data, str(out))
    return data, out.read_text()


class TestDraftPage:
    def test_seasons_and_forecast(self, page):
        data, _ = page
        assert [r["year"] for r in data["results"]] == [2026, 2025]
        assert data["forecast_year"] == 2027
        k = {x["year"]: x for x in data["keepers"]}
        assert k[2027]["is_forecast"] and k[2027]["as_of_week"] == 13
        assert 2026 in k and not k[2026]["is_forecast"]
        assert 2025 not in k  # no prior season to compute from

    def test_team_identity_uses_season_name(self, page):
        data, _ = page
        names_2025 = {t["team_id"]: t["name"] for t in data["results"][1]["teams"]}
        names_2026 = {t["team_id"]: t["name"] for t in data["results"][0]["teams"]}
        assert names_2025[1] == "Old Name" and names_2026[1] == "New Name"

    def test_keeper_values_and_flags(self, page):
        data, _ = page
        k2026 = next(x for x in data["keepers"] if x["year"] == 2026)
        rows = {r["player_id"]: r for r in k2026["all_rows"]}
        assert rows[10]["cost"] == 13 and rows[10]["kept"] and rows[10]["paid"] == 11  # undercharged
        assert rows[11]["cost"] == 10  # FA pickup
        forecast = {r["player_id"]: r for r in data["keepers"][0]["all_rows"]}
        assert forecast[10]["cost"] == 11 + 10 and forecast[10]["prior_rules_cost"] == 13

    def test_nominations(self, page):
        data, html = page
        nom = data["results"][0]["nominations"]
        assert nom["available"] and [r["n"] for r in nom["rows"]] == [1, 2]
        assert nom["rows"][1]["own"] is True and len(nom["keepers"]) == 1
        assert "Nomination order wasn't recorded for the 2025 draft" in html

    def test_html_structure(self, page):
        _, html = page
        assert 'data-tab="results"' in html and 'data-tab="keepers"' in html
        assert "2027 Forecast" in html and "as of Week 13" in html
        assert 'data-received="35"' in html  # Moore's Law traded budget from config/keepers.yaml
        assert "⚠️" in html
        assert 'href="index.html"' in html

    def test_forecast_prefers_latest_roster(self):
        gen = TemplatedFantasyHTMLGenerator()
        latest = [{"team_id": 1, "player_id": 10, "name": "P10", "position": "QB",
                   "acquisition_type": "TRADE", "total_points": 190.0}]
        data = DraftPageBuilder(gen, stored_seasons()).build(
            latest_roster=latest, latest_roster_season=2026, latest_roster_week=14)
        fc = data["keepers"][0]
        assert fc["as_of_week"] == 14 and [r["team_id"] for r in fc["all_rows"]] == [1]


class TestHubLink:
    def _hub(self, tmp_path, drafts_url):
        gen = TemplatedFantasyHTMLGenerator()
        hub = gen.build_hub_data(current_season=2026, drafts_url=drafts_url)
        out = tmp_path / "hub.html"
        gen.generate_hub_page(hub, str(out))
        return out.read_text()

    def test_card_shown_with_url(self, tmp_path):
        html = self._hub(tmp_path, "https://will.moore.fyi/duke-football-invitational/drafts.html")
        assert "Draft Room" in html and "drafts.html" in html

    def test_card_hidden_without_url(self, tmp_path):
        assert "Draft Room" not in self._hub(tmp_path, None)


# ---------------------------------------------------------------- pipeline wiring
class TestPipelineWiring:
    def test_aggregate_lifts_keeper_roster_out_of_current_week(self):
        from tests.test_aggregate_stage import TestAggregateStage
        t = TestAggregateStage()
        t.setup_method()
        raw = dict(t.sample_raw_data, keeper_roster=[{"team_id": 1, "player_id": 5}])
        enhanced = t.aggregate_stage._create_enhanced_data(raw, "rid", [], True)
        assert "keeper_roster" not in enhanced["current_week"]
        assert enhanced["keeper_roster"] == [{"team_id": 1, "player_id": 5}]
        assert "keeper_roster" not in strip_unstored_fields(enhanced)

    def test_deploy_uploads_drafts_before_hub_and_links_it(self, tmp_path):
        from src.pipeline.deploy_stage import DeployStage
        stage = DeployStage(league_id=380491, dry_run=True)
        s3 = MagicMock()
        calls = []
        s3.upload_file.side_effect = lambda path, bucket, key, **kw: calls.append(key)
        gen = TemplatedFantasyHTMLGenerator()

        def fake_drafts(*a, **k):
            calls.append("drafts")
            return "duke-football-invitational/drafts.html"

        enhanced = {"current_week": {"week": 13, "season": 2026, "divisions": []}, "season_context": {}}
        with patch.object(stage, "_generate_and_upload_drafts", side_effect=fake_drafts), \
                patch.object(stage, "_get_boto3_session", side_effect=RuntimeError("no aws")), \
                patch.object(stage, "_discover_years", return_value=set()):
            result = stage._generate_and_upload_hub(gen, s3, "bucket", enhanced, 2026, tmp_path)
        assert calls.index("drafts") < calls.index("duke-football-invitational/index.html")
        assert result["drafts_s3_key"] == "duke-football-invitational/drafts.html"
        assert "Draft Room" in (tmp_path / "hub.html").read_text()

    def test_generate_and_upload_drafts(self, tmp_path):
        from src.pipeline.deploy_stage import DeployStage
        stage = DeployStage(league_id=380491, dry_run=True)
        stage.config.league.league_id = 380491
        s3 = MagicMock()
        with patch.object(stage, "_get_boto3_session", return_value=MagicMock()), \
                patch("src.uploaders.draft_uploader.DraftUploader.fetch_all_seasons",
                      return_value=stored_seasons()):
            key = stage._generate_and_upload_drafts(TemplatedFantasyHTMLGenerator(), s3, "bucket",
                                                    {"current_week": {"season": 2026, "week": 13}}, tmp_path)
        assert key == "duke-football-invitational/drafts.html"
        assert (tmp_path / "drafts.html").exists()
        s3.upload_file.assert_called_once()

    def test_no_stored_drafts_skips(self, tmp_path):
        from src.pipeline.deploy_stage import DeployStage
        stage = DeployStage(league_id=380491, dry_run=True)
        stage.config.league.league_id = 380491
        with patch.object(stage, "_get_boto3_session", return_value=MagicMock()), \
                patch("src.uploaders.draft_uploader.DraftUploader.fetch_all_seasons", return_value={}):
            assert stage._generate_and_upload_drafts(TemplatedFantasyHTMLGenerator(), MagicMock(), "b", {}, tmp_path) is None
