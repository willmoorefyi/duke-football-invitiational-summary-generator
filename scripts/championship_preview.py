#!/usr/bin/env python3
"""Generate the Championship Preview section for a semifinal-week newsletter.

Builds a grounded payload (finalists, season series, league title history), sends ONE
Bedrock Converse call using the newsletter system prompt plus
prompts/newsletter/championship_preview_v1.md, and writes:

  output/newsletters/fragments/championship_preview_week_{W}_{ts}.html   the section
  output/newsletters/fragments/championship_preview_week_{W}_{ts}.json   payload sent
  output/newsletters/newsletter_week_{W}_{ts}.html                       merged edition

The merged edition is a copy of the source newsletter with the preview inserted after
the semifinal recaps (before the Consolation Ladder) and the old Look Ahead section
removed, since both preview the same game. Nothing is uploaded and no audit row is
written; use `./fantasy-extractor pipeline newsletter-upload` after review.

Usage:
  python scripts/championship_preview.py [--dry-run] [--no-merge]
      [--condensed FILE] [--enhanced FILE] [--newsletter FILE]
"""

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from src.pipeline.newsletter_stage import NewsletterStage  # noqa: E402
from src.utils.config import get_config  # noqa: E402

PROMPT_FILE = ROOT / "prompts" / "newsletter" / "championship_preview_v1.md"
SECTION_PROMPT_FILE = ROOT / "prompts" / "newsletter" / "championship_preview_how_they_got_here_v1.md"
POSITIONS = ("QB", "RB", "WR", "TE", "K", "D/ST")


def latest(pattern: str) -> Path:
    files = sorted(ROOT.glob(pattern), key=lambda p: p.stat().st_mtime)
    if not files:
        sys.exit(f"No file matches {pattern}")
    return files[-1]


def owner_name(standing: Dict[str, Any]) -> Optional[str]:
    owners = standing.get("owners") or []
    if not owners:
        return None
    return " / ".join(f"{o.get('first_name', '')} {o.get('last_name', '')}".strip() for o in owners)


def r1(value: Any) -> float:
    return round(float(value), 1)


