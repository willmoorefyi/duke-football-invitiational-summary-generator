# Claude Code Context - Fantasy Football Summary Generator

## Application Overview

This is the **Duke Football Invitational Summary Generator** - a Python application that extracts structured data from ESPN Fantasy Football leagues and processes it through a comprehensive 5-stage data pipeline, generating enhanced reports and deployed websites designed for creating humorous, engaging summaries.

### Core Purpose
- Extract fantasy football data from ESPN leagues via API
- Process data through a full 5-stage pipeline: Extract → Aggregate → Upload → Generate → Deploy
- Generate structured JSON reports and enhanced season analytics for LLM analysis
- Deploy static websites with comprehensive league data and visualizations
- Store historical data in DynamoDB for season-long trends and analytics
- Create witty weekly summaries in the style of comedians like Mitch Hedberg and Norm MacDonald
- Track elaborate weekly awards and achievements with historical context

## Key Architecture Components

### 1. Pipeline Architecture (`src/pipeline/`)
- **6-Stage Pipeline**: Complete data processing from ESPN API to deployed websites and roast newsletter
  - **Stage 1 - Extract**: ESPN data extraction (team info, matchups, players - no ESPN standings)
  - **Stage 2 - Aggregate**: Calculate historical standings from matchup data, multi-week analytics, and season context
  - **Stage 3 - Upload**: DynamoDB storage of enhanced JSON with computed standings and AWS integration
  - **Stage 4 - Generate**: HTML generation using computed standings from aggregate stage
  - **Stage 5 - Deploy**: S3 deployment with CloudFront integration
  - **Stage 6 - Newsletter**: Roast-style HTML email generated via Amazon Bedrock from the condensed JSON. Runs automatically after deploy in `pipeline run` (opt out with `--no-newsletter`) and is **non-blocking** — a failure is logged but never fails the pipeline
- **Orchestrator**: `src/pipeline/orchestrator.py:48` - `PipelineOrchestrator` class manages execution
- **Stages**: Individual stage modules with clean separation and dependency management
  - `src/pipeline/base.py` - Abstract `PipelineStage` base class
  - `src/pipeline/extract_stage.py` - Stage 1: ESPN data extraction
  - `src/pipeline/aggregate_stage.py` - Stage 2: Historical standings calculation and data aggregation
  - `src/pipeline/upload_stage.py` - Stage 3: DynamoDB upload of enhanced data
  - `src/pipeline/generate_stage.py` - Stage 4: HTML generation with computed standings
  - `src/pipeline/deploy_stage.py` - Stage 5: S3 deployment
  - `src/pipeline/newsletter_stage.py` - Stage 6: Bedrock roast newsletter generation

### 2. Main Entry Points
- **CLI Tool**: `./fantasy-extractor` - Command-line interface for all operations
  - **Simple Commands**: `info`, `validate`, `config`, `week`, `clean` (utility commands)
  - **Pipeline Commands**: `pipeline run`, `pipeline extract`, `pipeline generate`, `pipeline status` (new functionality)
- **Python API**: `src/fantasy_extractor.py:16` - Main `FantasyFootballExtractor` class
- **Pipeline API**: `src/pipeline/orchestrator.py:48` - `PipelineOrchestrator` class
- **Config**: `config/config.yaml` and `config/secrets.yaml` for settings and authentication

### 3. Data Models (`src/models/data_models.py`)
- **Core Models**: `Team` (basic info only - standings calculated), `Player` (with detailed `PlayerStatistics`), `Matchup`, `Division`, `WeeklyReport`
- **Award Models**: `PlayerAward`, `TeamAward`, `LineupEfficiencyAward`, `CollapseAward`, `ProjectionFailAward`, `HonorableMention`
- **Enums**: `InjuryStatus` for player health tracking
- **Team Model**: Contains only basic info (id, name, owner, division, logo) - wins/losses/points/ranks computed in aggregate stage
- All models use Pydantic for validation and JSON serialization

### 4. Data Extraction (`src/extractors/`)
- **TeamExtractor**: Extracts basic team information (name, owner, division, logo) - no ESPN standings
- **MatchupExtractor**: Processes weekly matchup results
- **PlayerExtractor**: Extracts individual player performance, injury data, and detailed statistics from ESPN API (passing/rushing/receiving/kicking/defensive stats by position)
- **HistoryExtractor**: Extracts multi-year league history with champions, standings, and season records
- **Base classes** provide common functionality

### 5. League History Management (`src/extractors/history_extractor.py`, `src/uploaders/history_uploader.py`)
- **Purpose**: Extract and permanently store complete league history across multiple seasons
- **Data Models** (`src/models/history_models.py`): LeagueHistory, SeasonHistory, ChampionSummary, TeamSeasonStanding, DivisionInfo
- **History Extractor**: Fetches historical data from ESPN API for year ranges (e.g., 2020-2024)
- **History Uploader**: Uploads to DynamoDB using single-table design with `HISTORY#{league_id}` partition key
- **DynamoDB Schema**: METADATA record + individual SEASON#{year} records for efficient querying
- **CLI Commands**: `history extract`, `history upload`, `history sync`, `history info`
- **JSON Output**: Timestamped files in `output/history/` directory
- **Testing**: 52 comprehensive tests covering models, extraction, and DynamoDB operations
- **Future Integration**: Aggregate stage will fetch history for overview page champions table

### 6. AWS Integration
- **DynamoDB Storage**:
  - Weekly reports with computed standings (Stage 3 Upload)
  - League history with champions and season records (history uploader)
  - Single-table design using `season_week` + `data_type_id` composite key
- **S3 Deployment**: Static website hosting with asset management (Stage 5)
- **CloudFront**: Global content delivery network with cache invalidation (Stage 5)
- **Requirements**: Stages 3 and 5 require actual AWS resources and will fail if not available

### 7. Weekly Awards System
The application calculates 11 different weekly awards:

#### Individual Player Awards
- **MVP**: Highest scoring player on a winning team
- **MWP**: Highest scoring player on a losing team  
- **MUP**: Lowest scoring healthy starter
- **MDP**: Highest scoring bench player

#### Team Awards  
- **HSL**: Highest scoring losing team
- **LSW**: Lowest scoring winning team

#### Lineup Efficiency Awards
- **SSL**: Team with most efficient lineup (closest to optimal)
- **IFM**: Losing team with worst lineup efficiency
- **Accidental Genius**: Winning team with worst lineup efficiency

#### Collapse Awards (Single Winner + Honorable Mentions)
- **McCollapse**: Team with greatest difference between optimal and actual score that would've won with optimal lineup but lost
- **Clapper Collapse**: Team with greatest difference between projected and actual score that was projected to win but lost
- **Honorable Mentions**: Additional eligible teams for McCollapse and Clapper awards displayed in a separate section with full award name, team, and statistics

### 8. Configuration & Authentication
- **ESPN Cookies**: Requires `espn_s2` and `swid` cookies for private leagues
- **AWS Credentials**: Required for pipeline functionality (DynamoDB, S3, CloudFront) and league history uploads
- **League ID**: Set in config or pass via CLI
- **Output**: Multiple output directories - `output/raw/`, `output/enhanced/`, `output/condensed/`, `output/html/`, `output/history/`, `output/newsletters/`, `output/logs/`

## Common Tasks & Commands

