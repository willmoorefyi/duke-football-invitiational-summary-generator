import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.pipeline.newsletter_stage import SECTIONS, NewsletterStage
from src.utils.config import (
    AWSConfig,
    Config,
    NewsletterConfig,
    PipelineConfig,
)


def _condensed(**overrides):
    """Minimal but realistically-shaped condensed payload (post-refactor fields)."""
    data = {
        "league_name": "Duke Football Invitational",
        "week": 1,
        "season": 2025,
        "team_standings": [
            {"name": "Bad JuJu", "division": "East", "wins": 1, "losses": 0,
             "overall_rank": 1, "division_rank": 1},
            {"name": "Team Team", "division": "East", "wins": 0, "losses": 1,
             "overall_rank": 2, "division_rank": 2},
        ],
        "matchups": [{
            "home_team": {
                "name": "Bad JuJu", "points_scored": 150.0,
                "players": [{"name": "Caleb Williams", "player_id": 1, "position": "QB",
                             "roster_slot": "QB", "actual_score": 39.26,
                             "injury_status": "HEALTHY"}],
            },
            "away_team": {
                "name": "Team Team", "points_scored": 90.0,
                "players": [{"name": "Hurt Guy", "player_id": 2, "position": "WR",
                             "roster_slot": "WR", "actual_score": 3.0,
                             "injury_status": "OUT"}],
            },
            "winning_team": "Bad JuJu",
        }],
        "awards": {"mvp": {"player_name": "Caleb Williams", "score": 39.26}},
        "position_strength": {
            "positions": ["QB"],
            "teams": {"Bad JuJu": {"QB": {"points": 39.3, "vs_median": 10.0}}},
        },
        "draft_board": [
            {"player_id": 1, "name": "Caleb Williams", "bid_amount": 5.0,
             "drafting_team_name": "Bad JuJu"},
        ],
        "standings_insights": {
            "draft_value_extremes": {"highest_priced": [], "lowest_priced": []},
            "season_top_scorers": {"league_wide": [], "team_leaders": {}},
            "positional_outliers": {"over_performers": [], "under_performers": []},
        },
        "team_week_by_week": {
            "Bad JuJu": [{"week": 1, "opponent_name": "Team Team", "result": "W",
                          "team_score": 150.0, "opponent_score": 90.0}],
        },
    }
    data.update(overrides)
    return data


def _converse_response(text, stop_reason="end_turn", in_tok=100, out_tok=50):
    return {
        "output": {"message": {"content": [{"text": text}]}},
        "usage": {"inputTokens": in_tok, "outputTokens": out_tok},
        "stopReason": stop_reason,
    }


