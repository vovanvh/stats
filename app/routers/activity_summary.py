import datetime
import logging
import time
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from app.database import get_clickhouse_client
from app.services.activity_summary import DEFAULT_WEEK_START, WEEK_START_MODES, DailyGoal, build_summary

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/stats", tags=["statistics"])


class DailyGoalRequest(BaseModel):
    """One goal of the user's history: practice minutes in force from a local day on."""

    fromDate: datetime.date
    minutes: int = Field(gt=0)


class ActivitySummaryRequest(BaseModel):
    """Request body of POST /stats/activity-summary."""

    externalId: int
    languageId: int
    timeZone: str
    weekStart: str = DEFAULT_WEEK_START
    # Optional: a caller without goals gets the default goal on every day
    dailyGoals: List[DailyGoalRequest] = Field(default_factory=list)

    @field_validator("weekStart")
    @classmethod
    def validate_week_start(cls, value: str) -> str:
        """
        Accept only the week starts listed in WEEK_START_MODES (surfaced as a 422).
        """
        # Reject any value without a toStartOfWeek mode
        if value not in WEEK_START_MODES:
            raise ValueError(f"weekStart must be one of {sorted(WEEK_START_MODES)}")
        return value


class ActivityDayResponse(BaseModel):
    """One local day in last7Days."""

    date: str
    active: bool
    minutes: int


class ActivitySummaryResponse(BaseModel):
    """Streak, minutes, today's progress against the goal and accuracy for one user and language."""

    currentStreak: int
    activeToday: bool
    last7Days: List[ActivityDayResponse]
    minutesToday: int
    goalMinutes: int
    actionsToday: int
    actionsGoal: int
    minutesThisWeek: int
    accuracy: Optional[float]
    timeZone: str


@router.post("/activity-summary", response_model=ActivitySummaryResponse)
def activity_summary(req: ActivitySummaryRequest):
    """
    Return streak, last-7-days activity, practice minutes and weekly accuracy in the caller's time zone.
    A day is active when it reaches the goal in force on it (`dailyGoals`) and the minimum of learning actions.
    Returns 500 with the ClickHouse error message when a read fails.
    """
    # Read and aggregate; surface a readable error instead of a bare failure
    try:
        client = get_clickhouse_client()
        daily_goals = [DailyGoal(from_date=goal.fromDate, minutes=goal.minutes) for goal in req.dailyGoals]
        return build_summary(
            client, req.externalId, req.languageId, req.timeZone, req.weekStart, int(time.time()), daily_goals
        )
    except Exception as exc:
        logger.exception("ClickHouse activity summary for externalId %s failed", req.externalId)
        raise HTTPException(
            status_code=500,
            detail=f"ClickHouse activity summary failed: {exc}",
        ) from exc
