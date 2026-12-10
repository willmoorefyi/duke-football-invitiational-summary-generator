"""Pydantic models for stored draft seasons (Draft Room page)."""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field

from .data_models import DraftPick, RosterEntry


class SeasonTeam(BaseModel):
    team_id: int
    name: str
    owner: str = ""
    logo_url: str = ""


class SeasonDraft(BaseModel):
    """One season's auction draft plus the rosters used for next season's keeper values."""
    league_id: int
    year: int
    teams: List[SeasonTeam] = Field(default_factory=list)
    picks: List[DraftPick] = Field(default_factory=list)  # ordered by overall_pick
    final_rosters: List[RosterEntry] = Field(default_factory=list)
    rosters_as_of_week: Optional[int] = None  # None = final (season complete)
    nomination_data_available: bool = False
    extracted_at: datetime = Field(default_factory=datetime.now)
