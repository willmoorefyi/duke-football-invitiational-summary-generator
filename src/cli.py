#!/usr/bin/env python3

import sys
from pathlib import Path

# Add the parent directory to the Python path so we can import from src
current_dir = Path(__file__).parent
parent_dir = current_dir.parent
sys.path.insert(0, str(parent_dir))
sys.path.insert(0, str(current_dir))

import click
import json
from datetime import datetime
from typing import Optional


class OrderedGroup(click.Group):
    """Custom Group class that preserves the order commands were added."""

    def list_commands(self, ctx):
        """Return commands in the order they were added, not alphabetically."""
        return list(self.commands.keys())

try:
    # Try relative imports first (when run as part of package)
    from .fantasy_extractor import FantasyFootballExtractor
    from .utils.config import get_config
    from .generators.templated_html_generator import TemplatedFantasyHTMLGenerator
    from .pipeline.orchestrator import PipelineOrchestrator
    from .pipeline.newsletter_stage import NewsletterStage
except ImportError:
    # Fall back to absolute imports (when run as script)
    from fantasy_extractor import FantasyFootballExtractor
    from utils.config import get_config
    from generators.templated_html_generator import TemplatedFantasyHTMLGenerator
    from pipeline.orchestrator import PipelineOrchestrator
    from pipeline.newsletter_stage import NewsletterStage


def _get_history_uploader(config, table_name):
    """
    Build a HistoryUploader whose DynamoDB resource honors the configured AWS
    profile/region (same as the pipeline), so history reads and writes hit the
    same table/account/region. Without this the uploader falls back to a bare
    ``boto3.resource('dynamodb')`` using the default profile/region, which can
    raise ResourceNotFoundException even when the pipeline can read the table.
    Falls back to the default resource if session setup fails.
    """
    try:
        from .uploaders.history_uploader import HistoryUploader
    except ImportError:
        from src.uploaders.history_uploader import HistoryUploader
    try:
        import boto3
        profile = getattr(config.pipeline.aws, 'profile', None)
        region = config.pipeline.aws.region
        session = (boto3.Session(profile_name=profile, region_name=region)
                   if profile else boto3.Session(region_name=region))
        dynamodb = session.resource('dynamodb')
        return HistoryUploader(dynamodb_resource=dynamodb, table_name=table_name)
    except Exception:
        return HistoryUploader(table_name=table_name)


@click.group(context_settings={'help_option_names': ['-h', '--help']})
@click.version_option(version="1.0.0")
def cli():
    """
    Fantasy Football Data Extractor
    
    Extract structured data from ESPN Fantasy Football leagues for LLM analysis.
    """
    pass



@cli.command()
@click.argument('league_id', type=int, required=False)
@click.option('--year', '-y', type=int, help='Fantasy season year (default: current year)')
@click.option('--espn-s2', help='ESPN_S2 cookie value (overrides config)')
@click.option('--swid', help='SWID cookie value (overrides config)')
def info(league_id: Optional[int], year: Optional[int], espn_s2: Optional[str], swid: Optional[str]):
    """
    Display league information and team standings.
    
    LEAGUE_ID: ESPN fantasy league ID (optional if set in config)
    """
    try:
        # Get league_id from config if not provided
        if league_id is None:
            config = get_config()
            league_id = config.league.league_id
            if league_id is None:
                click.echo("Error: League ID must be provided either as argument or in config file", err=True)
                sys.exit(1)
        
        # Create extractor
        extractor = FantasyFootballExtractor(
            league_id=league_id,
            year=year,
            espn_s2=espn_s2,
            swid=swid
        )
        
        # Get league summary
        summary = extractor.get_league_summary()
        
        # Display league info
        league_info = summary['league_info']
        click.echo(f"League: {league_info['name']}")
        click.echo(f"Year: {league_info['year']}")
        click.echo(f"Current Week: {league_info['current_week']}")
        click.echo(f"Teams: {league_info['team_count']}")
        click.echo()
        
        # Display divisions and standings
        for division in summary['divisions']:
            click.echo(f"{division['name']} Division:")
            for team in division['teams']:
                click.echo(f"  {team['rank']}. {team['name']} ({team['owner']}) - {team['record']}")
            click.echo()
        
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@cli.command()
@click.argument('input_file', type=str)
def validate(input_file: str):
    """
    Validate a JSON report file against the expected schema.
    
    INPUT_FILE: Path to JSON file to validate (checks output/ directory if no path given)
    """
    try:
        try:
            from .models.data_models import WeeklyReport
        except ImportError:
            from models.data_models import WeeklyReport
        
        # Convert input_file to Path and check if it exists
        input_path = Path(input_file)
        
        # If file doesn't exist and no directory specified, try output directory
        if not input_path.exists() and '/' not in input_file:
            input_path = Path('output') / input_file
        
        # Check if file exists
        if not input_path.exists():
            click.echo(f"✗ File not found: {input_file}", err=True)
            sys.exit(1)
        
        # Load and parse JSON
        with open(input_path, 'r') as f:
            data = json.load(f)
        
        # Validate against schema
        report = WeeklyReport.model_validate(data)
        
        click.echo(f"✓ Valid report file: {input_path}")
        click.echo(f"  League: {report.league_name}")
        click.echo(f"  Week: {report.week}")
        click.echo(f"  Matchups: {len(report.matchups)}")
        click.echo(f"  Injured Starters: {len(report.injured_starters)}")
        
    except Exception as e:
        click.echo(f"✗ Invalid report file: {e}", err=True)
        sys.exit(1)


@cli.command()
@click.argument('config_path', type=click.Path(), required=False)
def config(config_path: Optional[str]):
    """
    Display current configuration or validate a config file.
    
    CONFIG_PATH: Optional path to config file to validate
    """
    try:
        if config_path:
            # Validate specific config file
            try:
                from .utils.config import ConfigManager
            except ImportError:
                from utils.config import ConfigManager
            manager = ConfigManager(Path(config_path))
            config_obj = manager.load_config()
            click.echo(f"✓ Valid configuration file: {config_path}")
        else:
            # Display current config
            config_obj = get_config()
            click.echo("Current Configuration:")
        
        # Display config as JSON
        config_dict = {
            'espn': {
                'espn_s2': '***' if config_obj.espn.espn_s2 else None,
                'swid': '***' if config_obj.espn.swid else None
            },
            'league': {
                'league_id': config_obj.league.league_id,
                'divisions': config_obj.league.divisions
            },
            'nfl_schedule': {
                'season_start': config_obj.nfl_schedule.season_start,
                'regular_season_weeks': config_obj.nfl_schedule.regular_season_weeks,
                'playoff_weeks': config_obj.nfl_schedule.playoff_weeks
            },
            'output': {
                'filename_pattern': config_obj.output.filename_pattern,
                'pretty_print': config_obj.output.pretty_print,
                'include_debug_info': config_obj.output.include_debug_info
            },
            'logging': {
                'level': config_obj.logging.level,
                'format': config_obj.logging.format
            }
        }
        
        click.echo(json.dumps(config_dict, indent=2))
        
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@cli.command()
@click.option('--date', '-d', help='Reference date (ISO format, default: today)')
def week(date: Optional[str]):
    """
    Calculate the current NFL week based on a date.
    """
    try:
        try:
            from .utils.date_utils import get_nfl_week_calculator, parse_date_input
        except ImportError:
            from utils.date_utils import get_nfl_week_calculator, parse_date_input
        
        reference_date = parse_date_input(date)
        calculator = get_nfl_week_calculator()
        
        current_week = calculator.get_current_nfl_week(reference_date)
        target_week = calculator.get_previous_complete_week(reference_date)
        is_complete = calculator.is_week_complete(current_week, reference_date)
        
        click.echo(f"Reference Date: {reference_date.strftime('%Y-%m-%d')}")
        click.echo(f"Current NFL Week: {current_week}")
        click.echo(f"Week Complete: {'Yes' if is_complete else 'No'}")
        click.echo(f"Target Week for Extraction: {target_week}")
        
        start_date, end_date = calculator.get_week_date_range(current_week)
        click.echo(f"Current Week Range: {start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}")
        
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@cli.command()
@click.option('--dry-run', is_flag=True, help='Show what would be cleaned without actually removing files')
@click.option('--verbose', '-v', is_flag=True, help='Show detailed information about files being processed')
@click.option('--keep-days', type=int, help='Keep files newer than N days (mutually exclusive with --keep-latest)')
@click.option('--keep-latest', type=int, help='Keep latest N files in each directory (mutually exclusive with --keep-days)')
def clean(dry_run: bool, verbose: bool, keep_days: Optional[int], keep_latest: Optional[int]):
    """
    Clean unnecessary files from output directory while preserving structure.

    This command removes old output files to reduce clutter while maintaining
    the base directory structure and keeping recent/important files.

    DIRECTORIES CLEANED:
    \b
    • output/ (root files like test files and old reports)
    • output/raw/ (old raw JSON extracts)
    • output/enhanced/ (old enhanced JSON files)
    • output/condensed/ (old condensed JSON files)
    • output/html/ (old HTML reports)
    • output/logs/ (old pipeline logs)

    CLEANING STRATEGY (choose one):
    \b
    • --keep-days N: Keep files newer than N days (age-based retention)
    • --keep-latest N: Keep N newest files per directory (count-based retention)
    • Default: --keep-days 7 (if no options provided)

    PRESERVED FILES:
    \b
    • Files matching the retention policy (--keep-days or --keep-latest)
    • Important files: README*, .gitkeep, .gitignore
    • Currently running pipeline files

    SAFETY FEATURES:
    \b
    • Uses --dry-run to preview changes before execution
    • Never removes directories, only files
    • Provides detailed output with --verbose flag
    • Confirms total files before removal

    EXAMPLES:
    \b
    fantasy-extractor clean                           # Default: keep files from last 7 days
    fantasy-extractor clean --dry-run                 # Preview what would be cleaned
    fantasy-extractor clean --keep-days 14            # Keep files from last 2 weeks
    fantasy-extractor clean --keep-latest 3           # Keep 3 newest files per directory
    fantasy-extractor clean --keep-latest 1 --verbose # Keep only newest file, show details

    Use 'fantasy-extractor help clean' for detailed information.
    """
    try:
        # Import required modules
        import os
        import glob
        from pathlib import Path
        from datetime import datetime, timedelta

        # Validate mutually exclusive options
        if keep_days is not None and keep_latest is not None:
            click.echo("Error: --keep-days and --keep-latest are mutually exclusive. Choose one.", err=True)
            sys.exit(1)

        # Set default if neither option provided
        if keep_days is None and keep_latest is None:
            keep_days = 7  # Default to 7 days retention

        # Determine cleaning mode
        use_age_based = keep_days is not None
        use_count_based = keep_latest is not None

        # Define output directory structure
        output_base = Path("output")
        directories_to_clean = [
            output_base,  # Root output files
            output_base / "raw",
            output_base / "enhanced",
            output_base / "condensed",
            output_base / "html",
            output_base / "logs"
        ]

        # Files to never remove (protection patterns)
        protected_patterns = ['README*', '.gitkeep', '.gitignore', '*.md']

        # Calculate cutoff date (only for age-based mode)
        cutoff_date = None
        if use_age_based:
            cutoff_date = datetime.now() - timedelta(days=keep_days)

        total_files_found = 0
        total_files_to_remove = 0
        files_by_directory = {}

        # Scan all directories
        for directory in directories_to_clean:
            if not directory.exists():
                continue

            files_in_dir = []

            # Get all files in directory (not subdirectories)
            for file_path in directory.glob("*"):
                if file_path.is_file():
                    # Skip protected files
                    protected = False
                    for pattern in protected_patterns:
                        if file_path.match(pattern):
                            protected = True
                            break

                    if protected:
                        if verbose:
                            click.echo(f"Protecting: {file_path}")
                        continue

                    files_in_dir.append(file_path)
                    total_files_found += 1

            # Sort files by modification time (newest first)
            files_in_dir.sort(key=lambda f: f.stat().st_mtime, reverse=True)

            # Determine which files to remove
            files_to_remove = []

            if use_age_based:
                # Age-based retention: remove files older than cutoff date
                for file_path in files_in_dir:
                    file_age = datetime.fromtimestamp(file_path.stat().st_mtime)

                    if file_age > cutoff_date:
                        if verbose:
                            click.echo(f"Keeping (newer than {keep_days} days): {file_path}")
                    else:
                        if verbose:
                            click.echo(f"Removing (older than {keep_days} days): {file_path}")
                        files_to_remove.append(file_path)

            elif use_count_based:
                # Count-based retention: keep only N newest files
                for i, file_path in enumerate(files_in_dir):
                    if i < keep_latest:
                        if verbose:
                            click.echo(f"Keeping (top {keep_latest}): {file_path}")
                    else:
                        if verbose:
                            click.echo(f"Removing (beyond top {keep_latest}): {file_path}")
                        files_to_remove.append(file_path)

            files_by_directory[directory] = files_to_remove
            total_files_to_remove += len(files_to_remove)

        # Display summary
        click.echo(f"Output Directory Cleanup Summary")
        click.echo(f"=" * 40)
        click.echo(f"Total files found: {total_files_found}")
        click.echo(f"Files to remove: {total_files_to_remove}")
        click.echo(f"Files to keep: {total_files_found - total_files_to_remove}")

        if use_age_based:
            click.echo(f"Retention policy: Keep files newer than {keep_days} days")
            click.echo(f"Cutoff date: {cutoff_date.strftime('%Y-%m-%d %H:%M')}")
        elif use_count_based:
            click.echo(f"Retention policy: Keep {keep_latest} newest files per directory")

        click.echo()

        if total_files_to_remove == 0:
            click.echo("✓ No files need cleaning!")
            return

        # Show files to be removed by directory
        for directory, files_to_remove in files_by_directory.items():
            if files_to_remove:
                click.echo(f"📁 {directory}/")
                for file_path in files_to_remove:
                    file_age = datetime.fromtimestamp(file_path.stat().st_mtime)
                    size_mb = file_path.stat().st_size / (1024 * 1024)
                    if dry_run or verbose:
                        click.echo(f"  🗑️  {file_path.name} ({file_age.strftime('%Y-%m-%d %H:%M')}, {size_mb:.1f}MB)")

                    if not dry_run:
                        file_path.unlink()

                click.echo()

        # Final message
        if dry_run:
            click.echo(f"🔍 Dry run complete. Run without --dry-run to remove {total_files_to_remove} files.")
        else:
            click.echo(f"✅ Successfully removed {total_files_to_remove} files!")
            click.echo("📂 Directory structure preserved.")

    except Exception as e:
        click.echo(f"Error during cleanup: {e}", err=True)
        sys.exit(1)




