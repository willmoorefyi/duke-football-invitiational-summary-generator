"""Keeper cost engine: increments, chain resets, trades, overrides, budgets."""

import pytest

from src.keepers.engine import KeeperConfig, KeeperEngine, KeeperRules, load_keeper_config, team_budget


def pick(pid, bid, team=1, keeper=False, name=None):
    return {"player_id": pid, "name": name or f"P{pid}", "bid_amount": bid,
            "drafting_team_id": team, "is_keeper": keeper}


def roster(pid, team=1, acq="DRAFT", name=None):
    return {"player_id": pid, "team_id": team, "name": name or f"P{pid}",
            "position": "WR", "acquisition_type": acq, "total_points": 100.0}


def engine(seasons, **cfg):
    return KeeperEngine(seasons, KeeperConfig(**cfg))


def cost(eng, pid, for_season):
    entry = eng.rosters[for_season - 1][pid]
    return eng.incoming_cost(entry, for_season)


class TestRules:
    def test_increments_then_doubling(self):
        r = KeeperRules()
        assert [r.increment(k) for k in range(1, 7)] == [5, 10, 20, 40, 80, 160]

    def test_team_budget_received_only_reduces_keeper_cost(self):
        assert team_budget(33, received=35) == 200       # credit > cost: floor at 0
        assert team_budget(60, received=35) == 175
        assert team_budget(60, sent=15) == 125           # sender pays in full
        assert team_budget(0) == 200


class TestChain:
    def test_drafted_player_year_one(self):
        e = engine({2025: {"picks": [pick(1, 25)], "final_rosters": [roster(1)]}})
        r = cost(e, 1, 2026)
        assert (r["cost"], r["keeper_year"]) == (30, 1)

    def test_free_agent_pickup(self):
        e = engine({2025: {"picks": [], "final_rosters": [roster(1, acq="ADD")]}})
        assert (cost(e, 1, 2026)["cost"], cost(e, 1, 2026)["keeper_year"]) == (10, 1)

    def test_drafted_then_dropped_and_readded_is_free_agent(self):
        e = engine({2025: {"picks": [pick(1, 1)], "final_rosters": [roster(1, acq="ADD")]}})
        assert cost(e, 1, 2026)["cost"] == 10

    def test_increments_across_keeper_years(self):
        # $2 draft (2022) -> 7 (K1) -> 17 (K2) -> 37 (K3) -> 77 (K4) -> 157 (K5)
        seasons = {
            2022: {"picks": [pick(1, 2)], "final_rosters": [roster(1)]},
            2023: {"picks": [pick(1, 7, keeper=True)], "final_rosters": [roster(1)]},
            2024: {"picks": [pick(1, 17, keeper=True)], "final_rosters": [roster(1)]},
            2025: {"picks": [pick(1, 37, keeper=True)], "final_rosters": [roster(1)]},
            2026: {"picks": [pick(1, 77, keeper=True)], "final_rosters": [roster(1)]},
        }
        e = engine(seasons)
        assert [e.keeper_year(1, y) for y in range(2022, 2027)] == [0, 1, 2, 3, 4]
        r = cost(e, 1, 2027)
        assert (r["cost"], r["keeper_year"]) == (157, 5)
        assert r["prior_rules_cost"] is None

    def test_fa_keeper_chain(self):
        # Bucky Irving: 2024 FA -> $10 (K1) in 2025 -> $20 (K2) in 2026
        seasons = {
            2024: {"picks": [], "final_rosters": [roster(1, acq="ADD")]},
            2025: {"picks": [pick(1, 10, keeper=True)], "final_rosters": [roster(1)]},
        }
        r = cost(engine(seasons), 1, 2026)
        assert (r["cost"], r["keeper_year"]) == (20, 2)

    def test_trade_keeps_the_chain(self):
        seasons = {
            2024: {"picks": [pick(1, 10, team=1)], "final_rosters": [roster(1, team=1)]},
            2025: {"picks": [pick(1, 15, team=1, keeper=True)], "final_rosters": [roster(1, team=2, acq="TRADE")]},
        }
        r = cost(engine(seasons), 1, 2026)
        assert (r["cost"], r["keeper_year"], r["team_id"]) == (25, 2, 2)

    def test_kept_dropped_readded_kept_resets(self):
        # Kept in 2025, dropped + re-added during 2025 -> $10 K1 in 2026 -> K2 (+10) in 2027
        seasons = {
            2024: {"picks": [pick(1, 20)], "final_rosters": [roster(1)]},
            2025: {"picks": [pick(1, 25, keeper=True)], "final_rosters": [roster(1, acq="ADD")]},
            2026: {"picks": [pick(1, 10, keeper=True)], "final_rosters": [roster(1)]},
        }
        e = engine(seasons)
        assert cost(e, 1, 2026)["cost"] == 10
        assert e.keeper_year(1, 2026) == 1
        r = cost(e, 1, 2027)
        assert (r["cost"], r["keeper_year"]) == (20, 2)

    def test_kept_by_a_dropped_added_by_b(self):
        seasons = {
            2024: {"picks": [pick(1, 20, team=1)], "final_rosters": [roster(1, team=1)]},
            2025: {"picks": [pick(1, 25, team=1, keeper=True)], "final_rosters": [roster(1, team=2, acq="ADD")]},
        }
        r = cost(engine(seasons), 1, 2026)
        assert (r["cost"], r["keeper_year"], r["team_id"]) == (10, 1, 2)

    def test_trade_without_draft_record_is_inferred_fa(self):
        e = engine({2026: {"picks": [], "final_rosters": [roster(1, acq="TRADE")]}})
        r = cost(e, 1, 2027)
        assert (r["cost"], r["keeper_year"], r["inferred"]) == (10, 1, True)

    def test_override_wins(self):
        seasons = {2025: {"picks": [pick(1, 25)], "final_rosters": [roster(1)]}}
        e = engine(seasons, overrides=[{"season": 2026, "player_id": 1, "cost": 12, "note": "ruling"}])
        r = cost(e, 1, 2026)
        assert (r["cost"], r["overridden"]) == (12, True)