class TestNewsletterStage:
    def setup_method(self):
        self.stage = NewsletterStage(league_id=380491)
        self.stage.config = Config(
            pipeline=PipelineConfig(
                aws=AWSConfig(region="us-east-1", dynamodb_table="test-table", profile="test-profile"),
                newsletter=NewsletterConfig(
                    bedrock_model_id="mistral.mistral-large-3-675b-instruct",
                    temperature=0.9,
                    max_tokens=4000,
                    prompt_version="v3",
                ),
            )
        )

    def _write_condensed(self, tmpdir, **overrides):
        path = Path(tmpdir) / "condensed.json"
        path.write_text(json.dumps(_condensed(**overrides)))
        return str(path)

    # --- validation -------------------------------------------------------

    def test_missing_keys_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text(json.dumps({"league_name": "x", "week": 1}))
            with pytest.raises(ValueError, match="missing required keys"):
                self.stage.execute(condensed_file=str(path))

    # --- dry run ----------------------------------------------------------

    @patch("src.pipeline.newsletter_stage.boto3")
    def test_dry_run_makes_no_aws_calls(self, mock_boto3):
        self.stage.dry_run = True
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_condensed(tmp)
            out, meta = self.stage.execute(condensed_file=path, output_dir=tmp)
        assert out is None
        assert meta["dry_run"] is True
        assert meta["week"] == 1
        mock_boto3.Session.assert_not_called()

    # --- prompt versioning ------------------------------------------------

    def test_v5_is_default_and_prompts_load(self):
        assert NewsletterConfig().prompt_version == "v5"
        system_prompt, task_prompt, prompt_hash = self.stage._load_prompts("v5")
        # v5 adds the playoff-week sections.
        for heading in ("## Playoff Games", "## Consolation Ladder", "## Look Ahead"):
            assert heading in task_prompt
        assert system_prompt.strip()
        assert task_prompt.strip()
        # Five sections (since v2); the standings section is its own.
        assert "Standings & divisional analysis" in task_prompt
        # v4 adds the final-regular-season-week playoff sections.
        assert "## Playoff Race" in task_prompt and "## Playoff Preview" in task_prompt
        assert len(prompt_hash) == 64

    def test_matchup_section_requires_plain_result_line(self):
        """Section 2 must instruct the model to plainly state each game's winner/score."""
        _, task_prompt, _ = self.stage._load_prompts("v3")
        assert "Plainly state the result of every game." in task_prompt
        # References the grounding fields and the winner-first score format.
        assert "points_scored" in task_prompt
        assert "winning_team" in task_prompt

    def test_positional_outlier_metric_presented_as_percentage(self):
        """Standings/schema must tell the model to express the metric in plain
        language (percentage / multiplier) and never print the raw decimal."""
        _, task_prompt, _ = self.stage._load_prompts("v3")
        # Must translate the metric into a percentage via round(metric * 100).
        assert "round(metric * 100)" in task_prompt
        # Must forbid echoing the raw decimal / the literal field name.
        assert 'the literal word "metric"' in task_prompt
        # Must include the K/D-ST small-median caveat.
        assert "K/D-ST caveat" in task_prompt

    # --- extraction helper ------------------------------------------------

    def test_extract_strips_fence_and_preamble_and_subject(self):
        raw = (
            "SUBJECT: Week 1 Chaos\n"
            "Here's your newsletter:\n"
            "```html\n"
            "<div>hello <b>world</b></div>\n"
            "```\n"
            "Hope you enjoy!"
        )
        subject, fragment = self.stage._extract_fragment(raw, want_subject=True)
        assert subject == "Week 1 Chaos"
        assert fragment == "<div>hello <b>world</b></div>"
        assert "```" not in fragment
        assert "Here's your newsletter" not in fragment
        assert "Hope you enjoy" not in fragment

    def test_extract_no_subject_when_not_wanted(self):
        subject, fragment = self.stage._extract_fragment("<p>hi</p>", want_subject=False)
        assert subject is None
        assert fragment == "<p>hi</p>"

    # --- per-section payload isolation ------------------------------------

    def test_section_payload_isolation(self):
        condensed = _condensed()

        standings = self.stage._section_payload("standings", condensed)
        assert "standings_insights" in standings
        assert "team_week_by_week" in standings
        assert "team_standings" in standings
        assert "position_strength" in standings
        # The standings section must NOT re-receive the current-week matchup detail.
        assert "matchups" not in standings

        matchups = self.stage._section_payload("matchups", condensed)
        assert "matchups" in matchups
        # Matchups section carries no season-anchored draft/insights data.
        assert "draft_board" not in matchups
        assert "standings_insights" not in matchups
        assert "team_week_by_week" not in matchups

        intro = self.stage._section_payload("intro", condensed)
        assert set(intro).issuperset({"league_name", "week", "season"})
        assert intro["standings_framing"]["division_leaders"]["East"] == {
            "team": "Bad JuJu", "record": "1-0",
        }
        assert "matchups" not in intro

        awards = self.stage._section_payload("awards", condensed)
        assert "awards" in awards
        assert awards["players"]  # flattened referenced players present
        assert "matchups" not in awards

        recap = self.stage._section_payload("recap", condensed)
        assert "team_standings" in recap and "awards" in recap
        assert recap["week_results"][0]["winning_team"] == "Bad JuJu"
        # Recap gets only a minimal results slice, not the full matchups/players.
        assert "matchups" not in recap
        assert "players" not in recap["week_results"][0]

    def test_section_payload_degrades_without_new_fields(self):
        """Old condensed files lacking the new fields must not raise KeyError."""
        legacy = {
            "league_name": "Old League",
            "week": 3,
            "season": 2024,
            "team_standings": [{"name": "A", "division": "East", "overall_rank": 1}],
            "matchups": [],
            "awards": {},
        }
        for key, _ in SECTIONS:
            payload = self.stage._section_payload(key, legacy)  # must not raise
            assert isinstance(payload, dict)
        standings = self.stage._section_payload("standings", legacy)
        assert "standings_insights" not in standings
        assert "team_week_by_week" not in standings
        assert "position_strength" not in standings
        assert standings["team_standings"] == legacy["team_standings"]

    def test_intro_payload_grounds_storylines_in_week_results(self):
        """The Overview must receive this week's results, winners, and post-week
        records — without them it invented storylines (wrong scores, a winner
        described as "nearly won", a 2-2 team called "undefeated")."""
        condensed = _condensed()
        m = condensed["matchups"][0]
        m["home_team"].update(projected_score=120.0, optimal_score=160.0)
        m["away_team"].update(projected_score=130.0, optimal_score=110.0)
        m["projected_winning_team"] = "Team Team"
        m["optimal_winning_team"] = "Bad JuJu"

        intro = self.stage._section_payload("intro", condensed)
        row = intro["week_results"][0]
        assert row["home"] == {
            "team": "Bad JuJu", "score": 150.0, "projected_score": 120.0,
            "optimal_score": 160.0, "record_after_week": "1-0",
        }
        assert row["away"] == {
            "team": "Team Team", "score": 90.0, "projected_score": 130.0,
            "optimal_score": 110.0, "record_after_week": "0-1",
        }
        assert row["winning_team"] == "Bad JuJu"
        assert row["projected_winning_team"] == "Team Team"
        assert row["optimal_winning_team"] == "Bad JuJu"
        # Still no player-level matchup detail in the Overview.
        assert "players" not in row["home"] and "players" not in row["away"]
        assert "matchups" not in intro

    def test_intro_highlights_are_precomputed_and_exhaustive(self):
        condensed = _condensed()
        m = condensed["matchups"][0]
        m["home_team"]["projected_score"] = 120.0
        m["away_team"].update(projected_score=130.0, optimal_score=155.0)
        m["projected_winning_team"] = "Team Team"
        m["optimal_winning_team"] = "Team Team"

        hl = self.stage._section_payload("intro", condensed)["week_highlights"]
        assert hl["high_score"] == {"team": "Bad JuJu", "score": 150.0}
        assert hl["low_score"] == {"team": "Team Team", "score": 90.0}
        assert hl["average_score"] == 120.0
        assert hl["lost_but_optimal_lineup_would_have_won"] == [{
            "team": "Team Team", "score": 90.0, "lost_to": "Bad JuJu",
            "opponent_score": 150.0, "optimal_score": 155.0,
        }]
        assert hl["lost_despite_being_projected_to_win"][0]["team"] == "Team Team"
        assert hl["undefeated_teams"] == ["Bad JuJu"]
        assert hl["winless_teams"] == ["Team Team"]

    def test_intro_highlights_empty_when_storyline_did_not_happen(self):
        """Favorites won with their best lineups -> no blown/upset entries."""
        condensed = _condensed()
        m = condensed["matchups"][0]
        m["projected_winning_team"] = m["optimal_winning_team"] = "Bad JuJu"
        hl = self.stage._section_payload("intro", condensed)["week_highlights"]
        assert hl["lost_but_optimal_lineup_would_have_won"] == []
        assert hl["lost_despite_being_projected_to_win"] == []

    def test_awards_payload_annotates_player_award_lineup_status(self):
        """Player awards carry the winner's lineup status so the model can't describe
        the MVP (always a starter) as having been benched."""
        condensed = _condensed()
        condensed["matchups"][0]["home_team"]["players"].append(
            {"name": "Bench Guy", "position": "RB", "roster_slot": "BE",
             "projected_score": 8.0, "actual_score": 25.0, "injury_status": "HEALTHY"})
        condensed["awards"] = {
            "mvp": {"player_name": "Caleb Williams", "team_name": "Bad JuJu", "score": 39.26},
            "mdp": {"player_name": "Bench Guy", "team_name": "Bad JuJu", "score": 25.0},
            "hsl": {"team_name": "Team Team", "score": 90.0},
        }
        awards = self.stage._section_payload("awards", condensed)["awards"]
        assert awards["mvp"]["lineup_status"] == "STARTER"
        assert awards["mvp"]["roster_slot"] == "QB"
        assert awards["mvp"]["injury_status"] == "HEALTHY"
        assert awards["mdp"]["lineup_status"] == "BENCH"
        assert awards["mdp"]["projected_score"] == 8.0
        # Team awards are untouched.
        assert awards["hsl"] == {"team_name": "Team Team", "score": 90.0}
        # The condensed input itself is not mutated.
        assert "lineup_status" not in condensed["awards"]["mvp"]

    def test_awards_payload_attaches_lineup_review_to_lineup_awards(self):
        """IFM/McCollapse/etc. carry the team's exact lineup mistakes so the model
        doesn't list correctly-benched players as should-have-started."""
        condensed = _condensed()
        review = {
            "should_have_started": [{"name": "Bench Stud", "position": "RB", "actual_score": 31.0}],
            "should_have_sat": [{"name": "Dud", "position": "WR", "roster_slot": "WR", "actual_score": 0.0}],
            "points_left_on_bench": 34.2,
        }
        condensed["matchups"][0]["away_team"]["lineup_review"] = review
        condensed["awards"] = {
            "ifm": {"team_name": "Team Team", "actual_score": 90.0, "optimal_score": 124.2},
            "ssl": {"team_name": "Bad JuJu", "actual_score": 150.0, "optimal_score": 150.0},
        }
        awards = self.stage._section_payload("awards", condensed)["awards"]
        assert {k: v for k, v in awards["ifm"]["lineup_review"].items() if k != "swaps"} == review
        assert awards["ifm"]["lineup_review"]["swaps"][0]["was_started_instead"]["name"] == "Dud"
        # No review on file for Bad JuJu -> award left as-is.
        assert "lineup_review" not in awards["ssl"]

    def test_swaps_pair_bench_player_with_the_starter_he_should_have_replaced(self):
        """The 1.7-point starter is the one who should have sat, never the reverse."""
        review = {
            "should_have_started": [
                {"name": "Rome Odunze", "position": "WR", "actual_score": 8.4},
                {"name": "Marvin Harrison Jr.", "position": "WR", "actual_score": 7.1},
                {"name": "Tucker Kraft", "position": "TE", "actual_score": 11.8},
            ],
            "should_have_sat": [
                {"name": "Cam Ward", "position": "QB", "roster_slot": "OP", "actual_score": 5.74},
                {"name": "Isaiah Likely", "position": "TE", "roster_slot": "TE", "actual_score": 1.7},
                {"name": "Germie Bernard", "position": "WR", "roster_slot": "WR", "actual_score": 3.2},
            ],
            "points_left_on_bench": 16.66,
        }
        swaps = NewsletterStage._review_with_swaps(review)["swaps"]
        pairs = {s["should_have_started"]["name"]: s["was_started_instead"]["name"] for s in swaps}
        assert pairs == {
            "Tucker Kraft": "Isaiah Likely",
            "Rome Odunze": "Germie Bernard",
            "Marvin Harrison Jr.": "Cam Ward",
        }
        assert round(sum(s["points_lost"] for s in swaps), 2) == 16.66
        assert "swaps" not in review  # input not mutated

    def test_swaps_handle_dst_slot_lineup_shuffle_and_empty_slot(self):
        dst = NewsletterStage._review_with_swaps({
            "should_have_started": [{"name": "Jaguars D/ST", "position": "D/ST", "actual_score": 0.0}],
            "should_have_sat": [{"name": "Ravens D/ST", "position": "D/ST", "roster_slot": "D/ST",
                                 "actual_score": -6.0}],
        })["swaps"]
        assert dst[0]["was_started_instead"]["name"] == "Ravens D/ST"
        assert dst[0]["points_lost"] == 6.0
        # A bench RB beats a WR-slot starter via a shuffle (flex WR moves to WR).
        shuffle = NewsletterStage._review_with_swaps({
            "should_have_started": [{"name": "Blake Corum", "position": "RB", "actual_score": 19.6}],
            "should_have_sat": [{"name": "Garrett Wilson", "position": "WR", "roster_slot": "WR",
                                 "actual_score": 3.1}],
        })["swaps"]
        assert shuffle[0]["was_started_instead"]["name"] == "Garrett Wilson"
        # Nobody started in the slot.
        empty = NewsletterStage._review_with_swaps({
            "should_have_started": [{"name": "James Cook III", "position": "RB", "actual_score": 25.3}],
            "should_have_sat": [],
        })["swaps"]
        assert empty[0]["was_started_instead"] == {"name": None, "empty_slot": True, "score": 0}
        assert empty[0]["points_lost"] == 25.3

    def test_matchups_payload_adds_swaps_without_mutating_condensed(self):
        condensed = _condensed()
        condensed["matchups"][0]["away_team"]["lineup_review"] = {
            "should_have_started": [{"name": "Bench Stud", "position": "RB", "actual_score": 31.0}],
            "should_have_sat": [{"name": "Dud", "position": "RB", "roster_slot": "RB", "actual_score": 0.0}],
        }
        payload = self.stage._section_payload("matchups", condensed)
        assert payload["matchups"][0]["away_team"]["lineup_review"]["swaps"][0]["points_lost"] == 31.0
        assert "swaps" not in condensed["matchups"][0]["away_team"]["lineup_review"]

    def test_deadpan_v2_prompt_uses_directional_swaps(self):
        system_prompt, task_prompt, _ = self.stage._load_prompts("deadpan_v2")
        assert 'Lineup mistakes come only from "lineup_review.swaps"' in task_prompt
        assert "Never reverse the two" in task_prompt
        assert "Paragraphs and flow" in system_prompt

    def test_prompt_restricts_lineup_mistakes_to_lineup_review(self):
        _, task_prompt, _ = self.stage._load_prompts("v3")
        assert 'Lineup mistakes come only from "lineup_review"' in task_prompt
        assert "CORRECTLY benched" in task_prompt

    def test_awards_prompt_fixes_lineup_status_by_award(self):
        _, task_prompt, _ = self.stage._load_prompts("v3")
        assert "Lineup status is fixed by the award" in task_prompt

    def test_recap_payload_includes_precomputed_score_summary(self):
        recap = self.stage._section_payload("recap", _condensed())
        assert recap["week_score_summary"] == {
            "average_score": 120.0,
            "high_score": {"team": "Bad JuJu", "score": 150.0},
            "low_score": {"team": "Team Team", "score": 90.0},
        }

    def test_record_includes_ties_only_when_present(self):
        assert NewsletterStage._record({"wins": 2, "losses": 1, "ties": 0}) == "2-1"
        assert NewsletterStage._record({"wins": 2, "losses": 1, "ties": 1}) == "2-1-1"
        assert NewsletterStage._record({"name": "No record"}) is None

    def test_overview_prompt_forbids_storylines_not_in_data(self):
        system_prompt, task_prompt, _ = self.stage._load_prompts("v3")
        assert "never from this prompt, and never by doing your own math" in task_prompt
        assert "placeholders" in task_prompt
        # The example intro no longer names real teams as if they were facts.
        assert "where Bad JuJu has apparently" not in task_prompt
        assert "placeholders, never facts" in system_prompt
        # The injury example must not carry a real player/score the model can copy.
        assert "Sam Darnold managing 0.53" not in task_prompt
        assert "do not name or joke about individual players here" in task_prompt

    # --- week grounding ---------------------------------------------------

    def test_section_directive_grounds_the_week_for_every_section(self):
        """Every per-section directive must state the current week so the model can't
        guess or copy a different week number from the prompt's example intro."""
        for key, description in SECTIONS:
            directive = self.stage._section_directive(key, description, week=3, season=2025)
            assert "Week 3" in directive
            assert "2025" in directive

    def test_matchups_payload_includes_week(self):
        """The matchups slice carries week/season (belt-and-suspenders anchoring)."""
        condensed = _condensed(week=3, season=2025)
        matchups = self.stage._section_payload("matchups", condensed)
        assert matchups["week"] == 3
        assert matchups["season"] == 2025
        assert "matchups" in matchups

    # --- design normalization pass ----------------------------------------

    def test_normalize_html_replaces_garish_fonts_and_softens_white(self):
        raw = (
            '<h2 style="font-family: Impact, \'Arial Black\', sans-serif; color: #ffffff;">HELLO</h2>'
            '<p style="color: white; background-color: #1a1a1a;">body</p>'
            '<div style="font-family: \'Comic Sans MS\', cursive; color:#FFF;">x</div>'
        )
        out = self.stage._normalize_html(raw)
        assert "Impact" not in out
        assert "Arial Black" not in out
        assert "Comic Sans" not in out
        assert out.count("-apple-system") == 2
        assert "#ffffff" not in out
        assert "color: white" not in out
        assert "#e8e8e8" in out
        assert "background-color: #1a1a1a" in out

    def test_normalize_html_leaves_good_styling_untouched(self):
        raw = '<p style="font-family: Arial, sans-serif; color: #e8e8e8;">clean</p>'
        assert self.stage._normalize_html(raw) == raw

    # --- happy path -------------------------------------------------------

    @patch("src.pipeline.newsletter_stage.boto3")
    def test_full_generation_assembles_and_audits(self, mock_boto3):
        def converse(**kwargs):
            # Route on the unique parenthetical text in each per-section DIRECTIVE.
            user_text = kwargs["messages"][0]["content"][0]["text"]
            if "(the matchup summaries)" in user_text:
                return _converse_response("<div>MATCHUPS</div>")
            if "(the awards)" in user_text:
                return _converse_response("<div>AWARDS</div>")
            if "(the standings & divisional analysis)" in user_text:
                return _converse_response("<div>STANDINGS</div>")
            if "(the final recap)" in user_text:
                return _converse_response("<div>RECAP</div>")
            return _converse_response("SUBJECT: Week 1 Mayhem\n<div>INTRO</div>")

        bedrock = MagicMock()
        bedrock.converse.side_effect = converse
        table = MagicMock()
        session = MagicMock()
        session.client.return_value = bedrock
        session.resource.return_value.Table.return_value = table
        mock_boto3.Session.return_value = session

        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_condensed(tmp)
            out, meta = self.stage.execute(condensed_file=path, output_dir=tmp)
            assert out is not None
            html = Path(out).read_text()

        # Five section calls made (one per SECTIONS entry).
        assert bedrock.converse.call_count == 5

        # Assembled HTML contains every section and a wrapper.
        for marker in ("INTRO", "MATCHUPS", "AWARDS", "STANDINGS", "RECAP"):
            assert marker in html
        assert "<!DOCTYPE html>" in html

        # Assembly ORDER matches the new SECTIONS order.
        order = [html.index(m) for m in ("INTRO", "MATCHUPS", "AWARDS", "STANDINGS", "RECAP")]
        assert order == sorted(order)

        # Static preamble links present above the AI content.
        expected_url = (
            "https://will.moore.fyi/duke-football-invitational/weekly-reports/"
            "newsletters/newsletter_2025_week_1.html"
        )
        assert "Weekly Rundown:" in html
        assert "Survivor Pool Results:" in html
        assert "fantasy_report_2025_week_1.html" in html
        assert "survivor.html" in html

        # Metadata.
        assert meta["subject"] == "Week 1 Mayhem"
        assert meta["model_id"] == "mistral.mistral-large-3-675b-instruct"
        assert meta["input_tokens"] == 500  # 100 * 5
        assert meta["output_tokens"] == 250  # 50 * 5
        assert meta["audit_key"]["pk"] == "NEWSLETTER#380491"
        assert meta["season"] == 2025
        assert meta["newsletter_url"] == expected_url
        assert meta["delivery_result"] == "deployed"

        # Audit record written with expected shape (incl. ordered section keys).
        table.put_item.assert_called_once()
        item = table.put_item.call_args.kwargs["Item"]
        assert item["season_week"] == "NEWSLETTER#380491"
        assert item["data_type_id"].startswith("SEASON#2025#WEEK#1#")
        assert item["prompt_version"] == "v3"
        assert item["season"] == 2025
        assert item["sections"] == ["intro", "matchups", "awards", "standings", "recap"]
        assert item["delivery_result"] == "deployed"
        assert item["output_html_ref"] == expected_url
        assert item["local_html_ref"].endswith(".html")
        assert item["subject"] == "Week 1 Mayhem"
        assert "prompt_content_hash" in item
        assert "condensed_input_hash" in item

    # --- S3 upload failure is non-blocking and audited --------------------

    @patch("src.pipeline.newsletter_stage.boto3")
    def test_s3_upload_failure_records_not_sent(self, mock_boto3):
        """If the S3 upload raises, the stage still finishes, writing a not_sent audit."""
        bedrock = MagicMock()
        bedrock.converse.side_effect = lambda **kw: _converse_response(
            "SUBJECT: Wk1\n<div>x</div>"
            if "SUBJECT: " in kw["messages"][0]["content"][0]["text"]
            else "<div>x</div>"
        )
        s3 = MagicMock()
        s3.put_object.side_effect = RuntimeError("access denied")
        table = MagicMock()

        def client(service, **kwargs):
            return bedrock if service == "bedrock-runtime" else s3

        session = MagicMock()
        session.client.side_effect = client
        session.resource.return_value.Table.return_value = table
        mock_boto3.Session.return_value = session

        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_condensed(tmp)
            out, meta = self.stage.execute(condensed_file=path, output_dir=tmp)

        # Stage still produced the local file and did not crash.
        assert out is not None
        assert meta["delivery_result"] == "not_sent"

        # Audit records the local path and not_sent (upload failed).
        item = table.put_item.call_args.kwargs["Item"]
        assert item["delivery_result"] == "not_sent"
        assert item["output_html_ref"].endswith(".html")
        assert item["output_html_ref"] == item["local_html_ref"]

    # --- truncation is a hard failure -------------------------------------

    @patch("src.pipeline.newsletter_stage.boto3")
    def test_max_tokens_stop_raises(self, mock_boto3):
        bedrock = MagicMock()
        bedrock.converse.return_value = _converse_response("<div>x</div>", stop_reason="max_tokens")
        session = MagicMock()
        session.client.return_value = bedrock
        mock_boto3.Session.return_value = session

        with tempfile.TemporaryDirectory() as tmp:
            path = self._write_condensed(tmp)
            with pytest.raises(RuntimeError, match="max_tokens"):
                self.stage.execute(condensed_file=path, output_dir=tmp)