@cli.group(cls=OrderedGroup, context_settings={'help_option_names': ['-h', '--help']})
def pipeline():
    """
    Fantasy Football Data Pipeline

    Run multi-stage pipeline for ESPN data extraction, DynamoDB storage,
    data aggregation, and S3 website deployment.
    """
    pass


@pipeline.command()
@click.argument('league_id', type=int, required=False)
@click.option('--year', '-y', type=int, help='Fantasy season year (default: current year)')
@click.option('--espn-s2', help='ESPN_S2 cookie value (overrides config)')
@click.option('--swid', help='SWID cookie value (overrides config)')
@click.option('--week', '-w', type=int, help='Specific week to process (defaults to current week)')
@click.option('--output-dir', help='Base output directory for all stages (default: uses stage defaults)')
@click.option('--dry-run', is_flag=True, help='Simulate execution without making changes (all stages)')
@click.option('--no-newsletter', is_flag=True, help='Skip the Bedrock roast newsletter (runs by default after deploy)')
@click.option('--allow-incomplete-week', is_flag=True,
              help='Publish even if ESPN reports some matchups as not final (an unplayed, all-zero week is always refused)')
@click.option('--verbose', '-v', is_flag=True, help='Enable verbose logging for all stages')
def run(league_id: Optional[int], year: Optional[int], espn_s2: Optional[str],
        swid: Optional[str], week: Optional[int], output_dir: Optional[str],
        dry_run: bool, no_newsletter: bool, allow_incomplete_week: bool, verbose: bool):
    """
    Run the complete 5-stage fantasy football data pipeline.

    PIPELINE STAGES:
    \b
    1. EXTRACT    ESPN data extraction → Raw JSON (output/raw/)
    2. UPLOAD     DynamoDB storage with schema versioning
    3. AGGREGATE  Historical data combination → Enhanced JSON (output/enhanced/)
    4. GENERATE   HTML generation → HTML files (output/html/)
    5. DEPLOY     S3 deployment → CloudFront URL

    LEAGUE_ID: ESPN fantasy league ID (optional if set in config)

    REQUIREMENTS:
    \b
    • ESPN authentication (espn_s2, swid cookies) for private leagues
    • AWS credentials for stages 2 and 5 (DynamoDB table, S3 bucket)
    • Stage 5 requires S3 and CloudFront permissions for deployment

    EXAMPLES:
    \b
    fantasy-extractor pipeline run                    # Current week, config league_id
    fantasy-extractor pipeline run 123456 --week 5   # Specific league and week
    fantasy-extractor pipeline run --dry-run          # Test without AWS calls
    fantasy-extractor pipeline run --verbose          # Detailed execution logs

    Use 'fantasy-extractor pipeline help run' for detailed information.
    """
    if verbose:
        import logging
        logging.getLogger().setLevel(logging.DEBUG)

    try:
        # Get league_id from config if not provided
        if league_id is None:
            config = get_config()
            league_id = config.league.league_id
            if league_id is None:
                click.echo("Error: League ID must be provided either as argument or in config file", err=True)
                sys.exit(1)

        # Create pipeline orchestrator
        orchestrator = PipelineOrchestrator(
            league_id=league_id,
            year=year,
            espn_s2=espn_s2,
            swid=swid,
            dry_run=dry_run
        )

        # Run full pipeline
        click.echo(f"Starting full pipeline execution for league {league_id}")
        results = orchestrator.run_full_pipeline(week=week, output_dir=output_dir,
                                                 generate_newsletter=not no_newsletter,
                                                 allow_incomplete_week=allow_incomplete_week)

        # Display results
        for stage_name, result in results.items():
            status_icon = "✓" if result.status.value == "success" else "✗"
            click.echo(f"{status_icon} {stage_name.title()}: {result.status.value}")
            if result.output_path:
                click.echo(f"  Output: {result.output_path}")
            if result.execution_time:
                click.echo(f"  Time: {result.execution_time:.2f}s")

        # Save pipeline log
        log_path = orchestrator.save_pipeline_log()
        click.echo(f"Pipeline log saved to: {log_path}")

    except Exception as e:
        click.echo(f"Pipeline execution failed: {e}", err=True)
        sys.exit(1)


@pipeline.command()
@click.argument('league_id', type=int, required=False)
@click.option('--year', '-y', type=int, help='Fantasy season year (default: current year)')
@click.option('--espn-s2', help='ESPN_S2 cookie value (overrides config)')
@click.option('--swid', help='SWID cookie value (overrides config)')
@click.option('--week', '-w', type=int, help='Specific week to extract (default: most recent completed week)')
@click.option('--output-dir', help='Output directory for raw JSON files (default: output/raw/)')
@click.option('--dry-run', is_flag=True, help='Simulate extraction without saving files')
@click.option('--verbose', '-v', is_flag=True, help='Enable detailed ESPN API logging')
def extract(league_id: Optional[int], year: Optional[int], espn_s2: Optional[str],
           swid: Optional[str], week: Optional[int], output_dir: Optional[str],
           dry_run: bool, verbose: bool):
    """
    STAGE 1: ESPN Data Extraction

    Extract comprehensive fantasy football data from ESPN API and save as raw JSON.

    DATA EXTRACTED:
    \b
    • Team standings and divisions with rankings
    • Weekly matchup results with scores and winners
    • Player performance (projected vs actual scores)
    • Injury tracking for all starters
    • 11 different weekly awards (MVP, MWP, SSL, McCollapse, etc.)
    • Optimal lineup calculations and efficiency metrics

    LEAGUE_ID: ESPN fantasy league ID (optional if set in config)

    AUTHENTICATION:
    \b
    • Public leagues: No authentication required
    • Private leagues: Requires ESPN cookies (espn_s2, swid)
    • Cookies can be set in config/secrets.yaml or passed via CLI

    OUTPUT:
    \b
    • File: output/raw/raw_week_{week}_{timestamp}.json
    • Size: ~90KB for typical 12-team league
    • Format: Structured JSON with Pydantic validation

    EXAMPLES:
    \b
    fantasy-extractor pipeline extract                    # Current week, config league
    fantasy-extractor pipeline extract 123456 --week 5   # Specific league and week
    fantasy-extractor pipeline extract --dry-run          # Test without saving files
    fantasy-extractor pipeline extract --verbose          # See ESPN API calls

    Use 'fantasy-extractor pipeline help extract' for detailed information.
    """
    if verbose:
        import logging
        logging.getLogger().setLevel(logging.DEBUG)

    try:
        # Get league_id from config if not provided
        if league_id is None:
            config = get_config()
            league_id = config.league.league_id
            if league_id is None:
                click.echo("Error: League ID must be provided either as argument or in config file", err=True)
                sys.exit(1)

        # Create pipeline orchestrator
        orchestrator = PipelineOrchestrator(
            league_id=league_id,
            year=year,
            espn_s2=espn_s2,
            swid=swid,
            dry_run=dry_run
        )

        # Run extract stage
        result = orchestrator.run_stage('extract', week=week, output_dir=output_dir)

        if result.status.value == "success":
            click.echo(f"✓ Extract completed: {result.output_path}")
        else:
            click.echo(f"✗ Extract failed: {result.error_message}", err=True)
            sys.exit(1)

    except Exception as e:
        click.echo(f"Extract stage failed: {e}", err=True)
        sys.exit(1)


