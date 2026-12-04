from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field
from enum import Enum


class InjuryStatus(str, Enum):
    HEALTHY = "HEALTHY"
    QUESTIONABLE = "QUESTIONABLE"
    DOUBTFUL = "DOUBTFUL"
    OUT = "OUT"
    IR = "IR"
    UNKNOWN = "UNKNOWN"


class PlayerStatistics(BaseModel):
    """Detailed player statistics from ESPN API."""
    # QB Statistics
    passing_completions: Optional[int] = None
    passing_attempts: Optional[int] = None
    passing_yards: Optional[float] = None
    passing_touchdowns: Optional[int] = None
    passing_interceptions: Optional[int] = None

    # Rushing Statistics (QB, RB, etc.)
    rushing_attempts: Optional[int] = None
    rushing_yards: Optional[float] = None
    rushing_touchdowns: Optional[int] = None

    # Receiving Statistics (WR, TE, RB, etc.)
    receiving_receptions: Optional[int] = None
    receiving_yards: Optional[float] = None
    receiving_touchdowns: Optional[int] = None
    receiving_targets: Optional[int] = None

    # Kicking Statistics
    field_goals_made: Optional[int] = None
    field_goals_attempted: Optional[int] = None
    extra_points_made: Optional[int] = None
    extra_points_attempted: Optional[int] = None

    # Defense/Special Teams Statistics
    defensive_touchdowns: Optional[int] = None
    defensive_interceptions: Optional[int] = None
    defensive_fumbles_recovered: Optional[int] = None
    defensive_safeties: Optional[int] = None
    defensive_sacks: Optional[float] = None
    points_allowed: Optional[int] = None
    yards_allowed: Optional[int] = None


class Player(BaseModel):
    name: str
    position: str  # NFL position (QB, RB, WR, TE, etc.)
    roster_slot: Optional[str] = None  # Fantasy roster slot (QB, RB, WR, TE, OP, FLEX, BE, IR, etc.)
    team: str
    projected_score: float
    actual_score: float
    is_starter: bool
    should_have_started: Optional[bool] = None  # Whether this player should have been in optimal lineup
    injury_status: InjuryStatus = InjuryStatus.UNKNOWN
    statistics: Optional[PlayerStatistics] = None  # Detailed game statistics
    auction_price: float = 0.0  # Draft auction price paid; 0 for free-agent pickups
    player_id: int = 0  # ESPN player id; collision-free join key across draft/roll-up (0 if unknown)


class DraftPick(BaseModel):
    """A single pick from the league draft (auction league: bid_amount is dollars)."""
    player_id: int = 0
    name: str = ""
    position: str = ""  # ESPN draft picks don't carry position; best-effort, may be blank
    bid_amount: float = 0.0
    drafting_team_id: int = 0
    drafting_team_name: str = ""
    overall_pick: Optional[int] = None  # Purchase order (1-based); keepers are entered first
    is_keeper: bool = False  # Pre-draft keeper (no nomination)
    nominating_team_id: Optional[int] = None  # None = unknown / not applicable (keepers)


class RosterEntry(BaseModel):
    """A player on a team's roster, with how the team acquired him (keeper eligibility)."""
    team_id: int
    player_id: int
    name: str = ""
    position: str = ""
    acquisition_type: str = ""  # ESPN: DRAFT, ADD (free agent / waiver), TRADE
    total_points: float = 0.0


class Team(BaseModel):
    id: int
    name: str
    abbreviation: str
    owner: str
    division: str
    logo: Optional[str] = None  # Team logo URL
    # ESPN standings data (fetched from ESPN API, not calculated)
    wins: int = 0
    losses: int = 0
    ties: int = 0
    points_for: float = 0.0
    points_against: float = 0.0
    standing: int = 0  # ESPN's playoff seed/standing position (1-based)
    playoff_pct: float = 0.0  # ESPN's playoff percentage (0.0-1.0)
    division_rank: Optional[int] = None  # Rank within division (calculated in aggregate stage)


