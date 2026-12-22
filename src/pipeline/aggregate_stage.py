"""
Aggregate Stage

Stage 3: Aggregate Data Generation
Combines current week data with historical DynamoDB data to create
enhanced JSON with season context.
Currently a scaffold - needs DynamoDB integration.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple

from .base import PipelineStage
from decimal import Decimal
from statistics import median


# Roster slots that are not part of the starting lineup
BENCH_SLOTS = {"BE", "IR"}

# Position groups for power rankings
# Maps NFL positions to standardized groups
POSITION_GROUPS = {
    'QB': ['QB'],
    'RB': ['RB', 'FB'],
    'WR': ['WR'],
    'TE': ['TE'],
    'K': ['K', 'PK'],
    'D/ST': ['D/ST', 'DEF', 'DST']
}

# Standings-insights tuning (kept as module constants so the aggregate stage owns them).
# Only the top/bottom-N rows are emitted to keep the condensed JSON compact.
STANDINGS_INSIGHTS_TOP_N = 8
# Minimum started (median>0) weeks before a player is eligible as a positional outlier,
# so a single lucky/unlucky week can't dominate the scale-free ranking.
STANDINGS_INSIGHTS_MIN_STARTS = 3


class AggregateStage(PipelineStage):
    """
    Stage 3: Aggregate Data Generation

    Combines current week data with historical DynamoDB data to create
    enhanced JSON with season context.
    Currently a scaffold - needs DynamoDB integration.
    """

    def execute(self, current_week_file: str,
                dynamodb_record_id: Optional[str] = None,
                output_dir: Optional[str] = None) -> Tuple[Optional[str], Dict[str, Any]]:
        """
        Aggregate current week data with historical context.

        Args:
            current_week_file: Path to current week JSON from extract stage
            dynamodb_record_id: Record ID from upload stage (for tracking)
            output_dir: Output directory (defaults to config)

        Returns:
            Tuple of (enhanced_json_path, metadata)
        """
        self.logger.info(f"Starting data aggregation for file: {current_week_file}")

        # Determine output directory
        if output_dir is None:
            output_dir = 'output/enhanced'

        # Ensure output directory exists
        output_path = self._ensure_output_directory(output_dir)
        # Condensed JSON lives in a sibling 'condensed' dir (output/enhanced -> output/condensed)
        condensed_dir = str(Path(output_dir).parent / 'condensed')

        if self.dry_run:
            condensed_output_path = self._ensure_output_directory(condensed_dir)
            self.logger.info(f"DRY RUN: Would aggregate data and save enhanced to {output_path}")
            self.logger.info(f"DRY RUN: Would save condensed data to {condensed_output_path}")
            return None, {"dry_run": True}

        try:
            # Load current week data
            with open(current_week_file, 'r') as f:
                current_data = json.load(f)

            # Fetch historical data from DynamoDB for multi-week context
            historical_data, is_latest_week = self._fetch_historical_data(current_data)

            # Fetch league history from DynamoDB
            league_id = current_data.get('league_id')
            league_history = None
            if league_id:
                league_history = self._fetch_league_history(str(league_id))

            # Calculate enhanced season context with historical data
            enhanced_data = self._create_enhanced_data(current_data, dynamodb_record_id, historical_data, is_latest_week, league_history)

            # Create condensed data from enhanced data
            condensed_data = self._create_condensed_data(enhanced_data)

            # Save enhanced JSON
            week = current_data.get('week', 'unknown')
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_file = output_path / f"enhanced_week_{week}_{timestamp}.json"

            with open(output_file, 'w') as f:
                json.dump(enhanced_data, f, indent=2, default=str)

            # Save condensed JSON
            condensed_output_path = self._ensure_output_directory(condensed_dir)
            condensed_output_file = condensed_output_path / f"condensed_week_{week}_{timestamp}.json"

            with open(condensed_output_file, 'w') as f:
                json.dump(condensed_data, f, indent=2, default=str)

            # Log success with historical data details
            historical_weeks_count = len(historical_data)
            total_weeks = historical_weeks_count + 1  # +1 for current week

            if historical_weeks_count > 0:
                self.logger.info(f"Successfully aggregated data to {output_file} with {historical_weeks_count} historical weeks (total: {total_weeks} weeks)")
                self.logger.info(f"Generated condensed data file: {condensed_output_file}")
            else:
                self.logger.info(f"Successfully aggregated data to {output_file} (current week only, no historical data available)")
                self.logger.info(f"Generated condensed data file: {condensed_output_file}")

            metadata = {
                "week": week,
                "enhanced_file": str(output_file),
                "condensed_file": str(condensed_output_file),
                "historical_weeks_count": historical_weeks_count,
                "aggregation_timestamp": timestamp
            }

            return str(output_file), metadata

        except Exception as e:
            self.logger.error(f"Failed to aggregate data: {e}")
            raise

    def _convert_decimal_to_float(self, obj: Any, parent_key: str = None) -> Any:
        """
        Recursively convert DynamoDB Decimal objects to float/int for JSON compatibility.

        Converts whole number floats to integers for specific fields like wins, losses,
        playoff_weeks, team_id, etc.

        Args:
            obj: Object that may contain Decimal values
            parent_key: Key name from parent dict for context

        Returns:
            Object with Decimal values converted to appropriate numeric types
        """
        # Fields that should always be integers
        integer_fields = {
            'year', 'wins', 'losses', 'ties', 'rank', 'final_standing',
            'playoff_seed', 'team_id', 'division_id', 'playoff_weeks',
            'regular_season_weeks', 'total_teams', 'total_seasons'
        }

        if isinstance(obj, Decimal):
            float_val = float(obj)
            # Convert to int if it's a whole number and should be an integer
            if parent_key in integer_fields and float_val == int(float_val):
                return int(float_val)
            return float_val
        elif isinstance(obj, float):
            # Also handle regular floats that should be integers
            if parent_key in integer_fields and obj == int(obj):
                return int(obj)
            return obj
        elif isinstance(obj, dict):
            return {key: self._convert_decimal_to_float(value, key) for key, value in obj.items()}
        elif isinstance(obj, list):
            # For lists like seasons_list, convert whole numbers to int
            if parent_key == 'seasons_list':
                return [int(item) if isinstance(item, (float, Decimal)) and item == int(item) else item for item in obj]
            return [self._convert_decimal_to_float(item, parent_key) for item in obj]
        else:
            return obj

    def _fetch_historical_data(self, current_data: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], bool]:
        """
        Fetch historical weekly data from DynamoDB for the current season.
        Also determines if the current week is the latest completed week.

        Args:
            current_data: Current week data to extract season/league info

        Returns:
            Tuple of (historical week data records, is_latest_week flag)
        """
        try:
            # Extract current season and league info
            current_season = current_data.get('season', datetime.now().year)
            current_week = current_data.get('week', 1)
            league_id = current_data.get('league_id')

            if not league_id:
                self.logger.warning("No league_id found, skipping historical data fetch")
                return [], True  # Assume latest if no league_id

            # Check if boto3 is available
            try:
                import boto3
                from botocore.exceptions import ClientError, NoCredentialsError
            except ImportError:
                self.logger.warning("boto3 not available, skipping historical data fetch")
                return [], True  # Assume latest if boto3 not available

            # Get AWS configuration
            table_name = self.config.pipeline.aws.dynamodb_table
            region = self.config.pipeline.aws.region
            profile = getattr(self.config.pipeline.aws, 'profile', None)

            self.logger.info(f"Fetching historical data from DynamoDB table '{table_name}' for league {league_id}, season {current_season}")

            # Create DynamoDB resource with profile support
            if profile:
                session = boto3.Session(profile_name=profile, region_name=region)
                dynamodb = session.resource('dynamodb')
            else:
                dynamodb = boto3.resource('dynamodb', region_name=region)
            table = dynamodb.Table(table_name)

            historical_records = []

            # Query for all weeks in current season (from week 1 to current_week - 1)
            for week_num in range(1, current_week):
                season_week = f"{current_season}-{week_num:02d}"

                try:
                    # Query for the weekly_report record for this season_week
                    response = table.get_item(
                        Key={
                            'season_week': season_week,
                            'data_type_id': 'weekly_report'
                        }
                    )

                    if 'Item' in response:
                        item = response['Item']
                        # Verify this record is for the correct league
                        if str(item.get('league_id', '')) == str(league_id):
                            # Extract the embedded week data and convert Decimal values to float
                            week_data = item.get('data', {})
                            if week_data:
                                # Handle both raw and enhanced data formats
                                if 'current_week' in week_data:
                                    # Enhanced format: extract the raw week data from current_week
                                    raw_week_data = week_data.get('current_week', {})
                                else:
                                    # Raw format: use data as-is
                                    raw_week_data = week_data

                                # Convert Decimal values from DynamoDB to float
                                week_data_converted = self._convert_decimal_to_float(raw_week_data)
                                historical_records.append(week_data_converted)
                                self.logger.info(f"Retrieved historical data for week {week_num}")
                        else:
                            self.logger.debug(f"League ID mismatch for week {week_num}: found {item.get('league_id')}, expected {league_id}")
                    else:
                        self.logger.debug(f"No data found for week {week_num}")

                except ClientError as e:
                    error_code = e.response.get('Error', {}).get('Code', 'Unknown')
                    if error_code == 'ResourceNotFoundException':
                        self.logger.warning(f"DynamoDB table '{table_name}' not found")
                        return [], True
                    else:
                        self.logger.warning(f"Error querying DynamoDB for week {week_num}: {e}")

            # Check if any weeks exist AFTER the current week (to determine if this is latest)
            is_latest_week = True
            max_check_weeks = 5  # Check up to 5 weeks ahead
            for future_week_num in range(current_week + 1, current_week + max_check_weeks + 1):
                season_week = f"{current_season}-{future_week_num:02d}"
                try:
                    response = table.get_item(
                        Key={
                            'season_week': season_week,
                            'data_type_id': 'weekly_report'
                        }
                    )

                    if 'Item' in response:
                        item = response['Item']
                        # If we find a future week for this league, current week is NOT latest
                        if str(item.get('league_id', '')) == str(league_id):
                            is_latest_week = False
                            self.logger.info(f"Found data for week {future_week_num}, so week {current_week} is NOT the latest")
                            break
                except ClientError:
                    # If we hit an error checking future weeks, ignore and continue
                    pass

            if is_latest_week:
                self.logger.info(f"Week {current_week} is the latest completed week in the season")

            self.logger.info(f"Successfully fetched {len(historical_records)} historical week records")
            return historical_records, is_latest_week

        except NoCredentialsError:
            self.logger.warning("AWS credentials not available, skipping historical data fetch")
            return [], True
        except Exception as e:
            self.logger.warning(f"Failed to fetch historical data: {e}")
            return [], True

    def _fetch_league_history(self, league_id: str) -> Optional[Dict[str, Any]]:
        """
        Fetch league history from DynamoDB.

        Args:
            league_id: League identifier

        Returns:
            League history data or None if not found/error
        """
        try:
            # Check if boto3 is available
            try:
                import boto3
                from botocore.exceptions import ClientError, NoCredentialsError
            except ImportError:
                self.logger.warning("boto3 not available, skipping league history fetch")
                return None

            # Get AWS configuration
            table_name = self.config.pipeline.aws.dynamodb_table
            region = self.config.pipeline.aws.region
            profile = getattr(self.config.pipeline.aws, 'profile', None)

            self.logger.info(f"Fetching league history from DynamoDB table '{table_name}' for league {league_id}")

            # Create DynamoDB resource with profile support
            if profile:
                session = boto3.Session(profile_name=profile, region_name=region)
                dynamodb = session.resource('dynamodb')
            else:
                dynamodb = boto3.resource('dynamodb', region_name=region)

            # Import HistoryUploader
            try:
                from ..uploaders.history_uploader import HistoryUploader
            except ImportError:
                from src.uploaders.history_uploader import HistoryUploader

            # Create uploader with configured dynamodb resource
            uploader = HistoryUploader(dynamodb_resource=dynamodb, table_name=table_name)

            # Fetch league history
            result = uploader.fetch_league_history(str(league_id))

            if result:
                # Convert Decimal values to float for JSON compatibility
                result_converted = self._convert_decimal_to_float(result)
                self.logger.info(f"Successfully fetched league history: {result_converted.get('metadata', {}).get('total_seasons', 0)} seasons")
                return result_converted
            else:
                self.logger.info(f"No league history found for league {league_id}")
                return None

        except NoCredentialsError:
            self.logger.warning("AWS credentials not available, skipping league history fetch")
            return None
        except Exception as e:
            self.logger.warning(f"Failed to fetch league history: {e}")
            return None

    def _validate_historical_data(self, current_week: int, historical_data: List[Dict[str, Any]],
                                   regular_season_weeks: int) -> None:
        """
        Validate that all required historical weeks exist in DynamoDB.

        Args:
            current_week: The week being processed
            historical_data: List of historical week data from DynamoDB
            regular_season_weeks: Number of regular season weeks (from league settings)

        Raises:
            ValueError: If any weeks are missing from historical data
        """
        if current_week <= 1:
            return  # Week 1 has no historical data requirement

        # Only validate up to regular season weeks (playoff weeks don't require prior playoff data)
        max_week_to_validate = min(current_week - 1, regular_season_weeks)
        expected_weeks = set(range(1, max_week_to_validate + 1))
        found_weeks = {week_data.get('week') for week_data in historical_data}
        missing_weeks = expected_weeks - found_weeks

        if missing_weeks:
            raise ValueError(
                f"Missing historical data for weeks: {sorted(missing_weeks)}. "
                f"Cannot calculate accurate standings without complete historical data."
            )

    def _validate_team_matchups(self, week_data: Dict[str, Any], team_ids: set,
                                 week_num: int) -> None:
        """
        Validate that all teams have matchups in a regular season week.

        Args:
            week_data: Data for a single week
            team_ids: Set of all team IDs in the league
            week_num: The week number being validated

        Raises:
            ValueError: If any team is missing a matchup
        """
        # Collect all team IDs that appear in matchups
        teams_with_matchups = set()
        for matchup in week_data.get('matchups', []):
            home_id = matchup.get('home_team', {}).get('id')
            away_id = matchup.get('away_team', {}).get('id')
            if home_id:
                teams_with_matchups.add(home_id)
            if away_id:
                teams_with_matchups.add(away_id)

        missing_teams = team_ids - teams_with_matchups
        if missing_teams:
            raise ValueError(
                f"Teams with IDs {sorted(missing_teams)} have no matchup in week {week_num}. "
                f"All teams must have matchups during regular season weeks."
            )

    def _get_league_settings(self, current_data: Dict[str, Any]) -> Dict[str, int]:
        """
        Get league settings including regular season weeks and playoff team count.

        Args:
            current_data: Current week data

        Returns:
            Dictionary with regular_season_weeks and playoff_team_count
        """
        try:
            # Try to get from ESPN client
            try:
                from ..utils.espn_client import ESPNClient
            except ImportError:
                from src.utils.espn_client import ESPNClient

            league_id = current_data.get('league_id')
            if league_id:
                client = ESPNClient(league_id=league_id)
                league_info = client.get_league_info()
                return {
                    'regular_season_weeks': league_info.get('regular_season_count', 14),
                    'playoff_team_count': league_info.get('playoff_team_count', 6)
                }
        except Exception as e:
            self.logger.warning(f"Could not get league settings from ESPN: {e}")

        # Fallback defaults
        return {
            'regular_season_weeks': 14,
            'playoff_team_count': 6
        }

    def _create_playoff_context(self, current_data: Dict[str, Any], league_settings: Dict[str, int],
                                  all_weeks_data: List[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Create playoff context including full bracket structure.

        Args:
            current_data: Current week data with matchups
            league_settings: Dictionary with regular_season_weeks and playoff_team_count
            all_weeks_data: All weeks data including historical playoff weeks

        Returns:
            Playoff context dictionary with full bracket structure
        """
        week = current_data.get('week', 1)
        regular_season_weeks = league_settings.get('regular_season_weeks', 14)
        playoff_team_count = league_settings.get('playoff_team_count', 6)

        is_playoff_week = week > regular_season_weeks
        playoff_week_number = max(0, week - regular_season_weeks) if is_playoff_week else 0

        # Initialize bracket lists for current week
        championship_bracket = []
        consolation_bracket = []

        # Build full tournament bracket structure using historical data
        bracket_structure = self._build_bracket_structure(current_data, playoff_team_count,
                                                          all_weeks_data, regular_season_weeks)

        # Get teams that have been eliminated from championship bracket
        eliminated_team_ids = self._get_eliminated_team_ids(all_weeks_data, regular_season_weeks,
                                                            playoff_team_count)

        # Calculate what place each team is fighting for based on playoff progression
        team_fighting_for = self._calculate_team_fighting_positions(
            all_weeks_data, regular_season_weeks, playoff_team_count
        )

        if is_playoff_week:
            matchups = current_data.get('matchups', [])

            for matchup in matchups:
                home_team = matchup.get('home_team', {})
                away_team = matchup.get('away_team', {})

                home_id = home_team.get('id')
                away_id = away_team.get('id')
                home_standing = home_team.get('standing', 999)
                away_standing = away_team.get('standing', 999)

                # A game is a championship game if:
                # 1. Both teams started in top playoff_team_count (seeds 1-6)
                # 2. Neither team has been eliminated from championship bracket
                is_championship_game = (
                    home_standing <= playoff_team_count and
                    away_standing <= playoff_team_count and
                    home_id not in eliminated_team_ids and
                    away_id not in eliminated_team_ids
                )

                # Determine what place this matchup is fighting for
                # Use the better (lower) position between the two teams
                home_position = team_fighting_for.get(home_id, home_standing)
                away_position = team_fighting_for.get(away_id, away_standing)
                fighting_for_place = min(home_position, away_position)

                # For championship bracket games still in contention
                if is_championship_game:
                    # Semifinals fight for 1st (winner goes to finals)
                    # Finals fight for 1st
                    fighting_for_place = 1

                matchup_info = {
                    'home_team': {
                        'id': home_id,
                        'name': home_team.get('name', ''),
                        'seed': home_standing,
                        'logo': home_team.get('logo', '')
                    },
                    'away_team': {
                        'id': away_id,
                        'name': away_team.get('name', ''),
                        'seed': away_standing,
                        'logo': away_team.get('logo', '')
                    },
                    'home_score': matchup.get('home_score', 0),
                    'away_score': matchup.get('away_score', 0),
                    'is_complete': matchup.get('is_complete', False),
                    'winner_id': matchup.get('winner_id'),
                    'fighting_for_place': fighting_for_place
                }

                if is_championship_game:
                    championship_bracket.append(matchup_info)
                else:
                    consolation_bracket.append(matchup_info)

        # Sort consolation bracket by fighting_for_place (best positions first)
        consolation_bracket.sort(key=lambda m: m.get('fighting_for_place', 999))

        return {
            'is_playoff_week': is_playoff_week,
            # Final regular-season week: seeds are locked, so the report shows a playoff preview
            'is_preview_week': week == regular_season_weeks,
            'playoff_week_number': playoff_week_number,
            'regular_season_weeks': regular_season_weeks,
            'playoff_team_count': playoff_team_count,
            'championship_bracket': championship_bracket,
            'consolation_bracket': consolation_bracket,
            'bracket_structure': bracket_structure
        }

    def _calculate_team_fighting_positions(self, all_weeks_data: List[Dict[str, Any]],
                                            regular_season_weeks: int,
                                            playoff_team_count: int) -> Dict[int, int]:
        """
        Calculate what place each team is currently fighting for based on playoff progression.

        In a ladder playoff format:
        - Winners advance to fight for better positions
        - Losers drop to fight for worse positions
        - Championship bracket losers drop to consolation positions

        Args:
            all_weeks_data: All weeks data including historical playoff weeks
            regular_season_weeks: Number of regular season weeks
            playoff_team_count: Number of teams in championship bracket (usually 6)

        Returns:
            Dictionary mapping team_id to the position they're fighting for
        """
        # Initialize with seed positions
        team_positions = {}  # team_id -> current fighting position

        if not all_weeks_data:
            return team_positions

        # Get all teams and initialize their fighting position to their seed
        current_data = all_weeks_data[-1]
        for division in current_data.get('divisions', []):
            for team in division.get('teams', []):
                team_id = team.get('id')
                seed = team.get('standing', 999)
                if team_id:
                    team_positions[team_id] = seed

        # Track eliminated teams from championship bracket
        eliminated_from_championship = set()

        # Process historical playoff weeks to update positions
        for week_data in all_weeks_data[:-1]:  # Exclude current week
            week_num = week_data.get('week', 0)
            if week_num <= regular_season_weeks:
                continue  # Skip regular season weeks

            playoff_week = week_num - regular_season_weeks

            # Process each matchup to update positions
            for matchup in week_data.get('matchups', []):
                home_team = matchup.get('home_team', {})
                away_team = matchup.get('away_team', {})
                home_id = home_team.get('id')
                away_id = away_team.get('id')
                home_seed = home_team.get('standing', 999)
                away_seed = away_team.get('standing', 999)
                home_score = matchup.get('home_score', 0)
                away_score = matchup.get('away_score', 0)

                if home_score == away_score or home_id is None or away_id is None:
                    continue  # Skip ties or incomplete data

                winner_id = home_id if home_score > away_score else away_id
                loser_id = away_id if home_score > away_score else home_id
                winner_seed = home_seed if home_score > away_score else away_seed
                loser_seed = away_seed if home_score > away_score else home_seed

                # Check if this was a championship bracket game
                is_champ_game = (
                    home_seed <= playoff_team_count and
                    away_seed <= playoff_team_count and
                    home_id not in eliminated_from_championship and
                    away_id not in eliminated_from_championship
                )

                if is_champ_game:
                    # Loser of championship bracket game drops to consolation
                    eliminated_from_championship.add(loser_id)

                    # Championship bracket losers fight for positions based on round:
                    # QF losers (playoff week 1): fight for 5th place
                    # SF losers (playoff week 2): fight for 3rd place
                    if playoff_week == 1:
                        team_positions[loser_id] = 5  # QF losers fight for 5th
                    elif playoff_week == 2:
                        team_positions[loser_id] = 3  # SF losers fight for 3rd

                    # Winner stays in championship contention (fighting for 1st)
                    team_positions[winner_id] = 1
                else:
                    # Consolation bracket game - ladder movement
                    winner_current = team_positions.get(winner_id, winner_seed)
                    loser_current = team_positions.get(loser_id, loser_seed)

                    # The position being contested is the better of the two positions
                    contested_position = min(winner_current, loser_current)

                    # Winner gets/keeps the better position
                    team_positions[winner_id] = contested_position

                    # Loser drops to worse position (contested_position + 2 for standard ladder)
                    # In a 12-team league with 6-team championship:
                    # Positions 7,8 -> winner at 7, loser at 9 (moves to 9th place fight)
                    # Positions 9,10 -> winner at 9, loser at 11
                    # Positions 11,12 -> winner at 11, loser at 12
                    if contested_position <= 8:
                        team_positions[loser_id] = 9
                    elif contested_position <= 10:
                        team_positions[loser_id] = 11
                    else:
                        team_positions[loser_id] = 12

        return team_positions

    def _get_eliminated_team_ids(self, all_weeks_data: List[Dict[str, Any]],
                                  regular_season_weeks: int, playoff_team_count: int) -> set:
        """
        Get team IDs that have been eliminated from championship bracket in previous playoff weeks.

        A team is eliminated when they lose a championship bracket game.

        Args:
            all_weeks_data: All weeks data including historical playoff weeks
            regular_season_weeks: Number of regular season weeks
            playoff_team_count: Number of teams in championship bracket

        Returns:
            Set of team IDs that have been eliminated
        """
        eliminated = set()

        if not all_weeks_data:
            return eliminated

        # Get the current week number
        current_week = all_weeks_data[-1].get('week', 1)

        # Process only historical playoff weeks (not current week)
        for week_data in all_weeks_data[:-1]:  # Exclude current week
            week_num = week_data.get('week', 0)
            if week_num <= regular_season_weeks:
                continue  # Skip regular season weeks

            # Look at matchups and find losers in championship bracket games
            for matchup in week_data.get('matchups', []):
                home_team = matchup.get('home_team', {})
                away_team = matchup.get('away_team', {})

                home_id = home_team.get('id')
                away_id = away_team.get('id')
                home_standing = home_team.get('standing', 999)
                away_standing = away_team.get('standing', 999)

                # This was a championship bracket game if both teams have seeds in top playoff_team_count
                # and neither was previously eliminated
                if (home_standing <= playoff_team_count and
                    away_standing <= playoff_team_count and
                    home_id not in eliminated and
                    away_id not in eliminated):

                    home_score = matchup.get('home_score', 0)
                    away_score = matchup.get('away_score', 0)

                    # The loser is eliminated from championship bracket
                    if home_score > away_score:
                        eliminated.add(away_id)
                    elif away_score > home_score:
                        eliminated.add(home_id)
                    # Ties don't eliminate anyone (unusual in playoffs)

        return eliminated

    def _build_bracket_structure(self, current_data: Dict[str, Any], playoff_team_count: int,
                                   all_weeks_data: List[Dict[str, Any]] = None,
                                   regular_season_weeks: int = 14) -> Dict[str, Any]:
        """
        Build full March Madness-style bracket structure from team standings and historical playoff data.

        For a 6-team playoff:
        - Seeds 1 and 2 get byes
        - Quarterfinals: #3 vs #6, #4 vs #5
        - Semifinals: #1 vs QF winner (lower seed), #2 vs QF winner (higher seed)
        - Finals: SF winners

        Args:
            current_data: Current week data
            playoff_team_count: Number of playoff teams (typically 6)
            all_weeks_data: All weeks data including historical playoff weeks
            regular_season_weeks: Number of regular season weeks

        Returns:
            Bracket structure with all rounds
        """
        # Get playoff teams from divisions data, sorted by standing
        playoff_teams = []
        divisions = current_data.get('divisions', [])

        for division in divisions:
            for team in division.get('teams', []):
                standing = team.get('standing', 999)
                if standing <= playoff_team_count:
                    playoff_teams.append({
                        'id': team.get('id'),
                        'name': team.get('name', ''),
                        'seed': standing,
                        'logo': team.get('logo', ''),
                        'wins': team.get('wins', 0),
                        'losses': team.get('losses', 0)
                    })

        # Sort by seed
        playoff_teams.sort(key=lambda t: t['seed'])

        # Find teams by seed
        teams_by_seed = {t['seed']: t for t in playoff_teams}

        # Also create lookup by team ID for resolving winners
        teams_by_id = {t['id']: t for t in playoff_teams}

        # Collect matchup results from ALL playoff weeks (historical + current)
        matchup_results = self._collect_playoff_matchup_results(all_weeks_data, regular_season_weeks)

        # Add current week matchups -- only once the playoffs have started. In the
        # final regular-season week (the playoff preview) a regular-season game
        # between, say, seeds 3 and 6 would otherwise fill in a quarterfinal result.
        current_week = current_data.get('week', 1)
        current_matchups = current_data.get('matchups', []) if current_week > regular_season_weeks else []
        for m in current_matchups:
            home = m.get('home_team', {})
            away = m.get('away_team', {})
            key = tuple(sorted([home.get('standing', 0), away.get('standing', 0)]))
            matchup_results[key] = {
                'home_team': home,
                'away_team': away,
                'home_score': m.get('home_score', 0),
                'away_score': m.get('away_score', 0),
                'is_complete': m.get('is_complete', False),
                'winner_id': m.get('winner_id')
            }

        # Build quarterfinals
        qf1 = self._build_matchup_slot(teams_by_seed.get(3), teams_by_seed.get(6), matchup_results.get((3, 6)))
        qf2 = self._build_matchup_slot(teams_by_seed.get(4), teams_by_seed.get(5), matchup_results.get((4, 5)))

        # Resolve QF winners - use teams_by_id to get full team info
        qf1_winner = qf1.get('winner')
        qf2_winner = qf2.get('winner')

        # If we have a winner with an ID but missing full info, look it up
        if qf1_winner and qf1_winner.get('id') and not qf1_winner.get('logo'):
            full_team = teams_by_id.get(qf1_winner.get('id'))
            if full_team:
                qf1_winner = full_team
                qf1['winner'] = full_team

        if qf2_winner and qf2_winner.get('id') and not qf2_winner.get('logo'):
            full_team = teams_by_id.get(qf2_winner.get('id'))
            if full_team:
                qf2_winner = full_team
                qf2['winner'] = full_team

        # Build semifinals (with byes)
        # SF1: #2 seed vs winner of QF1 (#3 vs #6)
        sf1_opponent = qf1_winner if qf1.get('is_complete') else {'name': 'Winner of #3/#6', 'seed': None}

        # Try to find SF1 result - need to check matchup between seed 2 and QF1 winner's seed
        sf1_result = None
        if qf1_winner and qf1_winner.get('seed'):
            sf1_result = matchup_results.get((2, qf1_winner['seed']))
        if not sf1_result:
            sf1_result = matchup_results.get((2, 3)) or matchup_results.get((2, 6))

        sf1 = self._build_matchup_slot(teams_by_seed.get(2), sf1_opponent, sf1_result)

        # SF2: #1 seed vs winner of QF2 (#4 vs #5)
        sf2_opponent = qf2_winner if qf2.get('is_complete') else {'name': 'Winner of #4/#5', 'seed': None}

        # Try to find SF2 result
        sf2_result = None
        if qf2_winner and qf2_winner.get('seed'):
            sf2_result = matchup_results.get((1, qf2_winner['seed']))
        if not sf2_result:
            sf2_result = matchup_results.get((1, 4)) or matchup_results.get((1, 5))

        sf2 = self._build_matchup_slot(teams_by_seed.get(1), sf2_opponent, sf2_result)

        # Resolve SF winners
        sf1_winner = sf1.get('winner')
        sf2_winner = sf2.get('winner')

        if sf1_winner and sf1_winner.get('id') and not sf1_winner.get('logo'):
            full_team = teams_by_id.get(sf1_winner.get('id'))
            if full_team:
                sf1_winner = full_team
                sf1['winner'] = full_team

        if sf2_winner and sf2_winner.get('id') and not sf2_winner.get('logo'):
            full_team = teams_by_id.get(sf2_winner.get('id'))
            if full_team:
                sf2_winner = full_team
                sf2['winner'] = full_team

        # Build finals
        finals_team1 = sf1_winner if sf1.get('is_complete') else {'name': 'Winner SF1', 'seed': None}
        finals_team2 = sf2_winner if sf2.get('is_complete') else {'name': 'Winner SF2', 'seed': None}

        # Try to find finals result
        finals_result = None
        if sf1_winner and sf2_winner and sf1_winner.get('seed') and sf2_winner.get('seed'):
            finals_result = matchup_results.get(tuple(sorted([sf1_winner['seed'], sf2_winner['seed']])))

        finals = self._build_matchup_slot(finals_team1, finals_team2, finals_result)

        return {
            'playoff_teams': playoff_teams,
            'rounds': {
                'quarterfinals': [qf1, qf2],
                'semifinals': [sf1, sf2],
                'finals': [finals]
            },
            'bye_teams': [teams_by_seed.get(1), teams_by_seed.get(2)]
        }

    def _collect_playoff_matchup_results(self, all_weeks_data: List[Dict[str, Any]],
                                          regular_season_weeks: int) -> Dict[tuple, Dict[str, Any]]:
        """
        Collect matchup results from all historical playoff weeks.

        Args:
            all_weeks_data: All weeks data
            regular_season_weeks: Number of regular season weeks

        Returns:
            Dictionary mapping (seed1, seed2) tuples to matchup results
        """
        results = {}

        if not all_weeks_data:
            return results

        # Process historical playoff weeks (exclude current week)
        for week_data in all_weeks_data[:-1]:
            week_num = week_data.get('week', 0)
            if week_num <= regular_season_weeks:
                continue  # Skip regular season weeks

            for m in week_data.get('matchups', []):
                home = m.get('home_team', {})
                away = m.get('away_team', {})
                home_standing = home.get('standing', 0)
                away_standing = away.get('standing', 0)

                if home_standing > 0 and away_standing > 0:
                    key = tuple(sorted([home_standing, away_standing]))
                    results[key] = {
                        'home_team': home,
                        'away_team': away,
                        'home_score': m.get('home_score', 0),
                        'away_score': m.get('away_score', 0),
                        'is_complete': m.get('is_complete', False),
                        'winner_id': m.get('winner_id')
                    }

        return results

    def _build_matchup_slot(self, team1: Optional[Dict], team2: Optional[Dict],
                            result: Optional[Dict]) -> Dict[str, Any]:
        """Build a single matchup slot for the bracket."""
        slot = {
            'team1': team1 or {'name': 'TBD', 'seed': None},
            'team2': team2 or {'name': 'TBD', 'seed': None},
            'is_complete': False,
            'team1_score': None,
            'team2_score': None,
            'winner': None
        }

        if result and result.get('is_complete'):
            slot['is_complete'] = True
            # Determine which team is team1 and team2 based on seeds
            home_seed = result.get('home_team', {}).get('standing', 0)
            away_seed = result.get('away_team', {}).get('standing', 0)

            if team1 and team1.get('seed') == home_seed:
                slot['team1_score'] = result.get('home_score')
                slot['team2_score'] = result.get('away_score')
            else:
                slot['team1_score'] = result.get('away_score')
                slot['team2_score'] = result.get('home_score')

            # Determine winner
            if result.get('home_score', 0) > result.get('away_score', 0):
                winner_seed = home_seed
            else:
                winner_seed = away_seed

            slot['winner'] = team1 if team1 and team1.get('seed') == winner_seed else team2

        return slot

    @staticmethod
    def _playoff_tier(rank: Any, playoff_team_count: int, bye_count: int) -> str:
        """'bye', 'playoffs' or 'out' for an overall rank (= playoff seed)."""
        if not isinstance(rank, int) or rank <= 0:
            return 'out'
        if rank <= bye_count:
            return 'bye'
        return 'playoffs' if rank <= playoff_team_count else 'out'

    @staticmethod
    def _playoff_race_summary(name: Any, seed_before: Any, record_before: str, tier_before: str,
                              seed_after: Any, record_after: str, tier_after: str,
                              hunt_playoffs: bool, hunt_bye: bool, result: Dict[str, Any]) -> str:
        """One plain-English sentence on a team's final week, for the newsletter to quote.

        Spelled out in code because the model misread the tier/outcome fields (calling a
        team that chased the last playoff spot a bye contender, and a team that climbed
        from #2 to #1 one that "held" #1).
        """
        tier_words = {'bye': 'a first-round bye', 'playoffs': 'a playoff spot without a bye',
                      'out': 'no playoff spot'}
        if tier_before == 'bye':
            stakes = 'holding a first-round bye'
        elif tier_before == 'playoffs':
            stakes = ('holding a playoff spot and one win from a bye' if hunt_bye
                      else 'holding a playoff spot')
        elif hunt_playoffs:
            stakes = 'one win from the last playoff spot'
        else:
            stakes = 'already out of the playoff race'
        verb = {'W': 'beat', 'L': 'lost to', 'T': 'tied'}.get(result.get('result'), 'played')
        game = (f"{verb} {result.get('opponent')} {float(result.get('team_score') or 0):.1f}-"
                f"{float(result.get('opponent_score') or 0):.1f}" if result else 'did not play')
        if seed_before == seed_after:
            movement = f"stayed at #{seed_after}"
        else:
            movement = f"{'rose' if (seed_after or 99) < (seed_before or 99) else 'fell'} from #{seed_before} to #{seed_after}"
        if tier_after == tier_before == 'out':
            ending = 'missed the playoffs'
        elif tier_after == tier_before:
            ending = f"kept {tier_words[tier_after]}"
        elif tier_words[tier_after] == 'no playoff spot':
            ending = 'missed the playoffs'
        else:
            ending = f"{'earned' if tier_after == 'bye' or tier_before == 'out' else 'dropped to'} {tier_words[tier_after]}"
        return (f"{name} entered the final week at #{seed_before} ({record_before}), {stakes}; "
                f"{game}; {movement} ({record_after}) and {ending}.")

    def _calculate_playoff_race(self, all_weeks_data: List[Dict[str, Any]],
                                team_standings: Dict[Any, Dict[str, Any]],
                                regular_season_weeks: int,
                                playoff_team_count: int = 6) -> Optional[Dict[str, Any]]:
        """
        Summarize how the final regular-season week decided the playoff field.

        Compares the standings entering the final week (recomputed from every earlier
        week with the same ranking rules, so they are the seeds teams held going in)
        with the final standings. Everything is pre-computed so the newsletter never has
        to work out seeds, tiers or stakes itself.

        "In the hunt" means within one win of the line (the 6th seed's wins for a
        playoff spot, the 2nd seed's for a bye) entering the week, i.e. the final game
        could still matter. It ignores tiebreak math, so a team may be listed as in the
        hunt even if a tiebreaker had already settled its fate.

        Returns None unless the current week is the final regular-season week.
        """
        if not all_weeks_data:
            return None
        current = all_weeks_data[-1]
        week = current.get('week') or 0
        if week != regular_season_weeks:
            return None
        prior = [w for w in all_weeks_data[:-1] if 0 < w.get('week', 0) < week]
        if not prior:
            return None
        # Label teams with their latest names (a team renamed mid-season must not split
        # in two): standings take team metadata from the last week passed in.
        prior = prior[:-1] + [{**prior[-1], 'divisions': current.get('divisions', [])}]
        before = self._calculate_team_standings(prior, week - 1, regular_season_weeks)

        bye_count = 2 if playoff_team_count == 6 else 0
        tier_level = {'out': 0, 'playoffs': 1, 'bye': 2}

        def by_rank(standings: Dict[Any, Dict[str, Any]], rank: int) -> Optional[Dict[str, Any]]:
            return next((t for t in standings.values() if t.get('overall_rank') == rank), None)

        def record(t: Dict[str, Any]) -> str:
            ties = t.get('ties', 0)
            return f"{t.get('wins', 0)}-{t.get('losses', 0)}" + (f"-{ties}" if ties else "")

        cut = by_rank(before, playoff_team_count)
        bye_cut = by_rank(before, bye_count) if bye_count else None
        cut_wins = cut.get('wins', 0) if cut else 0
        bye_cut_wins = bye_cut.get('wins', 0) if bye_cut else None

        # This week's result per team id
        results: Dict[Any, Dict[str, Any]] = {}
        for m in current.get('matchups', []):
            home, away = m.get('home_team', {}), m.get('away_team', {})
            hs, as_ = m.get('home_score', 0) or 0, m.get('away_score', 0) or 0
            for team, opp, ts, os_ in ((home, away, hs, as_), (away, home, as_, hs)):
                results[team.get('id')] = {
                    'opponent': opp.get('name'),
                    'opponent_id': opp.get('id'),
                    'result': 'W' if ts > os_ else ('L' if ts < os_ else 'T'),
                    'team_score': round(float(ts), 2),
                    'opponent_score': round(float(os_), 2),
                }

        teams = []
        for team_id, after in team_standings.items():
            prev = before.get(team_id)
            if not prev:
                continue
            seed_before, seed_after = prev.get('overall_rank'), after.get('overall_rank')
            tier_before = self._playoff_tier(seed_before, playoff_team_count, bye_count)
            tier_after = self._playoff_tier(seed_after, playoff_team_count, bye_count)
            wins_before = prev.get('wins', 0)
            hunt_playoffs = tier_before != 'out' or wins_before >= cut_wins - 1
            hunt_bye = bye_cut_wins is not None and (tier_before == 'bye' or wins_before >= bye_cut_wins - 1)
            res = results.get(team_id, {})
            change = tier_level[tier_after] - tier_level[tier_before]
            if change > 0:
                outcome = 'seized'          # moved up a tier (into the playoffs / onto a bye)
            elif change < 0:
                outcome = 'blew_it'         # fell a tier (out of the playoffs / off a bye)
            elif tier_after == 'out' and hunt_playoffs:
                outcome = 'won_but_not_enough' if res.get('result') == 'W' else 'missed_chance'
            elif tier_after == 'out':
                outcome = 'already_eliminated'
            elif res.get('result') == 'L':
                outcome = 'backed_in'       # lost the final game and kept its tier anyway
            else:
                outcome = 'held'
            teams.append({
                'team_id': team_id,
                'team': after.get('name'),
                'summary': self._playoff_race_summary(
                    after.get('name'), seed_before, record(prev), tier_before, seed_after,
                    record(after), tier_after, hunt_playoffs, hunt_bye, res),
                'division': after.get('division'),
                'seed_entering_week': seed_before,
                'record_entering_week': record(prev),
                'tier_entering_week': tier_before,
                'final_seed': seed_after,
                'final_record': record(after),
                'final_tier': tier_after,
                'seed_change': (seed_before - seed_after) if isinstance(seed_before, int) and isinstance(seed_after, int) else None,
                'in_the_hunt_for_playoffs': hunt_playoffs,
                'in_the_hunt_for_bye': hunt_bye,
                'outcome': outcome,
                'final_week_result': {k: v for k, v in res.items() if k != 'opponent_id'},
            })
        teams.sort(key=lambda t: t['final_seed'] or 999)
        by_id = {t['team_id']: t for t in teams}

        # Games that touched the race: a team changed tier, or a team in the hunt played.
        deciding_games = []
        for m in current.get('matchups', []):
            hid, aid = m.get('home_team', {}).get('id'), m.get('away_team', {}).get('id')
            h, a = by_id.get(hid), by_id.get(aid)
            if not h or not a:
                continue
            relevant = (h['outcome'] in ('seized', 'blew_it') or a['outcome'] in ('seized', 'blew_it')
                        or h['in_the_hunt_for_playoffs'] or a['in_the_hunt_for_playoffs'])
            if not relevant:
                continue
            winner, loser = (h, a) if h['final_week_result'].get('result') == 'W' else (a, h)
            consequences = []
            for t in (winner, loser):
                if t['seed_entering_week'] != t['final_seed']:
                    consequences.append(f"{t['team']} went from the #{t['seed_entering_week']} seed to #{t['final_seed']}")
                else:
                    consequences.append(f"{t['team']} stayed at #{t['final_seed']}")
                if t['outcome'] == 'seized':
                    consequences.append(f"{t['team']} moved up to {'a first-round bye' if t['final_tier'] == 'bye' else 'a playoff spot'}")
                elif t['outcome'] == 'blew_it':
                    consequences.append(f"{t['team']} fell to {'no bye' if t['final_tier'] == 'playoffs' else 'out of the playoffs'}")
            deciding_games.append({
                'winner': winner['team'],
                'loser': loser['team'],
                'winner_score': winner['final_week_result'].get('team_score'),
                'loser_score': loser['final_week_result'].get('team_score'),
                'consequences': consequences,
            })

        # Teams that ended up below the line or fell a tier, plus the league basement.
        lowest = min(teams, key=lambda t: t['final_week_result'].get('team_score', 1e9)) if teams else None
        shame_candidates = []
        for t in teams:
            reasons = []
            if t['outcome'] == 'blew_it':
                reasons.append('fell a tier in the final week')
            if t['outcome'] == 'missed_chance':
                reasons.append('was within a win of the playoffs and lost the final game')
            if t['final_seed'] == len(teams):
                reasons.append('finished last in the league')
            if lowest and t['team_id'] == lowest['team_id']:
                reasons.append('lowest score of the final week')
            if reasons:
                shame_candidates.append({'team': t['team'], 'final_seed': t['final_seed'],
                                         'final_record': t['final_record'], 'reasons': reasons})

        for t in teams:
            t.pop('team_id', None)
        return {
            'final_regular_season_week': week,
            'playoff_team_count': playoff_team_count,
            'bye_count': bye_count,
            'playoff_line_entering_week': {'seed': playoff_team_count, 'team': cut.get('name') if cut else None,
                                           'record': record(cut) if cut else None},
            'bye_line_entering_week': ({'seed': bye_count, 'team': bye_cut.get('name'), 'record': record(bye_cut)}
                                       if bye_cut else None),
            'teams': teams,
            'deciding_games': deciding_games,
            'shame_candidates': shame_candidates,
        }

    @staticmethod
    def _playoff_team_profile(team: Dict[str, Any], standings_by_name: Dict[str, Dict[str, Any]],
                              team_week_by_week: Dict[str, List[Dict[str, Any]]],
                              leaders: Dict[str, Any], rsw: int) -> Dict[str, Any]:
        """Regular-season profile of a playoff team (record, scoring, recent form, top
        scorer), plus its playoff results so far once the playoffs have started."""
        name = team.get('name')
        st = standings_by_name.get(name, {})
        all_games = team_week_by_week.get(name, [])
        games = [g for g in all_games if (g.get('week') or 0) <= rsw]
        scores = [g.get('team_score') for g in games if g.get('team_score') is not None]
        last_three = games[-3:]

        def brief(g: Dict[str, Any]) -> Dict[str, Any]:
            return {'week': g.get('week'), 'opponent': g.get('opponent_name'), 'result': g.get('result'),
                    'team_score': g.get('team_score'), 'opponent_score': g.get('opponent_score')}

        out = {
            'seed': team.get('seed'),
            'team': name,
            'record': f"{st.get('wins', team.get('wins'))}-{st.get('losses', team.get('losses'))}",
            'points_for': round(float(st['points_for']), 1) if st.get('points_for') is not None else None,
            'points_against': round(float(st['points_against']), 1) if st.get('points_against') is not None else None,
            'points_per_game': round(sum(scores) / len(scores), 1) if scores else None,
            'season_high': max(scores) if scores else None,
            'season_low': min(scores) if scores else None,
            'last_three_weeks': [brief(g) for g in last_three],
            'last_three_record': (f"{sum(g.get('result') == 'W' for g in last_three)}-"
                                  f"{sum(g.get('result') == 'L' for g in last_three)}"),
        }
        if name in leaders:
            out['top_scorer'] = {'player': leaders[name].get('player_name'), 'season_points': leaders[name].get('points')}
        playoff_games = [brief(g) for g in all_games if (g.get('week') or 0) > rsw]
        if playoff_games:
            out['playoff_results'] = playoff_games
        return out

    @staticmethod
    def _season_series(a: str, b: str, team_week_by_week: Dict[str, List[Dict[str, Any]]],
                       rsw: int) -> List[Dict[str, Any]]:
        """This season's regular-season meetings between teams ``a`` and ``b``."""
        return [
            {'week': g.get('week'), 'winner': a if g.get('result') == 'W' else (b if g.get('result') == 'L' else None),
             'score': f"{a} {g.get('team_score')} - {b} {g.get('opponent_score')}"}
            for g in team_week_by_week.get(a, []) if g.get('opponent_name') == b and (g.get('week') or 0) <= rsw
        ]

    @staticmethod
    def _ordinal(n: int) -> str:
        suffix = 'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
        return f"{n}{suffix}"

    @staticmethod
    def _build_playoff_week(playoff_context: Dict[str, Any],
                            team_standings: List[Dict[str, Any]],
                            team_week_by_week: Dict[str, List[Dict[str, Any]]],
                            standings_insights: Dict[str, Any],
                            matchups: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        Pre-computed playoff picture for a playoff week's newsletter: the round, each
        championship-bracket result with its consequence, who is eliminated and who is
        still alive, the consolation games, and the next round's pairings with team
        profiles. ``matchups`` are the condensed current-week matchups (for the
        home-field bonus). Returns None outside the playoffs.
        """
        if not playoff_context.get('is_playoff_week'):
            return None
        bracket = playoff_context.get('bracket_structure') or {}
        rounds = bracket.get('rounds') or {}
        playoff_teams = bracket.get('playoff_teams') or []
        if not playoff_teams:
            return None

        rsw = playoff_context.get('regular_season_weeks', 14)
        number = playoff_context.get('playoff_week_number', 0)
        week = rsw + number
        round_name = {1: 'quarterfinals', 2: 'semifinals', 3: 'championship'}.get(number, 'playoffs')
        standings_by_name = {t.get('name'): t for t in team_standings}
        leaders = (standings_insights.get('season_top_scorers') or {}).get('team_leaders') or {}

        bonuses = {}
        for m in matchups:
            home = m.get('home_team') or {}
            away = m.get('away_team') or {}
            if home.get('home_field_bonus'):
                bonuses[frozenset((home.get('name'), away.get('name')))] = (home.get('name'), home['home_field_bonus'])

        def ref(team: Dict[str, Any]) -> Dict[str, Any]:
            return {'seed': team.get('seed'), 'team': team.get('name')}

        def label(team: Dict[str, Any]) -> str:
            return f"#{team.get('seed')} {team.get('name')}"

        def game(info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
            home, away = info.get('home_team') or {}, info.get('away_team') or {}
            hs, as_ = info.get('home_score') or 0, info.get('away_score') or 0
            if hs == as_:
                return None  # unplayed or tied: no result to report
            (winner, ws), (loser, ls) = ((home, hs), (away, as_)) if hs > as_ else ((away, as_), (home, hs))
            out = {
                'winner': {**ref(winner), 'score': ws},
                'loser': {**ref(loser), 'score': ls},
                'margin': round(ws - ls, 2),
            }
            bonus = bonuses.get(frozenset((home.get('name'), away.get('name'))))
            if bonus:
                out['home_field_bonus'] = {'team': bonus[0], 'points': bonus[1]}
                out['decided_by_home_field_bonus'] = bonus[0] == winner.get('name') and (ws - ls) < bonus[1]
            return out

        def find_slot(slots: List[Dict[str, Any]], team_id: Any) -> Optional[Dict[str, Any]]:
            for slot in slots:
                if team_id is not None and team_id in ((slot.get('team1') or {}).get('id'), (slot.get('team2') or {}).get('id')):
                    return slot
            return None

        def opponent_in(slot: Optional[Dict[str, Any]], team_id: Any) -> Optional[Dict[str, Any]]:
            if not slot:
                return None
            t1, t2 = slot.get('team1') or {}, slot.get('team2') or {}
            other = t2 if t1.get('id') == team_id else t1
            return other if other.get('id') is not None else None

        championship_games, alive, eliminated_now = [], [], []
        for info in playoff_context.get('championship_bracket') or []:
            g = game(info)
            if not g:
                continue
            home, away = info['home_team'], info['away_team']
            winner, loser = (home, away) if g['winner']['team'] == home.get('name') else (away, home)
            g['round'] = round_name
            if number == 1:
                nxt = opponent_in(find_slot(rounds.get('semifinals') or [], winner.get('id')), winner.get('id'))
                g['consequence'] = (
                    f"{label(winner)} advances to the semifinals (week {week + 1})"
                    + (f" against {label(nxt)}, who had a first-round bye" if nxt else "")
                    + f". {label(loser)} is eliminated from the title race and drops to the consolation bracket."
                )
            elif number == 2:
                nxt = opponent_in(find_slot(rounds.get('finals') or [], winner.get('id')), winner.get('id'))
                g['consequence'] = (
                    f"{label(winner)} advances to the championship game (week {week + 1})"
                    + (f" against {label(nxt)}" if nxt else "")
                    + f". {label(loser)} is eliminated from the title race and will play for third place."
                )
            elif number == 3:
                g['consequence'] = (f"{label(winner)} wins the league championship. "
                                    f"{label(loser)} finishes as the runner-up.")
            else:
                g['consequence'] = f"{label(winner)} advances. {label(loser)} is eliminated from the title race."
            championship_games.append(g)
            alive.append(ref(winner))
            eliminated_now.append(ref(loser))

        byes = []
        if number == 1:
            byes = [ref(t) for t in (bracket.get('bye_teams') or []) if t]
            alive.extend(byes)
        alive.sort(key=lambda t: t.get('seed') or 99)
        settled = {t['team'] for t in alive} | {t['team'] for t in eliminated_now}

        consolation_games = []
        for info in playoff_context.get('consolation_bracket') or []:
            g = game(info)
            if not g:
                continue
            place = info.get('fighting_for_place')
            if isinstance(place, int):
                g['playing_for_place'] = place
                g['stakes'] = (f"decides {AggregateStage._ordinal(place)} place" if number >= 3
                               else f"winner stays in line for {AggregateStage._ordinal(place)} place")
            g['title_contender'] = False
            consolation_games.append(g)

        result: Dict[str, Any] = {
            'round': round_name,
            'playoff_week_number': number,
            'week': week,
            'seeds': [{'seed': t.get('seed'), 'team': t.get('name'),
                       'regular_season_record': f"{t.get('wins')}-{t.get('losses')}"} for t in playoff_teams],
            'championship_games': championship_games,
            'eliminated_this_week': eliminated_now,
            'eliminated_in_earlier_rounds': [ref(t) for t in playoff_teams
                                             if number > 1 and t.get('name') not in settled],
            'still_alive_for_title': alive,
            'consolation_games': consolation_games,
        }
        if byes:
            result['first_round_byes_did_not_play'] = byes

        if number == 3 and championship_games:
            final = championship_games[0]
            result['champion'] = {k: final['winner'][k] for k in ('seed', 'team')}
            result['runner_up'] = {k: final['loser'][k] for k in ('seed', 'team')}
            result['still_alive_for_title'] = []

        # Next round's pairings, once every slot is known.
        next_key, next_name = {1: ('semifinals', 'semifinals'), 2: ('finals', 'championship')}.get(number, (None, None))
        slots = rounds.get(next_key) or [] if next_key else []
        if slots and all((s.get('team1') or {}).get('id') is not None and (s.get('team2') or {}).get('id') is not None
                         for s in slots):
            bye_names = {t['team'] for t in byes}
            games = []
            for slot in slots:
                t1, t2 = sorted((slot['team1'], slot['team2']), key=lambda t: t.get('seed') or 99)
                profiles = []
                for t in (t1, t2):
                    prof = AggregateStage._playoff_team_profile(t, standings_by_name, team_week_by_week, leaders, rsw)
                    if t.get('name') in bye_names:
                        prof['had_first_round_bye'] = True
                    profiles.append(prof)
                meetings = AggregateStage._season_series(t1.get('name'), t2.get('name'), team_week_by_week, rsw)
                wins1 = sum(m['winner'] == t1.get('name') for m in meetings)
                wins2 = sum(m['winner'] == t2.get('name') for m in meetings)
                games.append({
                    'higher_seed': profiles[0],
                    'lower_seed': profiles[1],
                    'home_field_bonus_goes_to': t1.get('name') if bonuses else None,
                    'season_series': meetings,
                    'season_series_summary': (f"{t1.get('name')} {wins1}-{wins2}" if meetings
                                              else "did not play each other in the regular season"),
                })
            result['next_round'] = {'round': next_name, 'week': week + 1, 'games': games}
        return result

    @staticmethod
    def _build_playoff_preview(playoff_context: Dict[str, Any],
                               team_standings: List[Dict[str, Any]],
                               team_week_by_week: Dict[str, List[Dict[str, Any]]],
                               standings_insights: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """
        Pre-computed quarterfinal preview for the final regular-season week's newsletter:
        each bye and quarterfinal team's season profile, recent form and season series.
        Returns None outside the preview week or when the seeds are incomplete.
        """
        if not playoff_context.get('is_preview_week'):
            return None
        bracket = playoff_context.get('bracket_structure') or {}
        rounds = bracket.get('rounds') or {}
        qfs = rounds.get('quarterfinals') or []
        sfs = rounds.get('semifinals') or []
        if len(bracket.get('playoff_teams') or []) < playoff_context.get('playoff_team_count', 6) or not qfs:
            return None

        standings_by_name = {t.get('name'): t for t in team_standings}
        leaders = (standings_insights.get('season_top_scorers') or {}).get('team_leaders') or {}
        rsw = playoff_context.get('regular_season_weeks', 14)

        def profile(team: Dict[str, Any]) -> Dict[str, Any]:
            return AggregateStage._playoff_team_profile(team, standings_by_name, team_week_by_week, leaders, rsw)

        def series(a: str, b: str) -> List[Dict[str, Any]]:
            return AggregateStage._season_series(a, b, team_week_by_week, rsw)

        # SF slot i: bye team (team1) waits for the winner of QF i (see _build_bracket_structure).
        quarterfinals = []
        for i, qf in enumerate(qfs):
            t1, t2 = qf.get('team1') or {}, qf.get('team2') or {}
            games = series(t1.get('name'), t2.get('name'))
            higher_wins = sum(g['winner'] == t1.get('name') for g in games)
            lower_wins = sum(g['winner'] == t2.get('name') for g in games)
            waiting = (sfs[i].get('team1') if i < len(sfs) else None) or {}
            quarterfinals.append({
                'week': rsw + 1,
                'higher_seed': profile(t1),
                'lower_seed': profile(t2),
                'season_series': games,
                'season_series_summary': (f"{t1.get('name')} {higher_wins}-{lower_wins}" if games
                                          else "did not play each other this season"),
                'winner_faces_in_semifinal': {'seed': waiting.get('seed'), 'team': waiting.get('name')} if waiting.get('name') else None,
            })

        byes = []
        for i, sf in enumerate(sfs):
            bye_team = sf.get('team1') or {}
            if not bye_team.get('name'):
                continue
            qf = qfs[i] if i < len(qfs) else {}
            byes.append({
                **profile(bye_team),
                'awaits_winner_of': (f"#{(qf.get('team1') or {}).get('seed')} {(qf.get('team1') or {}).get('name')} vs "
                                     f"#{(qf.get('team2') or {}).get('seed')} {(qf.get('team2') or {}).get('name')}"),
            })
        byes.sort(key=lambda t: t.get('seed') or 99)

        return {
            'quarterfinal_week': rsw + 1,
            'semifinal_week': rsw + 2,
            'championship_week': rsw + 3,
            'byes': byes,
            'quarterfinals': quarterfinals,
        }

    def _create_enhanced_data(self, current_data: Dict[str, Any], dynamodb_record_id: Optional[str], historical_data: List[Dict[str, Any]], is_latest_week: bool, league_history: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Create enhanced data structure with season context from current and historical week data.

        Args:
            current_data: Current week raw data
            dynamodb_record_id: DynamoDB record ID for tracking
            historical_data: List of historical week data from DynamoDB
            is_latest_week: Flag indicating if current week is the latest completed week
            league_history: League history data with champions and season records

        Returns:
            Enhanced data structure with season context
        """
        try:
            # Extract basic info
            week = current_data.get('week', 1)
            season = current_data.get('season', datetime.now().year)
            league_id = current_data.get('league_id')

            # Get league settings for playoff detection and standings calculation
            league_settings = self._get_league_settings(current_data)
            regular_season_weeks = league_settings.get('regular_season_weeks', 14)

            # Validate historical data completeness (fail fast)
            self._validate_historical_data(week, historical_data, regular_season_weeks)

            # Combine current data with historical data for comprehensive analysis
            all_weeks_data = historical_data + [current_data]

            # Create playoff context (needs all_weeks_data for historical playoff results)
            playoff_context = self._create_playoff_context(current_data, league_settings, all_weeks_data)

            # Calculate team performance metrics across all weeks
            team_performance = self._calculate_multi_week_team_performance(all_weeks_data)

            # Calculate cumulative team standings from matchup results
            team_standings = self._calculate_team_standings(all_weeks_data, week, regular_season_weeks)

            # Calculate matchup history with weekly results
            matchup_history = self._calculate_matchup_history(all_weeks_data)

            # Calculate award summaries across all weeks
            award_summaries = self._calculate_multi_week_award_summaries(all_weeks_data)

            # Calculate running totals across all teams and weeks
            running_totals = self._calculate_multi_week_running_totals(all_weeks_data)

            # Calculate weekly statistics for all weeks (for Weekly Totals table)
            weekly_stats = self._calculate_all_weeks_statistics(all_weeks_data)

            # Calculate division strength across all weeks
            division_strength = self._calculate_division_strength(all_weeks_data)

            # Calculate position-based stats for power rankings
            position_stats = self._calculate_position_stats(all_weeks_data)

            # Per-(team, player) cumulative STARTER points across the season. A player
            # traded mid-season yields a separate entry per team that started them.
            player_season_rollup = self._calculate_player_season_rollup(all_weeks_data)

            # Per-team ordered week-by-week results (actual scores only) for arc narratives.
            team_week_by_week = self._calculate_team_week_by_week(matchup_history)

            # Pre-summarized, season-anchored standings insights (draft steals/busts, top
            # scorers, positional over/under-performers). Only top/bottom-N rows are kept.
            draft_board = current_data.get('draft_board', [])
            standings_insights = self._calculate_standings_insights(
                draft_board, player_season_rollup, position_stats, all_weeks_data
            )

            # Final regular-season week only: how the last games moved the playoff seeds
            # (feeds the newsletter's Playoff Race section). None in every other week.
            playoff_race = None
            if playoff_context.get('is_preview_week'):
                try:
                    playoff_race = self._calculate_playoff_race(
                        all_weeks_data, team_standings, regular_season_weeks,
                        league_settings.get('playoff_team_count', 6),
                    )
                except Exception as e:
                    # Optional newsletter input: never fail the aggregate stage over it.
                    self.logger.warning(f"Could not calculate playoff race: {e}")

            # Create enhanced structure
            # Lift the keeper roster out of current_week so the upload stage's top-level
            # UNSTORED_FIELDS strip keeps it out of the 400 KB weekly DynamoDB item.
            current_week_data = {k: v for k, v in current_data.items() if k != 'keeper_roster'}
            enhanced_data = {
                "current_week": current_week_data,
                "season_context": {
                    "team_standings": team_standings,
                    "standings_progression": [
                        {
                            "week": week,
                            "standings": team_standings,
                            "timestamp": datetime.now().isoformat()
                        }
                    ],
                    "matchup_history": matchup_history,
                    "award_summaries": award_summaries,
                    "performance_trends": {
                        "team_metrics": team_performance,
                        "weekly_averages": {
                            "league_average_score": team_performance.get("league_average", 0),
                            "total_points_scored": team_performance.get("total_points", 0)
                        }
                    },
                    "running_totals": running_totals,
                    "weekly_statistics": weekly_stats,
                    "division_strength": division_strength,
                    "playoff_context": playoff_context,
                    "position_stats": position_stats,
                    "player_season_rollup": player_season_rollup,
                    "team_week_by_week": team_week_by_week,
                    "standings_insights": standings_insights
                },
                "league_history": league_history,
                "keeper_roster": current_data.get('keeper_roster', []),
                # Final regular-season week only (else None). Top-level so the upload
                # stage's UNSTORED_FIELDS keeps it out of the 400 KB weekly item; the
                # newsletter reads it from the condensed JSON built in the same run.
                "playoff_race": playoff_race,
                "metadata": {
                    "aggregation_timestamp": datetime.now().isoformat(),
                    "dynamodb_record_id": dynamodb_record_id,
                    "historical_weeks_included": len(historical_data),
                    "season": season,
                    "league_id": league_id,
                    "current_week": week,
                    "total_weeks_processed": len(all_weeks_data),
                    "data_source": "multi_week" if historical_data else "current_week_only",
                    "is_latest_week": is_latest_week,
                    "is_playoff_week": playoff_context.get('is_playoff_week', False),
                    "league_history_available": league_history is not None
                }
            }

            return enhanced_data

        except Exception as e:
            self.logger.error(f"Failed to create enhanced data structure: {e}")
            # Return minimal structure on error
            return {
                "current_week": current_data,
                "season_context": {
                    "standings_progression": [],
                    "matchup_history": {"weekly_results": {}},
                    "award_summaries": {},
                    "performance_trends": {}
                },
                "metadata": {
                    "aggregation_timestamp": datetime.now().isoformat(),
                    "dynamodb_record_id": dynamodb_record_id,
                    "historical_weeks_included": 0,
                    "error": str(e)
                }
            }

    @staticmethod
    def _lineup_review(
        players: List[Dict[str, Any]], actual_score: Any, optimal_score: Any,
    ) -> Optional[Dict[str, Any]]:
        """Exactly which lineup decisions cost a team points, from should_have_started.

        Lists the benched players who belonged in the optimal lineup and the starters
        who did not. Without it the newsletter model treats every benched player as a
        mistake (e.g. a 3-point bench RB as one who "should have started").
        Returns None when the optimal-lineup flags are unavailable.
        """
        if not any(p.get("should_have_started") is not None for p in players):
            return None
        should_have_started = [
            {"name": p["name"], "position": p["position"], "actual_score": p["actual_score"]}
            for p in players
            if p.get("roster_slot") == "BE" and p.get("should_have_started")
        ]
        should_have_sat = [
            {"name": p["name"], "position": p["position"], "roster_slot": p["roster_slot"],
             "actual_score": p["actual_score"]}
            for p in players
            if p.get("roster_slot") not in BENCH_SLOTS and p.get("should_have_started") is False
        ]
        review: Dict[str, Any] = {
            "should_have_started": should_have_started,
            "should_have_sat": should_have_sat,
        }
        if isinstance(actual_score, (int, float)) and isinstance(optimal_score, (int, float)):
            review["points_left_on_bench"] = round(optimal_score - actual_score, 2)
        return review

    def _create_condensed_data(self, enhanced_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Create condensed data structure for systems with limited context.

        Args:
            enhanced_data: Full enhanced data structure

        Returns:
            Condensed data structure with essential information
        """
        try:
            current_week = enhanced_data.get("current_week", {})
            season_context = enhanced_data.get("season_context", {})

            # Extract basic league information
            league_name = current_week.get("league_name", "Unknown League")
            week = current_week.get("week", 1)

            # Reuse the season already computed for the enhanced JSON metadata so the
            # newsletter/deploy stages key on the same season. Fall back to the raw
            # current_week season, then the current year; always emit a plain int.
            season = enhanced_data.get("metadata", {}).get("season")
            if season is None:
                season = current_week.get("season", datetime.now().year)
            try:
                season = int(season)
            except (TypeError, ValueError):
                season = datetime.now().year

            # Extract team standings (already sorted by rank)
            team_standings_raw = season_context.get("team_standings", {})
            team_standings = []

            # Convert team standings dict to sorted array
            for team_id, team_data in team_standings_raw.items():
                team_info = {
                    "name": team_data.get("name", "Unknown Team"),
                    "division": team_data.get("division", "Unknown"),
                    "wins": team_data.get("wins", 0),
                    "losses": team_data.get("losses", 0),
                    "ties": team_data.get("ties", 0),
                    "points_for": round(team_data.get("points_for", 0)),
                    "points_against": round(team_data.get("points_against", 0)),
                    "overall_rank": team_data.get("overall_rank", 999),
                    "division_rank": team_data.get("division_rank", 999)
                }
                team_standings.append(team_info)

            # Sort by overall rank (lowest number = best rank)
            team_standings.sort(key=lambda x: x["overall_rank"])

            # Extract current week matchups
            matchups = []
            for matchup in current_week.get("matchups", []):
                # Extract home team data
                home_team = matchup.get("home_team", {})
                home_team_data = {
                    "name": home_team.get("name", "Unknown"),
                    "points_scored": matchup.get("home_score", 0),
                    "projected_score": matchup.get("home_projected_score", 0),
                    "optimal_score": matchup.get("home_optimal_score", 0),
                    "players": []
                }

                # Extract away team data
                away_team = matchup.get("away_team", {})
                away_team_data = {
                    "name": away_team.get("name", "Unknown"),
                    "points_scored": matchup.get("away_score", 0),
                    "projected_score": matchup.get("away_projected_score", 0),
                    "optimal_score": matchup.get("away_optimal_score", 0),
                    "players": []
                }

                # Extract player data
                for player in matchup.get("players", []):
                    player_data = {
                        "name": player.get("name", "Unknown"),
                        "player_id": player.get("player_id", 0),
                        "position": player.get("position", "UNKNOWN"),
                        "roster_slot": player.get("roster_slot", "UNKNOWN"),
                        "projected_score": player.get("projected_score", 0),
                        "actual_score": player.get("actual_score", 0),
                        "auction_price": player.get("auction_price", 0),
                        "injury_status": player.get("injury_status", "UNKNOWN"),
                        "should_have_started": player.get("should_have_started"),
                    }

                    # Add to appropriate team
                    if player.get("team") == home_team.get("name"):
                        home_team_data["players"].append(player_data)
                    elif player.get("team") == away_team.get("name"):
                        away_team_data["players"].append(player_data)

                for team_data in (home_team_data, away_team_data):
                    review = self._lineup_review(
                        team_data["players"], team_data["points_scored"], team_data["optimal_score"],
                    )
                    if review:
                        team_data["lineup_review"] = review

                # Playoff home-field bonus: the home score exceeds its starters' total.
                starter_points = [p["actual_score"] for p in home_team_data["players"]
                                  if p.get("roster_slot") not in BENCH_SLOTS
                                  and isinstance(p.get("actual_score"), (int, float))]
                if starter_points and isinstance(home_team_data["points_scored"], (int, float)):
                    bonus = round(home_team_data["points_scored"] - sum(starter_points), 2)
                    if 0 < bonus <= 10:
                        home_team_data["home_field_bonus"] = bonus

                # Determine winning teams for each category
                home_score = matchup.get("home_score", 0)
                away_score = matchup.get("away_score", 0)
                home_projected = matchup.get("home_projected_score", 0)
                away_projected = matchup.get("away_projected_score", 0)
                home_optimal = matchup.get("home_optimal_score", 0)
                away_optimal = matchup.get("away_optimal_score", 0)

                # Winning team (actual results)
                if home_score > away_score:
                    winning_team = home_team_data["name"]
                elif away_score > home_score:
                    winning_team = away_team_data["name"]
                else:
                    winning_team = None  # Tie game

                # Projected winning team
                if home_projected > away_projected:
                    projected_winning_team = home_team_data["name"]
                elif away_projected > home_projected:
                    projected_winning_team = away_team_data["name"]
                else:
                    projected_winning_team = None  # Tie projection

                # Optimal winning team
                if home_optimal > away_optimal:
                    optimal_winning_team = home_team_data["name"]
                elif away_optimal > home_optimal:
                    optimal_winning_team = away_team_data["name"]
                else:
                    optimal_winning_team = None  # Tie in optimal scores

                matchups.append({
                    "home_team": home_team_data,
                    "away_team": away_team_data,
                    "winning_team": winning_team,
                    "projected_winning_team": projected_winning_team,
                    "optimal_winning_team": optimal_winning_team
                })

            # Extract awards data
            awards_raw = current_week.get("awards", {})
            awards = {}

            # Individual player awards
            for award_type in ["mvp", "mwp", "mup", "mdp"]:
                if award_type in awards_raw and awards_raw[award_type]:
                    awards[award_type] = awards_raw[award_type]
                else:
                    awards[award_type] = None

            # Team awards
            for award_type in ["hsl", "lsw", "ssl", "ifm", "accidental_genius"]:
                if award_type in awards_raw and awards_raw[award_type]:
                    awards[award_type] = awards_raw[award_type]
                else:
                    awards[award_type] = None

            # Collapse awards (may be lists or single items)
            for award_type in ["mccollapse", "clapper_collapse"]:
                if award_type in awards_raw and awards_raw[award_type]:
                    awards[award_type] = awards_raw[award_type]
                else:
                    awards[award_type] = None

            # Compact position-strength summary (season-to-date) for the heatmap signal
            position_strength = self._condense_position_strength(season_context)

            # NOTE: the full draft board is intentionally NOT emitted into the condensed
            # JSON. No newsletter section is fed the raw board; its value (draft
            # steals/busts) is already captured by the pre-summarized standings_insights
            # below. The board remains in the enhanced JSON / current_week data so
            # _calculate_standings_insights can still compute the draft extremes from it.

            # Create condensed structure
            condensed_data = {
                "league_name": league_name,
                "week": week,
                "season": season,
                "team_standings": team_standings,
                "matchups": matchups,
                "awards": awards,
                "position_strength": position_strength,
                # Pre-summarized, season-anchored insights + per-team week-by-week for
                # the standings section (computed in _create_enhanced_data).
                "standings_insights": season_context.get("standings_insights", {}),
                "team_week_by_week": season_context.get("team_week_by_week", {}),
            }

            # Final regular-season week only: the race that set the seeds, and a preview
            # of the quarterfinals (newsletter Playoff Race / Playoff Preview sections).
            playoff_race = enhanced_data.get("playoff_race")
            if playoff_race:
                condensed_data["playoff_race"] = playoff_race
            standings_raw = season_context.get("team_standings", {})
            playoff_preview = self._build_playoff_preview(
                season_context.get("playoff_context") or {},
                list(standings_raw.values()) if isinstance(standings_raw, dict) else list(standings_raw),
                season_context.get("team_week_by_week", {}),
                season_context.get("standings_insights", {}),
            )
            if playoff_preview:
                condensed_data["playoff_preview"] = playoff_preview

            # Playoff weeks: round, bracket results, eliminations and next-round pairings
            # (newsletter playoff edition).
            playoff_week = self._build_playoff_week(
                season_context.get("playoff_context") or {},
                list(standings_raw.values()) if isinstance(standings_raw, dict) else list(standings_raw),
                season_context.get("team_week_by_week", {}),
                season_context.get("standings_insights", {}),
                matchups,
            )
            if playoff_week:
                condensed_data["playoff_week"] = playoff_week

            return condensed_data

        except Exception as e:
            self.logger.error(f"Failed to create condensed data structure: {e}")
            # Return minimal structure on error
            return {
                "league_name": "Unknown League",
                "week": 1,
                "season": datetime.now().year,
                "team_standings": [],
                "matchups": [],
                "awards": {},
                "error": str(e)
            }

    def _condense_position_strength(self, season_context: Dict[str, Any]) -> Dict[str, Any]:
        """
        Build a compact, season-to-date position-strength summary for the condensed report.

        Distills the full position_stats heatmap data down to, per team, each position's
        cumulative points and vs_median (points above/below the league median starter at
        that position), plus the league average per starter for context. Keyed by team
        name to match the rest of the condensed report.
        """
        season_totals = season_context.get("position_stats", {}).get("season_totals", {})
        team_totals = season_totals.get("team_totals", {})
        league_averages = season_totals.get("league_averages", {})
        if not team_totals:
            return {}

        # Stable position ordering from the known groups, limited to those with data.
        positions = [p for p in POSITION_GROUPS if p in league_averages]

        league_avg = {
            pos: league_averages.get(pos, {}).get("avg_per_starter", 0)
            for pos in positions
        }

        teams = {}
        for team_data in team_totals.values():
            name = team_data.get("team_name", "Unknown Team")
            team_positions = team_data.get("positions", {})
            teams[name] = {
                pos: {
                    "points": round(team_positions.get(pos, {}).get("total_points", 0), 1),
                    "vs_median": round(team_positions.get(pos, {}).get("total_vs_median", 0), 1),
                }
                for pos in positions
            }

        return {
            "positions": positions,
            "league_avg_per_starter": league_avg,
            "teams": teams,
        }

    def _calculate_team_performance_metrics(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Calculate team performance metrics from current week data"""
        try:
            matchups = data.get('matchups', [])
            all_scores = []
            team_scores = {}

            for matchup in matchups:
                home_score = matchup.get('home_team', {}).get('score', 0)
                away_score = matchup.get('away_team', {}).get('score', 0)

                home_id = matchup.get('home_team', {}).get('id')
                away_id = matchup.get('away_team', {}).get('id')

                if home_id:
                    team_scores[home_id] = home_score
                    all_scores.append(home_score)
                if away_id:
                    team_scores[away_id] = away_score
                    all_scores.append(away_score)

            if not all_scores:
                return {"error": "No scores found"}

            return {
                "average_scores": team_scores,
                "league_average": sum(all_scores) / len(all_scores) if all_scores else 0,
                "highest_score": max(all_scores) if all_scores else 0,
                "lowest_score": min(all_scores) if all_scores else 0,
                "total_points": sum(all_scores),
                "total_teams": len(team_scores)
            }
        except Exception as e:
            return {"error": str(e)}

    def _calculate_team_standings(self, all_weeks_data: List[Dict[str, Any]], current_week: int,
                                    regular_season_weeks: int = 14) -> Dict[str, Any]:
        """
        Calculate team standings by computing wins/losses/points from matchup results.

        Iterates through all weeks' matchups to build accurate cumulative standings.
        Only processes regular season weeks - playoff weeks don't affect standings.

        Args:
            all_weeks_data: List of weekly data (historical + current)
            current_week: Current week number
            regular_season_weeks: Number of regular season weeks (default 14)

        Returns:
            Dictionary with team standings data
        """
        try:
            self.logger.info(f"Computing team standings from matchups for week {current_week}")

            # Initialize team standings from current week's team data (for names, logos, etc.)
            current_data = all_weeks_data[-1] if all_weeks_data else {}
            team_standings = self._initialize_team_standings(current_data)
            team_ids = set(team_standings.keys())
            # Head-to-head records ({team_id: {opponent_id: [w, l, t]}}) for tiebreaks.
            # Kept out of team_standings so the stored/enhanced JSON shape is unchanged.
            head_to_head: Dict[Any, Dict[Any, List[int]]] = {}

            # Iterate through regular season weeks only
            for week_data in all_weeks_data:
                week_num = week_data.get('week', 0)
                if week_num > regular_season_weeks:
                    continue  # Skip playoff weeks

                # Validate all teams have matchups in regular season weeks
                self._validate_team_matchups(week_data, team_ids, week_num)

                # Process matchups for standings
                for matchup in week_data.get('matchups', []):
                    self._process_matchup_for_standings(matchup, team_standings, head_to_head)

            # Calculate overall and division rankings
            self._calculate_overall_ranks(team_standings, head_to_head)
            self._calculate_division_ranks(team_standings, head_to_head)

            self.logger.info(f"Successfully computed standings for {len(team_standings)} teams from matchups")
            return team_standings

        except Exception as e:
            self.logger.error(f"Failed to calculate team standings: {e}")
            raise

    def _initialize_team_standings(self, current_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Initialize team standings structure with zero wins/losses/points.

        Uses team metadata from current week data (names, divisions, logos, etc.)
        but starts all standings values at zero for computation.

        Args:
            current_data: Current week data containing divisions and teams

        Returns:
            Dictionary with team standings initialized to zero
        """
        team_standings = {}
        divisions = current_data.get('divisions', [])

        for division in divisions:
            for team in division.get('teams', []):
                team_id = team.get('id')
                if team_id:
                    team_standings[team_id] = {
                        'id': team_id,
                        'name': team.get('name', ''),
                        'division': division.get('name', 'Unknown'),
                        'owner': team.get('owner', ''),
                        'abbreviation': team.get('abbreviation', ''),
                        'logo': team.get('logo', ''),
                        # Initialize standings values to zero - will be computed from matchups
                        'wins': 0,
                        'losses': 0,
                        'ties': 0,
                        'points_for': 0.0,
                        'points_against': 0.0,
                        'overall_rank': 0,
                        'division_rank': 0
                    }

        return team_standings

    def _process_matchup_for_standings(self, matchup: Dict[str, Any], standings: Dict[str, Any],
                                       head_to_head: Optional[Dict[Any, Dict[Any, List[int]]]] = None) -> None:
        """
        Process a single matchup and update team standings.

        Updates wins/losses/ties and points for/against based on matchup results.

        Args:
            matchup: Matchup data containing teams and scores
            standings: Team standings dictionary (modified in place)
            head_to_head: Optional head-to-head ledger (modified in place),
                ``{team_id: {opponent_id: [wins, losses, ties]}}``
        """
        home_team = matchup.get('home_team', {})
        away_team = matchup.get('away_team', {})
        home_id = home_team.get('id')
        away_id = away_team.get('id')
        home_score = float(matchup.get('home_score', 0))
        away_score = float(matchup.get('away_score', 0))

        if home_id not in standings or away_id not in standings:
            return  # Skip if team not found

        # Update points
        standings[home_id]['points_for'] += home_score
        standings[home_id]['points_against'] += away_score
        standings[away_id]['points_for'] += away_score
        standings[away_id]['points_against'] += home_score

        # Update wins/losses/ties
        if home_score > away_score:
            standings[home_id]['wins'] += 1
            standings[away_id]['losses'] += 1
        elif away_score > home_score:
            standings[away_id]['wins'] += 1
            standings[home_id]['losses'] += 1
        else:  # Tie game
            standings[home_id]['ties'] += 1
            standings[away_id]['ties'] += 1

        if head_to_head is not None:
            home_rec = head_to_head.setdefault(home_id, {}).setdefault(away_id, [0, 0, 0])
            away_rec = head_to_head.setdefault(away_id, {}).setdefault(home_id, [0, 0, 0])
            if home_score > away_score:
                home_rec[0] += 1
                away_rec[1] += 1
            elif away_score > home_score:
                away_rec[0] += 1
                home_rec[1] += 1
            else:
                home_rec[2] += 1
                away_rec[2] += 1

    def _calculate_overall_ranks(self, team_standings: Dict[str, Any],
                                 head_to_head: Optional[Dict[Any, Dict[Any, List[int]]]] = None) -> None:
        """
        Calculate overall league rankings for all teams (see
        ``_rank_teams_by_performance`` for the ordering rules).

        Args:
            team_standings: Dictionary of team standings (modified in place)
            head_to_head: Head-to-head ledger used to break ties in record
        """
        teams_list = list(team_standings.values())
        ranked_teams = self._rank_teams_by_performance(teams_list, head_to_head)

        for rank, team in enumerate(ranked_teams, 1):
            team_standings[team['id']]['overall_rank'] = rank

    def _rank_teams_by_performance(self, teams: List[Dict[str, Any]],
                                   head_to_head: Optional[Dict[Any, Dict[Any, List[int]]]] = None
                                   ) -> List[Dict[str, Any]]:
        """
        Rank teams the way ESPN does for this league (tiebreak rule ``H2H_RECORD``):
        1. Wins (most)
        2. Losses (fewest)
        3. Head-to-head record among the teams tied on that record (best
           win percentage, ties counting half). Applied only when every tied
           team has played at least one of the others; otherwise skipped.
        4. Points for (most)
        5. Points against (fewest)

        Args:
            teams: List of team standing dictionaries
            head_to_head: ``{team_id: {opponent_id: [w, l, t]}}``. When omitted,
                the head-to-head step is skipped.

        Returns:
            List of teams sorted by ranking criteria
        """
        def fallback_key(team):
            return (-team['points_for'], team['points_against'])

        groups: Dict[tuple, List[Dict[str, Any]]] = {}
        for team in teams:
            groups.setdefault((team['wins'], team['losses']), []).append(team)

        ranked: List[Dict[str, Any]] = []
        for record in sorted(groups, key=lambda r: (-r[0], r[1])):
            group = groups[record]
            h2h_pct = self._head_to_head_pcts(group, head_to_head) if len(group) > 1 else None
            if h2h_pct is None:
                ranked.extend(sorted(group, key=fallback_key))
            else:
                ranked.extend(sorted(group, key=lambda t: (-h2h_pct[t['id']], *fallback_key(t))))
        return ranked

    @staticmethod
    def _head_to_head_pcts(group: List[Dict[str, Any]],
                           head_to_head: Optional[Dict[Any, Dict[Any, List[int]]]]
                           ) -> Optional[Dict[Any, float]]:
        """Win percentage of each team in games against the other teams in ``group``.

        Returns None (skip the head-to-head step) when no ledger is given or any
        team in the group has not played any of the others.
        """
        if not head_to_head:
            return None
        ids = [t['id'] for t in group]
        pcts: Dict[Any, float] = {}
        for team_id in ids:
            wins = losses = ties = 0
            for opp_id in ids:
                if opp_id == team_id:
                    continue
                w, l, t = head_to_head.get(team_id, {}).get(opp_id, (0, 0, 0))
                wins, losses, ties = wins + w, losses + l, ties + t
            games = wins + losses + ties
            if games == 0:
                return None
            pcts[team_id] = (wins + 0.5 * ties) / games
        return pcts

    def _calculate_division_ranks(self, team_standings: Dict[str, Any],
                                  head_to_head: Optional[Dict[Any, Dict[Any, List[int]]]] = None) -> None:
        """
        Calculate division rankings for teams based on computed performance.

        Uses the same ranking criteria as overall rankings but within each division.

        Args:
            team_standings: Dictionary of team standings (modified in place)
        """
        # Group teams by division
        divisions = {}
        for team in team_standings.values():
            division = team['division']
            if division not in divisions:
                divisions[division] = []
            divisions[division].append(team)

        # Rank teams within each division using performance criteria
        for division_teams in divisions.values():
            # Use the same ranking algorithm as overall rankings
            ranked_division_teams = self._rank_teams_by_performance(division_teams, head_to_head)

            for rank, team in enumerate(ranked_division_teams, 1):
                team_id = team['id']
                team_standings[team_id]['division_rank'] = rank

    def _calculate_matchup_statistics(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Calculate matchup statistics from current week"""
        try:
            matchups = data.get('matchups', [])
            stats = {
                "total_matchups": len(matchups),
                "completed_matchups": 0,
                "blowouts": [],  # Wins by > 30 points
                "close_games": [],  # Wins by < 10 points
                "upsets": []  # Lower seed beating higher seed
            }

            for matchup in matchups:
                home_score = matchup.get('home_team', {}).get('score', 0)
                away_score = matchup.get('away_team', {}).get('score', 0)

                if home_score > 0 or away_score > 0:
                    stats["completed_matchups"] += 1

                    # Calculate margin
                    margin = abs(home_score - away_score)

                    if margin > 30:
                        stats["blowouts"].append({
                            "winner": matchup.get('home_team', {}).get('name') if home_score > away_score else matchup.get('away_team', {}).get('name'),
                            "margin": margin
                        })
                    elif margin < 10:
                        stats["close_games"].append({
                            "winner": matchup.get('home_team', {}).get('name') if home_score > away_score else matchup.get('away_team', {}).get('name'),
                            "margin": margin
                        })

            return stats
        except Exception as e:
            self.logger.warning(f"Failed to calculate matchup statistics: {e}")
            return {"error": str(e)}

    def _calculate_award_summaries(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Calculate award summaries from current week awards"""
        try:
            awards = data.get('awards', {})
            summaries = {
                "current_week_awards": awards,
                "season_totals": {
                    "mvp_winners": [],
                    "mwp_winners": [],
                    "mup_winners": [],
                    "mdp_winners": [],
                    "team_awards": {}
                }
            }

            # Extract current week award winners for season tracking
            if awards.get('mvp'):
                summaries["season_totals"]["mvp_winners"].append({
                    "week": data.get('week', 1),
                    "player": awards['mvp'].get('player_name'),
                    "team": awards['mvp'].get('team_name'),
                    "score": awards['mvp'].get('score')
                })

            # Add other awards similarly
            for award_type in ['mwp', 'mup', 'mdp']:
                if awards.get(award_type):
                    summaries["season_totals"][f"{award_type}_winners"].append({
                        "week": data.get('week', 1),
                        "player": awards[award_type].get('player_name'),
                        "team": awards[award_type].get('team_name'),
                        "score": awards[award_type].get('score')
                    })

            return summaries
        except Exception as e:
            self.logger.warning(f"Failed to calculate award summaries: {e}")
            return {"error": str(e)}

    def _calculate_running_totals(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Calculate running totals for all teams from matchup data"""
        try:
            matchups = data.get('matchups', [])
            team_totals = {}

            # Get all team info from divisions first to ensure we have all teams
            divisions = data.get('divisions', [])
            all_teams = {}
            for division in divisions:
                for team in division.get('teams', []):
                    team_id = team.get('id')
                    if team_id:
                        all_teams[team_id] = {
                            'name': team.get('name', ''),
                            'logo': team.get('logo', ''),
                            'division': team.get('division', ''),
                            'actual': 0.0,
                            'projected': 0.0,
                            'optimal': 0.0,
                            'efficiency': 0.0
                        }

            # Extract scores from matchups
            for matchup in matchups:
                home_team_id = matchup.get('home_team', {}).get('id')
                away_team_id = matchup.get('away_team', {}).get('id')

                home_score = matchup.get('home_score', 0)
                away_score = matchup.get('away_score', 0)
                home_projected = matchup.get('home_projected_score', 0)
                away_projected = matchup.get('away_projected_score', 0)
                home_optimal = matchup.get('home_optimal_score', 0)
                away_optimal = matchup.get('away_optimal_score', 0)

                # Update home team totals
                if home_team_id and home_team_id in all_teams:
                    all_teams[home_team_id]['actual'] += home_score
                    all_teams[home_team_id]['projected'] += home_projected
                    all_teams[home_team_id]['optimal'] += home_optimal

                # Update away team totals
                if away_team_id and away_team_id in all_teams:
                    all_teams[away_team_id]['actual'] += away_score
                    all_teams[away_team_id]['projected'] += away_projected
                    all_teams[away_team_id]['optimal'] += away_optimal

            # Calculate efficiency percentages and format data
            for team_id, team_data in all_teams.items():
                if team_data['optimal'] > 0:
                    team_data['efficiency'] = (team_data['actual'] / team_data['optimal']) * 100
                else:
                    team_data['efficiency'] = 0.0

                team_totals[team_id] = team_data

            return team_totals

        except Exception as e:
            self.logger.warning(f"Failed to calculate running totals: {e}")
            return {"error": str(e)}

    @staticmethod
    def _latest_team_names(matchup_lists) -> Dict[str, str]:
        """Map team id -> most recent name, given matchup lists in ascending week order.

        Teams can be renamed mid-season; per-team aggregations keyed by name use this
        so a rename doesn't split one team into two entries.
        """
        latest: Dict[str, str] = {}
        for matchups in matchup_lists:
            for m in matchups or []:
                for side in ('home_team', 'away_team'):
                    team = m.get(side) or {}
                    if team.get('id') is not None and team.get('name'):
                        latest[str(team['id'])] = team['name']
        return latest

    @staticmethod
    def _team_display_name(team: Dict[str, Any], latest: Dict[str, str]) -> str:
        """Latest name for a matchup team dict, falling back to its own name."""
        tid = team.get('id')
        if tid is not None and str(tid) in latest:
            return latest[str(tid)]
        return team.get('name', '')

    def _calculate_multi_week_team_performance(self, all_weeks_data: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Calculate team performance metrics across multiple weeks"""
        try:
            all_scores = []
            team_scores_by_week = {}
            team_total_scores = {}
            latest_names = self._latest_team_names(
                w.get('matchups', []) for w in sorted(all_weeks_data, key=lambda w: w.get('week', 0)))

            for week_data in all_weeks_data:
                week_num = week_data.get('week', 0)
                matchups = week_data.get('matchups', [])

                for matchup in matchups:
                    home_team = matchup.get('home_team', {})
                    away_team = matchup.get('away_team', {})
                    home_score = matchup.get('home_score', 0)
                    away_score = matchup.get('away_score', 0)

                    # Track all scores
                    all_scores.extend([home_score, away_score])

                    # Track by team
                    home_name = self._team_display_name(home_team, latest_names)
                    away_name = self._team_display_name(away_team, latest_names)

                    if home_name:
                        if home_name not in team_total_scores:
                            team_total_scores[home_name] = []
                        team_total_scores[home_name].append(home_score)

                    if away_name:
                        if away_name not in team_total_scores:
                            team_total_scores[away_name] = []
                        team_total_scores[away_name].append(away_score)

            # Calculate averages and totals
            team_averages = {}
            for team_name, scores in team_total_scores.items():
                team_averages[team_name] = sum(scores) / len(scores) if scores else 0

            return {
                "average_scores": team_averages,
                "league_average": sum(all_scores) / len(all_scores) if all_scores else 0,
                "highest_score": max(all_scores) if all_scores else 0,
                "lowest_score": min(all_scores) if all_scores else 0,
                "total_points": sum(all_scores),
                "total_weeks": len(all_weeks_data)
            }

        except Exception as e:
            self.logger.warning(f"Failed to calculate multi-week team performance: {e}")
            return {"error": str(e)}

    def _calculate_matchup_history(self, all_weeks_data: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Calculate comprehensive matchup history with weekly results"""
        try:
            weekly_results = {}

            for week_data in all_weeks_data:
                week_num = int(week_data.get('week', 0))
                if week_num <= 0:
                    continue

                weekly_results[week_num] = []

                for matchup in week_data.get('matchups', []):
                    home_team = matchup.get('home_team', {})
                    away_team = matchup.get('away_team', {})

                    # Extract all required data
                    home_score = float(matchup.get('home_score', 0))
                    away_score = float(matchup.get('away_score', 0))
                    home_projected = float(matchup.get('home_projected_score', 0))
                    away_projected = float(matchup.get('away_projected_score', 0))
                    home_optimal = float(matchup.get('home_optimal_score', 0))
                    away_optimal = float(matchup.get('away_optimal_score', 0))

                    # Determine winner and loser (ensure consistent string IDs)
                    winner_id = None
                    loser_id = None
                    if home_score > away_score:
                        winner_id = str(int(float(home_team.get('id', 0)))) if home_team.get('id') is not None else None
                        loser_id = str(int(float(away_team.get('id', 0)))) if away_team.get('id') is not None else None
                    elif away_score > home_score:
                        winner_id = str(int(float(away_team.get('id', 0)))) if away_team.get('id') is not None else None
                        loser_id = str(int(float(home_team.get('id', 0)))) if home_team.get('id') is not None else None
                    # If scores are equal, both winner_id and loser_id remain None (tie)

                    matchup_result = {
                        "home_team": {
                            "id": str(int(float(home_team.get('id', 0)))) if home_team.get('id') is not None else None,
                            "name": home_team.get('name', ''),
                            "abbreviation": home_team.get('abbreviation', '')
                        },
                        "away_team": {
                            "id": str(int(float(away_team.get('id', 0)))) if away_team.get('id') is not None else None,
                            "name": away_team.get('name', ''),
                            "abbreviation": away_team.get('abbreviation', '')
                        },
                        "home_score": home_score,
                        "away_score": away_score,
                        "home_projected_score": home_projected,
                        "away_projected_score": away_projected,
                        "home_optimal_score": home_optimal,
                        "away_optimal_score": away_optimal,
                        "winner_id": winner_id,
                        "loser_id": loser_id
                    }

                    weekly_results[week_num].append(matchup_result)

            return {"weekly_results": weekly_results}

        except Exception as e:
            self.logger.warning(f"Failed to calculate matchup history: {e}")
            return {"error": str(e)}

    def _calculate_multi_week_award_summaries(self, all_weeks_data: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Calculate award summaries across multiple weeks for all 11 award types."""
        try:
            summaries = {
                "season_totals": {
                    # Player awards
                    "mvp_winners": [],
                    "mwp_winners": [],
                    "mup_winners": [],
                    "mdp_winners": [],
                    # Team awards
                    "hsl_winners": [],
                    "lsw_winners": [],
                    "ssl_winners": [],
                    "ifm_winners": [],
                    "accidental_genius_winners": [],
                    "mccollapse_winners": [],
                    "clapper_collapse_winners": []
                }
            }

            for week_data in all_weeks_data:
                week_num = week_data.get('week', 0)
                awards = week_data.get('awards', {})
                matchups = week_data.get('matchups', [])

                # Build team matchup lookup for this week
                team_matchup_lookup = self._build_team_matchup_lookup(matchups)

                # Track player awards (MVP, MWP, MUP, MDP)
                for award_type in ['mvp', 'mwp', 'mup', 'mdp']:
                    if awards.get(award_type):
                        award = awards[award_type]
                        team_name = award.get('team_name')
                        matchup_info = team_matchup_lookup.get(team_name, {})

                        summaries["season_totals"][f"{award_type}_winners"].append({
                            "week": week_num,
                            "player": award.get('player_name'),
                            "team": team_name,
                            "position": award.get('position', ''),
                            "score": award.get('score'),
                            "team_logo": matchup_info.get('team_logo', ''),
                            "result": matchup_info.get('result', '')
                        })

                # Calculate scoring ranks for this week
                scoring_ranks = self._calculate_week_scoring_ranks(matchups)

                # Track HSL (Highest Scoring Loser)
                if awards.get('hsl'):
                    award = awards['hsl']
                    team_name = award.get('team_name')
                    matchup_info = team_matchup_lookup.get(team_name, {})
                    summaries["season_totals"]["hsl_winners"].append({
                        "week": week_num,
                        "team": team_name,
                        "team_logo": matchup_info.get('team_logo', ''),
                        "score": award.get('score'),
                        "opponent_score": matchup_info.get('opponent_score', 0),
                        "opponent_name": matchup_info.get('opponent_name', ''),
                        "place": scoring_ranks.get(team_name, 0)
                    })

                # Track LSW (Lowest Scoring Winner)
                if awards.get('lsw'):
                    award = awards['lsw']
                    team_name = award.get('team_name')
                    matchup_info = team_matchup_lookup.get(team_name, {})
                    summaries["season_totals"]["lsw_winners"].append({
                        "week": week_num,
                        "team": team_name,
                        "team_logo": matchup_info.get('team_logo', ''),
                        "score": award.get('score'),
                        "opponent_score": matchup_info.get('opponent_score', 0),
                        "opponent_name": matchup_info.get('opponent_name', ''),
                        "place": scoring_ranks.get(team_name, 0)
                    })

                # Track SSL (Smartest Starting Lineup)
                if awards.get('ssl'):
                    award = awards['ssl']
                    team_name = award.get('team_name')
                    matchup_info = team_matchup_lookup.get(team_name, {})
                    summaries["season_totals"]["ssl_winners"].append({
                        "week": week_num,
                        "team": team_name,
                        "team_logo": matchup_info.get('team_logo', ''),
                        "actual": award.get('actual_score', 0),
                        "optimal": award.get('optimal_score', 0),
                        "efficiency": award.get('efficiency_percentage', 0),
                        "result": matchup_info.get('result', '')
                    })

                # Track IFM (I Fucked Myself)
                if awards.get('ifm'):
                    award = awards['ifm']
                    team_name = award.get('team_name')
                    matchup_info = team_matchup_lookup.get(team_name, {})
                    summaries["season_totals"]["ifm_winners"].append({
                        "week": week_num,
                        "team": team_name,
                        "team_logo": matchup_info.get('team_logo', ''),
                        "actual": award.get('actual_score', 0),
                        "optimal": award.get('optimal_score', 0),
                        "efficiency": award.get('efficiency_percentage', 0),
                        "result": matchup_info.get('result', '')
                    })

                # Track Accidental Genius
                if awards.get('accidental_genius'):
                    award = awards['accidental_genius']
                    team_name = award.get('team_name')
                    matchup_info = team_matchup_lookup.get(team_name, {})
                    summaries["season_totals"]["accidental_genius_winners"].append({
                        "week": week_num,
                        "team": team_name,
                        "team_logo": matchup_info.get('team_logo', ''),
                        "actual": award.get('actual_score', 0),
                        "optimal": award.get('optimal_score', 0),
                        "efficiency": award.get('efficiency_percentage', 0),
                        "result": matchup_info.get('result', '')
                    })

                # Track McCollapse
                if awards.get('mccollapse'):
                    award = awards['mccollapse']
                    team_name = award.get('team_name')
                    matchup_info = team_matchup_lookup.get(team_name, {})
                    summaries["season_totals"]["mccollapse_winners"].append({
                        "week": week_num,
                        "team": team_name,
                        "team_logo": matchup_info.get('team_logo', ''),
                        "actual": award.get('actual_score', 0),
                        "optimal": award.get('optimal_score', 0),
                        "opponent_score": award.get('opponent_score', 0),
                        "points_difference": award.get('points_difference', 0),
                        "result": "L"  # McCollapse is always a loss
                    })

                # Track Clapper Collapse
                if awards.get('clapper_collapse'):
                    award = awards['clapper_collapse']
                    team_name = award.get('team_name')
                    matchup_info = team_matchup_lookup.get(team_name, {})
                    summaries["season_totals"]["clapper_collapse_winners"].append({
                        "week": week_num,
                        "team": team_name,
                        "team_logo": matchup_info.get('team_logo', ''),
                        "projected": award.get('projected_score', 0),
                        "actual": award.get('actual_score', 0),
                        "opponent_projected": award.get('opponent_projected_score', 0),
                        "opponent_actual": award.get('opponent_actual_score', 0),
                        "result": "L"  # Clapper Collapse is always a loss
                    })

            return summaries

        except Exception as e:
            self.logger.warning(f"Failed to calculate multi-week award summaries: {e}")
            return {"error": str(e)}

    def _build_team_matchup_lookup(self, matchups: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        """Build a lookup dictionary mapping team names to their matchup info for a week."""
        lookup = {}
        for matchup in matchups:
            home_team = matchup.get('home_team', {})
            away_team = matchup.get('away_team', {})
            home_name = home_team.get('name', '')
            away_name = away_team.get('name', '')
            home_score = matchup.get('home_score', 0)
            away_score = matchup.get('away_score', 0)
            winner_id = matchup.get('winner_id')

            # Determine results
            home_result = 'W' if winner_id == home_team.get('id') else ('L' if winner_id == away_team.get('id') else 'T')
            away_result = 'W' if winner_id == away_team.get('id') else ('L' if winner_id == home_team.get('id') else 'T')

            lookup[home_name] = {
                'opponent_name': away_name,
                'opponent_score': away_score,
                'team_score': home_score,
                'team_logo': home_team.get('logo', ''),
                'result': home_result
            }
            lookup[away_name] = {
                'opponent_name': home_name,
                'opponent_score': home_score,
                'team_score': away_score,
                'team_logo': away_team.get('logo', ''),
                'result': away_result
            }
        return lookup

    def _calculate_week_scoring_ranks(self, matchups: List[Dict[str, Any]]) -> Dict[str, int]:
        """Calculate scoring ranks (1st, 2nd, etc.) for all teams in a week's matchups."""
        scores = []
        for matchup in matchups:
            home_team = matchup.get('home_team', {})
            away_team = matchup.get('away_team', {})
            home_name = home_team.get('name', '')
            away_name = away_team.get('name', '')
            home_score = matchup.get('home_score', 0) or 0
            away_score = matchup.get('away_score', 0) or 0

            if home_name:
                scores.append((home_name, home_score))
            if away_name:
                scores.append((away_name, away_score))

        # Sort by score descending
        scores.sort(key=lambda x: x[1], reverse=True)

        # Create rank lookup (1-based)
        return {name: rank + 1 for rank, (name, _) in enumerate(scores)}

    def _get_position_group(self, position: str) -> Optional[str]:
        """Map NFL position to position group for power rankings."""
        if not position:
            return None
        position_upper = position.upper()
        for group, positions in POSITION_GROUPS.items():
            if position_upper in positions:
                return group
        return None

    def _calculate_position_stats(self, all_weeks_data: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Calculate position-based stats for power rankings across all weeks."""
        try:
            weekly_stats = {}
            season_team_totals = {}  # team_id -> {positions: {pos: {total_points, total_starters, total_vs_median}}}
            season_league_totals = {}  # pos -> {total_points, total_starters}

            # Initialize season league totals
            for pos in POSITION_GROUPS:
                season_league_totals[pos] = {'total_points': 0.0, 'total_starters': 0}

            for week_data in all_weeks_data:
                week_num = week_data.get('week', 0)
                matchups = week_data.get('matchups', [])

                # Collect all starter scores by position for this week
                all_position_scores = {pos: [] for pos in POSITION_GROUPS}
                team_position_data = {}  # team_id -> {pos: [scores]}

                for matchup in matchups:
                    players = matchup.get('players', [])
                    home_team = matchup.get('home_team', {})
                    away_team = matchup.get('away_team', {})

                    for player in players:
                        if not player.get('is_starter', False):
                            continue

                        pos_group = self._get_position_group(player.get('position', ''))
                        if not pos_group:
                            continue

                        actual_score = float(player.get('actual_score', 0) or 0)

                        # Add to league-wide scores for this position
                        all_position_scores[pos_group].append(actual_score)

                        # Determine which team this player belongs to
                        player_team = player.get('team', '')
                        team_id = None
                        team_name = None
                        team_logo = None

                        if player_team == home_team.get('name'):
                            team_id = home_team.get('id')
                            team_name = home_team.get('name')
                            team_logo = home_team.get('logo', '')
                        elif player_team == away_team.get('name'):
                            team_id = away_team.get('id')
                            team_name = away_team.get('name')
                            team_logo = away_team.get('logo', '')

                        if team_id:
                            if team_id not in team_position_data:
                                team_position_data[team_id] = {
                                    'team_name': team_name,
                                    'team_logo': team_logo,
                                    'positions': {pos: [] for pos in POSITION_GROUPS}
                                }
                            team_position_data[team_id]['positions'][pos_group].append(actual_score)

                # Calculate medians and league totals for this week
                week_medians = {}
                week_league_totals = {}
                for pos, scores in all_position_scores.items():
                    if scores:
                        week_medians[pos] = median(scores)
                        week_league_totals[pos] = {
                            'total_points': round(sum(scores), 2),
                            'total_starters': len(scores)
                        }
                    else:
                        week_medians[pos] = 0.0
                        week_league_totals[pos] = {'total_points': 0.0, 'total_starters': 0}

                # Calculate team stats for this week
                week_team_stats = {}
                for team_id, team_data in team_position_data.items():
                    team_positions = {}
                    for pos, scores in team_data['positions'].items():
                        points = sum(scores)
                        starters = len(scores)
                        # Calculate vs_median: sum of (each score - median)
                        vs_median = sum(score - week_medians[pos] for score in scores)

                        team_positions[pos] = {
                            'points': round(points, 2),
                            'starters': starters,
                            'vs_median': round(vs_median, 2)
                        }

                        # Update season totals for this team
                        if team_id not in season_team_totals:
                            season_team_totals[team_id] = {
                                'team_name': team_data['team_name'],
                                'team_logo': team_data['team_logo'],
                                'positions': {p: {'total_points': 0.0, 'total_starters': 0, 'total_vs_median': 0.0} for p in POSITION_GROUPS}
                            }
                        season_team_totals[team_id]['positions'][pos]['total_points'] += points
                        season_team_totals[team_id]['positions'][pos]['total_starters'] += starters
                        season_team_totals[team_id]['positions'][pos]['total_vs_median'] += vs_median

                        # Update league totals
                        season_league_totals[pos]['total_points'] += points
                        season_league_totals[pos]['total_starters'] += starters

                    week_team_stats[team_id] = {
                        'team_name': team_data['team_name'],
                        'positions': team_positions
                    }

                weekly_stats[week_num] = {
                    'medians': {pos: round(m, 2) for pos, m in week_medians.items()},
                    'league_totals': week_league_totals,
                    'team_stats': week_team_stats
                }

            # Calculate league averages
            league_averages = {}
            for pos, totals in season_league_totals.items():
                avg = totals['total_points'] / totals['total_starters'] if totals['total_starters'] > 0 else 0.0
                league_averages[pos] = {
                    'total_points': round(totals['total_points'], 2),
                    'total_starters': totals['total_starters'],
                    'avg_per_starter': round(avg, 2)
                }

            # Round season team totals
            for team_id, data in season_team_totals.items():
                for pos in data['positions']:
                    data['positions'][pos]['total_points'] = round(data['positions'][pos]['total_points'], 2)
                    data['positions'][pos]['total_vs_median'] = round(data['positions'][pos]['total_vs_median'], 2)

            return {
                'weekly_stats': weekly_stats,
                'season_totals': {
                    'team_totals': season_team_totals,
                    'league_averages': league_averages
                }
            }

        except Exception as e:
            self.logger.warning(f"Failed to calculate position stats: {e}")
            return {'weekly_stats': {}, 'season_totals': {'team_totals': {}, 'league_averages': {}}}

    def _calculate_player_season_rollup(self, all_weeks_data: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Per-(team, player) cumulative STARTER points across the season.

        Points are attributed to the team that STARTED the player each week, so a
        player traded mid-season yields a separate entry per team. Keyed by
        (team_id, player_id); a missing/zero player_id falls back to the player name
        so distinct unidentified players don't collapse together. Starter points only.

        Logic adapted from annual_recap_generator._aggregate_team_stats /
        _process_player_stats (copied, not imported, to avoid a generators -> pipeline
        dependency).

        Returns:
            {"players": [{player_id, player_name, team_id, team_name, points, starts}, ...]}
            sorted by points descending.
        """
        try:
            rollup: Dict[Any, Dict[str, Any]] = {}  # (team_id, join_key) -> entry
            latest_names = self._latest_team_names(
                w.get('matchups', []) for w in sorted(all_weeks_data, key=lambda w: w.get('week', 0)))
            for week_data in all_weeks_data:
                for matchup in week_data.get('matchups', []):
                    home_team = matchup.get('home_team', {})
                    away_team = matchup.get('away_team', {})
                    for player in matchup.get('players', []):
                        if not player.get('is_starter', False):
                            continue
                        player_team = player.get('team', '')
                        if player_team == home_team.get('name'):
                            team_id, team_name = home_team.get('id'), home_team.get('name')
                        elif player_team == away_team.get('name'):
                            team_id, team_name = away_team.get('id'), away_team.get('name')
                        else:
                            continue
                        if team_id is None:
                            continue
                        team_id = str(int(float(team_id)))
                        player_id = int(player.get('player_id', 0) or 0)
                        player_name = player.get('name', 'Unknown')
                        # Collision-free join on player_id; fall back to name when absent.
                        join_key = player_id if player_id else f"name:{player_name}"
                        key = (team_id, join_key)
                        entry = rollup.get(key)
                        if entry is None:
                            entry = {
                                "player_id": player_id,
                                "player_name": player_name,
                                "team_id": team_id,
                                "team_name": latest_names.get(team_id, team_name),
                                "points": 0.0,
                                "starts": 0,
                            }
                            rollup[key] = entry
                        entry["points"] += float(player.get('actual_score', 0) or 0)
                        entry["starts"] += 1

            players = sorted(rollup.values(), key=lambda e: e["points"], reverse=True)
            for e in players:
                e["points"] = round(e["points"], 1)
            return {"players": players}

        except Exception as e:
            self.logger.warning(f"Failed to calculate player season rollup: {e}", exc_info=True)
            return {"players": []}

    def _calculate_team_week_by_week(self, matchup_history: Dict[str, Any]) -> Dict[str, Any]:
        """
        Per-team ordered week-by-week results using ACTUAL final scores only.

        Derived from matchup_history.weekly_results. Each team gets a list ordered by
        week of {week, opponent_name, result (W/L/T), team_score, opponent_score}.
        Keyed by each team's latest name (matched by team id, so a mid-season
        rename stays one entry) to match the rest of the condensed report.
        """
        try:
            weekly_results = (matchup_history or {}).get('weekly_results', {}) or {}
            by_team: Dict[str, List[Dict[str, Any]]] = {}
            weeks = sorted(weekly_results.keys(), key=lambda w: int(w))
            latest_names = self._latest_team_names(weekly_results[w] for w in weeks)
            for week_num in weeks:
                for m in weekly_results[week_num]:
                    home = m.get('home_team', {})
                    away = m.get('away_team', {})
                    home_name = self._team_display_name(home, latest_names)
                    away_name = self._team_display_name(away, latest_names)
                    home_score = float(m.get('home_score', 0) or 0)
                    away_score = float(m.get('away_score', 0) or 0)
                    winner_id = m.get('winner_id')  # normalized string id, or None (tie)
                    home_id = home.get('id')

                    if winner_id is None:
                        home_result, away_result = 'T', 'T'
                    elif winner_id == home_id:
                        home_result, away_result = 'W', 'L'
                    else:
                        home_result, away_result = 'L', 'W'

                    for name, opp_name, res, ts, opp_s in (
                        (home_name, away_name, home_result, home_score, away_score),
                        (away_name, home_name, away_result, away_score, home_score),
                    ):
                        if not name:
                            continue
                        by_team.setdefault(name, []).append({
                            "week": int(week_num),
                            "opponent_name": opp_name,
                            "result": res,
                            "team_score": round(ts, 1),
                            "opponent_score": round(opp_s, 1),
                        })
            return by_team

        except Exception as e:
            self.logger.warning(f"Failed to calculate team week-by-week: {e}", exc_info=True)
            return {}

    def _calculate_standings_insights(self, draft_board: List[Dict[str, Any]],
                                      player_season_rollup: Dict[str, Any],
                                      position_stats: Dict[str, Any],
                                      all_weeks_data: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Pre-summarized, season-anchored standings insights for the newsletter's
        standings section. Only the top/bottom-N rows are emitted to keep the
        condensed JSON compact. Contains:

          - draft_value_extremes: highest/lowest auction bids joined by player_id to
            season starter points (drafted-then-never-started => 0 pts busts).
            Free agents (no bid) are omitted from draft extremes.
          - season_top_scorers: league-wide top scorers plus each team's leading scorer.
          - positional_outliers: see _calculate_positional_outliers.
        """
        n = STANDINGS_INSIGHTS_TOP_N
        min_starts = STANDINGS_INSIGHTS_MIN_STARTS
        try:
            rollup_players = (player_season_rollup or {}).get('players', [])

            # Season starter points summed by player_id (a traded player's per-team
            # entries roll up to one season total for league-wide joins).
            points_by_pid: Dict[int, float] = {}
            pid_display: Dict[int, str] = {}
            for e in rollup_players:
                pid = e.get('player_id', 0)
                if pid:
                    points_by_pid[pid] = points_by_pid.get(pid, 0.0) + e.get('points', 0.0)
                    pid_display.setdefault(pid, e.get('player_name', 'Unknown'))

            # --- draft value extremes ---
            priced = []
            for pick in (draft_board or []):
                bid = float(pick.get('bid_amount', 0) or 0)
                if bid <= 0:
                    continue  # free-agent / no auction price -> not a draft extreme
                pid = int(pick.get('player_id', 0) or 0)
                priced.append({
                    "player_id": pid,
                    "name": pick.get('name', ''),
                    "drafting_team_name": pick.get('drafting_team_name', ''),
                    "bid_amount": round(bid, 1),
                    # Missing join (drafted-then-never-started) surfaces as a 0-pt bust.
                    "season_points": round(points_by_pid.get(pid, 0.0), 1),
                })
            draft_value_extremes = {
                "highest_priced": sorted(priced, key=lambda r: r['bid_amount'], reverse=True)[:n],
                "lowest_priced": sorted(priced, key=lambda r: r['bid_amount'])[:n],
            }

            # --- season top scorers (league-wide + per-team leader) ---
            league_wide = sorted(
                [{"player_id": pid, "name": pid_display.get(pid, 'Unknown'), "points": round(pts, 1)}
                 for pid, pts in points_by_pid.items()],
                key=lambda r: r['points'], reverse=True
            )[:n]
            team_leaders: Dict[str, Dict[str, Any]] = {}
            for e in rollup_players:
                tname = e.get('team_name', '')
                if not tname:
                    continue
                cur = team_leaders.get(tname)
                if cur is None or e.get('points', 0.0) > cur['points']:
                    team_leaders[tname] = {
                        "player_name": e.get('player_name', 'Unknown'),
                        "points": round(e.get('points', 0.0), 1),
                    }
            season_top_scorers = {"league_wide": league_wide, "team_leaders": team_leaders}

            positional_outliers = self._calculate_positional_outliers(
                all_weeks_data, position_stats, n, min_starts
            )

            return {
                "top_n": n,
                "min_starts": min_starts,
                "draft_value_extremes": draft_value_extremes,
                "season_top_scorers": season_top_scorers,
                "positional_outliers": positional_outliers,
            }

        except Exception as e:
            self.logger.warning(f"Failed to calculate standings insights: {e}", exc_info=True)
            return {}

    def _calculate_positional_outliers(self, all_weeks_data: List[Dict[str, Any]],
                                       position_stats: Dict[str, Any],
                                       n: int, min_starts: int) -> Dict[str, Any]:
        """
        Rank starters by the mean scale-free deviation from the weekly positional median.

        For each week a player started, if the position median for that week is > 0,
        record (actual - median) / median. A player's metric is the mean of those
        samples; players with fewer than ``min_starts`` qualifying weeks are excluded.
        Weeks where the position median is <= 0 are skipped entirely. FLEX players are
        attributed to their true NFL position via POSITION_GROUPS (the shared
        _get_position_group / week medians from _calculate_position_stats).

        Returns top-N positive (over-performers) and top-N negative (under-performers).
        """
        try:
            weekly_stats = (position_stats or {}).get('weekly_stats', {})
            # (team_id, join_key) -> {"name", "team_name", "position", "ratios": [...]}
            samples: Dict[Any, Dict[str, Any]] = {}
            latest_names = self._latest_team_names(
                w.get('matchups', []) for w in sorted(all_weeks_data, key=lambda w: w.get('week', 0)))
            for week_data in all_weeks_data:
                week_num = week_data.get('week', 0)
                week_medians = (weekly_stats.get(week_num, {}) or {}).get('medians', {})
                for matchup in week_data.get('matchups', []):
                    home_team = matchup.get('home_team', {})
                    away_team = matchup.get('away_team', {})
                    for player in matchup.get('players', []):
                        if not player.get('is_starter', False):
                            continue
                        pos_group = self._get_position_group(player.get('position', ''))
                        if not pos_group:
                            continue
                        med = week_medians.get(pos_group, 0)
                        if med is None or med <= 0:
                            continue  # skip weeks with a non-positive positional median
                        player_team = player.get('team', '')
                        if player_team == home_team.get('name'):
                            team_id, team_name = home_team.get('id'), home_team.get('name')
                        elif player_team == away_team.get('name'):
                            team_id, team_name = away_team.get('id'), away_team.get('name')
                        else:
                            continue
                        if team_id is None:
                            continue
                        team_id = str(int(float(team_id)))
                        pid = int(player.get('player_id', 0) or 0)
                        pname = player.get('name', 'Unknown')
                        key = (team_id, pid if pid else f"name:{pname}")
                        actual = float(player.get('actual_score', 0) or 0)
                        ratio = (actual - float(med)) / float(med)
                        s = samples.get(key)
                        if s is None:
                            s = {"name": pname, "team_name": latest_names.get(team_id, team_name),
                                 "position": pos_group, "ratios": []}
                            samples[key] = s
                        s["ratios"].append(ratio)

            rows = []
            for s in samples.values():
                if len(s["ratios"]) < min_starts:
                    continue
                metric = sum(s["ratios"]) / len(s["ratios"])
                rows.append({
                    "name": s["name"],
                    "team_name": s["team_name"],
                    "position": s["position"],
                    "metric": round(metric, 3),
                    "starts": len(s["ratios"]),
                })
            return {
                "over_performers": sorted(rows, key=lambda r: r["metric"], reverse=True)[:n],
                "under_performers": sorted(rows, key=lambda r: r["metric"])[:n],
            }

        except Exception as e:
            self.logger.warning(f"Failed to calculate positional outliers: {e}", exc_info=True)
            return {"over_performers": [], "under_performers": []}

    def _calculate_multi_week_running_totals(self, all_weeks_data: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Calculate running totals across all teams and weeks"""
        try:
            team_totals = {}

            # Get team info from the most recent week data (which should be current_data)
            if all_weeks_data:
                latest_week = all_weeks_data[-1]
                divisions = latest_week.get('divisions', [])
                for division in divisions:
                    for team in division.get('teams', []):
                        team_id = team.get('id')
                        if team_id:
                            team_totals[team_id] = {
                                'name': team.get('name', ''),
                                'logo': team.get('logo', ''),
                                'division': team.get('division', ''),
                                'actual': 0.0,
                                'projected': 0.0,
                                'optimal': 0.0,
                                'efficiency': 0.0
                            }

            # Accumulate scores across all weeks
            for week_data in all_weeks_data:
                matchups = week_data.get('matchups', [])
                for matchup in matchups:
                    home_team_id = matchup.get('home_team', {}).get('id')
                    away_team_id = matchup.get('away_team', {}).get('id')

                    home_score = matchup.get('home_score', 0)
                    away_score = matchup.get('away_score', 0)
                    home_projected = matchup.get('home_projected_score', 0)
                    away_projected = matchup.get('away_projected_score', 0)
                    home_optimal = matchup.get('home_optimal_score', 0)
                    away_optimal = matchup.get('away_optimal_score', 0)

                    # Update home team totals
                    if home_team_id and home_team_id in team_totals:
                        team_totals[home_team_id]['actual'] += home_score
                        team_totals[home_team_id]['projected'] += home_projected
                        team_totals[home_team_id]['optimal'] += home_optimal

                    # Update away team totals
                    if away_team_id and away_team_id in team_totals:
                        team_totals[away_team_id]['actual'] += away_score
                        team_totals[away_team_id]['projected'] += away_projected
                        team_totals[away_team_id]['optimal'] += away_optimal

            # Calculate efficiency percentages
            for team_id, team_data in team_totals.items():
                if team_data['optimal'] > 0:
                    team_data['efficiency'] = (team_data['actual'] / team_data['optimal']) * 100
                else:
                    team_data['efficiency'] = 0.0

            return team_totals

        except Exception as e:
            self.logger.warning(f"Failed to calculate multi-week running totals: {e}")
            return {"error": str(e)}

    def _calculate_all_weeks_statistics(self, all_weeks_data: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        """Calculate statistics for each individual week (for Weekly Totals table)"""
        try:
            weekly_statistics = []

            for week_data in all_weeks_data:
                week_num = week_data.get('week', 0)
                matchups = week_data.get('matchups', [])

                # Collect all scores for this week
                scores = []
                team_scores = []  # For finding max/min teams

                for matchup in matchups:
                    home_team = matchup.get('home_team', {})
                    away_team = matchup.get('away_team', {})
                    # Ensure scores are float, not Decimal or string
                    home_score = float(matchup.get('home_score', 0))
                    away_score = float(matchup.get('away_score', 0))
                    home_optimal = float(matchup.get('home_optimal_score', home_score))
                    away_optimal = float(matchup.get('away_optimal_score', away_score))

                    scores.extend([home_score, away_score])

                    # Calculate efficiency for each team this week
                    home_efficiency = (home_score / home_optimal * 100) if home_optimal > 0 else 0.0
                    away_efficiency = (away_score / away_optimal * 100) if away_optimal > 0 else 0.0

                    team_scores.append({
                        'team': home_team,
                        'score': home_score,
                        'efficiency': home_efficiency
                    })
                    team_scores.append({
                        'team': away_team,
                        'score': away_score,
                        'efficiency': away_efficiency
                    })

                if scores:
                    # Calculate basic statistics
                    import statistics
                    median_score = statistics.median(scores)
                    mean_score = statistics.mean(scores)
                    std_dev = statistics.stdev(scores) if len(scores) > 1 else 0.0
                    max_score = max(scores)
                    min_score = min(scores)

                    # Find teams with max/min scores
                    max_team = next((ts for ts in team_scores if ts['score'] == max_score), None)
                    min_team = next((ts for ts in team_scores if ts['score'] == min_score), None)

                    # Calculate average efficiency for the week
                    efficiencies = [ts['efficiency'] for ts in team_scores]
                    avg_efficiency = statistics.mean(efficiencies) if efficiencies else 0.0

                    weekly_statistics.append({
                        'week': int(week_num),
                        'median': float(median_score),
                        'average': float(mean_score),
                        'max': float(max_score),
                        'min': float(min_score),
                        'std_dev': float(std_dev),
                        'max_team_name': str(max_team['team'].get('name', '') if max_team else ''),
                        'max_logo_url': '', # Will be populated by template logic
                        'min_team_name': str(min_team['team'].get('name', '') if min_team else ''),
                        'min_logo_url': '', # Will be populated by template logic
                        'average_efficiency': float(avg_efficiency)
                    })

            return {'weeks': weekly_statistics}

        except Exception as e:
            self.logger.warning(f"Failed to calculate weekly statistics: {e}")
            return {"error": str(e)}

    def _calculate_division_strength(self, all_weeks_data: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Calculate division strength based on inter-division performance.

        Calculates for each division:
        - Wins against other divisions (excluding ties and intra-division games)
        - Losses against other divisions (excluding ties and intra-division games)
        - Points for (total points scored by all teams in division, all games)
        - Points against (total points scored by teams playing against this division)

        Rankings based on: 1) Wins (desc), 2) Losses (asc), 3) Points For (desc), 4) Points Against (desc)
        """
        try:
            # Get all divisions from current week data
            divisions = {}
            team_divisions = {}

            # Extract division information from the most recent week
            if all_weeks_data:
                current_data = all_weeks_data[-1]  # Use most recent week for division structure
                for division in current_data.get('divisions', []):
                    division_name = division.get('name', '')
                    divisions[division_name] = {
                        'name': division_name,
                        'wins': 0,
                        'losses': 0,
                        'points_for': 0,
                        'points_against': 0,
                        'teams': []
                    }

                    # Map teams to their divisions
                    for team in division.get('teams', []):
                        team_id = team.get('id')
                        team_name = team.get('name', '')
                        divisions[division_name]['teams'].append(team_name)
                        team_divisions[team_id] = division_name
                        team_divisions[team_name] = division_name  # Also map by name for flexibility

            # Process all matchups across all weeks
            for week_data in all_weeks_data:
                for matchup in week_data.get('matchups', []):
                    home_team = matchup.get('home_team', {})
                    away_team = matchup.get('away_team', {})
                    home_score = float(matchup.get('home_score', 0))
                    away_score = float(matchup.get('away_score', 0))

                    # Get team divisions
                    home_team_id = home_team.get('id')
                    away_team_id = away_team.get('id')
                    home_team_name = home_team.get('name', '')
                    away_team_name = away_team.get('name', '')

                    # Try to find division by ID first, then by name
                    home_division = team_divisions.get(home_team_id) or team_divisions.get(home_team_name)
                    away_division = team_divisions.get(away_team_id) or team_divisions.get(away_team_name)

                    if not home_division or not away_division:
                        continue

                    # Add points for each division (from all games, including intra-division)
                    if home_division in divisions:
                        divisions[home_division]['points_for'] += home_score
                    if away_division in divisions:
                        divisions[away_division]['points_for'] += away_score

                    # Add points against (points scored by opponents against this division)
                    if home_division in divisions:
                        divisions[home_division]['points_against'] += away_score
                    if away_division in divisions:
                        divisions[away_division]['points_against'] += home_score

                    # Only count wins/losses for inter-division games (exclude ties)
                    if home_division != away_division and home_score != away_score:
                        if home_score > away_score:
                            # Home team wins
                            if home_division in divisions:
                                divisions[home_division]['wins'] += 1
                            if away_division in divisions:
                                divisions[away_division]['losses'] += 1
                        else:
                            # Away team wins
                            if away_division in divisions:
                                divisions[away_division]['wins'] += 1
                            if home_division in divisions:
                                divisions[home_division]['losses'] += 1

            # Convert to list and rank divisions
            division_list = list(divisions.values())

            # Sort by ranking criteria: wins (desc), losses (asc), points_for (desc), points_against (desc)
            division_list.sort(key=lambda d: (-d['wins'], d['losses'], -d['points_for'], -d['points_against']))

            # Assign ranks
            for i, division in enumerate(division_list):
                division['rank'] = i + 1

            return {
                'divisions': division_list,
                'ranking_criteria': 'Wins (desc), Losses (asc), Points For (desc), Points Against (desc)'
            }

        except Exception as e:
            self.logger.warning(f"Failed to calculate division strength: {e}")
            return {
                'divisions': [],
                'error': str(e)
            }