# --- Final regular-season week: Playoff Race + Playoff Preview -----------------------

def _playoff_condensed():
    """Condensed JSON for a final regular-season week: one deciding game, one irrelevant one."""
    irrelevant = {"home_team": {"name": "Moore's Law", "points_scored": 80.0, "players": []},
                  "away_team": {"name": "Weak(ly) Showing", "points_scored": 70.0, "players": []},
                  "winning_team": "Moore's Law"}
    race = {
        "playoff_team_count": 6, "bye_count": 2,
        "teams": [
            {"team": "Bad JuJu", "final_seed": 1, "final_record": "1-0", "outcome": "seized"},
            {"team": "Team Team", "final_seed": 7, "final_record": "0-1", "outcome": "blew_it"},
        ],
        "deciding_games": [{"winner": "Bad JuJu", "loser": "Team Team", "consequences": []}],
        "shame_candidates": [{"team": "Team Team", "reasons": ["fell a tier in the final week"]}],
    }
    preview = {"quarterfinal_week": 2, "byes": [], "quarterfinals": []}
    base = _condensed()
    return _condensed(playoff_race=race, playoff_preview=preview,
                      matchups=base["matchups"] + [irrelevant])


class TestPlayoffNewsletterSections:
    def setup_method(self):
        self.stage = NewsletterStage(league_id=380491)

    def test_section_list_switches_only_with_data_and_v4_prompt(self):
        from src.pipeline.newsletter_stage import PLAYOFF_PREVIEW_SECTIONS
        _, task_v3, _ = self.stage._load_prompts("v3")
        _, task_v4, _ = self.stage._load_prompts("v4")
        assert self.stage._sections_for(_condensed(), task_v4) == SECTIONS
        assert self.stage._sections_for(_playoff_condensed(), task_v3) == SECTIONS
        sections = self.stage._sections_for(_playoff_condensed(), task_v4)
        assert sections == PLAYOFF_PREVIEW_SECTIONS
        assert [k for k, _ in sections] == ["intro", "playoff_race", "playoff_preview", "awards", "recap"]

    def test_playoff_payloads_are_isolated(self):
        condensed = _playoff_condensed()
        race = self.stage._section_payload("playoff_race", condensed)
        assert set(race) == {"playoff_race", "week", "season", "matchups"}
        # Only the deciding game, with auction prices stripped (no draft talk).
        assert [m["winning_team"] for m in race["matchups"]] == ["Bad JuJu"]
        for side in ("home_team", "away_team"):
            assert all("auction_price" not in p for p in race["matchups"][0][side]["players"])
        preview = self.stage._section_payload("playoff_preview", condensed)
        assert set(preview) == {"playoff_preview", "week", "season"}

    def test_overview_and_recap_get_locked_seeds_only_in_preview_week(self):
        condensed = _playoff_condensed()
        for key in ("intro", "recap"):
            field = self.stage._section_payload(key, condensed)["playoff_field"]
            assert field["final_regular_season_week"] is True
            assert field["seeds"] == [{"seed": 1, "team": "Bad JuJu", "record": "1-0", "first_round_bye": True}]
            assert "playoff_field" not in self.stage._section_payload(key, _condensed())
        # Non-playoff games are left out of the Overview and Recap game lists.
        assert len(self.stage._section_payload("intro", condensed)["week_results"]) == 1
        recap = self.stage._section_payload("recap", condensed)
        assert [r["winning_team"] for r in recap["week_results"]] == ["Bad JuJu"]
        assert recap["week_score_summary"]["low_score"]["team"] == "Weak(ly) Showing"

    @patch("src.pipeline.newsletter_stage.boto3")
    def test_preview_week_generates_six_sections_in_order(self, mock_boto3):
        def converse(**kwargs):
            user_text = kwargs["messages"][0]["content"][0]["text"]
            for marker, label in (("(the matchup summaries)", "MATCHUPS"), ("(the awards)", "AWARDS"),
                                  ("(the Playoff Race", "RACE"), ("(the Playoff Preview", "PREVIEW"),
                                  ("(the final recap)", "RECAP")):
                if marker in user_text:
                    return _converse_response(f"<div>{label}</div>")
            return _converse_response("SUBJECT: Seeds Are Set\n<div>INTRO</div>")

        bedrock = MagicMock()
        bedrock.converse.side_effect = converse
        mock_boto3.Session.return_value.client.return_value = bedrock
        self.stage.config = Config(pipeline=PipelineConfig(
            aws=AWSConfig(region="us-east-1", dynamodb_table="t"),
            newsletter=NewsletterConfig(prompt_version="v4", max_tokens=4000),
        ))
        with tempfile.TemporaryDirectory() as tmp:
            gen = self.stage._generate(_playoff_condensed(), "v4", tmp)
        assert bedrock.converse.call_count == 5
        markers = ("INTRO", "RACE", "PREVIEW", "AWARDS", "RECAP")
        order = [gen["html"].index(m) for m in markers]
        assert order == sorted(order)
        assert "STANDINGS" not in gen["html"] and "MATCHUPS" not in gen["html"]
        assert gen["sections"] == ["intro", "playoff_race", "playoff_preview", "awards", "recap"]