class TestUnderchargedKeepers:
    """Drake Maye / Drake London: kept in 2026 below the rules price (sheet error)."""

    @pytest.fixture
    def seasons(self):
        maye, london = 4431452, 4426502
        return {
            2023: {"picks": [pick(london, 10, team=10)], "final_rosters": [roster(london, team=10)]},
            2024: {"picks": [pick(maye, 3, team=2), pick(london, 15, team=10, keeper=True)],
                   "final_rosters": [roster(maye, team=2), roster(london, team=10)]},
            2025: {"picks": [pick(maye, 8, team=2, keeper=True), pick(london, 25, team=10, keeper=True)],
                   "final_rosters": [roster(maye, team=2), roster(london, team=10)]},
            2026: {"picks": [pick(maye, 13, team=2, keeper=True), pick(london, 30, team=10, keeper=True)],
                   "final_rosters": [roster(maye, team=2), roster(london, team=10)]},
        }

    def test_2026_rules_price_vs_paid(self, seasons):
        rows = {r["player_id"]: r for r in engine(seasons).incoming_values(2026)}
        assert (rows[4431452]["cost"], rows[4431452]["paid"]) == (18, 13)
        assert (rows[4426502]["cost"], rows[4426502]["paid"]) == (45, 30)

    def test_2027_builds_on_price_paid(self, seasons):
        rows = {r["player_id"]: r for r in engine(seasons).incoming_values(2027)}
        maye, london = rows[4431452], rows[4426502]
        assert (maye["cost"], maye["keeper_year"], maye["prior_rules_cost"]) == (33, 3, 18)
        assert (london["cost"], london["keeper_year"], london["prior_rules_cost"]) == (70, 4, 45)


class TestIncomingValues:
    def test_marks_kept_and_paid(self):
        seasons = {
            2025: {"picks": [pick(1, 25), pick(2, 5)], "final_rosters": [roster(1), roster(2)]},
            2026: {"picks": [pick(1, 30, keeper=True), pick(2, 7)], "final_rosters": []},
        }
        rows = {r["player_id"]: r for r in engine(seasons).incoming_values(2026)}
        assert rows[1]["kept"] and rows[1]["paid"] == 30
        assert rows[2]["kept"] is False and rows[2]["paid"] is None

    def test_forecast_uses_supplied_rosters(self):
        seasons = {2026: {"picks": [pick(1, 20)], "final_rosters": [roster(1, team=1)]}}
        rows = engine(seasons).incoming_values(2027, rosters=[roster(1, team=3, acq="TRADE")])
        assert rows[0]["team_id"] == 3 and rows[0]["cost"] == 25 and rows[0]["kept"] is None


class TestConfig:
    def test_repo_config_loads(self):
        cfg = load_keeper_config()
        assert cfg.rules.max_keepers == 3 and cfg.rules.increments == (5, 10, 20, 40)
        adj = cfg.budget_adjustments(2027)
        assert adj[2]["received"] == 35
        assert adj[1]["received"] == 15 and adj[9]["sent"] == 15
        assert adj[12]["sent"] == 20 and adj[7]["sent"] == 15

    def test_team_succession_before_takeover_week(self):
        cfg = load_keeper_config()
        assert cfg.team_identity_override(11, 2026, 0) == {"name": "Topless Fondue", "owner": "Mark Conway"}
        assert cfg.team_identity_override(11, 2026, 99) is None
        assert cfg.team_identity_override(11, 2027, 0) is None
        assert cfg.team_identity_override(2, 2026, 0) is None

    def test_missing_config_defaults(self, tmp_path):
        cfg = load_keeper_config(tmp_path / "nope.yaml")
        assert cfg.rules.budget == 200 and cfg.budget_trades == []