def build_payload(condensed: Dict[str, Any], enhanced: Dict[str, Any]) -> Dict[str, Any]:
    season, week = condensed["season"], condensed["week"]
    playoff_week = condensed["playoff_week"]
    next_round = playoff_week.get("next_round") or {}
    if next_round.get("round") != "championship" or not next_round.get("games"):
        sys.exit("The condensed file has no championship game to preview.")
    game = next_round["games"][0]

    context = enhanced["season_context"]
    standings = context["team_standings"]
    standings = list(standings.values()) if isinstance(standings, dict) else standings
    name_to_id = {t["name"]: int(t["id"]) for t in standings}
    id_to_name = {v: k for k, v in name_to_id.items()}

    seasons = sorted(enhanced["league_history"]["seasons"], key=lambda s: s["year"])
    successions = (yaml.safe_load((ROOT / "config" / "keepers.yaml").read_text()) or {}).get("team_successions") or []

    # --- league history: one row per season, with the champion's seed and owner -------
    def podium(season_row: Dict[str, Any], place: int) -> Optional[Dict[str, Any]]:
        return next((s for s in season_row["final_standings"] if s.get("final_standing") == place), None)

    champions = []
    for s in seasons:
        champ = podium(s, 1)
        if champ:
            champions.append({
                "season": s["year"], "team_id": champ["team_id"], "team": champ["team_name"],
                "owner": owner_name(champ), "record": f"{champ['wins']}-{champ['losses']}",
                "playoff_seed": champ.get("playoff_seed"),
            })

    def current_owner(team_id: int) -> Optional[str]:
        """This season's manager: a mid-season successor if configured, else last season's owner."""
        for s in successions:
            if s.get("team_id") == team_id and s.get("season") == season:
                return s["successor"]["owner"]
        row = next((x for x in seasons[-1]["final_standings"] if x["team_id"] == team_id), None)
        return owner_name(row) if row else None

    def owner_era(team_id: int, owner: Optional[str]) -> List[Dict[str, Any]]:
        """Past seasons this team slot was run by ``owner`` (titles follow the manager,
        matching the hub's Title Chase)."""
        rows = []
        for s in seasons:
            row = next((x for x in s["final_standings"] if x["team_id"] == team_id), None)
            if row and owner_name(row) == owner:
                rows.append({"season": s["year"], **row})
        return rows

    # Title chase by current manager.
    title_chase = []
    for team_id, name in id_to_name.items():
        owner = current_owner(team_id)
        years = [c["season"] for c in champions if c["team_id"] == team_id and c["owner"] == owner]
        title_chase.append({"team": name, "owner": owner, "titles": len(years), "title_years": years})
    title_chase.sort(key=lambda t: (-t["titles"], -(max(t["title_years"]) if t["title_years"] else 0)))
    never_won = [t["team"] for t in title_chase if t["titles"] == 0]
    current_owners = {t["owner"] for t in title_chase}
    former = Counter(c["owner"] for c in champions if c["owner"] not in current_owners)

    seed_wins = Counter(c["playoff_seed"] for c in champions)
    history_facts = [
        f"The league has crowned {len(champions)} champions, {champions[0]['season']} through {champions[-1]['season']}; "
        f"the {season} title game is for championship number {len(champions) + 1}.",
        "Champions by playoff seed: " + ", ".join(
            f"#{seed} seed {n} time{'s' if n != 1 else ''} ({', '.join(str(c['season']) for c in champions if c['playoff_seed'] == seed)})"
            for seed, n in sorted(seed_wins.items())) + ".",
    ]
    leader = title_chase[0]
    history_facts.append(
        f"Most titles by a current manager: {leader['owner']} ({leader['team']}) with {leader['titles']} "
        f"({', '.join(map(str, leader['title_years']))}).")
    for owner, n in former.items():
        years = [c["season"] for c in champions if c["owner"] == owner]
        history_facts.append(
            f"{owner}, who is no longer in the league, won {n} title{'s' if n != 1 else ''} "
            f"({', '.join(map(str, years))}) as {champions[[c['owner'] for c in champions].index(owner)]['team']}.")
    back_to_back = [(a["owner"], a["season"], b["season"]) for a, b in zip(champions, champions[1:]) if a["owner"] == b["owner"]]
    if back_to_back:
        seed_in = {c["season"]: c["playoff_seed"] for c in champions}
        history_facts.append("Back-to-back champions: " + "; ".join(
            f"{o} ({y1} as a #{seed_in[y1]} seed, {y2} as a #{seed_in[y2]} seed)" for o, y1, y2 in back_to_back) + ".")
    runner_up_seeds = Counter(row.get("playoff_seed") for s in seasons for row in s["final_standings"]
                              if row.get("final_standing") == 2)
    for side in ("higher_seed", "lower_seed"):
        seed = game[side]["seed"]
        n = seed_wins.get(seed, 0)
        history_facts.append(
            f"A #{seed} seed has won the championship {n} time{'s' if n != 1 else ''} in {len(champions)} seasons"
            + (f" ({', '.join(str(c['season']) for c in champions if c['playoff_seed'] == seed)})." if n else " - never.")
            + f" Record of #{seed} seeds in championship games: {n}-{runner_up_seeds.get(seed, 0)}.")
    low_finalists = [(s["year"], row) for s in seasons for row in s["final_standings"]
                     if row.get("final_standing") in (1, 2) and (row.get("playoff_seed") or 0) >= 5]
    if low_finalists:
        lost = [x for x in low_finalists if x[1]["final_standing"] == 2]
        history_facts.append(
            f"No team seeded #5 or lower reached the championship game before {low_finalists[0][0]}. Since then "
            f"{len(low_finalists)} have: " + "; ".join(
                f"{year} #{row['playoff_seed']} {row['team_name']} ({owner_name(row)}) - "
                f"{'won' if row['final_standing'] == 1 else 'lost'}" for year, row in low_finalists)
            + f". {len(lost)} of those {len(low_finalists)} lost the title game.")
        history_facts.append(
            f"If #{game['lower_seed']['seed']} {game['lower_seed']['team']} wins, it becomes the lowest seed ever to win "
            f"the championship.")
    lowest = max(seed_wins)
    history_facts.append(
        f"The lowest seed ever to win the title is a #{lowest} seed "
        f"({', '.join(str(c['season']) + ' ' + c['team'] for c in champions if c['playoff_seed'] == lowest)}).")

    # --- defending champion --------------------------------------------------------
    last = champions[-1]
    defending_name = id_to_name.get(last["team_id"], last["team"])
    defending = {"season_won": last["season"], "team": defending_name, "owner": last["owner"]}
    for g in playoff_week.get("championship_games", []):
        if g["loser"]["team"] == defending_name:
            defending["fate"] = (
                f"Eliminated in this season's {playoff_week['round']} (week {week}) by #{g['winner']['seed']} "
                f"{g['winner']['team']}, {r1(g['winner']['score'])}-{r1(g['loser']['score'])}.")
    if "fate" not in defending:
        alive = [t["team"] for t in playoff_week.get("still_alive_for_title", [])]
        defending["fate"] = ("Still alive for the title." if defending_name in alive
                             else "Already out of this season's title race.")

    # --- finalists -----------------------------------------------------------------
    rollup = context["player_season_rollup"]["players"]
    by_week = condensed["team_week_by_week"]
    semifinal_teams = {}
    for m in condensed["matchups"]:
        for side in ("home_team", "away_team"):
            semifinal_teams[m[side]["name"]] = m[side]
    strength = condensed.get("position_strength", {}).get("teams", {})
    regular_weeks = min(p["week"] for p in game["lower_seed"].get("playoff_results", [{"week": week}])
                        + game["higher_seed"].get("playoff_results", [{"week": week}])) - 1
    seed_of = {s["team"]: s["seed"] for s in playoff_week["seeds"]}

    def finalist(profile: Dict[str, Any]) -> Dict[str, Any]:
        name = profile["team"]
        team_id = name_to_id[name]
        owner = current_owner(team_id)
        results = by_week[name]

        road = []
        playoff_games = {p["week"]: p for p in profile.get("playoff_results", [])}
        if profile.get("had_first_round_bye") or (regular_weeks + 1) not in playoff_games:
            road.append(f"Quarterfinals (week {regular_weeks + 1}): first-round bye as the #{profile['seed']} seed - did not play.")
        for wk in sorted(playoff_games):
            p = playoff_games[wk]
            rnd = "Quarterfinals" if wk == regular_weeks + 1 else "Semifinals"
            margin = r1(abs(p["team_score"] - p["opponent_score"]))
            road.append(
                f"{rnd} (week {wk}): beat #{seed_of.get(p['opponent'], '?')} {p['opponent']} "
                f"{p['team_score']}-{p['opponent_score']}, a margin of {margin} points.")

        streak = 0
        for g in reversed(results):
            if g["result"] != "W":
                break
            streak += 1
        form = [f"Current winning streak: {streak} game{'s' if streak != 1 else ''}"
                + (f" (weeks {results[-streak]['week']}-{results[-1]['week']}, playoffs included)." if streak > 1
                   else (f" (week {results[-1]['week']})." if streak else "."))]
        form.append(f"Last three regular-season games: {profile['last_three_record']}.")
        wins = sum(1 for g in results if g["result"] == "W")
        form.append(f"All games this season, playoffs included: {wins}-{len(results) - wins}.")

        # Ownership change this season. Per the commissioner, the predecessor quit right
        # after the draft; the ESPN/config takeover week is only when the records caught up.
        notes = []
        ownership: List[str] = []
        succession = next((s for s in successions if s.get("team_id") == team_id and s.get("season") == season), None)
        prior_owner = None
        if succession:
            prior_owner = succession["predecessor"]["owner"]
            wins_all = sum(1 for g in results if g["result"] == "W")
            ownership = [
                f"{prior_owner} drafted this roster as {succession['predecessor']['name']} and quit the league right "
                f"after the {season} draft. He has not managed a single game this season.",
                f"{owner} has managed this team for every game of {season}: {wins_all}-{len(results) - wins_all}, "
                f"playoffs included. The league's ownership records only caught up later, when the team was renamed "
                f"{name}.",
            ]
            notes.extend(ownership)

        era = owner_era(team_id, owner)
        titles = [r["season"] for r in era if r.get("final_standing") == 1]
        history: Dict[str, Any] = {
            "current_owner": owner,
            "titles": len(titles), "title_years": titles,
            "last_title": max(titles) if titles else None,
            "seasons_since_last_title": (season - max(titles)) if titles else None,
            "runner_up_years": [r["season"] for r in era if r.get("final_standing") == 2],
            "third_place_years": [r["season"] for r in era if r.get("final_standing") == 3],
        }
        if era:
            names = list(dict.fromkeys(r["team_name"] for r in era))
            notes.append(
                f"{owner} has run this team since {era[0]['season']} ({len(era)} completed seasons before {season}), "
                f"under the names: {', '.join(names)}.")
            for r in era:
                if r.get("final_standing") == 1:
                    notes.append(f"{r['season']} champion as {r['team_name']} ({r['wins']}-{r['losses']}, #{r.get('playoff_seed')} seed).")
        elif not succession:
            notes.append(f"{owner} has no completed season on record with this team.")
        if prior_owner:
            prior = owner_era(team_id, prior_owner)
            if prior:
                p_titles = [r["season"] for r in prior if r.get("final_standing") == 1]
                p_second = [r["season"] for r in prior if r.get("final_standing") == 2]
                p_third = [r["season"] for r in prior if r.get("final_standing") == 3]
                history["titles"], history["title_years"] = len(p_titles), p_titles
                history["runner_up_years"], history["third_place_years"] = p_second, p_third
                history["runner_up_and_third_place_years_belong_to"] = f"{prior_owner} (the previous owner), not {owner}"
                notes.append(
                    f"Under {prior_owner} ({prior[0]['season']}-{prior[-1]['season']}) this team won {len(p_titles)} championships, "
                    f"finished runner-up {len(p_second)} time{'s' if len(p_second) != 1 else ''}"
                    + (f" ({', '.join(map(str, p_second))})" if p_second else "")
                    + f" and third {len(p_third)} time{'s' if len(p_third) != 1 else ''}"
                    + (f" ({', '.join(map(str, p_third))})" if p_third else "") + "."
                )
        # The manager's own title-game record, across every team they have run.
        finals = [(s["year"], row) for s in seasons for row in s["final_standings"]
                  if owner_name(row) == owner and row.get("final_standing") in (1, 2)]
        if not finals:
            notes.append(f"{owner} has never played in a championship game in this league before.")
        else:
            notes.append(
                f"{owner}'s previous championship games as a manager: " + "; ".join(
                    f"{year} {'WON' if row['final_standing'] == 1 else 'LOST'} as {row['team_name']} (#{row.get('playoff_seed')} seed)"
                    for year, row in finals) + ".")
        fw = sum(1 for _, row in finals if row["final_standing"] == 1)
        history["manager_record_in_championship_games"] = f"{owner}: {fw}-{len(finals) - fw} (wins-losses) before this one"
        own = [(s["year"], row) for s in seasons for row in s["final_standings"] if owner_name(row) == owner]
        seconds = [y for y, row in own if row.get("final_standing") == 2]
        thirds = [y for y, row in own if row.get("final_standing") == 3]
        notes.append(
            f"{owner}'s career finishes as a manager, all teams: {fw} championship{'s' if fw != 1 else ''}, "
            f"{len(seconds)} runner-up finish{'es' if len(seconds) != 1 else ''}"
            + (f" ({', '.join(map(str, seconds))})" if seconds else "")
            + f", {len(thirds)} third-place finish{'es' if len(thirds) != 1 else ''}"
            + (f" ({', '.join(map(str, thirds))})" if thirds else "") + ".")
        others = [t for t in standings if int(t["id"]) != team_id and current_owner(int(t["id"])) == owner]
        own_team = None
        for t in others:
            own_era = owner_era(int(t["id"]), owner)
            if own_era:
                o_titles = [r["season"] for r in own_era if r.get("final_standing") == 1]
                o_second = [r["season"] for r in own_era if r.get("final_standing") == 2]
                o_third = [r["season"] for r in own_era if r.get("final_standing") == 3]
                charter = own_era[0]["season"] == seasons[0]["year"]
                own_team = {
                    "team": t["name"], "charter_manager": charter,
                    "first_season": own_era[0]["season"], "completed_seasons": len(own_era),
                    "championships": len(o_titles),
                    "best_finishes": {"runner_up": o_second, "third_place": o_third},
                    "team_names_over_the_years": list(dict.fromkeys(r["team_name"] for r in own_era)),
                    "this_season": f"{t['wins']}-{t['losses']}, #{t['overall_rank']} of {len(standings)} in the regular season",
                    "facts": [
                        (f"{owner} is a charter manager: he has run {t['name']} since the league's first season in "
                         f"{own_era[0]['season']}." if charter else f"{owner} has run {t['name']} since {own_era[0]['season']}."),
                        f"In {len(own_era)} completed seasons with his own team he has won {len(o_titles)} championships; "
                        f"{season} is season number {len(own_era) + 1} and that team is not in the title game either.",
                        "His best finishes with his own team: "
                        + (f"runner-up in {', '.join(map(str, o_second))}" if o_second else "never a runner-up")
                        + (f"; third place in {', '.join(map(str, o_third))}" if o_third else "; never third") + ".",
                        f"His own team this season: {t['name']} went {t['wins']}-{t['losses']} and finished "
                        f"#{t['overall_rank']} of {len(standings)}.",
                        f"The only title game {owner} has reached in {season} is with {name}, the team he took over from "
                        f"{prior_owner}." if prior_owner else f"{owner} reached this title game with {name}.",
                    ],
                }
                notes.extend(own_team["facts"])
            notes.append(
                f"{owner} also manages {t['name']} this season, which went {t['wins']}-{t['losses']} "
                f"and finished #{t['overall_rank']} of {len(standings)} in the regular season.")
        other_owners = [c for c in champions if c["team_id"] == team_id and c["owner"] not in (owner, prior_owner)]
        if other_owners:
            notes.append(
                "This team slot also won titles under a DIFFERENT manager, which do NOT count for "
                f"{owner}: " + ", ".join(f"{c['season']} {c['team']} ({c['owner']})" for c in other_owners) + ".")
        history["notes"] = notes

        # What a title would mean.
        if history["titles"] and not prior_owner:
            new_total = history["titles"] + 1
            tied = [t for t in title_chase if t["titles"] == new_total and t["team"] != name]
            ahead = [t for t in title_chase if t["titles"] > new_total]
            meaning = (f"A win gives {owner} title number {new_total}, the first since {history['last_title']} "
                       f"({history['seasons_since_last_title']} seasons ago)")
            place = len({t["titles"] for t in title_chase if t["titles"] > new_total}) + 1
            ordinal = {1: "most", 2: "second-most", 3: "third-most"}.get(place, f"#{place}")
            meaning += f", which would be the {ordinal} titles of any current manager"
            if tied:
                meaning += ", tying " + " and ".join(f"{t['owner']} ({t['team']})" for t in tied) + f" at {new_total}"
            if ahead:
                meaning += ", still behind " + " and ".join(f"{t['owner']} ({t['team']}, {t['titles']})" for t in ahead)
            history["what_a_title_would_mean"] = meaning + "."
        else:
            remaining = [t for t in never_won if t != name]
            history["what_a_title_would_mean"] = (
                f"A win is the first championship ever for {name}, and for {owner}, taking the team off the list of "
                f"teams that have never won a title ({', '.join(never_won)})"
                + (f" and leaving only {', '.join(remaining)} on it." if remaining else "."))

        semi = semifinal_teams.get(name, {})
        starters = [{"player": p["name"], "position": p["position"], "points": p["actual_score"]}
                    for p in semi.get("players", []) if p.get("roster_slot") not in ("BE", "IR")]
        positions = strength.get(name)
        if positions is None:  # position_strength may still be keyed by a pre-rename name
            old = [s["predecessor"]["name"] for s in successions if s.get("team_id") == team_id]
            positions = next((strength[o] for o in old if o in strength), None)
        top = sorted((p for p in rollup if int(p["team_id"]) == team_id), key=lambda p: -p["points"])[:6]

        out = {
            "seed": profile["seed"], "team": name, "owner": owner,
            "regular_season_record": profile["record"],
            "points_for": profile["points_for"], "points_against": profile["points_against"],
            "points_per_game": profile["points_per_game"],
            "season_high": profile["season_high"], "season_low": profile["season_low"],
            "road_to_the_final": road, "form": form,
            "season_results": [{"week": g["week"], "opponent": g["opponent_name"], "result": g["result"],
                                "team_score": g["team_score"], "opponent_score": g["opponent_score"]} for g in results],
            "season_top_scorers": [{"player": p["player_name"], "season_points": r1(p["points"]), "starts": p["starts"]} for p in top],
            "semifinal_lineup": {"starters": starters, "lineup_review": semi.get("lineup_review")},
            "franchise_history": history,
        }
        if ownership:
            out["ownership"] = ownership
        if own_team:
            out["own_team_history"] = own_team
        if prior_owner and owner_era(team_id, prior_owner):
            out["previous_owner_history"] = next(n for n in notes if n.startswith(f"Under {prior_owner}"))
        out["manager_record_in_championship_games"] = history["manager_record_in_championship_games"]
        if positions:
            ranked = sorted(POSITIONS, key=lambda pos: positions.get(pos, {}).get("vs_median", 0))
            out["position_strength"] = {
                "by_position": {pos: positions[pos] for pos in POSITIONS if pos in positions},
                "strongest": ranked[-1], "weakest": ranked[0],
            }
        return out

    high, low = finalist(game["higher_seed"]), finalist(game["lower_seed"])

    def tape(stat: str, a: Any, b: Any, higher_is_better: bool = True) -> Dict[str, Any]:
        if a == b:
            edge = "even"
        else:
            edge = high["team"] if (a > b) == higher_is_better else low["team"]
        return {"stat": stat, high["team"]: a, low["team"]: b, "edge": edge}

    def streak_of(team: Dict[str, Any]) -> int:
        n = 0
        for g in reversed(team["season_results"]):
            if g["result"] != "W":
                break
            n += 1
        return n

    tale = [
        {"stat": "Playoff seed", high["team"]: f"#{high['seed']}", low["team"]: f"#{low['seed']}", "edge": high["team"]},
        {"stat": "Regular-season record", high["team"]: high["regular_season_record"], low["team"]: low["regular_season_record"],
         "edge": high["team"]},
        tape("Points per game", high["points_per_game"], low["points_per_game"]),
        tape("Points for", high["points_for"], low["points_for"]),
        tape("Points against", high["points_against"], low["points_against"], higher_is_better=False),
        tape("Season high", high["season_high"], low["season_high"]),
        tape("Season low", high["season_low"], low["season_low"]),
        tape("Current winning streak", streak_of(high), streak_of(low)),
        tape("Semifinal score (each against a different opponent)", high["season_results"][-1]["team_score"], low["season_results"][-1]["team_score"]),
        tape("Championships (current manager)", high["franchise_history"]["titles"] if not any(
            s.get("team_id") == name_to_id[high["team"]] and s.get("season") == season for s in successions) else 0,
             low["franchise_history"]["titles"] if not any(
            s.get("team_id") == name_to_id[low["team"]] and s.get("season") == season for s in successions) else 0),
    ]

    series = game.get("season_series", [])
    series_facts = []
    for g in series:
        mine = next((r for r in by_week[high["team"]] if r["week"] == g["week"]), None)
        if mine:
            margin = r1(abs(mine["team_score"] - mine["opponent_score"]))
            series_facts.append(f"Week {g['week']}: {g['winner']} won by {margin} points ({g['score']}).")
    if series:
        totals = {high["team"]: 0.0, low["team"]: 0.0}
        for g in series:
            mine = next(r for r in by_week[high["team"]] if r["week"] == g["week"])
            totals[high["team"]] += mine["team_score"]
            totals[low["team"]] += mine["opponent_score"]
        series_facts.append(
            f"Combined points across the {len(series)} meetings: "
            + ", ".join(f"{t} {r1(v)}" for t, v in totals.items()) + ".")

    if series:
        series_facts.append(
            f"Those {len(series)} regular-season games are the only times these teams have played each other this "
            f"season. They did NOT meet in the playoffs: each won its semifinal against a different opponent.")
    bonus = next((g.get("home_field_bonus", {}).get("points") for g in playoff_week.get("championship_games", [])
                  if g.get("home_field_bonus")), None)

    return {
        "league_name": condensed["league_name"], "season": season, "week": week,
        "championship_game": {
            "week": next_round["week"],
            "matchup": f"#{high['seed']} {high['team']} vs #{low['seed']} {low['team']}",
            "home_field_bonus": {"team": game.get("home_field_bonus_goes_to"), "points": bonus},
            "defending_champion": defending,
        },
        "finalists": [high, low],
        "season_series": {"summary": game.get("season_series_summary"), "meetings": series, "facts": series_facts},
        "tale_of_the_tape": tale,
        "league_history": {
            "champions": [{k: v for k, v in c.items() if k != "team_id"} for c in reversed(champions)],
            "title_chase": title_chase,
            "never_won_a_title": never_won,
            "facts": history_facts,
        },
    }