# --- Playoff weeks: Playoff Games + Consolation Ladder + Look Ahead -------------------

def _playoff_week_condensed(next_round=True, consolation=True):
    """Condensed JSON for a quarterfinal week: one title game, one consolation game."""
    def team(name, score, **extra):
        return {"name": name, "points_scored": score, "projected_score": 100.0, "optimal_score": score + 5,
                "players": [{"name": f"{name} QB", "position": "QB", "roster_slot": "QB",
                             "actual_score": 20.0, "auction_price": 40, "injury_status": "HEALTHY"}], **extra}

    title = {"home_team": team("Bad JuJu", 143.0, home_field_bonus=3.0), "away_team": team("Team Team", 142.2),
             "winning_team": "Bad JuJu", "projected_winning_team": "Bad JuJu", "optimal_winning_team": "Team Team"}
    other = {"home_team": team("Moore's Law", 80.0), "away_team": team("Weak(ly) Showing", 70.0),
             "winning_team": "Moore's Law", "projected_winning_team": "Moore's Law",
             "optimal_winning_team": "Moore's Law"}
    playoff_week = {
        "round": "quarterfinals", "playoff_week_number": 1, "week": 15,
        "seeds": [{"seed": 3, "team": "Bad JuJu", "regular_season_record": "9-5"}],
        "championship_games": [{
            "winner": {"seed": 3, "team": "Bad JuJu", "score": 143.0},
            "loser": {"seed": 6, "team": "Team Team", "score": 142.2}, "margin": 0.8,
            "decided_by_home_field_bonus": True, "consequence": "#3 Bad JuJu advances.",
        }],
        "eliminated_this_week": [{"seed": 6, "team": "Team Team"}],
        "still_alive_for_title": [{"seed": 3, "team": "Bad JuJu"}],
        "consolation_games": [{
            "winner": {"seed": 7, "team": "Moore's Law", "score": 80.0},
            "loser": {"seed": 8, "team": "Weak(ly) Showing", "score": 70.0},
            "stakes": "winner stays in line for 7th place",
        }] if consolation else [],
    }
    if next_round:
        playoff_week["next_round"] = {"round": "semifinals", "week": 16, "games": [{
            "higher_seed": {"seed": 2, "team": "Auckland", "points_per_game": 116.2},
            "lower_seed": {"seed": 3, "team": "Bad JuJu", "points_per_game": 130.0},
            "season_series": [], "season_series_summary": "did not play each other in the regular season",
        }]}
    return _condensed(week=15, matchups=[title, other], playoff_week=playoff_week)