### Pipeline Operations
```bash
# Run full 6-stage pipeline (newsletter runs automatically after deploy)
./fantasy-extractor pipeline run                    # Current week, uses config league_id
./fantasy-extractor pipeline run --week 5           # Specific week
./fantasy-extractor pipeline run --dry-run          # Test without making changes
./fantasy-extractor pipeline run --no-newsletter    # Skip the Bedrock newsletter stage

# Individual pipeline stages
./fantasy-extractor pipeline extract --week 5       # Stage 1: ESPN extraction
./fantasy-extractor pipeline upload file.json      # Stage 2: DynamoDB upload
./fantasy-extractor pipeline aggregate file.json   # Stage 3: Season aggregation
./fantasy-extractor pipeline generate enhanced.json # Stage 4: HTML generation
./fantasy-extractor pipeline deploy html_file.html  # Stage 5: S3 deployment
./fantasy-extractor pipeline newsletter condensed.json  # Stage 6: Bedrock roast newsletter (generate + deploy + audit)

# Stage 6 review loop: regenerate locally → review → upload (split generation from deploy)
./fantasy-extractor pipeline newsletter-regenerate                 # Regenerate LOCALLY from latest output/condensed/*.json (no S3, no audit)
./fantasy-extractor pipeline newsletter-regenerate condensed.json  # Regenerate from a specific condensed file
./fantasy-extractor pipeline newsletter-upload                     # Upload latest output/newsletters/*.html to S3 + invalidate CloudFront + audit
./fantasy-extractor pipeline newsletter-upload file.html --season 2025  # Upload a specific file; season defaults to current year

# Pipeline monitoring
./fantasy-extractor pipeline status                 # View pipeline status
./fantasy-extractor pipeline logs                   # View execution logs
```

### Simple Data Extraction (Original)
```bash
# Extract current week data
./fantasy-extractor extract

# Extract specific week
./fantasy-extractor extract --week 5

# Get league info and standings
./fantasy-extractor info

# Generate HTML from JSON
./fantasy-extractor pipeline generate report.json

# Validate generated reports
./fantasy-extractor validate filename.json
```


### Utility Commands
```bash
# Testing
python -m pytest tests/ -v                    # Run all tests
python -m pytest --cov=src tests/            # Test with coverage

# Other utilities
./fantasy-extractor clean                    # Clean old output files (see --help for options)
./fantasy-extractor info                     # Get league info and standings
./fantasy-extractor validate file.json       # Validate JSON report
```

### League History Management
```bash
# Extract historical data from ESPN API
./fantasy-extractor history extract --start-year 2020 --end-year 2024
./fantasy-extractor history extract --start-year 2023 --end-year 2023  # Single year

# Upload history to DynamoDB
./fantasy-extractor history upload output/history/league_history_123456_2020-2024.json
./fantasy-extractor history upload file.json --dry-run  # Test without uploading

# Extract and upload in one step
./fantasy-extractor history sync --start-year 2020 --end-year 2024
./fantasy-extractor history sync --start-year 2023 --dry-run

# View stored history from DynamoDB
./fantasy-extractor history info
./fantasy-extractor history info --league-id 123456
```

### Draft Room (Auction History + Keepers)
```bash
./fantasy-extractor drafts sync                      # ESPN drafts + rosters 2018..now -> DynamoDB DRAFT#{league_id}
./fantasy-extractor drafts sync --start-year 2026    # refresh one season (e.g. after the championship)
./fantasy-extractor drafts generate [--deploy]       # render drafts.html (+ upload, hub rebuild, invalidation)
# Traded keeper budget / rulings: edit config/keepers.yaml
```

### Annual Recap / Fantasy Wrapped
```bash
# Generate annual recap from DynamoDB (recommended)
./fantasy-extractor annual-recap --source dynamodb --season 2024

# Generate from local JSON files
./fantasy-extractor annual-recap --source local --directory output/enhanced/

# Output is saved to output/html/annual_recap_YYYY.html
```

### Linting & Type Checking
Check the README.md or ask the user for the specific commands to run linting and type checking, then add them to this section.

## Important Implementation Details

### Key Implementation Notes
- **Award Calculation**: Handles tie games correctly, graceful negative case handling, optimal lineup algorithm
- **DynamoDB Upload**: Multi-record strategy (`season_week` + `data_type_id` primary key), float-to-Decimal conversion
- **Team renames**: owners can rename teams mid-season (2026 week 12: team 11 "Topless Fondue" → "Dipperless Fondue"). Per-team aggregations must identify teams by **id** and display the latest name. Name-keying split the team in two and crowned the renamed team Survivor champion a week late. `build_survivor_data()` and the aggregate stage's `_calculate_team_week_by_week`, `_calculate_multi_week_team_performance`, `_calculate_player_season_rollup` and `_calculate_positional_outliers` use `AggregateStage._latest_team_names()` / a matching id→latest-name map. Historical records (matchup history, award entries) intentionally keep the name the team had at the time. Two more places follow the same rule:
  - **Logos for old names:** `_create_team_logo_lookup` adds every name from `season_context.matchup_history`, resolved by team id to the current logo, unless `config/team_logos.yaml` has its own entry for the old name. Tables that keep the old name, such as the Weekly Totals max/min cells, then still show a logo.
  - **Annual recap:** `AnnualRecapGenerator._directory()` builds an id → latest-name/logo map plus a name → id map. The team list, awards, season recap and team stats are keyed by id and labelled with the latest name. Weekly highlights keep the name the team had that week, with its logo resolved by id.
- **400 KB item limit**: the `weekly_report` item holds the whole enhanced JSON, which grows ~10 KB/week (`season_context`). Week 12 of 2026 hit the limit, so `UNSTORED_FIELDS` in `src/pipeline/upload_stage.py` drops `league_history` (~82 KB, already stored under `HISTORY#{league_id}`) from the stored item. Never read `league_history` from a stored weekly item; fetch it via `HistoryUploader.fetch_league_history()`. Before adding new large fields to the enhanced JSON, check the stored size. **Future enhancement**: gzip `data` as a Binary attribute; readers (aggregate `_fetch_historical_data`, annual recap, `scripts/backfill_restyle.py`) must then accept both compressed and legacy items. See README "Item Size Limit".
- **S3 Deploy**: Uploads to `will.moore.fyi` bucket, CloudFront invalidation (dist `E10BJV5LJCPKIE`), standardized naming
- **Multi-Week Aggregation**: `_fetch_historical_data()` queries all previous weeks, creates `season_context` with running totals, performance trends, and weekly statistics
- **League History**: Single-table design using `HISTORY#{league_id}` partition key with `METADATA` and `SEASON#{year}` sort keys for efficient querying

### League History Implementation (`src/extractors/history_extractor.py`, `src/uploaders/history_uploader.py`)

**Purpose**: Extract and store complete league history across multiple seasons for champions tracking and historical analysis.

**Architecture**:
```
ESPN API → HistoryExtractor → JSON File → HistoryUploader → DynamoDB
                              (output/history/)              (fantasy-league-data table)
```

**Data Models** (`src/models/history_models.py`):
- `LeagueHistory`: Top-level container with metadata and seasons list
- `SeasonHistory`: Individual season with standings, champion, runner-up, third place
- `ChampionSummary`: Team record (ID, name, owner, wins, losses, points)
- `TeamSeasonStanding`: Full season record with division info
- `DivisionInfo`: Division metadata and team lists

