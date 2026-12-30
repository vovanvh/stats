"""
Activity summary: streak, local-day activity, practice minutes and accuracy for one user and language.

Calendar math (local day, week start, local midnights) runs in ClickHouse via the caller's IANA zone;
Python turns the rows of a day into tasks, walks the streak and sums the per-day rows.
"""
import math
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

# Days shown in last7Days and the fallback week length
WEEK_LENGTH_DAYS = 7
# Longest streak that is counted; also how far back activity and minutes are read
STREAK_LOOKBACK_DAYS = 365
# Practice minutes that mark a day without a stored goal; keep in sync with my-nest-voc DAILY_GOAL_DEFAULT_MINUTES
DEFAULT_DAILY_GOAL_MINUTES = 10
# Tasks a day needs, besides the goal, to be marked
MIN_DAILY_ACTIONS = 3
# Actions that make one task: single answers and phrases, and chat messages.
# The settings text of front-main and mini-app (settings.dailyGoal.description) repeats the 10 and the 5: keep in sync.
ANSWER_BATCH_SIZE = 10
CHAT_BATCH_SIZE = 5
# Type whose rows are either checked answers (batched) or finished drills and dialogues (one task each)
GRAMMAR_EXERCISE_TYPE = "grammar-exercise"
# Batch size per my-nest-voc LearningActivityType value
ACTION_BATCH_SIZES: Dict[str, int] = {
    "sr-answer": ANSWER_BATCH_SIZE,
    "read-aloud": ANSWER_BATCH_SIZE,
    GRAMMAR_EXERCISE_TYPE: ANSWER_BATCH_SIZE,
    "chat-exchange": CHAT_BATCH_SIZE,
    "chat-hint-exchange": CHAT_BATCH_SIZE,
}
# Batch size of every other type, also of one added later
DEFAULT_BATCH_SIZE = 1
# Whole-number parts of one task, divisible by every batch size, so ten tenths are exactly one task
UNITS_PER_TASK = math.lcm(*ACTION_BATCH_SIZES.values())
# Zone used when the caller's zone is unknown to ClickHouse
DEFAULT_TIME_ZONE = "UTC"
# toStartOfWeek mode per accepted weekStart value
WEEK_START_MODES = {"monday": 1, "sunday": 0}
# weekStart used when the caller omits it
DEFAULT_WEEK_START = "monday"
# Tables read by the summary (created by ddl/003 and ddl/004)
APP_USAGE_MINUTE_TABLE = "appUsageMinute"
LEARNING_ACTIVITY_TABLE = "learningActivity"

# Today, week start and the read lower bound (as UTC epoch seconds of a local midnight) in the caller's zone
CALENDAR_SQL = (
    "SELECT toDate(toDateTime({now:UInt32}), {tz:String}) AS today, "
    "toStartOfWeek(today, {weekMode:UInt8}) AS weekStart, "
    "toUnixTimestamp(toDateTime(today - {lookback:UInt16}, {tz:String})) AS fromTs"
)

# Learning actions per local day, type and result; Python turns them into tasks and accuracy counts
ACTIVITY_SQL = (
    "SELECT toDate(ts, {tz:String}) AS day, activityType, result, count() AS actions "
    f"FROM {LEARNING_ACTIVITY_TABLE} "
    "WHERE externalId = {externalId:Int64} AND languageId = {languageId:Int8} "
    "AND ts >= toDateTime({fromTs:UInt32}) AND ts <= toDateTime({now:UInt32}) "
    "GROUP BY day, activityType, result"
)

# Distinct app-usage minutes per local day; uniqExact ignores not-yet-merged duplicate rows
MINUTES_SQL = (
    "SELECT toDate(minuteTs, {tz:String}) AS day, uniqExact(minuteTs) AS minutes "
    f"FROM {APP_USAGE_MINUTE_TABLE} "
    "WHERE externalId = {externalId:Int64} AND languageId = {languageId:Int8} "
    "AND minuteTs >= toDateTime({fromTs:UInt32}) AND minuteTs <= toDateTime({now:UInt32}) "
    "GROUP BY day"
)