def splice(html: str, part: str) -> str:
    """Replace the 'How They Got Here' block (its <h3> up to the next <h3>) with ``part``."""
    at = html.find("How They Got Here</h3>")
    if at == -1:
        sys.exit("Could not find the 'How They Got Here' heading.")
    start = html.rfind("<h3", 0, at)
    end = html.find("<h3", at)
    return html[:start] + part.strip() + "\n\n  " + html[end:]


def merge(newsletter: str, fragment: str) -> str:
    """Insert the preview before the Consolation Ladder section and drop the Look Ahead."""
    def section_start(html: str, marker: str) -> int:
        at = html.find(marker)
        if at == -1:
            sys.exit(f"Could not find the '{marker}' section in the newsletter.")
        return html.rfind("<div style=", 0, at)

    start = section_start(newsletter, "LOOK AHEAD")
    end = newsletter.find("\n<div style=", start + 1)
    newsletter = newsletter[:start] + newsletter[end + 1:]
    at = section_start(newsletter, "Consolation Ladder")
    return newsletter[:at] + fragment + "\n" + newsletter[at:]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--condensed")
    parser.add_argument("--enhanced")
    parser.add_argument("--newsletter")
    parser.add_argument("--dry-run", action="store_true", help="Build and print the payload; no Bedrock call")
    parser.add_argument("--no-merge", action="store_true", help="Write the fragment only")
    parser.add_argument("--section", choices=["how-they-got-here"],
                        help="Regenerate only this part and splice it into the latest preview fragment and newsletter")
    args = parser.parse_args()

    condensed_file = Path(args.condensed) if args.condensed else latest("output/condensed/condensed_week_*.json")
    condensed = json.loads(condensed_file.read_text())
    week = condensed["week"]
    enhanced_file = Path(args.enhanced) if args.enhanced else latest(f"output/enhanced/enhanced_week_{week}_*.json")
    enhanced = json.loads(enhanced_file.read_text())
    payload = build_payload(condensed, enhanced)

    if args.section:
        payload = {
            "league_name": payload["league_name"], "season": payload["season"], "week": payload["week"],
            "championship_game": payload["championship_game"],
            "finalists": [{k: v for k, v in f.items() if k != "franchise_history"} for f in payload["finalists"]],
        }
    if args.dry_run:
        print(json.dumps(payload, indent=2))
        return

    config = get_config()
    cfg = config.pipeline.newsletter
    stage = NewsletterStage(league_id=config.league.league_id)
    system_prompt = (ROOT / "prompts" / "newsletter" / f"system_{cfg.prompt_version}.md").read_text()
    task_prompt = (SECTION_PROMPT_FILE if args.section else PROMPT_FILE).read_text()
    season = condensed["season"]
    directive = (
        f"This newsletter is for Week {week} of the {season} season - the semifinals were just played and the "
        f"championship game is in Week {payload['championship_game']['week']}. You are writing the weekly roast "
        f"newsletter in phases. For THIS response, write ONLY "
        + ("the 'How They Got Here' part of the Championship Preview" if args.section else "the Championship Preview section")
        + ". Emit an HTML "
        f"fragment using inline styles only - do NOT include <html>, <head>, or <body> tags, and do NOT write any "
        f"other section. Do not wrap the output in markdown code fences or add any commentary."
    )
    user = f"{task_prompt}\n\n{directive}\n\nDATA (JSON):\n{json.dumps(payload, indent=1)}"

    region = cfg.region or config.pipeline.aws.region
    client = stage._get_bedrock_client(region)
    text, usage, stop_reason = stage._invoke(client, cfg.bedrock_model_id, system_prompt, user, cfg.temperature, cfg.max_tokens)
    if stop_reason == "max_tokens":
        sys.exit("Bedrock stopped at max_tokens; the section is truncated.")
    _, fragment = stage._extract_fragment(text, want_subject=False)
    fragment = stage._normalize_html(fragment)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    if args.section:
        out_dir = ROOT / cfg.output_dir
        frag_src = latest(f"output/newsletters/fragments/championship_preview_week_{week}_*.html")
        news_src = Path(args.newsletter) if args.newsletter else latest(f"output/newsletters/newsletter_week_{week}_*.html")
        print(f"model: {cfg.bedrock_model_id}  tokens in/out: {usage.get('inputTokens')}/{usage.get('outputTokens')}  stop: {stop_reason}")
        part = out_dir / "fragments" / f"how_they_got_here_week_{week}_{stamp}.html"
        part.write_text(fragment)
        part.with_suffix(".json").write_text(json.dumps(payload, indent=2))
        for src, dest in ((frag_src, frag_src.with_name(f"championship_preview_week_{week}_{stamp}.html")),
                          (news_src, out_dir / f"newsletter_week_{week}_{stamp}.html")):
            dest.write_text(splice(src.read_text(), fragment))
            print(f"wrote {dest}  (from {src.name})")
        return
    out_dir = ROOT / cfg.output_dir
    frag_dir = out_dir / "fragments"
    frag_dir.mkdir(parents=True, exist_ok=True)
    frag_file = frag_dir / f"championship_preview_week_{week}_{stamp}.html"
    frag_file.write_text(fragment)
    frag_file.with_suffix(".json").write_text(json.dumps(payload, indent=2))
    print(f"model: {cfg.bedrock_model_id}  tokens in/out: {usage.get('inputTokens')}/{usage.get('outputTokens')}  stop: {stop_reason}")
    print(f"fragment: {frag_file}")

    if not args.no_merge:
        source = Path(args.newsletter) if args.newsletter else latest(f"output/newsletters/newsletter_week_{week}_*.html")
        merged = out_dir / f"newsletter_week_{week}_{stamp}.html"
        merged.write_text(merge(source.read_text(), fragment))
        print(f"merged:   {merged}  (from {source.name})")


if __name__ == "__main__":
    main()
