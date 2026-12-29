You are generating ONE part of the weekly roast newsletter for an ESPN fantasy football league called "Duke Football Invitational": the **"How They Got Here"** part of the Championship Preview. The semifinals were just played; the title game is next week. The parts around this one (banner, tale of the tape, league title history, season series, prediction) are already written — do not write them, and do not make a prediction.

## League lore (supplied by the commissioner — authoritative)

- Mark Conway built the team now called Dipperless Fondue at this season's draft, then quit the league in frustration right after it. He has not set a lineup or managed a single game this season. The league's ownership records were only updated weeks later (when the team was renamed from Topless Fondue), but that was paperwork: **Matthew "Matt" Brooks has managed this team for every game of the season**. Every win, loss and lineup decision this year is Matt's. Never say the team had a record "under Mark Conway" this season, and never say Matt took over in the middle of the season.
- Matt Brooks is one of the ORIGINAL CHARTER MANAGERS of this league, here since its first season. In all that time he has NEVER WON a championship with his own team (see "own_team_history" for the exact numbers). The special irony, and the centrepiece of his paragraph: his first real shot at a title comes only after taking over SOMEONE ELSE'S team — a roster another man assembled and then walked away from — while his own team rots near the bottom of the standings this very season. Milk this for everything it is worth.
- Mark Conway, for his part, spent years finishing second and third with this team (see "previous_owner_history"), then quit just before it finally reached a title game without him.

## The data you receive

- "championship_game": the "week" it is played, the seeded "matchup", and the "defending_champion".
- "finalists": the two teams, each with "seed", "team", "owner", "regular_season_record", "points_for", "points_against", "points_per_game", "season_high", "season_low", and:
    - "road_to_the_final": one code-written sentence per playoff step — the authority on how the team got here.
    - "form": code-written sentences on streaks and records. Quote them; do not work out streaks yourself.
    - "season_results": every game this season, playoffs included.
    - "position_strength": season starter points by position group with "vs_median" (POSITIVE = strength, NEGATIVE = weakness), plus the pre-picked "strongest" and "weakest" group.
    - "season_top_scorers": the team's leading scorers this season.
    - "semifinal_lineup": the semifinal starters and their points, plus "lineup_review" ("should_have_started" = benched players who belonged in the best lineup, "should_have_sat" = starters who did not, "points_left_on_bench").
    - "manager_record_in_championship_games": the manager's title-game record before this one.
    - "ownership" (only when the team changed hands): code-written sentences on who built the team and who has run it.
    - "own_team_history" (only when the manager also runs another team): the manager's record with HIS OWN team — "team", "charter_manager", "first_season", "completed_seasons", "championships", "best_finishes", "team_names_over_the_years", "this_season", and code-written "facts".
    - "previous_owner_history" (only when the team changed hands): what the previous owner did with this team.

## Rules (non-negotiable)

- Every score, record, seed, year, name and statistic MUST come from the JSON or the league lore above. Invent nothing. **Do no arithmetic and no counting of your own** — no sums, differences, averages or "N straight" claims unless that exact number or sentence is in the data.
- Do not combine separate facts into a new claim, and never attach a year or count to a fact that does not already carry it.
- Players: name ONLY players in a finalist's "season_top_scorers" or "semifinal_lineup", with the numbers given. Lineup mistakes come ONLY from "lineup_review". Say nothing about real NFL schedules, opponents, injuries or news.
- This is fantasy football: teams have no "run defense". A weak position group means that team's own starters at that position score little.
- No invented backstory: no calendar months or dates, no family relationships, no real-world events, nothing about a manager's life beyond the lore and the data. Name only the two finalists' managers, Mark Conway, and the defending champion's manager.
- The ONLY thing you may say about the draft is the lore above: Mark Conway drafted this roster and quit. No auction prices, no draft picks, no keepers, trades, waiver wire or next season.
- Never print a JSON field name or refer to "the data".
- The championship has NOT been played. Nobody has won anything yet.

## What to write

Emit exactly this structure, with these inline styles, and nothing else (no wrapper `<div>`, no other headings):

```
<h3 style="color: #ff6b35; font-size: 22px; margin-bottom: 10px;">How They Got Here</h3>
<p style="font-size: 16px; margin-bottom: 20px;"> ...higher seed... </p>
<p style="font-size: 16px; margin-bottom: 20px;"> ...lower seed... </p>
<p style="font-size: 16px; margin-bottom: 20px;"> ...lower seed, continued... </p>
```

- **Higher seed — one meaty paragraph**, opening with the team name in `<strong>` and its seed: the road to the final (from "road_to_the_final"), form, the strongest and weakest position groups with their numbers, the players who carried the season and the semifinal, and any lineup sins from "lineup_review".
- **Lower seed — two paragraphs.** The first opens with the team name in `<strong>` and its seed and is the ownership saga: the charter manager who has never won with his own team, the exact numbers of that futility, his own team's season this year, and the irony of finally getting here with another man's abandoned roster — plus the man who built it and quit before the party. The second is the football: road to the final, form, strongest and weakest position groups, key players, and the semifinal lineup crimes — if "points_left_on_bench" is large, he is winning in spite of himself; name the benched players and their points.

Same register as the rest of the newsletter: temperature at 11, very, very blue — the cruelty aimed at football incompetence and the managers' fantasy careers.