# Whether ClickHouse knows the zone
TIME_ZONE_SQL = "SELECT count() FROM system.time_zones WHERE time_zone = {tz:String}"

# Per-process cache of zone lookups: zone name -> known to ClickHouse
_known_time_zones: Dict[str, bool] = {}


@dataclass
class Calendar:
    """Local calendar anchors for one request, computed by ClickHouse."""

    today: date
    week_start: date
    from_ts: int


@dataclass
class ActivityDay:
    """
    Counts for one local day: `actions` is the number of whole tasks, `correct` and `graded` count rows.
    """

    actions: int
    correct: int
    graded: int


@dataclass
class DailyGoal:
    """Practice-minute goal in force from one local day until the next goal starts."""

    from_date: date
    minutes: int


def resolve_time_zone(client: Any, time_zone: str) -> str:
    """
    Return `time_zone` when ClickHouse knows it, else DEFAULT_TIME_ZONE.
    Lookups are cached per process.
    """
    # Ask ClickHouse once per zone name
    if time_zone not in _known_time_zones:
        rows = client.query(TIME_ZONE_SQL, parameters={"tz": time_zone}).result_rows
        _known_time_zones[time_zone] = bool(rows and rows[0][0])

    # Fall back to UTC for an unknown zone
    return time_zone if _known_time_zones[time_zone] else DEFAULT_TIME_ZONE


def load_calendar(client: Any, time_zone: str, week_start: str, now_ts: int) -> Calendar:
    """
    Compute today, the week start and the read lower bound in the caller's zone.
    """
    # One row with the local anchors
    row = client.query(
        CALENDAR_SQL,
        parameters={
            "now": now_ts,
            "tz": time_zone,
            "weekMode": WEEK_START_MODES[week_start],
            "lookback": STREAK_LOOKBACK_DAYS,
        },
    ).result_rows[0]
    return Calendar(today=row[0], week_start=row[1], from_ts=row[2])