@pipeline.command()
@click.argument('input_file', type=click.Path(exists=True))
@click.option('--dry-run', is_flag=True, help='Simulate upload without writing to DynamoDB')
@click.option('--allow-incomplete-week', is_flag=True,
              help='Upload even if ESPN reports some matchups as not final (an unplayed, all-zero week is always refused)')
@click.option('--verbose', '-v', is_flag=True, help='Enable detailed AWS operation logging')
def upload(input_file: str, dry_run: bool, allow_incomplete_week: bool, verbose: bool):
    """
    STAGE 2: DynamoDB Storage

    Upload structured fantasy football data to DynamoDB with schema versioning.

    INPUT_FILE: Path to raw JSON file from Stage 1 (extract)

    AWS CONFIGURATION REQUIRED:
    \b
    • Valid AWS credentials (CLI, environment variables, or IAM role)
    • DynamoDB table 'fantasy-league-data' must exist
    • Required permissions: dynamodb:PutItem
    • AWS region: us-east-1 (configurable)

    DYNAMODB SCHEMA:
    \b
    • Table: fantasy-league-data
    • Partition Key: league_id (String)
    • Sort Key: week_year (String, format: "YYYY-WW")
    • Attributes: data (JSON), timestamp, season, week, schema_version

    DATA PROCESSING:
    \b
    • Converts float values to Decimal (DynamoDB requirement)
    • Adds metadata: record_id, timestamp, schema_version
    • Validates JSON structure before upload
    • Generates unique record IDs for tracking

    ERROR HANDLING:
    \b
    • ResourceNotFoundException: DynamoDB table doesn't exist
    • NoCredentialsError: AWS credentials not configured
    • AccessDenied: Insufficient DynamoDB permissions

    EXAMPLES:
    \b
    fantasy-extractor pipeline upload output/raw/raw_week_5_*.json
    fantasy-extractor pipeline upload file.json --dry-run
    fantasy-extractor pipeline upload file.json --verbose

    Use 'fantasy-extractor pipeline help upload' for detailed information.
    """
    if verbose:
        import logging
        logging.getLogger().setLevel(logging.DEBUG)

    try:
        # Extract league_id from input file to create orchestrator
        with open(input_file, 'r') as f:
            data = json.load(f)

        league_id = data.get('league_id')
        if not league_id:
            click.echo("Error: Could not determine league_id from input file", err=True)
            sys.exit(1)

        # Create pipeline orchestrator
        orchestrator = PipelineOrchestrator(
            league_id=league_id,
            dry_run=dry_run
        )

        # Run upload stage
        result = orchestrator.run_stage('upload', input_file=input_file,
                                        allow_incomplete_week=allow_incomplete_week)

        if result.status.value == "success":
            click.echo(f"✓ Upload completed: {result.metadata.get('record_id', 'N/A')}")
        else:
            click.echo(f"✗ Upload failed: {result.error_message}", err=True)
            sys.exit(1)

    except Exception as e:
        click.echo(f"Upload stage failed: {e}", err=True)
        sys.exit(1)


@pipeline.command()
@click.argument('input_file', type=click.Path(exists=True))
@click.option('--dynamodb-record-id', help='DynamoDB record ID from Stage 2 (for tracking)')
@click.option('--output-dir', help='Output directory for enhanced JSON files (default: output/enhanced/)')
@click.option('--dry-run', is_flag=True, help='Simulate aggregation without saving files')
@click.option('--verbose', '-v', is_flag=True, help='Enable detailed aggregation process logging')
def aggregate(input_file: str, dynamodb_record_id: Optional[str],
             output_dir: Optional[str], dry_run: bool, verbose: bool):
    """
    STAGE 3: Data Aggregation & Season Context

    Enhance current week data with season context, analytics, and historical trends.

    INPUT_FILE: Path to raw JSON file from Stage 1 (extract)

    ENHANCEMENTS ADDED:
    \b
    • Season Context: Historical standings progression
    • Matchup Statistics: Head-to-head records, close games, blowouts
    • Award Summaries: Season-long award tracking and analytics
    • Performance Trends: Team metrics, league averages, efficiency analytics
    • Metadata: Aggregation timestamps, record IDs, data source tracking

    OUTPUT STRUCTURE:
    \b
    • current_week: Full raw weekly report data
    • season_context: Enhanced analytics and historical data
    • metadata: Processing information and data lineage

    DATA CALCULATIONS:
    \b
    • Team Performance: Average scores, highest/lowest weekly scores
    • League Analytics: Overall averages, total points, team counts
    • Matchup Analysis: Completed games, margins, upset detection
    • Standings Extraction: Current division standings with records

    FUTURE FEATURES:
    \b
    • Historical Data: Query DynamoDB for multi-week aggregations
    • Trend Analysis: Performance progression across season
    • Advanced Stats: Head-to-head records, consistency metrics

    EXAMPLES:
    \b
    fantasy-extractor pipeline aggregate output/raw/raw_week_5_*.json
    fantasy-extractor pipeline aggregate file.json --output-dir custom/
    fantasy-extractor pipeline aggregate file.json --dry-run

    Use 'fantasy-extractor pipeline help aggregate' for detailed information.
    """
    if verbose:
        import logging
        logging.getLogger().setLevel(logging.DEBUG)

    try:
        # Extract league_id from input file to create orchestrator
        with open(input_file, 'r') as f:
            data = json.load(f)

        league_id = data.get('league_id')
        if not league_id:
            click.echo("Error: Could not determine league_id from input file", err=True)
            sys.exit(1)

        # Create pipeline orchestrator
        orchestrator = PipelineOrchestrator(
            league_id=league_id,
            dry_run=dry_run
        )

        # Run aggregate stage
        result = orchestrator.run_stage('aggregate',
                                      current_week_file=input_file,
                                      dynamodb_record_id=dynamodb_record_id,
                                      output_dir=output_dir)

        if result.status.value == "success":
            click.echo(f"✓ Aggregate completed: {result.output_path}")
        else:
            click.echo(f"✗ Aggregate failed: {result.error_message}", err=True)
            sys.exit(1)

    except Exception as e:
        click.echo(f"Aggregate stage failed: {e}", err=True)
        sys.exit(1)


@pipeline.command()
@click.argument('input_file', type=click.Path(exists=True))
@click.option('--output-dir', help='Output directory for HTML files (default: output/html/)')
@click.option('--dry-run', is_flag=True, help='Simulate HTML generation without saving files')
@click.option('--verbose', '-v', is_flag=True, help='Enable detailed HTML generation logging')
def generate(input_file: str, output_dir: Optional[str], dry_run: bool, verbose: bool):
    """
    STAGE 4: HTML Generation

    Generate responsive HTML website from enhanced JSON data.

    INPUT_FILE: Path to enhanced JSON file from Stage 3 (aggregate)

    HTML GENERATION:
    \b
    • Uses existing TemplatedFantasyHTMLGenerator
    • Creates responsive HTML with team standings and awards
    • Processes enhanced JSON with season context
    • Outputs ready-to-deploy HTML files

    OUTPUT:
    \b
    • File: output/html/fantasy_report_week_{week}_{timestamp}.html
    • Format: Responsive HTML with embedded CSS/JS
    • Ready for deployment to web hosting platforms

    DATA PROCESSING:
    \b
    • Extracts current_week data from enhanced JSON
    • Applies existing Jinja2 templates for layout
    • Includes team logos, standings, and award details
    • Handles both enhanced and raw JSON formats

    EXAMPLES:
    \b
    fantasy-extractor pipeline generate output/enhanced/enhanced_week_5_*.json
    fantasy-extractor pipeline generate file.json --output-dir custom/
    fantasy-extractor pipeline generate file.json --dry-run

    Use 'fantasy-extractor pipeline help generate' for detailed information.
    """
    if verbose:
        import logging
        logging.getLogger().setLevel(logging.DEBUG)

    try:
        # Extract league_id from input file to create orchestrator
        with open(input_file, 'r') as f:
            data = json.load(f)

        # Handle both raw and enhanced JSON structures
        league_id = data.get('league_id') or data.get('current_week', {}).get('league_id')
        if not league_id:
            click.echo("Error: Could not determine league_id from input file", err=True)
            sys.exit(1)

        # Create pipeline orchestrator
        orchestrator = PipelineOrchestrator(
            league_id=league_id,
            dry_run=dry_run
        )

        # Run generate stage
        result = orchestrator.run_stage('generate', input_file=input_file, output_dir=output_dir)

        if result.status.value == "success":
            click.echo(f"✓ Generate completed: {result.output_path}")
        else:
            click.echo(f"✗ Generate failed: {result.error_message}", err=True)
            sys.exit(1)

    except Exception as e:
        click.echo(f"Generate stage failed: {e}", err=True)
        sys.exit(1)