class Matchup(BaseModel):
    week: int
    home_team: Team
    away_team: Team
    home_score: float
    away_score: float
    home_projected_score: Optional[float] = None  # Projected score of all starters
    away_projected_score: Optional[float] = None  # Projected score of all starters
    home_optimal_score: Optional[float] = None  # Optimal score if best lineup was used
    away_optimal_score: Optional[float] = None  # Optimal score if best lineup was used
    winner_id: Optional[int] = None
    loser_id: Optional[int] = None
    is_complete: bool
    players: List[Player]


class Division(BaseModel):
    name: str
    teams: List[Team]


class InjuredStarter(BaseModel):
    player_name: str
    team_name: str
    position: str
    injury_status: InjuryStatus


class PlayerAward(BaseModel):
    """Award for individual players."""
    player_name: str
    team_name: str
    position: str
    score: float


class TeamAward(BaseModel):
    """Award for teams."""
    team_name: str
    score: float
    additional_info: Optional[str] = None


class LineupEfficiencyAward(BaseModel):
    """Award for lineup management efficiency."""
    team_name: str
    actual_score: float
    optimal_score: float
    efficiency_percentage: float
    additional_info: Optional[str] = None


class CollapseAward(BaseModel):
    """Award for teams that collapsed (would have won with optimal lineup)."""
    team_name: str
    actual_score: float
    optimal_score: float
    opponent_score: float
    points_difference: float  # How much they lost by with actual vs would have won by with optimal


class ProjectionFailAward(BaseModel):
    """Award for teams that were projected to win but lost."""
    team_name: str
    projected_score: float
    actual_score: float
    opponent_projected_score: float
    opponent_actual_score: float


class HonorableMention(BaseModel):
    """Honorable mention for awards with multiple eligible teams."""
    award_type: str  # 'mccollapse' or 'clapper_collapse'
    award_name: str  # Full award name (e.g., 'Mike McCoy "McCollapse" Award')
    team_name: str
    opponent_name: str
    opponent_score: float
    primary_stat: float  # actual_score for mccollapse, projected_score for clapper
    secondary_stat: float  # optimal_score for mccollapse, actual_score for clapper
    stat_difference: float  # The difference used for ranking


class WeeklyAwards(BaseModel):
    """All awards for a given week."""
    mvp: Optional[PlayerAward] = None  # Most Valuable Player
    mwp: Optional[PlayerAward] = None  # Most Wasted Player
    mup: Optional[PlayerAward] = None  # Most Useless Player
    mdp: Optional[PlayerAward] = None  # Most Disrespected Player
    hsl: Optional[TeamAward] = None    # Highest Scoring Loser
    lsw: Optional[TeamAward] = None    # Lowest Scoring Winner
    ssl: Optional[LineupEfficiencyAward] = None  # Smartest Starting Lineup
    ifm: Optional[LineupEfficiencyAward] = None  # I Fucked Myself (losing team with worst lineup)
    accidental_genius: Optional[LineupEfficiencyAward] = None  # Winning team with worst lineup
    mccollapse: Optional[CollapseAward] = None  # McCollapse award (single winner)
    clapper_collapse: Optional[ProjectionFailAward] = None  # Clapper Collapse award (single winner)
    honorable_mentions: List[HonorableMention] = Field(default_factory=list)  # Honorable mentions for awards with multiple eligible teams


class WeeklyReport(BaseModel):
    league_id: int
    league_name: str
    season: int
    week: int
    report_date: datetime
    divisions: List[Division]
    matchups: List[Matchup]
    injured_starters: List[InjuredStarter]
    awards: WeeklyAwards
    draft_board: List[DraftPick] = Field(default_factory=list)  # Full league draft (auction prices)
    # Current rosters with acquisition type, for the keeper forecast. The aggregate stage
    # lifts this out of current_week so it is never stored in the weekly DynamoDB item.
    keeper_roster: List[RosterEntry] = Field(default_factory=list)
    # Note: In Pydantic V2, datetime automatically serializes to ISO format