**DynamoDB Schema** (uses existing `fantasy-league-data` table):
```python
# METADATA Record
PK: "HISTORY#{league_id}"
SK: "METADATA"
Attributes: league_name, total_seasons, year_range, seasons_list[], extracted_at

# SEASON Records (one per year)
PK: "HISTORY#{league_id}"
SK: "SEASON#{year}"
Attributes: year, total_teams, divisions[], final_standings[], champion, runner_up, third_place
```

**Key Features**:
- **Multi-Year Extraction**: Fetches data for year ranges (e.g., 2020-2024) in single operation
- **Team Identity Tracking**: Stores team IDs to track teams across name/owner changes
- **Robust Error Handling**: Continues extraction even if individual seasons fail
- **Decimal Conversion**: Recursively converts floats to Decimal for DynamoDB compatibility
- **Fetch Methods**: `fetch_league_history()` and `fetch_season()` for querying stored data
- **JSON Output**: Timestamped files saved to `output/history/` with sanitized filenames

**CLI Commands** (`src/cli.py` lines 1275-1571):
- `history extract`: Fetch data from ESPN API for specified year range
- `history upload`: Upload JSON file to DynamoDB with validation
- `history sync`: Combined extract + upload operation
- `history info`: Display stored history with champions summary

**Testing** (`tests/test_history_*.py`):
- **52 comprehensive tests** covering all components
- **test_history_models.py**: 15 tests for Pydantic validation and serialization
- **test_history_extractor.py**: 20 tests for ESPN API extraction and JSON saving
- **test_history_uploader.py**: 17 tests for DynamoDB upload and fetch operations
- **Edge cases**: Single-team leagues, missing runner-up, filename sanitization, DynamoDB errors

**Future Integration**:
- Aggregate stage will fetch history during multi-week processing
- Overview page will display champions table with historical records

### HTML Frontend Enhancements (`src/generators/templates/`)
- **Interactive Sortable Tables**: JavaScript-powered column sorting with visual indicators, supports grouped rows (division + logo rows)
- **Division Strength Table**: Inter-division rankings with team logos, ranked by wins/losses/points
- **Weekly Summary Table**: Current week performance with win/loss results and margins vs median score
- **Position Power Rankings**: Blue-to-red heatmap visualization showing team strength by position (QB, RB, WR, TE, K, D/ST)
- **Team Lightbox Modal**: Click team rows/awards/headers to view full season history, weekly results, and stats
- **Multi-Week Rendering**: Weekly Totals table displays all weeks using `all_weeks_stats` array from enhanced JSON
- **Responsive Design**: Mobile-friendly with optimized column widths and modular Jinja2 templates

### Data Flow
1. **Extract** (Stage 1): ESPN API → Raw JSON with team info, matchups, players
2. **Aggregate** (Stage 2): Raw JSON + DynamoDB historical data → Enhanced JSON with computed standings and season context
3. **Upload** (Stage 3): Enhanced JSON → DynamoDB storage
4. **Generate** (Stage 4): Enhanced JSON → HTML reports
5. **Deploy** (Stage 5): HTML → S3 bucket + CloudFront invalidation

### Output Formats
- **Raw JSON** (`output/raw/`): ESPN data with team info, matchups, players, awards, optimal lineups
- **Enhanced JSON** (`output/enhanced/`): Raw data + computed standings + season context (team_standings, weekly_statistics, running_totals, performance_trends, matchup_history, award_summaries, position_stats, is_latest_week flag)
- **Condensed JSON** (`output/condensed/`): Simplified format for external systems with essential fields only (team standings, matchups with 3 winner types, awards, players)
- **HTML Files** (`output/html/`): Mobile-friendly reports with sortable tables, team standings, division strength, weekly summaries, interactive lightbox modals
- **Overview Page** (`index.html`): Season overview with league standings, Weekly Totals table with clickable week links, deployed only for latest completed week
- **Pipeline Logs** (`output/logs/`): Execution tracking, timing, errors, metadata

## Debugging & Troubleshooting

### Common Issues
- **ESPN Authentication**: Cookies in `config/secrets.yaml` expire periodically and need refreshing
- **AWS Resources**: Stages 3 and 5 require DynamoDB table `fantasy-league-data` and S3 bucket `will.moore.fyi`
- **Pipeline Dependencies**: Each stage requires output from previous stage; use `--verbose` and check `output/logs/`
- **Testing Without AWS**: Use `--dry-run` flag to test pipeline workflow without making AWS calls

### Testing
- **335 total tests** covering data models, award calculations, pipeline stages, HTML generation, frontend features, league history, annual recap, playoff view, and position power rankings
- **Key areas**: DynamoDB integration, multi-week aggregation, template rendering, condensed JSON, interactive tables, overview page generation, league history extraction and storage, playoff detection, annual recap generation, position stats calculation
- **Playoff View Tests** (`tests/test_playoff_view.py`): 8 tests covering playoff detection, bracket categorization, and matchup filtering
- **Annual Recap Tests** (`tests/test_annual_recap_generator.py`): 8 integration tests covering full pipeline, data aggregation, and edge cases
- **Overview Page Tests** (`tests/test_overview_page.py`): 6 tests covering page generation, conditional logic, week links, and deploy stage integration
- **League History Tests** (`tests/test_history_*.py`): 52 tests covering models, extraction, and DynamoDB upload
  - `test_history_models.py`: 15 tests for Pydantic validation and serialization
  - `test_history_extractor.py`: 20 tests for ESPN API extraction and JSON saving
  - `test_history_uploader.py`: 17 tests for DynamoDB upload and fetch operations
- **Position Power Rankings Tests** (`tests/test_position_power_rankings.py`): 12 tests covering:
  - Position stats calculation in aggregate stage
  - Heatmap color generation (blue-white-red gradient)
  - Text color contrast calculation
  - Weekly and season rankings data preparation
  - League share percentage calculations
- **Test isolation**: tests must never touch the repo's real `output/` tree. `clean` and the aggregate stage resolve relative `output/...` paths, so tests `contextlib.chdir()` into a temp dir (patching `Path.cwd` does NOT redirect relative paths — it previously let `test_clean_command.py` delete live reports) and pass an explicit temp `output_dir`; the aggregate stage writes condensed JSON to a sibling `condensed/` of its `output_dir`.
- **Edge cases**: Tie games, zero scores, missing data, malformed structures, single-team leagues, filename sanitization, playoff week detection
- **Mock ESPN Client**: Avoids external dependencies in tests