@pipeline.command()
@click.argument('input_file', type=click.Path(exists=True))
@click.option('--dry-run', is_flag=True, help='Simulate S3 deployment without upload (returns mock URL)')
@click.option('--verbose', '-v', is_flag=True, help='Enable detailed S3 deployment logging')
def deploy(input_file: str, dry_run: bool, verbose: bool):
    """
    STAGE 5: S3 Deployment

    Deploy HTML website to S3 bucket with CloudFront cache invalidation.

    INPUT_FILE: Path to HTML file from Stage 4 (generate)

    FEATURES:
    \b
    • S3 Upload: Deploys HTML files to static website hosting
    • CloudFront: Automatic cache invalidation for immediate updates
    • Standardized Naming: Converts timestamped files to week-based format
    • Error Handling: Graceful handling of AWS service failures

    AWS CONFIGURATION REQUIRED:
    \b
    • Valid AWS credentials with S3 and CloudFront permissions
    • S3 bucket 'will.moore.fyi' (pre-configured)
    • Required permissions: s3:PutObject, cloudfront:CreateInvalidation
    • CloudFront distribution ID: E10BJV5LJCPKIE (pre-configured)

    OUTPUT STRUCTURE:
    \b
    • S3 Path: s3://will.moore.fyi/duke-football-invitational/weekly-reports/
    • Filename: fantasy_report_YYYY_week_N.html
    • URL: https://will.moore.fyi/duke-football-invitational/weekly-reports/fantasy_report_YYYY_week_N.html
    • Cache: 1-hour TTL with automatic invalidation

    HTML FEATURES:
    \b
    • Responsive design with team logos and standings
    • Complete weekly awards with detailed descriptions
    • Matchup analysis with projected vs actual scores
    • Player performance tables with injury indicators
    • Mobile-friendly layout with Google Fonts integration

    ERROR HANDLING:
    \b
    • S3 bucket access validation
    • CloudFront distribution verification
    • Filename parsing with fallback logic
    • Graceful CloudFront failure handling (deployment succeeds)

    EXAMPLES:
    \b
    fantasy-extractor pipeline deploy output/html/fantasy_report_week_5_*.html --dry-run
    fantasy-extractor pipeline deploy report.html --verbose

    Use 'fantasy-extractor pipeline help deploy' for detailed information.
    """
    if verbose:
        import logging
        logging.getLogger().setLevel(logging.DEBUG)

    try:
        # Extract league_id from HTML filename for orchestrator
        # HTML files are named like: fantasy_report_week_5_20240915_143022.html
        input_path = Path(input_file)
        filename = input_path.stem

        # Try to extract league_id from filename or use a default
        # For now, we'll use a placeholder since league_id is needed for orchestrator
        # In a real implementation, this could be stored in HTML metadata or config
        config = get_config()
        league_id = config.league.league_id
        if not league_id:
            click.echo("Error: League ID must be available in config for deploy stage", err=True)
            sys.exit(1)

        # Create pipeline orchestrator
        orchestrator = PipelineOrchestrator(
            league_id=league_id,
            dry_run=dry_run
        )

        # Run deploy stage
        result = orchestrator.run_stage('deploy', input_file=input_file)

        if result.status.value == "success":
            if dry_run:
                click.echo(f"✓ Deploy dry-run completed: {result.metadata.get('cloudfront_url', 'Mock URL')}")
            else:
                click.echo(f"✓ Deploy completed: {result.output_path}")
                if result.metadata and result.metadata.get('cloudfront_url'):
                    click.echo(f"  URL: {result.metadata['cloudfront_url']}")
                if result.metadata and result.metadata.get('invalidation_id'):
                    invalidation_id = result.metadata['invalidation_id']
                    if invalidation_id == 'failed':
                        click.echo("  ⚠️ CloudFront cache invalidation failed (deployment successful)")
                    else:
                        click.echo(f"  CloudFront invalidation: {invalidation_id}")
        else:
            error_msg = result.error_message or "Unknown error"

            # Provide helpful error guidance
            if "boto3 is required" in error_msg:
                click.echo("✗ Deploy failed: boto3 not installed", err=True)
                click.echo("  Solution: pip install boto3", err=True)
            elif "does not exist" in error_msg and "bucket" in error_msg:
                click.echo("✗ Deploy failed: S3 bucket not accessible", err=True)
                click.echo("  Check: AWS credentials and bucket permissions", err=True)
            elif "Access denied" in error_msg:
                click.echo("✗ Deploy failed: AWS permissions insufficient", err=True)
                click.echo("  Required: s3:PutObject, cloudfront:CreateInvalidation", err=True)
            elif "HTML file not found" in error_msg:
                click.echo(f"✗ Deploy failed: Input file not found: {input_file}", err=True)
            else:
                click.echo(f"✗ Deploy failed: {error_msg}", err=True)

            sys.exit(1)

    except FileNotFoundError:
        click.echo(f"✗ Deploy failed: Input file not found: {input_file}", err=True)
        sys.exit(1)
    except ImportError as e:
        if "boto3" in str(e):
            click.echo("✗ Deploy failed: boto3 not installed", err=True)
            click.echo("  Solution: pip install boto3", err=True)
        else:
            click.echo(f"✗ Deploy failed: Missing dependency: {e}", err=True)
        sys.exit(1)
    except Exception as e:
        click.echo(f"✗ Deploy stage failed: {e}", err=True)
        sys.exit(1)


@pipeline.command()
@click.argument('condensed_file', type=click.Path(exists=True))
@click.option('--prompt-version', help='Prompt version to use (default: config, e.g. v1)')
@click.option('--dry-run', is_flag=True, help='Simulate generation without calling Bedrock or writing an audit record')
@click.option('--verbose', '-v', is_flag=True, help='Enable detailed newsletter generation logging')
def newsletter(condensed_file: str, prompt_version: Optional[str], dry_run: bool, verbose: bool):
    """
    STAGE 6: Roast Newsletter Generation

    Generate the humorous weekly HTML email from a condensed JSON file via Amazon Bedrock.

    CONDENSED_FILE: Path to a condensed JSON file (from Stage 3 aggregate, output/condensed/)

    FEATURES:
    \b
    • Multi-call generation: one Bedrock Converse call per section, assembled into one email
    • Grounded entirely in the condensed data (no invented stats)
    • Records a per-edition audit row in DynamoDB (model, prompt version, tokens, hashes)
    • Output written to output/newsletters/ (copy-paste into your email client)

    AWS CONFIGURATION REQUIRED:
    \b
    • Valid AWS credentials with Bedrock InvokeModel and DynamoDB PutItem permissions
    • Bedrock model access enabled for the configured model
    • DynamoDB table 'fantasy-league-data-prod' (pre-configured)

    EXAMPLES:
    \b
    fantasy-extractor pipeline newsletter output/condensed/condensed_week_5_*.json
    fantasy-extractor pipeline newsletter file.json --prompt-version v1 --dry-run

    Use 'fantasy-extractor pipeline help newsletter' for detailed information.
    """
    if verbose:
        import logging
        logging.getLogger().setLevel(logging.DEBUG)

    try:
        config = get_config()
        league_id = config.league.league_id
        if not league_id:
            click.echo("Error: League ID must be available in config for the newsletter stage", err=True)
            sys.exit(1)

        orchestrator = PipelineOrchestrator(league_id=league_id, dry_run=dry_run)

        kwargs = {'condensed_file': condensed_file}
        if prompt_version:
            kwargs['prompt_version'] = prompt_version
        result = orchestrator.run_stage('newsletter', **kwargs)

        if result.status.value == "success":
            if dry_run:
                click.echo(f"✓ Newsletter dry-run completed: {result.metadata.get('html_file')}")
            else:
                click.echo(f"✓ Newsletter generated: {result.output_path}")
                if result.metadata:
                    if result.metadata.get('subject'):
                        click.echo(f"  Subject: {result.metadata['subject']}")
                    click.echo(f"  Model: {result.metadata.get('model_id')} (prompt {result.metadata.get('prompt_version')})")
                    click.echo(f"  Tokens: in={result.metadata.get('input_tokens')} out={result.metadata.get('output_tokens')}")
        else:
            error_msg = result.error_message or "Unknown error"
            if "boto3 is required" in error_msg:
                click.echo("✗ Newsletter failed: boto3 not installed", err=True)
                click.echo("  Solution: pip install boto3", err=True)
            elif "max_tokens" in error_msg:
                click.echo(f"✗ Newsletter failed: {error_msg}", err=True)
                click.echo("  Solution: raise pipeline.newsletter.max_tokens in config", err=True)
            elif "AccessDenied" in error_msg or "not available for this account" in error_msg:
                click.echo("✗ Newsletter failed: Bedrock model access not enabled", err=True)
                click.echo("  Check: model access for the configured bedrock_model_id", err=True)
            else:
                click.echo(f"✗ Newsletter failed: {error_msg}", err=True)
            sys.exit(1)

    except FileNotFoundError as e:
        click.echo(f"✗ Newsletter failed: File not found: {e}", err=True)
        sys.exit(1)
    except Exception as e:
        click.echo(f"✗ Newsletter stage failed: {e}", err=True)
        sys.exit(1)


def _latest_file(directory: str, pattern: str) -> Optional[Path]:
    """Return the most recently modified file matching ``pattern`` in ``directory``.

    Used by the newsletter review-loop commands to default to the most recent
    condensed input / generated HTML when no explicit path is given.
    """
    candidates = list(Path(directory).glob(pattern))
    if not candidates:
        return None
    # Secondary key on name keeps selection deterministic when mtimes tie.
    return max(candidates, key=lambda p: (p.stat().st_mtime, p.name))


def _infer_season_from_condensed(week: int) -> Optional[int]:
    """Infer the season for a newsletter upload from the matching condensed file.

    The newsletter filename encodes only the week, so to avoid keying a past-season
    upload to the current year we look in output/condensed/ for the newest
    ``condensed_week_{week}_*.json`` and read its top-level ``season``. Returns None
    when no matching file exists or it lacks a usable season, so callers can fall
    back to the current year.
    """
    latest = _latest_file("output/condensed", f"condensed_week_{week}_*.json")
    if latest is None:
        return None
    try:
        data = json.loads(latest.read_text())
    except (OSError, ValueError):
        return None
    season = data.get("season")
    return int(season) if season is not None else None