def count_units(activity_type: str, result: int, actions: int) -> int:
    """
    Return what `actions` rows of one type and result are worth, in UNITS_PER_TASK parts of a task.
    An ungraded grammar row is a finished drill or dialogue, so it is a whole task.
    """
    # Only checked grammar answers are batched; other types ignore the result
    is_finished_drill = activity_type == GRAMMAR_EXERCISE_TYPE and result < 0
    batch_size = DEFAULT_BATCH_SIZE if is_finished_drill else ACTION_BATCH_SIZES.get(activity_type, DEFAULT_BATCH_SIZE)
    return actions * (UNITS_PER_TASK // batch_size)


def fetch_activity_days(
    client: Any, external_id: int, language_id: int, time_zone: str, from_ts: int, now_ts: int
) -> Dict[date, ActivityDay]:
    """
    Read the whole tasks and the graded rows per local day between `from_ts` and `now_ts`.
    """
    # Group the user's actions in this language by local day, type and result
    rows = client.query(
        ACTIVITY_SQL,
        parameters={
            "tz": time_zone,
            "externalId": external_id,
            "languageId": language_id,
            "fromTs": from_ts,
            "now": now_ts,
        },
    ).result_rows

    # Sum the groups of each day; `actions` holds units until all groups are added
    days: Dict[date, ActivityDay] = {}
    for day, activity_type, result, actions in rows:
        counts = days.setdefault(day, ActivityDay(actions=0, correct=0, graded=0))
        counts.actions += count_units(activity_type, result, actions)
        counts.correct += actions if result == 1 else 0
        counts.graded += actions if result >= 0 else 0

    # Round the total of each day down to whole tasks
    for counts in days.values():
        counts.actions //= UNITS_PER_TASK
    return days


def fetch_minute_days(
    client: Any, external_id: int, language_id: int, time_zone: str, from_ts: int, now_ts: int
) -> Dict[date, int]:
    """
    Read distinct app-usage minutes per local day between `from_ts` and `now_ts`.
    """
    # Group the user's minutes in this language by local day
    rows = client.query(
        MINUTES_SQL,
        parameters={
            "tz": time_zone,
            "externalId": external_id,
            "languageId": language_id,
            "fromTs": from_ts,
            "now": now_ts,
        },
    ).result_rows
    return {row[0]: row[1] for row in rows}


def goal_for_day(goals: Sequence[DailyGoal], day: date) -> int:
    """
    Return the goal in force on `day`: the newest one starting on or before it.
    `goals` must be sorted by `from_date`; a day before the first goal gets DEFAULT_DAILY_GOAL_MINUTES.
    """
    # Position after the last goal that already started; the later of two same-day goals wins
    position = bisect_right(goals, day, key=lambda goal: goal.from_date)
    return goals[position - 1].minutes if position else DEFAULT_DAILY_GOAL_MINUTES


def find_marked_days(
    activity: Dict[date, ActivityDay], minutes: Dict[date, int], goals: Sequence[DailyGoal]
) -> Set[date]:
    """
    Return the local days that count for the streak: at least MIN_DAILY_ACTIONS tasks
    and at least that day's goal in practice minutes.
    """
    return {
        day
        for day, counts in activity.items()
        if counts.actions >= MIN_DAILY_ACTIONS and minutes.get(day, 0) >= goal_for_day(goals, day)
    }


def compute_streak(active_days: Set[date], today: date) -> int:
    """
    Count consecutive active days ending today, or yesterday when today is not active yet.
    Returns 0 when neither is active; never exceeds STREAK_LOOKBACK_DAYS.
    """
    # The streak may still be alive from yesterday
    day = today if today in active_days else today - timedelta(days=1)

    # Walk back until the first gap or the cap
    streak = 0
    while day in active_days and streak < STREAK_LOOKBACK_DAYS:
        streak += 1
        day -= timedelta(days=1)
    return streak


def sum_minutes(minute_days: Dict[date, int], days: Iterable[date]) -> int:
    """
    Sum the minutes of the given local days.
    """
    return sum(minute_days.get(day, 0) for day in days)


def build_summary(
    client: Any,
    external_id: int,
    language_id: int,
    time_zone: str,
    week_start: str,
    now_ts: int,
    daily_goals: Sequence[DailyGoal] = (),
) -> Dict[str, Any]:
    """
    Build the full activity summary for one user and language at `now_ts`.
    `daily_goals` is the user's goal history in any order; without it every day uses the default goal.
    `timeZone` in the result is the zone actually used after the UTC fallback.
    """
    # Resolve the zone and the local calendar anchors
    zone = resolve_time_zone(client, time_zone)
    calendar = load_calendar(client, zone, week_start, now_ts)
    today = calendar.today

    goals = sorted(daily_goals, key=lambda goal: goal.from_date)

    # Read per-day activity and minutes over the whole streak window: a marked day needs both
    activity = fetch_activity_days(client, external_id, language_id, zone, calendar.from_ts, now_ts)
    minutes = fetch_minute_days(client, external_id, language_id, zone, calendar.from_ts, now_ts)
    active_days = find_marked_days(activity, minutes, goals)

    # Last WEEK_LENGTH_DAYS local days, oldest first
    last_days = [today - timedelta(days=offset) for offset in range(WEEK_LENGTH_DAYS - 1, -1, -1)]
    last_7_days: List[Dict[str, Any]] = [
        {"date": day.isoformat(), "active": day in active_days, "minutes": minutes.get(day, 0)}
        for day in last_days
    ]

    # Days of the current week up to today
    week_days = [calendar.week_start + timedelta(days=i) for i in range((today - calendar.week_start).days + 1)]

    # Accuracy over the current week; null without graded answers
    correct = sum(activity[day].correct for day in week_days if day in activity)
    graded = sum(activity[day].graded for day in week_days if day in activity)
    accuracy: Optional[float] = correct / graded if graded else None

    return {
        "currentStreak": compute_streak(active_days, today),
        "activeToday": today in active_days,
        "last7Days": last_7_days,
        "minutesToday": minutes.get(today, 0),
        "goalMinutes": goal_for_day(goals, today),
        "actionsToday": activity[today].actions if today in activity else 0,
        "actionsGoal": MIN_DAILY_ACTIONS,
        "minutesThisWeek": sum_minutes(minutes, week_days),
        "accuracy": accuracy,
        "timeZone": zone,
    }