class TestPlayoffWeekNewsletter:
    def setup_method(self):
        self.stage = NewsletterStage(league_id=380491)

    def _keys(self, condensed, version="v5"):
        _, task, _ = self.stage._load_prompts(version)
        return [k for k, _ in self.stage._sections_for(condensed, task)]

    def test_section_list_for_playoff_week(self):
        assert self._keys(_playoff_week_condensed()) == [
            "intro", "playoff_games", "consolation", "awards", "playoff_lookahead", "recap"]
        # Older prompts have no playoff-week instructions: regular sections.
        assert self._keys(_playoff_week_condensed(), "v4") == [k for k, _ in SECTIONS]
        # Regular and preview weeks are unchanged under v5.
        assert self._keys(_condensed()) == [k for k, _ in SECTIONS]
        assert self._keys(_playoff_condensed()) == ["intro", "playoff_race", "playoff_preview", "awards", "recap"]

    def test_empty_sections_are_dropped(self):
        # Championship week: no next round; a week with no consolation games.
        assert self._keys(_playoff_week_condensed(next_round=False, consolation=False)) == [
            "intro", "playoff_games", "awards", "recap"]

    def test_title_and_consolation_games_are_split(self):
        condensed = _playoff_week_condensed()
        games = self.stage._section_payload("playoff_games", condensed)
        assert [m["winning_team"] for m in games["matchups"]] == ["Bad JuJu"]
        assert "consolation_games" not in games["playoff_week"] and "next_round" not in games["playoff_week"]
        consolation = self.stage._section_payload("consolation", condensed)
        assert [m["winning_team"] for m in consolation["matchups"]] == ["Moore's Law"]
        assert "playoff_week" not in consolation
        for payload in (games, consolation):
            for side in ("home_team", "away_team"):
                assert all("auction_price" not in p for p in payload["matchups"][0][side]["players"])

    def test_no_regular_season_framing_in_playoff_week(self):
        condensed = _playoff_week_condensed()
        for key, _ in self.stage._sections_for(condensed, self.stage._load_prompts("v5")[1]):
            payload = self.stage._section_payload(key, condensed)
            for banned in ("team_standings", "standings_framing", "standings_insights", "position_strength"):
                assert banned not in payload, (key, banned)
        intro = self.stage._section_payload("intro", condensed)
        # Overview storylines are the title games; the league-wide low is still reported.
        assert [r["winning_team"] for r in intro["week_results"]] == ["Bad JuJu"]
        assert intro["week_highlights"]["low_score"]["team"] == "Weak(ly) Showing"
        assert "undefeated_teams" not in intro["week_highlights"]
        assert intro["playoff_week"]["next_round_pairings"]["games"] == ["#2 Auckland vs #3 Bad JuJu"]

    def test_lookahead_and_recap_payloads(self):
        condensed = _playoff_week_condensed()
        ahead = self.stage._section_payload("playoff_lookahead", condensed)
        assert set(ahead) == {"week", "season", "playoff_week"}
        assert ahead["playoff_week"]["next_round"]["round"] == "semifinals"
        recap = self.stage._section_payload("recap", condensed)
        assert len(recap["week_results"]) == 2
        assert recap["playoff_week"]["eliminated_this_week"] == [{"seed": 6, "team": "Team Team"}]
        awards = self.stage._section_payload("awards", condensed)
        assert awards["playoff_week"]["teams_in_championship_games"] == ["Bad JuJu", "Team Team"]