@pipeline.command(name='newsletter-regenerate')
@click.argument('condensed_file', type=click.Path(exists=True), required=False)
@click.option('--prompt-version', help='Prompt version to use (default: config, e.g. v2)')
@click.option('--model', 'model', help='Override the Bedrock model id / inference-profile id for this run only; does not change config')
@click.option('--dry-run', is_flag=True, help='Report what would be generated without calling Bedrock')
@click.option('--verbose', '-v', is_flag=True, help='Enable detailed newsletter generation logging')
def newsletter_regenerate(condensed_file: Optional[str], prompt_version: Optional[str],
                          model: Optional[str], dry_run: bool, verbose: bool):
    """
    STAGE 6 (review loop): Regenerate the newsletter LOCALLY for review.

    Runs GENERATION ONLY — the Bedrock per-section loop → a local HTML file in
    output/newsletters/. Does NOT upload to S3, invalidate CloudFront, or write a
    DynamoDB audit row, so you can iterate on the copy without deploy or audit-row
    spam. When it looks good, ship it with 'pipeline newsletter-upload'.

    CONDENSED_FILE: Path to a condensed JSON (defaults to the most recent
    output/condensed/*.json).

    EXAMPLES:
    \b
    fantasy-extractor pipeline newsletter-regenerate
    fantasy-extractor pipeline newsletter-regenerate output/condensed/condensed_week_5_*.json
    fantasy-extractor pipeline newsletter-regenerate --prompt-version v2
    """
    if verbose:
        import logging
        logging.getLogger().setLevel(logging.DEBUG)

    try:
        config = get_config()
        league_id = config.league.league_id
        if not league_id:
            click.echo("Error: League ID must be available in config for the newsletter stage", err=True)
            sys.exit(1)

        # Default to the most recent condensed file when none is given.
        if not condensed_file:
            condensed_latest = _latest_file("output/condensed", "*.json")
            if condensed_latest is None:
                click.echo("✗ Newsletter regenerate failed: no condensed JSON found in output/condensed/", err=True)
                click.echo("  Run 'fantasy-extractor pipeline aggregate' first, or pass a CONDENSED_FILE.", err=True)
                sys.exit(1)
            condensed_file = str(condensed_latest)
            click.echo(f"Using most recent condensed file: {condensed_file}")

        stage = NewsletterStage(league_id=league_id)
        prompt_version = prompt_version or config.pipeline.newsletter.prompt_version
        output_dir = config.pipeline.newsletter.output_dir
        # Per-run model override (does NOT mutate/save config). When --model is omitted,
        # fall back to the configured default so behavior is unchanged.
        model_id = model or config.pipeline.newsletter.bedrock_model_id

        # Validate the condensed input up front so both dry-run and real runs report
        # the resolved week/season consistently.
        condensed, _ = stage._load_condensed(condensed_file)
        week = condensed["week"]
        season = condensed["season"]

        # Echo the model id being used at the start of the run (before any Bedrock call).
        click.echo(f"Using model: {model_id}" + (" (--model override)" if model else " (config default)"))

        if dry_run:
            click.echo("✓ Newsletter regenerate dry-run (no Bedrock call)")
            click.echo(f"  Condensed: {condensed_file}")
            click.echo(f"  Week: {week}  Season: {season}")
            click.echo(f"  Prompt: {prompt_version}")
            click.echo(f"  Model: {model_id}")
            click.echo(f"  Would write local HTML to: {output_dir}/")
            return

        # LOCAL-ONLY generation: no S3, no CloudFront, no audit row. The resolved model
        # id is threaded into _generate for THIS run only.
        gen = stage._generate(condensed, prompt_version, output_dir, model_id=model_id)
        click.echo(f"✓ Newsletter regenerated locally: {gen['output_file']}")
        if gen.get("subject"):
            click.echo(f"  Subject: {gen['subject']}")
        click.echo(f"  Week: {gen['week']}  Season: {gen['season']}")
        click.echo(f"  Tokens: in={gen['input_tokens']} out={gen['output_tokens']}")
        click.echo("  Review it, then deploy with: fantasy-extractor pipeline newsletter-upload")

    except FileNotFoundError as e:
        click.echo(f"✗ Newsletter regenerate failed: File not found: {e}", err=True)
        sys.exit(1)
    except Exception as e:
        click.echo(f"✗ Newsletter regenerate failed: {e}", err=True)
        sys.exit(1)


@pipeline.command(name='newsletter-upload')
@click.argument('html_file', type=click.Path(exists=True), required=False)
@click.option('--season', type=int, help='Season year (default: current year)')
@click.option('--dry-run', is_flag=True, help='Report the S3 key/URL without uploading or writing an audit row')
@click.option('--verbose', '-v', is_flag=True, help='Enable detailed upload logging')
def newsletter_upload(html_file: Optional[str], season: Optional[int],
                      dry_run: bool, verbose: bool):
    """
    STAGE 6 (review loop): Upload a reviewed newsletter to S3 + invalidate CloudFront.

    Reads a locally-reviewed newsletter HTML file, uploads it to the newsletter S3
    key, invalidates the CloudFront path, and writes a fresh audit row ('deployed'
    on a successful upload, else 'not_sent'). Pairs with 'pipeline
    newsletter-regenerate' for the regenerate → review → upload loop.

    HTML_FILE: Path to a newsletter HTML file (defaults to the most recent
    output/newsletters/*.html). The week is parsed from the filename
    (newsletter_week_{week}_*.html).

    EXAMPLES:
    \b
    fantasy-extractor pipeline newsletter-upload
    fantasy-extractor pipeline newsletter-upload output/newsletters/newsletter_week_5_20260929_101112.html
    fantasy-extractor pipeline newsletter-upload --season 2025
    fantasy-extractor pipeline newsletter-upload --dry-run
    """
    if verbose:
        import logging
        logging.getLogger().setLevel(logging.DEBUG)

    try:
        config = get_config()
        league_id = config.league.league_id
        if not league_id:
            click.echo("Error: League ID must be available in config for the newsletter stage", err=True)
            sys.exit(1)

        # Default to the most recent generated newsletter when none is given.
        if not html_file:
            latest = _latest_file(config.pipeline.newsletter.output_dir, "*.html")
            if latest is None:
                click.echo(
                    f"✗ Newsletter upload failed: no HTML found in "
                    f"{config.pipeline.newsletter.output_dir}/", err=True
                )
                click.echo("  Run 'fantasy-extractor pipeline newsletter-regenerate' first, or pass an HTML_FILE.", err=True)
                sys.exit(1)
            html_file = str(latest)
            click.echo(f"Using most recent newsletter: {html_file}")

        # Parse the week from the filename (newsletter_week_{week}_{timestamp}.html).
        import re
        match = re.search(r"newsletter_week_(\d+)_", Path(html_file).name)
        if not match:
            click.echo(
                f"✗ Newsletter upload failed: could not parse week from filename "
                f"'{Path(html_file).name}' (expected newsletter_week_<week>_*.html)", err=True
            )
            sys.exit(1)
        week = int(match.group(1))

        # Season resolution order (the filename encodes only the week):
        #   (a) --season if provided
        #   (b) else infer from the matching condensed file's top-level "season"
        #   (c) else fall back to the current year (may be wrong for a past-season file)
        if season is not None:
            resolved_season = season
            season_source = "--season"
        else:
            inferred_season = _infer_season_from_condensed(week)
            if inferred_season is not None:
                resolved_season = inferred_season
                season_source = "from condensed file"
            else:
                resolved_season = datetime.now().year
                season_source = "default: current year — pass --season for a past season"

        # Always echo the resolved season + its source (applies to dry-run and real upload).
        click.echo(f"Season: {resolved_season} ({season_source})")
        if season is None and season_source.startswith("default"):
            click.echo(
                "  WARNING: season defaulted to the current year and may be wrong for a "
                "past-season file — pass --season to be safe.", err=True
            )

        bucket = config.pipeline.aws.s3_bucket
        from .utils.urls import newsletter_s3_key, newsletter_public_url
        s3_key = newsletter_s3_key(resolved_season, week)
        public_url = newsletter_public_url(resolved_season, week, bucket)

        if dry_run:
            click.echo("✓ Newsletter upload dry-run (no AWS calls)")
            click.echo(f"  File: {html_file}")
            click.echo(f"  Week: {week}  Season: {resolved_season}")
            click.echo(f"  Bucket: {bucket}")
            click.echo(f"  S3 key: {s3_key}")
            click.echo(f"  Public URL: {public_url}")
            return

        html = Path(html_file).read_text()

        stage = NewsletterStage(league_id=league_id)
        cfg = config.pipeline.newsletter
        region = cfg.region or config.pipeline.aws.region

        # Reuse the stage's S3/CloudFront helper — no duplicated boto3 logic here.
        upload = stage._upload(html, resolved_season, week)
        output_html_ref = (
            upload["public_url"] if upload["delivery_result"] == "deployed" else html_file
        )

        # Fresh audit row for this manual deploy. Generation-specific fields (prompt hash,
        # condensed input, tokens, subject, sections) are unknown at upload time — this
        # command only re-deploys a previously generated artifact — so they are left empty.
        stage._write_audit(
            region=region,
            week=week,
            season=resolved_season,
            model_id="",
            temperature=0.0,
            max_tokens=0,
            prompt_version="",
            prompt_hash="",
            condensed_text="",
            condensed_file="",
            output_html_ref=output_html_ref,
            local_html_ref=html_file,
            delivery_result=upload["delivery_result"],
            subject="",
            input_tokens=0,
            output_tokens=0,
            sections=[],
        )

        if upload["delivery_result"] == "deployed":
            click.echo(f"✓ Newsletter uploaded: {upload['public_url']}")
        else:
            click.echo(f"✗ Newsletter upload did not complete (delivery_result={upload['delivery_result']})", err=True)
            click.echo(f"  S3 key: {upload['s3_key']}", err=True)
            sys.exit(1)

    except FileNotFoundError as e:
        click.echo(f"✗ Newsletter upload failed: File not found: {e}", err=True)
        sys.exit(1)
    except Exception as e:
        click.echo(f"✗ Newsletter upload failed: {e}", err=True)
        sys.exit(1)