## File Structure
```
├── src/
│   ├── fantasy_extractor.py     # Main orchestrator class
│   ├── models/
│   │   ├── data_models.py       # Pydantic data models for weekly reports
│   │   └── history_models.py    # Pydantic data models for league history
│   ├── extractors/
│   │   ├── history_extractor.py # ESPN API history extraction
│   │   └── ...                  # Other extractors
│   ├── uploaders/
│   │   └── history_uploader.py  # DynamoDB history upload
│   ├── pipeline/                # 5-stage data pipeline
│   │   ├── __init__.py          # Clean public API exports
│   │   ├── orchestrator.py      # Pipeline coordination and management
│   │   ├── base.py              # Abstract PipelineStage base class
│   │   ├── extract_stage.py     # Stage 1: ESPN data extraction
│   │   ├── upload_stage.py      # Stage 2: DynamoDB upload
│   │   ├── aggregate_stage.py   # Stage 3: Data aggregation + playoff context
│   │   ├── generate_stage.py    # Stage 4: HTML generation
│   │   └── deploy_stage.py      # Stage 5: S3 deployment
│   ├── generators/              # HTML generation and templates
│   │   ├── templated_html_generator.py  # Weekly report generator with playoff detection
│   │   ├── annual_recap_generator.py    # Fantasy Wrapped/annual recap generator
│   │   └── templates/
│   │       ├── main.html                # Regular season weekly report template
│   │       ├── playoff_main.html        # Playoff week template
│   │       ├── playoff_bracket.html     # March Madness bracket visualization
│   │       ├── playoff_styles.css       # Playoff-specific CSS
│   │       ├── consolation_results.html # Consolation bracket table
│   │       ├── position_power_rankings.html # Position strength heatmap tables
│   │       └── annual-recap-template.html # Fantasy Wrapped template
│   └── utils/                   # Config, ESPN client, date utilities
├── tests/
│   ├── test_data_models.py      # Model validation tests
│   ├── test_award_calculations.py # Award calculation negative case tests
│   ├── test_playoff_view.py     # Playoff detection and bracket tests (8 tests)
│   ├── test_annual_recap_generator.py # Annual recap integration tests (8 tests)
│   ├── test_history_models.py   # History data model tests (15 tests)
│   ├── test_history_extractor.py # History extraction tests (20 tests)
│   ├── test_history_uploader.py # History DynamoDB upload tests (17 tests)
│   ├── test_aggregate_stage.py  # Multi-week aggregation and running totals tests (31 tests)
│   ├── test_aggregate_stage_condensed.py # Condensed JSON generation tests (8 tests)
│   ├── test_templated_html_generator_running_totals.py # HTML generator running totals tests (10 tests)
│   ├── test_templated_html_generator_weekly_summary.py # HTML generator weekly summary tests (8 tests)
│   ├── test_templated_html_generator_multiweek.py # Multi-week HTML generator tests (11 tests)
│   ├── test_position_power_rankings.py # Position stats and heatmap tests (12 tests)
│   ├── test_generate_stage.py   # HTML generation stage tests (15 tests)
│   ├── test_upload_stage.py     # DynamoDB upload stage tests (10 tests)
│   ├── test_deploy_stage.py     # S3 deployment stage tests (10 tests)
│   ├── test_team_logo_extraction.py # Logo extraction tests
│   └── test_clean_command.py    # CLI clean command tests
├── config/
│   ├── config.yaml              # Main configuration
│   └── secrets.yaml             # ESPN authentication (git-ignored)
├── output/                      # Generated reports and pipeline data
│   ├── raw/                     # Stage 1: Raw ESPN JSON data
│   ├── enhanced/                # Stage 3: Enhanced JSON with season context
│   ├── condensed/               # Stage 3: Condensed JSON for limited context systems
│   ├── html/                    # Stage 4: Generated HTML files
│   ├── history/                 # League history JSON files
│   ├── newsletters/             # Stage 6: Generated roast newsletter HTML emails
│   └── logs/                    # Pipeline execution logs
├── test_history_extraction.py   # Standalone history extraction test script (135 lines)
├── HISTORY_TESTING_GUIDE.md     # League history testing documentation
├── PIPELINE_PLAN.md             # Pipeline architecture documentation
└── fantasy-extractor            # CLI executable
```

## ChatGPT Integration
The `chatgpt_prompt.txt` file contains the prompt template for generating humorous weekly summaries. Key requirements:
- Mitch Hedberg + Norm MacDonald comedy style
- Division standings analysis
- All 11 award categories with descriptions
- Narrative matchup summaries with projections vs reality
- League contender forecasting

## Historical Standings Accuracy

### Problem Solved: ESPN Standings Inaccuracy
Previously, the application used ESPN's current season standings, causing **major issues with historical reporting**:
- **Week 5 reports showed Week 10+ records**: ESPN always returns current season totals
- **Impossible historical analysis**: Past reports constantly changed as season progressed
- **Inaccurate rankings**: Team positions reflected full season, not performance through specific week
- **Data integrity issues**: Historical reports became unreliable over time

### Solution: Computed Historical Standings Architecture
**Stage 2 (Aggregate)** now implements accurate historical standings calculation:

#### Ranking Algorithm
Teams ranked by precise criteria in order:
1. **Wins** (most wins = higher rank)
2. **Losses** (fewer losses = higher rank)
3. **Head-to-head** among the teams tied on record (best win % in games between them, ties count half). This matches the league's ESPN setting `H2H_RECORD`. The step is skipped for a tied group if any team in it never played the others.
4. **Points For** (more points scored = higher rank)
5. **Points Against** (fewer points allowed = higher rank)

`_rank_teams_by_performance()` applies this to both overall and division ranks. The head-to-head ledger is built in `_calculate_team_standings()` and kept out of the stored standings. Before December 2026 the ranking skipped step 3, so tied teams were ordered by points for and differed from ESPN; reports for past weeks keep that ordering unless re-aggregated.

#### Implementation Details
- **Matchup-Based Calculation**: All wins/losses/points derived from actual game results stored in DynamoDB
- **Week-Specific Accuracy**: Week 5 reports show exactly what standings were after Week 5 games
- **Historical Consistency**: Past reports remain accurate and never change
- **Cross-Week Analytics**: Track standings progression throughout entire season
- **Data Integrity**: Enhanced JSON includes both current week data and computed season context

#### Benefits Achieved
✅ **Historical Accuracy**: Any week report shows correct standings for that point in season
✅ **Season Progression Analysis**: Track how teams performed week-by-week throughout season
✅ **Data Reliability**: Reports remain consistent and don't change as season progresses
✅ **Enhanced Analytics**: Season context enables cross-week trend analysis and standing progression
✅ **Flexible Reporting**: Generate accurate historical reports for any past week

## Recent Changes & Fixes

### Draft Room: Auction History + Keepers (December 2026 - Latest)
- **Page**: `duke-football-invitational/drafts.html` (`drafts_s3_key()` / `drafts_public_url()` in `src/utils/urls.py`). A hub nav card links to it, shown only when `drafts_url` is set. The page has two tabs, Draft Results and Keepers, plus hash deep links (`#keepers/2027/teams`, `#results/2025/nominations`). It renders through the base env and `styles.css`, like hub and survivor.
  - Draft Results: views by team and nomination & purchase.
  - Keepers: past seasons and the next-season forecast with a client-side keeper/budget planner.
  - Every season is pre-rendered, so the raw HTML is about 2 MB, about 170 KB gzipped (CloudFront compresses HTML). `_collapse_whitespace` drops template indentation.
- **Source of truth is ESPN, not the commissioner's keeper spreadsheet.** The sheet had errors: it treated a keeper as year 1 whenever his prior-year price was blank, so Drake Maye and Drake London were undercharged in 2026 ($13 vs $18, $30 vs $45). The sheet also misspelled names. Key everything on ESPN player id.
  - ESPN `mDraftDetail` has full auction drafts for 2018–2026, including `overallPickNumber`, `keeper` and `nominatingTeamId`.
  - Picks are read from the raw payload (`build_draft_picks` in `src/extractors/draft_extractor.py`), because `espn_api`'s `BasePick` drops pick order and maps a keeper's nominator 0 to `None`.
  - Roster `acquisitionType` (DRAFT/ADD/TRADE) tells a free-agent pickup apart from a drafted or traded player.