@pipeline.command()
def help():
    """
    Display detailed information about each pipeline stage.

    Shows comprehensive documentation for all 5 pipeline stages including
    purpose, data flow, requirements, and examples.
    """
    click.echo("Fantasy Football Data Pipeline - Detailed Stage Information")
    click.echo("=" * 60)
    click.echo()

    # Stage 1: Extract
    click.echo("STAGE 1: EXTRACT - ESPN Data Extraction")
    click.echo("-" * 40)
    click.echo("PURPOSE:")
    click.echo("  Extract comprehensive fantasy football data from ESPN API and save as raw JSON.")
    click.echo()
    click.echo("DATA EXTRACTED:")
    click.echo("  • Team standings and divisions with rankings")
    click.echo("  • Weekly matchup results with scores and winners")
    click.echo("  • Player performance (projected vs actual scores)")
    click.echo("  • Injury tracking for all starters")
    click.echo("  • 11 different weekly awards (MVP, MWP, SSL, McCollapse, etc.)")
    click.echo("  • Optimal lineup calculations and efficiency metrics")
    click.echo()
    click.echo("REQUIREMENTS:")
    click.echo("  • ESPN authentication (espn_s2, swid cookies) for private leagues")
    click.echo("  • Valid league ID in config or passed via CLI")
    click.echo()
    click.echo("OUTPUT:")
    click.echo("  • File: output/raw/raw_week_{week}_{timestamp}.json")
    click.echo("  • Size: ~90KB for typical 12-team league")
    click.echo("  • Format: Structured JSON with Pydantic validation")
    click.echo()
    click.echo("EXAMPLE:")
    click.echo("  fantasy-extractor pipeline extract --week 5")
    click.echo()

    # Stage 2: Upload
    click.echo("STAGE 2: UPLOAD - DynamoDB Storage")
    click.echo("-" * 40)
    click.echo("PURPOSE:")
    click.echo("  Upload structured fantasy football data to DynamoDB with schema versioning.")
    click.echo()
    click.echo("REQUIREMENTS:")
    click.echo("  • Valid AWS credentials (CLI, environment variables, or IAM role)")
    click.echo("  • DynamoDB table 'fantasy-league-data' must exist")
    click.echo("  • Required permissions: dynamodb:PutItem")
    click.echo("  • AWS region: us-east-1 (configurable)")
    click.echo()
    click.echo("DATA PROCESSING:")
    click.echo("  • Converts float values to Decimal (DynamoDB requirement)")
    click.echo("  • Adds metadata: record_id, timestamp, schema_version")
    click.echo("  • Validates JSON structure before upload")
    click.echo("  • Generates unique record IDs for tracking")
    click.echo()
    click.echo("EXAMPLE:")
    click.echo("  fantasy-extractor pipeline upload output/raw/raw_week_5_*.json")
    click.echo()

    # Stage 3: Aggregate
    click.echo("STAGE 3: AGGREGATE - Data Aggregation & Season Context")
    click.echo("-" * 40)
    click.echo("PURPOSE:")
    click.echo("  Enhance current week data with season context, analytics, and historical trends.")
    click.echo()
    click.echo("ENHANCEMENTS ADDED:")
    click.echo("  • Season Context: Historical standings progression")
    click.echo("  • Matchup Statistics: Head-to-head records, close games, blowouts")
    click.echo("  • Award Summaries: Season-long award tracking and analytics")
    click.echo("  • Performance Trends: Team metrics, league averages, efficiency analytics")
    click.echo("  • Metadata: Aggregation timestamps, record IDs, data source tracking")
    click.echo()
    click.echo("OUTPUT STRUCTURE:")
    click.echo("  • current_week: Full raw weekly report data")
    click.echo("  • season_context: Enhanced analytics and historical data")
    click.echo("  • metadata: Processing information and data lineage")
    click.echo()
    click.echo("OUTPUT:")
    click.echo("  • File: output/enhanced/enhanced_week_{week}_{timestamp}.json")
    click.echo("  • Format: Enhanced JSON with season analytics")
    click.echo()
    click.echo("EXAMPLE:")
    click.echo("  fantasy-extractor pipeline aggregate output/raw/raw_week_5_*.json")
    click.echo()

    # Stage 4: Generate
    click.echo("STAGE 4: GENERATE - HTML Generation")
    click.echo("-" * 40)
    click.echo("PURPOSE:")
    click.echo("  Generate responsive HTML website from enhanced JSON using existing templates.")
    click.echo()
    click.echo("HTML GENERATION:")
    click.echo("  • Uses existing TemplatedFantasyHTMLGenerator")
    click.echo("  • Creates responsive HTML with team standings and awards")
    click.echo("  • Processes enhanced JSON with season context")
    click.echo("  • Outputs ready-to-deploy HTML files")
    click.echo()
    click.echo("OUTPUT:")
    click.echo("  • File: output/html/fantasy_report_week_{week}_{timestamp}.html")
    click.echo("  • Format: Responsive HTML with embedded CSS/JS")
    click.echo("  • Ready for deployment to web hosting platforms")
    click.echo()
    click.echo("EXAMPLE:")
    click.echo("  fantasy-extractor pipeline generate output/enhanced/enhanced_week_5_*.json")
    click.echo()

    # Stage 5: Deploy
    click.echo("STAGE 5: DEPLOY - S3 Deployment")
    click.echo("-" * 40)
    click.echo("PURPOSE:")
    click.echo("  Deploy HTML website to S3 bucket with CloudFront integration.")
    click.echo()
    click.echo("FEATURES:")
    click.echo("  • S3 Upload: Deploys HTML files to static website hosting")
    click.echo("  • CloudFront: Automatic cache invalidation for immediate updates")
    click.echo("  • Standardized Naming: Converts timestamped files to week-based format")
    click.echo("  • Error Handling: Graceful handling of AWS service failures")
    click.echo()
    click.echo("AWS REQUIREMENTS:")
    click.echo("  • Valid AWS credentials with S3 and CloudFront permissions")
    click.echo("  • S3 bucket 'will.moore.fyi' (pre-configured)")
    click.echo("  • Required permissions: s3:PutObject, cloudfront:CreateInvalidation")
    click.echo("  • CloudFront distribution ID: E10BJV5LJCPKIE (pre-configured)")
    click.echo()
    click.echo("EXAMPLES:")
    click.echo("  fantasy-extractor pipeline deploy output/html/fantasy_report_week_5_*.html")
    click.echo("  fantasy-extractor pipeline deploy report.html --dry-run --verbose")
    click.echo()

    # Pipeline Flow
    click.echo("COMPLETE PIPELINE FLOW")
    click.echo("-" * 40)
    click.echo("ESPN API → [Extract] → Raw JSON → [Upload] → DynamoDB")
    click.echo("                                      ↓")
    click.echo("                                 [Aggregate] → Enhanced JSON")
    click.echo("                                      ↑              ↓")
    click.echo("                                Historical Data  [Generate] → HTML Files")
    click.echo("                                                      ↓")
    click.echo("                                 CloudFront ← [Deploy] ← S3 Bucket")
    click.echo()

    # Common Commands
    click.echo("COMMON PIPELINE COMMANDS")
    click.echo("-" * 40)
    click.echo("# Run complete pipeline")
    click.echo("fantasy-extractor pipeline run --week 5")
    click.echo()
    click.echo("# Run individual stages")
    click.echo("fantasy-extractor pipeline extract --week 5")
    click.echo("fantasy-extractor pipeline upload output/raw/file.json")
    click.echo("fantasy-extractor pipeline aggregate output/raw/file.json")
    click.echo("fantasy-extractor pipeline generate output/enhanced/file.json")
    click.echo("fantasy-extractor pipeline deploy output/html/file.html")
    click.echo()
    click.echo("# Test without AWS resources")
    click.echo("fantasy-extractor pipeline run --dry-run")
    click.echo()
    click.echo("# Monitor execution")
    click.echo("fantasy-extractor pipeline status")
    click.echo("fantasy-extractor pipeline logs")
    click.echo()
    click.echo("For detailed help on specific stages:")
    click.echo("fantasy-extractor pipeline extract --help")
    click.echo("fantasy-extractor pipeline upload --help")
    click.echo("fantasy-extractor pipeline aggregate --help")
    click.echo("fantasy-extractor pipeline generate --help")
    click.echo("fantasy-extractor pipeline deploy --help")


@pipeline.command()
@click.option('--stage', help='Filter logs by specific stage (extract, upload, aggregate, deploy)')
@click.option('--execution-id', help='Filter logs by execution ID (pipeline_{league_id}_{timestamp})')
@click.option('--tail', '-n', type=int, default=50, help='Number of recent log lines to show (default: 50)')
@click.option('--follow', '-f', is_flag=True, help='Follow log output in real-time (not implemented)')
def logs(stage: Optional[str], execution_id: Optional[str], tail: int, follow: bool):
    """
    Display and filter pipeline execution logs.

    View detailed logs from pipeline execution, with filtering by stage or execution ID.

    ⚠️  STATUS: PARTIALLY IMPLEMENTED
    \b
    • Basic log file reading functionality exists (output/logs/)
    • Advanced filtering and real-time following not yet implemented
    • Currently shows placeholder message

    LOG FILE LOCATIONS:
    \b
    • Directory: output/logs/
    • Filename: pipeline_log_{execution_id}.json
    • Format: Structured JSON with timestamps and metadata

    FILTERING OPTIONS:
    \b
    • --stage: Show logs for specific stage (extract/upload/aggregate/deploy)
    • --execution-id: Show logs for specific pipeline run
    • --tail: Limit to recent N log entries
    • --follow: Real-time log following (planned)

    LOG CONTENT:
    \b
    • Pipeline execution metadata and timing
    • Stage-by-stage execution details
    • Success/failure status for each stage
    • Output file paths and AWS resource IDs
    • Error messages with full stack traces

    PLANNED FEATURES:
    \b
    • Real-time log streaming for active pipelines
    • Intelligent log parsing and formatting
    • Error highlighting and filtering
    • Multi-pipeline log aggregation
    • Log retention and cleanup policies

    EXAMPLES:
    \b
    fantasy-extractor pipeline logs                              # Recent 50 log lines
    fantasy-extractor pipeline logs --stage extract             # Extract stage only
    fantasy-extractor pipeline logs --execution-id pipeline_*   # Specific run
    fantasy-extractor pipeline logs --tail 100                  # Last 100 lines

    Use 'fantasy-extractor pipeline help logs' for detailed information.
    """
    # TODO: Implement log aggregation and filtering
    # This would read from the saved pipeline logs in output/logs/
    click.echo("Pipeline log viewing not yet implemented")
    if stage:
        click.echo(f"Would display logs for stage: {stage}")
    if execution_id:
        click.echo(f"Would display logs for execution: {execution_id}")
    click.echo(f"Would show last {tail} lines")


@pipeline.command()
@click.argument('execution_id', required=False)
def status(execution_id: Optional[str]):
    """
    Display pipeline execution status and progress.

    EXECUTION_ID: Optional execution ID to check specific pipeline run

    ⚠️  STATUS: NOT YET IMPLEMENTED
    \b
    • This command currently shows placeholder message
    • Implementation pending for persistent pipeline state tracking
    • Will display stage progress, timing, and success/failure status

    PLANNED FEATURES:
    \b
    • Real-time pipeline execution status
    • Stage-by-stage progress tracking
    • Execution timing and performance metrics
    • Error status and failure reasons
    • Historical pipeline run summaries

    EXECUTION ID FORMAT:
    \b
    • Format: pipeline_{league_id}_{timestamp}
    • Example: pipeline_380491_20240915_143022
    • Generated automatically during pipeline execution

    PLANNED OUTPUT:
    \b
    • Overall pipeline status (pending/running/success/failed)
    • Individual stage status with timing information
    • Output file locations for completed stages
    • Error messages for failed stages

    EXAMPLES:
    \b
    fantasy-extractor pipeline status
    fantasy-extractor pipeline status pipeline_380491_20240915_143022

    Use 'fantasy-extractor pipeline help status' for detailed information.
    """
    # TODO: Implement pipeline status tracking
    # This would require persistent storage of pipeline states
    click.echo("Pipeline status tracking not yet implemented")
    if execution_id:
        click.echo(f"Would display status for execution: {execution_id}")
    else:
        click.echo("Would display status for all recent pipeline executions")


@cli.group(cls=OrderedGroup, context_settings={'help_option_names': ['-h', '--help']})
def history():
    """
    League History Management

    Extract, store, and manage historical league data including
    champions, standings, and season records across multiple years.
    """
    pass


@history.command()
@click.option('--start-year', type=int, required=True, help='First season to extract (inclusive)')
@click.option('--end-year', type=int, help='Last season to extract (inclusive, default: current year - 1)')
@click.option('--league-id', type=int, help='Override config league ID')
@click.option('--output-dir', default='output/history', help='Output directory for JSON files')
@click.option('--dry-run', is_flag=True, help='Preview extraction without saving')
def extract(start_year: int, end_year: Optional[int], league_id: Optional[int],
            output_dir: str, dry_run: bool):
    """
    Extract historical league data from ESPN API.

    Fetches final standings, champions, and team records for specified years.
    Saves results to JSON file in output/history/.

    EXAMPLES:
    \b
    fantasy-extractor history extract --start-year 2020 --end-year 2024
    fantasy-extractor history extract --start-year 2023 --end-year 2023
    fantasy-extractor history extract --start-year 2020 --league-id 123456
    """
    try:
        from extractors.history_extractor import HistoryExtractor
    except ImportError:
        from src.extractors.history_extractor import HistoryExtractor

    try:
        # Load configuration
        config = get_config()

        # Get league ID
        league_id = league_id or config.league.league_id
        if not league_id:
            click.echo("Error: No league_id specified. Use --league-id or set in config.yaml", err=True)
            sys.exit(1)

        # Get ESPN credentials
        espn_s2 = config.espn.espn_s2
        swid = config.espn.swid

        # Determine end year
        if end_year is None:
            end_year = datetime.now().year - 1

        click.echo(f"Extracting league history for league {league_id}")
        click.echo(f"Year range: {start_year}-{end_year}")
        if dry_run:
            click.echo("DRY RUN: No files will be saved")
        click.echo()

        # Create extractor
        extractor = HistoryExtractor(
            league_id=league_id,
            espn_s2=espn_s2,
            swid=swid
        )

        # Extract history
        league_history = extractor.extract_history(start_year, end_year)

        # Display results
        click.echo("Extraction complete!")
        click.echo(f"League: {league_history.league_name}")
        click.echo(f"Seasons extracted: {league_history.metadata.total_seasons}")
        click.echo()

        if league_history.seasons:
            click.echo("Champions by year:")
            for season in league_history.seasons:
                click.echo(f"  {season.year}: {season.champion.team_name} "
                          f"({season.champion.owner_name}) - "
                          f"{season.champion.wins}-{season.champion.losses}, "
                          f"{season.champion.points_for:.2f} PF")

        # Save to JSON
        if not dry_run:
            filepath = extractor.save_to_json(league_history, output_dir=output_dir)
            click.echo()
            click.echo(f"✓ Saved to: {filepath}")

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@history.command()
@click.argument('json_file', type=click.Path(exists=True))
@click.option('--dry-run', is_flag=True, help='Preview upload without making changes')
def upload(json_file: str, dry_run: bool):
    """
    Upload history JSON file to DynamoDB.

    Takes a JSON file (created by 'extract' command) and uploads it to
    DynamoDB for permanent storage and quick retrieval.

    JSON_FILE: Path to history JSON file

    EXAMPLES:
    \b
    fantasy-extractor history upload output/history/league_history_123456_2020-2024.json
    fantasy-extractor history upload output/history/latest.json --dry-run
    """
    try:
        from uploaders.history_uploader import HistoryUploader
        from models.history_models import LeagueHistory
    except ImportError:
        from src.uploaders.history_uploader import HistoryUploader
        from src.models.history_models import LeagueHistory

    try:
        # Load configuration to get DynamoDB table name
        config = get_config()
        table_name = config.pipeline.aws.dynamodb_table

        # Load JSON file
        with open(json_file, 'r') as f:
            data = json.load(f)

        # Validate and parse
        league_history = LeagueHistory.model_validate(data)

        click.echo(f"Uploading league history for league {league_history.league_id}")
        click.echo(f"Seasons: {league_history.metadata.total_seasons}")
        click.echo(f"DynamoDB table: {table_name}")
        if dry_run:
            click.echo("DRY RUN: No data will be written to DynamoDB")
        click.echo()

        # Create uploader with configured table name
        uploader = _get_history_uploader(config, table_name)

        # Upload
        result = uploader.upload_league_history(league_history, dry_run=dry_run)

        # Display results
        if dry_run:
            click.echo(f"Would create {result['records_created']} DynamoDB records")
        else:
            click.echo(f"✓ Created {result['records_created']} DynamoDB records")
            click.echo(f"  - 1 METADATA record")
            click.echo(f"  - {len(result['season_records'])} SEASON records")

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@history.command()
@click.option('--start-year', type=int, required=True, help='First season to extract')
@click.option('--end-year', type=int, help='Last season to extract (default: current year - 1)')
@click.option('--league-id', type=int, help='Override config league ID')
@click.option('--output-dir', default='output/history', help='Output directory')
@click.option('--dry-run', is_flag=True, help='Preview without making changes')
def sync(start_year: int, end_year: Optional[int], league_id: Optional[int],
         output_dir: str, dry_run: bool):
    """
    Extract and upload league history in one step.

    Combines 'extract' and 'upload' commands for convenience.

    EXAMPLES:
    \b
    fantasy-extractor history sync --start-year 2020 --end-year 2024
    fantasy-extractor history sync --start-year 2023 --dry-run
    """
    try:
        from extractors.history_extractor import HistoryExtractor
        from uploaders.history_uploader import HistoryUploader
    except ImportError:
        from src.extractors.history_extractor import HistoryExtractor
        from src.uploaders.history_uploader import HistoryUploader

    try:
        # Load configuration
        config = get_config()

        # Get league ID
        league_id = league_id or config.league.league_id
        if not league_id:
            click.echo("Error: No league_id specified", err=True)
            sys.exit(1)

        # Get ESPN credentials
        espn_s2 = config.espn.espn_s2
        swid = config.espn.swid

        # Determine end year
        if end_year is None:
            end_year = datetime.now().year - 1

        click.echo("=" * 60)
        click.echo("STEP 1: Extract league history from ESPN")
        click.echo("=" * 60)
        click.echo()

        # Extract
        extractor = HistoryExtractor(league_id=league_id, espn_s2=espn_s2, swid=swid)
        league_history = extractor.extract_history(start_year, end_year)

        click.echo(f"✓ Extracted {league_history.metadata.total_seasons} seasons")

        # Save JSON
        filepath = extractor.save_to_json(league_history, output_dir=output_dir)
        click.echo(f"✓ Saved to: {filepath}")
        click.echo()

        click.echo("=" * 60)
        click.echo("STEP 2: Upload to DynamoDB")
        click.echo("=" * 60)
        click.echo()

        # Upload with configured table name
        table_name = config.pipeline.aws.dynamodb_table
        click.echo(f"DynamoDB table: {table_name}")
        uploader = _get_history_uploader(config, table_name)
        result = uploader.upload_league_history(league_history, dry_run=dry_run)

        if dry_run:
            click.echo(f"Would create {result['records_created']} DynamoDB records")
        else:
            click.echo(f"✓ Created {result['records_created']} DynamoDB records")

        click.echo()
        click.echo("=" * 60)
        click.echo("SUCCESS!")
        click.echo("=" * 60)

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@history.command()
@click.option('--league-id', type=int, help='League ID to query')
def info(league_id: Optional[int]):
    """
    Display stored league history from DynamoDB.

    Shows metadata and champion summaries for all stored seasons.

    EXAMPLES:
    \b
    fantasy-extractor history info
    fantasy-extractor history info --league-id 123456
    """
    try:
        from uploaders.history_uploader import HistoryUploader
    except ImportError:
        from src.uploaders.history_uploader import HistoryUploader

    try:
        # Get league ID and table name from config
        if league_id is None:
            config = get_config()
            league_id = config.league.league_id
            if not league_id:
                click.echo("Error: No league_id specified", err=True)
                sys.exit(1)
        else:
            config = get_config()

        table_name = config.pipeline.aws.dynamodb_table

        # Fetch from DynamoDB
        uploader = _get_history_uploader(config, table_name)
        result = uploader.fetch_league_history(str(league_id))

        if not result:
            click.echo(f"No history found for league {league_id}")
            sys.exit(1)

        # Display metadata
        metadata = result['metadata']
        click.echo(f"League: {metadata.get('league_name', 'Unknown')}")
        click.echo(f"League ID: {metadata.get('league_id')}")
        click.echo(f"Total Seasons: {metadata.get('total_seasons')}")
        click.echo(f"Year Range: {metadata.get('year_range')}")
        click.echo()

        # Display seasons
        click.echo("Champions by Year:")
        click.echo("-" * 60)
        for season in result['seasons']:
            champion = season.get('champion', {})
            year = season.get('year')
            team_name = champion.get('team_name')
            owner_name = champion.get('owner_name')
            wins = champion.get('wins', 0)
            losses = champion.get('losses', 0)
            points_for = champion.get('points_for', 0)

            click.echo(f"  {year}: {team_name} ({owner_name}) - "
                      f"{wins}-{losses}, {float(points_for):.2f} PF")

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@cli.command(name='annual-recap')
@click.option('--season', '-s', type=int, help='Season year (default: current year)')
@click.option('--league-id', type=int, help='League ID (uses config if not provided)')
@click.option('--output', '-o', type=click.Path(), default=None,
              help='Output HTML file path (default: output/html/annual-recap-{year}.html)')