- **Keeper engine** (`src/keepers/engine.py`, pure functions):
  - Cost for S+1 = price **paid** in S + `increment(keeper_year)`, where `increments` = 5/10/20/40, doubling after year 4. Free agents (ADD) cost $10 at keeper year 1. TRADE with no season-S pick is also $10 K1, flagged `inferred`.
  - `keeper_year` counts consecutive keeps, reset when a player wasn't kept or ended the prior season as ADD.
  - Paid-vs-rules gaps surface as `prior_rules_cost` (⚠ on the page). History is never rewritten.
  - Validated against ESPN: every 2023–2025 keeper price matches, and 2026 differs only for Maye and London. 2019–2022 show a handful of ⚠ (older rulings).
- **Config**: `config/keepers.yaml` holds `rules`, a `budget_trades` ledger (`season`, `to_team_id`, `from_team_id`, `amount`, `note`) and `overrides`. It is resolved from the project root.
  - Budget = `200 − max(0, keepers − received) − sent`.
  - 2027 entries: Darnold → Moore's Law $20 (Daniels/Dobbins), Auckland → Moore's Law $15 (Pickens/Washington), Williams → O'ahu $15 (Saquon/Watson).
  - `team_successions`: a new owner taking over a team slot mid-season. ESPN only reports the current name and owner, so the page shows the predecessor for that season's draft and earlier keeper views. Team 11 is Topless Fondue (Mark Conway) until 2026 week 12, then Dipperless Fondue (Matthew Brooks). The two are linked for history (Title Chase, logos) through the `team_logos.yaml` alias, but they are distinct owners.
- **Storage**: `PK DRAFT#{league_id}` / `SK SEASON#{year}`, written by `DraftUploader` (`src/uploaders/draft_uploader.py`), about 80 KB per item.
  - `drafts sync` writes teams, picks, `final_rosters` and `rosters_as_of_week` (None = final).
  - Re-sync after the championship so the final rosters are stored. Keeper eligibility uses rosters after the championship.
- **Weekly forecast rosters**: the extract stage adds `keeper_roster` (current rosters plus acquisition type) to the raw report. The aggregate stage **lifts it to a top-level enhanced key** (`UNSTORED_FIELDS` only strips top-level keys), and `UNSTORED_FIELDS` excludes it from the stored weekly item.
- **Deploy**: `_generate_and_upload_hub` builds `drafts.html` (`_generate_and_upload_drafts`) **before** rendering the hub, and adds `drafts_s3_key` to the invalidation. The drafts page is best-effort, and it is skipped when no draft seasons are stored.
  - Off-season: `drafts generate --deploy` rebuilds drafts + hub + survivor from the newest `is_latest_week` enhanced JSON and invalidates them.
- **Team identity**: teams are labelled with their name in that season. Colour and logo come from the team's latest name through `config/team_logos.yaml`, which now has the Dipperless Fondue entry and alias.
- **Tests**: `tests/test_keeper_engine.py` (rules, chain resets, trades, overrides, budgets, Maye/London) and `tests/test_draft_room.py` (raw pick parsing, item size under 350 KB, Decimal round-trip, page structure, hub card, aggregate lift + unstored strip, deploy ordering).

### Season-Scoped Themes + 2026 Weekly Report Redesign (October 2026)
- **Purpose**: Restyle 2026+ weekly reports for density (less scrolling) without changing how any earlier season's pages look when re-rendered.
- **Theme selection**: `theme_for_season(season, page)` in `src/generators/templated_html_generator.py` picks a directory under `src/generators/templates/themes/` whose files override same-named base templates (Jinja `ChoiceLoader`, theme first). `_env_for(theme)` caches one environment per theme; `self.env` is the unthemed base (hub, survivor).
  - Season < 2026, any page → `themes/legacy/` (frozen `styles.css` / `playoff_styles.css` from before the Sept 2026 refresh, `9896a96^` — matches the deployed 2025 pages)
  - Season ≥ 2026, weekly + playoff reports → `themes/2026/`
  - Season ≥ 2026, overview → base templates (deliberately unchanged)