@click.option('--deploy', is_flag=True, help='Deploy to S3 after generation')
def annual_recap(season: Optional[int], league_id: Optional[int], output: Optional[str], deploy: bool):
    """
    Generate an annual recap "Wrapped"-style interactive website from DynamoDB data.

    Creates a visual story-format experience with:
    - Horse-race leaderboard animation showing weekly standings progression
    - Season awards recap highlighting top performers
    - Weekly highlights with winners and scoring leaders

    Fetches all weekly data from DynamoDB for the specified season.

    Examples:
      # Generate for current season (uses league_id from config)
      fantasy-extractor annual-recap

      # Generate for specific season
      fantasy-extractor annual-recap --season 2024

      # Generate with explicit league ID and deploy to S3
      fantasy-extractor annual-recap --season 2024 --league-id 123456 --deploy

      # Custom output location
      fantasy-extractor annual-recap --output my-recap.html
    """
    try:
        # Import the generator
        try:
            from generators.annual_recap_generator import AnnualRecapGenerator
        except ImportError:
            from .generators.annual_recap_generator import AnnualRecapGenerator

        click.echo("Generating annual recap...")

        # Determine season year
        if not season:
            season = datetime.now().year

        # Set default output path with year if not provided
        if not output:
            output = f'output/html/annual-recap-{season}.html'

        # Get league_id from config if not provided
        if not league_id:
            config = get_config()
            league_id = config.league.league_id
            if not league_id:
                click.echo("Error: League ID required", err=True)
                click.echo("Provide via --league-id or set in config file", err=True)
                sys.exit(1)

        click.echo(f"Fetching data from DynamoDB for league {league_id}, season {season}...")

        # Import boto3
        try:
            import boto3
            from botocore.exceptions import ClientError
        except ImportError:
            click.echo("Error: boto3 required", err=True)
            click.echo("Install with: pip install boto3", err=True)
            sys.exit(1)

        # Get AWS configuration
        config = get_config()
        table_name = config.pipeline.aws.dynamodb_table
        region = config.pipeline.aws.region
        profile = getattr(config.pipeline.aws, 'profile', None)

        # Create DynamoDB connection
        if profile:
            session = boto3.Session(profile_name=profile, region_name=region)
            dynamodb = session.resource('dynamodb')
        else:
            dynamodb = boto3.resource('dynamodb', region_name=region)

        table = dynamodb.Table(table_name)

        # Query for all weeks in the season
        weekly_reports = []
        week = 1
        while True:
            season_week = f"{season}-{week:02d}"

            try:
                response = table.get_item(
                    Key={
                        'season_week': season_week,
                        'data_type_id': 'weekly_report'
                    }
                )

                if 'Item' not in response:
                    # No more weeks found
                    break

                item = response['Item']
                weekly_data = item.get('data', {})

                # Handle both raw and enhanced JSON structures
                if 'current_week' in weekly_data:
                    weekly_reports.append(weekly_data['current_week'])
                else:
                    weekly_reports.append(weekly_data)

                week += 1

            except ClientError as e:
                click.echo(f"Error fetching week {week}: {e}", err=True)
                break

        if not weekly_reports:
            click.echo(f"Error: No weekly reports found in DynamoDB for season {season}", err=True)
            sys.exit(1)

        click.echo(f"Loaded {len(weekly_reports)} weeks from DynamoDB")

        # Generate the annual recap HTML
        generator = AnnualRecapGenerator()
        output_file = generator.generate(weekly_reports, output)

        click.echo(f"✓ Annual recap generated: {output_file}")
        click.echo()
        click.echo(f"Open in browser: file://{Path(output_file).absolute()}")

        # Deploy to S3 if requested
        if deploy:
            click.echo()
            click.echo("Deploying to S3...")

            try:
                from pipeline.deploy_stage import DeployStage
            except ImportError:
                from .pipeline.deploy_stage import DeployStage

            try:
                deploy_stage = DeployStage(league_id=league_id)
                cloudfront_url, metadata = deploy_stage.execute(output_file)

                if cloudfront_url:
                    click.echo(f"✓ Deployed to: {cloudfront_url}")
                if metadata.get('invalidation_id'):
                    click.echo(f"✓ CloudFront cache invalidated: {metadata['invalidation_id']}")

            except Exception as deploy_error:
                click.echo(f"Warning: Deployment failed: {deploy_error}", err=True)
                click.echo("The file was generated successfully but not deployed to S3", err=True)

    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        import traceback
        traceback.print_exc()
        sys.exit(1)


# --------------------------------------------------------------------------------
# Draft Room (drafts.html): auction history, keeper values, keeper forecast
# --------------------------------------------------------------------------------

def _draft_modules():
    try:
        from .extractors.draft_extractor import DraftExtractor
        from .uploaders.draft_uploader import DraftUploader
        from .generators.draft_page_generator import render_drafts_from_enhanced
    except ImportError:
        from src.extractors.draft_extractor import DraftExtractor
        from src.uploaders.draft_uploader import DraftUploader
        from src.generators.draft_page_generator import render_drafts_from_enhanced
    return DraftExtractor, DraftUploader, render_drafts_from_enhanced


def _get_draft_uploader(config):
    """DraftUploader on the pipeline's AWS profile/region/table."""
    import boto3
    _, DraftUploader, _ = _draft_modules()
    profile = getattr(config.pipeline.aws, 'profile', None)
    region = config.pipeline.aws.region
    session = (boto3.Session(profile_name=profile, region_name=region)
               if profile else boto3.Session(region_name=region))
    return DraftUploader(dynamodb_resource=session.resource('dynamodb'),
                         table_name=config.pipeline.aws.dynamodb_table)


def _latest_enhanced_json(directory: str = 'output/enhanced'):
    """Newest enhanced JSON (by mtime) flagged is_latest_week, else None."""
    files = sorted(Path(directory).glob('*.json'), key=lambda p: p.stat().st_mtime, reverse=True)
    for f in files:
        try:
            data = json.loads(f.read_text())
        except Exception:
            continue
        if data.get('metadata', {}).get('is_latest_week'):
            return f, data
    return None, None


@cli.group(cls=OrderedGroup, context_settings={'help_option_names': ['-h', '--help']})
def drafts():
    """
    Draft Room: auction draft history, keeper values and the keeper forecast.

    \b
    Draft seasons are stored in DynamoDB under DRAFT#{league_id} / SEASON#{year}.
    Keeper rules and traded keeper budget live in config/keepers.yaml.
    """
    pass


@drafts.command('sync')
@click.option('--start-year', type=int, default=2018, show_default=True, help='First season to sync')
@click.option('--end-year', type=int, help='Last season to sync (default: current year)')
@click.option('--league-id', type=int, help='Override config league ID')
@click.option('--output-dir', default='output/drafts', show_default=True, help='Directory for the JSON snapshot')
@click.option('--dry-run', is_flag=True, help='Extract and report, but do not write to DynamoDB')
def drafts_sync(start_year: int, end_year: Optional[int], league_id: Optional[int],
                output_dir: str, dry_run: bool):
    """
    Pull auction drafts + rosters from ESPN and store one item per season.

    Re-run after each draft, and after the championship so the season's final
    rosters (used for next season's keeper values) are stored.

    \b
    fantasy-extractor drafts sync                       # 2018 through this season
    fantasy-extractor drafts sync --start-year 2026     # refresh one season
    """
    config = get_config()
    league_id = league_id or config.league.league_id
    end_year = end_year or datetime.now().year
    DraftExtractor, _, _ = _draft_modules()
    extractor = DraftExtractor(league_id, config.espn.espn_s2, config.espn.swid)
    seasons = extractor.extract_range(start_year, end_year)
    if not seasons:
        click.echo("✗ No draft seasons extracted", err=True)
        sys.exit(1)
    path = DraftExtractor.save_json(seasons, output_dir)
    click.echo(f"✓ Saved {len(seasons)} season(s) to {path}")
    uploader = None if dry_run else _get_draft_uploader(config)
    for season in seasons:
        nom = 'yes' if season.nomination_data_available else 'no'
        roster = f"week {season.rosters_as_of_week}" if season.rosters_as_of_week else "final"
        click.echo(f"  {season.year}: {len(season.picks)} picks "
                   f"({sum(1 for p in season.picks if p.is_keeper)} keepers), nominations: {nom}, rosters: {roster}")
        if uploader:
            uploader.upload_season(season)
    click.echo("✓ Dry run: nothing written to DynamoDB" if dry_run else "✓ Uploaded to DynamoDB")


@drafts.command('generate')
@click.option('--league-id', type=int, help='Override config league ID')
@click.option('--enhanced-json', type=click.Path(exists=True),
              help='Enhanced JSON for current rosters (default: newest is_latest_week file in output/enhanced/)')
@click.option('--output', 'output_path', default='output/html/drafts.html', show_default=True)
@click.option('--deploy', is_flag=True, help='Upload drafts.html, rebuild the hub, and invalidate CloudFront')
@click.option('--dry-run', is_flag=True, help='Report inputs without rendering or uploading')
def drafts_generate(league_id: Optional[int], enhanced_json: Optional[str], output_path: str,
                    deploy: bool, dry_run: bool):
    """
    Render the Draft Room page from stored draft seasons (no pipeline run needed).

    \b
    fantasy-extractor drafts generate             # local file only
    fantasy-extractor drafts generate --deploy    # upload + refresh hub link
    """
    config = get_config()
    league_id = league_id or config.league.league_id
    if enhanced_json:
        enhanced_path, enhanced = Path(enhanced_json), json.loads(Path(enhanced_json).read_text())
    else:
        enhanced_path, enhanced = _latest_enhanced_json()
    click.echo(f"Rosters from: {enhanced_path or 'stored season rosters (no is_latest_week enhanced JSON found)'}")
    if dry_run:
        click.echo(f"Would render {output_path}{' and deploy' if deploy else ''}")
        return

    _, _, render_drafts_from_enhanced = _draft_modules()
    seasons = _get_draft_uploader(config).fetch_all_seasons(league_id)
    if not seasons:
        click.echo("✗ No stored draft seasons; run `drafts sync` first", err=True)
        sys.exit(1)
    generator = TemplatedFantasyHTMLGenerator()
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    data = render_drafts_from_enhanced(generator, seasons, enhanced, output_path)
    click.echo(f"✓ Rendered {output_path} ({len(data['results'])} draft seasons, "
               f"keepers: {', '.join(str(k['year']) + (' forecast' if k['is_forecast'] else '') for k in data['keepers'][:3])}…)")

    if not deploy:
        return
    if not enhanced:
        click.echo("✗ --deploy needs an is_latest_week enhanced JSON to rebuild the hub", err=True)
        sys.exit(1)
    try:
        from .pipeline.deploy_stage import DeployStage
    except ImportError:
        from src.pipeline.deploy_stage import DeployStage
    stage = DeployStage(league_id=league_id)
    session = stage._get_boto3_session()
    s3_client = session.client('s3')
    bucket = config.pipeline.aws.s3_bucket
    season = stage._extract_season(enhanced)
    hub = stage._generate_and_upload_hub(generator, s3_client, bucket, enhanced, season,
                                         Path(output_path).parent)
    keys = [k for k in (hub.get('s3_key'), hub.get('survivor_s3_key'), hub.get('drafts_s3_key')) if k]
    if not hub.get('drafts_s3_key'):
        click.echo("✗ Draft Room upload failed (see log); hub rebuilt without it", err=True)
    invalidation = stage._invalidate_cloudfront_cache(keys)
    click.echo(f"✓ Uploaded {', '.join(keys)}; CloudFront invalidation {invalidation}")


if __name__ == '__main__':
    cli()