- **2026 theme** (`themes/2026/`): `main.html` reorders into collapsible `<details class="report-section">` panels — Week Results, Weekly Awards, Box Scores open; Season Stats folded at the bottom. `team_cell.html` macro (team-colour swatch + 32px logo + name) replaces the 90px background-logo cells in standings/summary/lineup/SoS/weekly-totals tables. `team_player_table.html` shows starters, only the bench players in the optimal lineup, optimal total, points/starter accuracy bars, and the rest of the bench in a collapsed `<details>`. `week_scoreboard.html` puts the Week Scoreboard beside a "Teams that would have won…" table (`_prepare_would_have_won`: losers whose optimal lineup beat the opponent's actual score) and a server-rendered SVG Max/Median/Min trend chart with hover tooltips (`_prepare_score_trend_chart` pre-computes geometry; colours are categorical slots 1–3, validated). Styles live in `themes/2026/theme.css` (layered on the base `styles.css`; `playoff_main.html` includes it with `ignore missing`).
- **Restyling past weeks** (no re-extract/re-aggregate): `python scripts/backfill_restyle.py --season 2026 --weeks 1-4 [--check-only] [--profile P]` reads each week's stored enhanced JSON from DynamoDB (read-only `get_item`, Decimals restored), validates it, and re-renders HTML into `output/backfill/`. Deploy each file **HTML-only** with `./fantasy-extractor pipeline deploy <file>` — never pass the enhanced JSON to the deploy stage for a past week, since every stored week has `is_latest_week = True` and would overwrite the season overview/hub/survivor pages with stale data. `pipeline deploy` takes the S3 year from the filename's date stamp, so only deploy files rendered in the season's own calendar year.
- **Rules**: never edit `themes/legacy/`; put 2026-only changes in `themes/2026/` so the base templates (2026 overview) stay put. Mobile CSS hides box-score column 1, so full-width box-score rows keep an empty leading `<td>`.
- **Testing**: `tests/test_report_layout.py` (theme mapping + resolution, box-score filtering/perfect-lineup/mobile row structure, team cell, section order, would-have-won selection, trend chart geometry/label spacing).

### Roast Newsletter Generation — Stage 6 (September 2026 - Latest)
- **Purpose**: Generate the humorous weekly recap email (previously hand-made in a commercial chat tool) inside the pipeline, via Amazon Bedrock, grounded in the condensed JSON.
- **Stage**: `src/pipeline/newsletter_stage.py` — `NewsletterStage(PipelineStage)`. Input is the condensed JSON (from the aggregate stage's `condensed_file` metadata key). Output is a Gmail-pasteable HTML email in `output/newsletters/`.
- **Model**: Configurable Bedrock model via the Converse API; default `mistral.mistral-large-3-675b-instruct` (chosen via a tone/grounding spike — it delivered the NSFW roast tone and accurate grounding where Llama 4 was too flat and xAI Grok was AccessDenied for the account). All frontier text models on this account serve via inference profiles (`us.*` / `global.*` prefixes).
- **Multi-call generation**: One Converse call per section, then fragments are assembled into one HTML document. A single call could not hold the full verbose newsletter (it truncated at `max_tokens`), and multi-call honors the prompt's "write in phases" instruction. `stop_reason == "max_tokens"` is a **hard failure** per section.
- **Section restructure (v2)**: the newsletter is now 5 sections in this order — Overview → Matchups → Awards → Standings & divisional analysis → Final Recap. Standings analysis was split out of the old Section-1 summary into its own section.
- **Per-section tailored data slice**: `_section_payload(key, condensed)` in `newsletter_stage.py` hands each section ONLY the slice of the condensed JSON it needs (via `pick()`, `.get()`-guarded so older condensed files degrade gracefully) instead of the same full condensed blob to every section. This fixes the overlap where the standings section rehashed the matchups section. E.g. the standings section gets `team_standings`/`position_strength`/`standings_insights`/`team_week_by_week` but NOT the current-week `matchups`; the matchups section gets only `matchups`.
- **Output handling**: `_extract_fragment()` strips markdown code fences, prose preamble/postamble (slices first `<` to last `>`), and parses the `SUBJECT:` line the intro section emits.
- **Prompts**: Versioned in `prompts/newsletter/` — `system_v{ver}.md` (persona + roast contract + grounding rule + Gmail-safe inline-HTML rule) and `task_v{ver}.md` (the per-section task). Bumped to **v2** (`system_v2.md`/`task_v2.md`) for the 5-section restructure, then to **v3** (current default) for Overview grounding; v1/v2 are retained for audit reproducibility. The intro is described by *shape*, not a copyable example, and no real comedians are named in the output (avoids every edition opening identically).
- **Overview grounding (v3)**: the Overview previously received only division-leader names, so the model invented its storylines (wrong scores, a winner described as having "nearly won", a 2-2 team called "undefeated"). It now receives `week_results` (per-team nested `home`/`away` objects with score/projected/optimal/record — nested so the model can't attach one team's score to its opponent), division leaders with records, and deterministic `week_highlights` (`_week_highlights()`: high/low/average score, `lost_but_optimal_lineup_would_have_won`, `lost_despite_being_projected_to_win`, `undefeated_teams`, `winless_teams` — each list exhaustive). The recap gets a pre-computed `week_score_summary` so it never does its own averaging. Prompt examples use `[PLACEHOLDER]` teams/scores instead of real ones (the model was copying the injury example's "Sam Darnold 0.53 points" verbatim). Rule of thumb: **any fact a section's prompt asks for must be in that section's payload, pre-computed when it requires arithmetic or comparison.**
- **Award & lineup grounding (v3)**: player awards (`mvp`/`mwp`/`mup`/`mdp`) are annotated in the Awards payload with the winner's `lineup_status` (STARTER/BENCH), `roster_slot`, `projected_score`, `injury_status` (`_annotate_player_awards`) — the model had described the MVP as benched. The condensed JSON now keeps each player's `should_have_started` (from the extractor's optimal-lineup calc) and adds a per-team `lineup_review` (`AggregateStage._lineup_review`: `should_have_started` = benched players in the optimal lineup, `should_have_sat` = starters not in it, `points_left_on_bench`); lineup awards (`ssl`/`ifm`/`accidental_genius`/`mccollapse`) carry their team's review (`_annotate_lineup_awards`). The prompt restricts lineup-mistake claims to `lineup_review` — any other benched player was correctly benched. Condensed files built before this change lack `lineup_review`; rebuild them from the enhanced JSON (`_create_condensed_data`).
- **Season-anchored data (aggregate stage → condensed JSON)**: the aggregate stage now computes and threads season-anchored fields into the condensed JSON to ground the standings section: `player_id` on each condensed player; a per-`(team_id, player_id)` season starter-points roll-up (`_calculate_player_season_rollup`); per-team `team_week_by_week` (opponent/result/actual scores, `_calculate_team_week_by_week`); and pre-summarized `standings_insights` (`_calculate_standings_insights`) — draft steals/busts, season top scorers (league-wide + per-team leader), and positional over/under-performers. The positional-outlier metric is the mean over a player's started weeks of `(actual − position_median)/position_median`, excluding weeks where the position median is <= 0, with a minimum of 3 qualifying starts. The full `draft_board` is intentionally NOT emitted into the condensed JSON (no section consumes it; `standings_insights` captures its value), but it REMAINS in the enhanced JSON / `current_week` so the insights computation can still derive the draft extremes from it.
- **Insights accuracy caveat**: draft/league-wide insights are only fully accurate once ALL season weeks carry `player_id`. Weeks extracted before this change lack it and fall back to name-keying, which can fragment a player's season totals across name variants. Re-extract prior weeks for full accuracy, or accept partial insights during the transition.
- **Final regular-season week edition (v4, December 2026)**: when the condensed JSON has `playoff_race`/`playoff_preview` and the prompt has a `## Playoff Race` section (v4+, now the default), `_sections_for()` swaps in `PLAYOFF_PREVIEW_SECTIONS`: Overview → Playoff Race → Playoff Preview → Awards → Final recap. That week there are no Matchup summaries and no Standings section, so no draft analysis either, and the prompt bans draft/keeper/next-season talk.
  - The Playoff Race section gets full box scores (auction prices stripped) for only the playoff-impacting games (`playoff_race.deciding_games`).
  - The Overview and Recap game lists are filtered to those games; the Recap's league-wide score summary still uses every game. The Overview and Recap also get the locked seeds as `playoff_field`.
  - **Data**: `AggregateStage._calculate_playoff_race()` recomputes the standings entering the final week, which are the seeds going in (league seeding is `H2H_RECORD` with no division-winner priority). It compares them with the final seeds: tier (bye/playoffs/out), `in_the_hunt` (within one win of the line), `outcome` (seized / blew_it / backed_in / held / missed_chance / won_but_not_enough / already_eliminated), a code-written plain-English `summary` per team, `deciding_games` with `consequences`, and `shame_candidates`. The model misread the raw tier fields, so the prompt makes `summary` the authority on stakes.
  - `_build_playoff_preview()` builds byes and quarterfinal profiles: points per game, PF/PA, high/low, last three results, top scorer, season series, and the waiting semifinal opponent.
  - `playoff_race` is a **top-level** enhanced key in `UNSTORED_FIELDS` (kept out of the 400 KB item); `playoff_preview` is built in `_create_condensed_data`.
  - Even with all this grounding, the temperature-0.9 model still slips (wrong lineup culprit, miscounted byes), so review the preview-week edition before `newsletter-upload`.
- **Playoff-week edition (v5, December 2026)**: in a playoff week the condensed JSON carries `playoff_week` and the prompt has a `## Playoff Games` section (v5+, now the default), so `_sections_for()` uses `PLAYOFF_WEEK_SECTIONS`: Overview → Playoff Games → Consolation Ladder → Awards → Look Ahead → Final recap. There is no Standings section; `consolation` and `playoff_lookahead` are dropped when there are no consolation games / no next round (championship week).
  - **Data**: `AggregateStage._build_playoff_week()` (called from `_create_condensed_data`) reads `playoff_context`: `round`, `seeds`, `championship_games` (winner/loser/margin plus a code-written `consequence`: who advances against whom, who is eliminated), `eliminated_this_week`, `still_alive_for_title`, first-round byes, `consolation_games` with `stakes`, `next_round` (team profiles via `_playoff_team_profile`, season series), and `champion`/`runner_up` in the championship week.
  - **Home-field bonus**: in the playoffs ESPN adds 3 points to the home (higher-seed) team, so its score exceeds its starters' total. The condensed home team gets `home_field_bonus`, and each playoff game gets `decided_by_home_field_bonus` (2026 quarterfinal: Williams beat Bad JuJu 143.02–142.24 only because of it).
  - **Payloads**: `_playoff_week_payload()` sends the title games (full box scores, auction prices stripped) to Playoff Games and the rest to Consolation Ladder, and keeps standings, division leaders and draft insights out of every section. The prompt bans playoff-race, draft and keeper talk in playoff weeks.
  - Condensed files built before this change lack `playoff_week`; rebuild them from the enhanced JSON (`_create_condensed_data`). Review before `newsletter-upload`: the model still invents the odd stat.
- **Grounding**: Trust-the-prompt for v1 ("invent nothing" + `temperature` 0.9); no separate validation pass.
- **S3 deploy**: after generating the HTML locally, the stage uploads it to S3 at `duke-football-invitational/weekly-reports/newsletters/newsletter_{season}_week_{week}.html` (see `src/utils/urls.py`) and invalidates that key on CloudFront. The upload is **non-blocking** — a failed upload leaves the audit row as `not_sent`; a failed CloudFront invalidation does not undo the successful upload.
- **Composable methods**: `execute()` is split into reusable steps so generation and deploy can run independently — `_load_condensed()` (read + validate the condensed JSON), `_generate(condensed, prompt_version, output_dir)` (the Bedrock per-section loop + assemble + normalize + write the local file — LOCAL-ONLY, no S3/audit), and `_upload(html, season, week)` (S3 deploy + CloudFront invalidation, returns `{delivery_result, public_url, s3_key}`). `execute()` composes generate → upload → `_write_audit`; the full `pipeline run` / `pipeline newsletter` behavior (generate + deploy + `deployed` audit) is unchanged.
- **Review loop (regenerate → review → upload)**: two CLI commands let you iterate on the copy without re-running ESPN extraction or spamming audit rows:
  - `pipeline newsletter-regenerate [CONDENSED_FILE] [--prompt-version vN] [--dry-run] [-v]` — runs GENERATION ONLY via `_generate` and writes a local HTML file to `output/newsletters/`. Does NOT upload to S3, invalidate CloudFront, or write a DynamoDB audit row. `CONDENSED_FILE` defaults to the most recent `output/condensed/*.json` by mtime. `--dry-run` skips the Bedrock call and just reports the resolved week/season/prompt.
  - `pipeline newsletter-upload [HTML_FILE] [--season YEAR] [--dry-run] [-v]` — reads a reviewed HTML file, uploads via `_upload`, and writes a fresh audit row via `_write_audit` (records `delivery_result = deployed` on a successful upload, else `not_sent`; `output_html_ref` = public URL when deployed, else the local path). `HTML_FILE` defaults to the most recent `output/newsletters/*.html` by mtime; the `week` is parsed from the filename (`newsletter_week_{week}_*.html`). `season` resolves in order: `--season` if given, else it is inferred from the matching condensed file (newest `output/condensed/condensed_week_{week}_*.json`, its top-level `season`), else it falls back to the current year (`datetime.now().year`) with a WARNING — **pass `--season` when uploading a past-season newsletter**. The resolved season and its source are always echoed (in `--dry-run` too). Since this command only re-deploys a pre-generated artifact, the audit row's generation-specific fields (prompt hash, condensed refs, token counts, subject, sections) are left empty. `--dry-run` makes NO AWS calls and prints the resolved file, S3 key, bucket, season/week, and public URL.
- **Static preamble**: a non-AI HTML preamble is prepended to the assembled newsletter with links back to the weekly report page and the Survivor pool page (`_preamble()` in `newsletter_stage.py`, URLs from `src/utils/urls.py`).
- **Audit trail** (DynamoDB, shared `fantasy-league-data-prod` table): `PK = NEWSLETTER#{league_id}`, `SK = SEASON#{year}#WEEK#{week}#{iso_timestamp}`. Records model, prompt version + content hash, condensed input ref + hash, token counts, subject, an ordered `sections` field (the section keys generated, in order), `output_html_ref` (the public URL when `delivery_result == deployed`, else the local path), a `local_html_ref` (always the local copy), and `delivery_result` (`deployed` on successful S3 upload, else `not_sent`; no SES send yet).
- **Config**: `NewsletterConfig` in `src/utils/config.py`, block at `pipeline.newsletter` in `config/config.yaml` (`bedrock_model_id`, `region`, `temperature`, `max_tokens` (8000/section), `prompt_version`, `output_dir`). S3 upload + CloudFront invalidation use the `AWSConfig` fields `s3_bucket` (default `will.moore.fyi`) and `cloudfront_distribution_id` (default `E10BJV5LJCPKIE`).
- **Season source of truth**: `season` is threaded into the condensed JSON (from `metadata.season`) and is the single source the newsletter/deploy stages key on. NOTE: condensed JSON files generated before this change lack `season` and must be regenerated (re-run the aggregate stage) before `pipeline newsletter` will run on them.
- **Weekly-report banner**: the weekly report page shows a self-healing "Read the Weekly Roast" banner, hidden by default and revealed only after a client-side HEAD check confirms the newsletter object exists (see `src/generators/templates/header.html`).
- **Orchestrator**: registered in `_initialize_stages()`; runs automatically after deploy in `run_full_pipeline` (default `generate_newsletter=True`), non-blocking on failure; `_get_overall_status()` excludes the optional `newsletter` stage from the failed-stage check.
- **CLI**: `pipeline newsletter <condensed.json> [--prompt-version v1] [--dry-run]` (full generate + deploy + audit); the review-loop commands `pipeline newsletter-regenerate` and `pipeline newsletter-upload` (see the Review loop bullet above); `pipeline run` opt-out flag `--no-newsletter`.
- **Delivery**: the newsletter is deployed to S3/CloudFront (linked from the weekly report banner) and also kept locally for copy-paste into email. SES send and an optional stat-validation pass are deferred.
- **Testing**: `tests/test_newsletter_stage.py` (mocked Bedrock client — key validation, dry-run, fragment extraction, per-section payload isolation, full multi-call assembly + audit shape, non-blocking S3 failure, and `max_tokens` hard failure) plus `tests/test_newsletter_review_commands.py` (9 CliRunner tests for the review loop — regenerate is local-only with no S3/CloudFront/DynamoDB calls, honors an explicit vs. latest condensed file, dry-run makes no Bedrock call; upload resolves the latest HTML by mtime, parses the week, uploads to the computed key + invalidates + audits `deployed`, respects `--season` and defaults to the current year, and dry-run makes no AWS calls).

### Position Power Rankings (December 2025)
- **Purpose**: Visualize team strength across NFL positions (QB, RB, WR, TE, K, D/ST) using heatmap coloring
- **Data Calculation**: Aggregate stage calculates position stats from starter data, comparing each player to league median
- **Three Metrics Displayed**:
  1. **Strength vs. Median**: Sum of (each player's score - median) per position
  2. **Overall Strength**: Total points scored at each position
  3. **League Share**: Percentage of league-wide points per position (season only)

#### Aggregate Stage (`src/pipeline/aggregate_stage.py`)
- `POSITION_GROUPS` constant maps positions: QB, RB (includes FB), WR, TE, K (includes PK), D/ST (includes DEF, DST)
- `_get_position_group()`: Maps player position to group
- `_calculate_position_stats()`: Calculates weekly and seasonal position statistics
- FLEX handling: Players in FLEX slots attributed to their actual NFL position
- Output stored in `season_context.position_stats` with `weekly_stats` and `season_totals`

#### HTML Generator (`src/generators/templated_html_generator.py`)
- `_calculate_heatmap_color()`: Blue-white-red gradient (blue = below median, white = neutral, red = above median)
- `_calculate_heatmap_text_color()`: Contrast-aware text color for readability
- `_prepare_position_rankings()`: Prepares weekly position data with colors
- `_prepare_season_position_rankings()`: Prepares season totals data
- `_prepare_season_strength_percentages()`: Calculates league share percentages

#### Templates
- `position_power_rankings.html`: New template with three tables (weekly strength, season strength, league share)
- `weekly_stats.html`: Updated to include position power rankings between Weekly Summary and Awards sections
- `styles.css`: Added ~220 lines for heatmap cells, power rankings table, legend, and responsive design

#### Data Structure
```python
{
    "position_stats": {
        "weekly_stats": {
            "1": {  # week number
                "medians": {"QB": 20.0, "RB": 12.5, ...},
                "league_totals": {"QB": {"total_points": 240.0, "total_starters": 12}, ...},
                "team_stats": {
                    "1": {  # team_id
                        "team_name": "Team A",
                        "positions": {
                            "QB": {"points": 24.5, "starters": 1, "vs_median": 4.5},
                            ...
                        }
                    }
                }
            }
        },
        "season_totals": {
            "team_totals": {...},
            "league_totals": {...}
        }
    }
}
```

### Playoff View (December 2025)
- **Automatic Playoff Detection**: System automatically detects playoff weeks (week > regular_season_weeks from ESPN API)
- **March Madness Bracket**: Visual tournament bracket showing all playoff rounds with team logos and team-specific colors
- **Bracket Structure** (6-team playoff):
  - Quarterfinals: #3 vs #6, #4 vs #5
  - Semifinals: #2 vs QF1 winner, #1 vs QF2 winner (bye teams)
  - Championship: SF winners
- **Visual Features**: Team logos (55x55px), team theme colors as backgrounds, winner highlighting with green glow and checkmark, champion crown emoji
- **Consolation Bracket**: Minimal table display for seeds 7-12
- **Templates**: `playoff_main.html`, `playoff_bracket.html`, `consolation_results.html`, `playoff_styles.css`
- **Data**: `playoff_context` added to `season_context` in enhanced JSON with `bracket_structure`, `championship_bracket`, `consolation_bracket`
- **Testing**: 8 tests in `tests/test_playoff_view.py` covering detection, categorization, and filtering
- **Playoff preview (December 2026)**: the final regular-season week (`week == regular_season_weeks`) gets a "Playoff Picture" section at the top of the 2026 weekly report: the seeded bracket plus byes and quarterfinal pairings. The aggregate stage sets `playoff_context.is_preview_week`; `_is_playoff_preview_week()` in the generator falls back to the week number for older enhanced JSON and skips the preview unless all playoff seeds are present. `_build_bracket_structure` only counts the **current** week's games once the playoffs have started. Before that fix, a regular-season game between seeds 3 and 6 (or 4 and 5, 1 and 4, ...) in the final week would have shown as a completed playoff game.
- **2026 playoff theme**: `themes/2026/` overrides `playoff_main.html` (collapsible sections: bracket, playoff box scores, consolation ladder, then week results/awards/season stats folded), `playoff_bracket_svg.html` (dashed "TBD" boxes instead of `#None`, long names step down a font size instead of truncating, record on the seed line, trophy/crown beside the seed) and `consolation_results.html` (same name sizing). The base/legacy playoff templates are unchanged, so 2025 pages re-render as before. Weekly awards on playoff pages still count every game, including consolation games.
- **Tests**: `tests/test_playoff_preview.py` (preview flag, regular-season games kept out of the bracket, preview detection incl. legacy fallback, TBD/name rendering, theme overrides, section order)

### Annual Recap / Fantasy Wrapped (December 2025)
- **Purpose**: Generate end-of-season recap page ("Fantasy Wrapped") with animated visualizations and comprehensive statistics
- **CLI Command**: `./fantasy-extractor annual-recap --source dynamodb --season 2024`
- **Data Source**: Fetches all weekly reports from DynamoDB for the specified season

#### Generator (`src/generators/annual_recap_generator.py`)
- `_aggregate_team_data()`: Builds week-by-week standings progression for horse-race animation
- `_aggregate_awards_data()`: Compiles season-long award tallies per team
- `_aggregate_weekly_highlights()`: Extracts weekly high/low scorers and matchup results
- `_aggregate_season_recap()`: Calculates season awards (Luckiest Team, Heartbreaking Loser, etc.)
- `_aggregate_team_stats()`: Per-team statistics including player performance

#### Template (`src/generators/templates/annual-recap-template.html`)
Five animated slides with auto-progression:
1. **Horse-Race Leaderboard**: Animated week-by-week standings progression with team logos and colors
2. **Awards Recap**: Season-long award winners with expandable team cards
3. **Weekly Highlights**: Week-by-week scores, winners, and notable performances
4. **Season Recap**: Overall season awards with Pythagorean wins calculation
5. **Team Stats**: Per-team detailed statistics in horizontal scroll cards

#### Season Recap Awards
- **Weekly High Scorer Champion**: Team with most weekly high scores
- **Weekly Low Scorer Champion**: Team with most weekly low scores
- **Luckiest Team**: Top-half finisher with lowest average margin of victory
- **Heartbreaking Loser**: Bottom-half finisher with lowest average margin of loss

#### Team Stats (per team)
- **MVP**: Highest scoring starter (cumulative)
- **Lowest Scoring Starter**: Lowest average points for starters with >1 start
- **Most Disrespected**: Highest cumulative bench points over season
- **Best Win**: Highest scoring win with opponent and score
- **Worst Loss**: Lowest scoring loss with opponent and score

#### Design Features
- **Championship Gold Theme**: Deep navy gradient with gold accents for Team Stats section
- **Mobile Responsive**: Scrollable cards, adaptive layouts
- **Auto-Advance**: Slides progress automatically with manual navigation available
- **Testing**: 8 integration tests in `tests/test_annual_recap_generator.py`

### Season Overview Page (October 2025)
- Automatic generation of season overview page (`index.html`) deployed to `https://will.moore.fyi/duke-football-invitational/weekly-reports/`
- **Conditional Generation**: Only creates overview for the latest completed week in the season
- **Latest Week Detection**: Aggregate stage checks DynamoDB for future weeks to determine if current week is latest
- **Content**: League logo, Overall League Standings, Weekly Totals table with embedded week report links
- **Week Links**: Week column in Weekly Totals table is clickable with arrow indicator (→) to access full weekly reports
- **Methods**: `generate_overview_page()` in HTML generator, `_generate_and_upload_overview()` in deploy stage
- **Testing**: 6 comprehensive tests covering page generation, conditional logic, and link structure (`tests/test_overview_page.py`)

### Team Lightbox with Full Season History
- Interactive modal showing complete game-by-game team history for entire season
- Data source: `matchup_history.weekly_results` with week-indexed matchup arrays
- Click targets: team rows, award cards, game headers, division logos
- Displays season stats, weekly results table with home/away indicators, running records
- Methods: `_calculate_matchup_history()` in aggregate stage, `_calculate_team_weekly_results()` in HTML generator

### Division Strength Table (September 2025)
- Inter-division performance rankings with wins/losses against other divisions and season points for/against
- Ranked by (1) wins, (2) losses, (3) points for, (4) points against
- Team logo rows attached to each division with grouped sorting support
- Source: `season_context.division_strength` in enhanced JSON

### Condensed JSON Output (September 2025)
- Stage 3 generates both enhanced (full) and condensed (simplified) JSON formats
- Flattened structure with essential fields: team standings, matchups, awards, player data
- Includes three winner fields: actual, projected, and optimal
- Designed for external systems with limited context windows

