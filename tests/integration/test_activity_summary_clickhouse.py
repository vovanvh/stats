"""
Real-ClickHouse fixture suite for the activity summary and the ddl/ files.

Runs only with STATS_IT=1; creates the database `stats_test`, applies ddl/ through
scripts/apply_ddl.py and drops the database afterwards.
"""
import os
from datetime import date, datetime, timezone

import pytest

from app.database import get_clickhouse_client
from app.services import activity_summary as svc
from app.services.activity_summary import (
    APP_USAGE_MINUTE_TABLE,
    DEFAULT_DAILY_GOAL_MINUTES,
    DEFAULT_TIME_ZONE,
    LEARNING_ACTIVITY_TABLE,
    MIN_DAILY_ACTIONS,
    WEEK_LENGTH_DAYS,
    DailyGoal,
    build_summary,
)
from scripts.apply_ddl import apply_ddl, creates_table, list_ddl_files

pytestmark = pytest.mark.skipif(os.getenv("STATS_IT") != "1", reason="set STATS_IT=1 to run against ClickHouse")

TEST_DATABASE = "stats_test"
UPGRADE_DATABASE = "stats_test_upgrade"
BERLIN = "Europe/Berlin"
LANG = 1
OTHER_LANG = 2
NOT_GRADED, WRONG, CORRECT = -1, 0, 1
ACTIVITY_COLUMNS = ["externalId", "languageId", "activityType", "entityId", "ts", "result"]
LEVEL_COLUMNS = ACTIVITY_COLUMNS + ["materialLevel", "learnerLevel", "score"]
READ_LEVELS_SQL = (
    f"SELECT materialLevel, learnerLevel, score, result FROM {LEARNING_ACTIVITY_TABLE} "
    "WHERE externalId = {user:Int64} ORDER BY ts"
)
NO_LEVEL = ""
NEW_ACTIVITY_TYPES = ["quiz", "mistake-practice", "grammar-exercise"]
MINUTE_COLUMNS = ["externalId", "languageId", "minuteTs", "platform", "appVersion"]
SECTION_COLUMNS = MINUTE_COLUMNS + ["app", "section"]
READ_SECTIONS_SQL = (
    f"SELECT app, section FROM {APP_USAGE_MINUTE_TABLE} FINAL "
    "WHERE externalId = {user:Int64} ORDER BY minuteTs"
)
NO_SECTION = ""
EXPECTED_TABLES = {"vocabularySR", "LikeDislikeStats", APP_USAGE_MINUTE_TABLE, LEARNING_ACTIVITY_TABLE}
SECONDS_PER_MINUTE = 60
APP_USAGE_MINUTE_KEY = "externalId, languageId, minuteTs"


def utc(text: str) -> int:
    """Epoch seconds of a 'YYYY-MM-DD HH:MM' UTC timestamp (the writer contract for DateTime columns)."""
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp())


@pytest.fixture(scope="module")
def client():
    """Fresh `stats_test` database with ddl/ applied; dropped after the module."""
    admin = get_clickhouse_client()
    admin.command(f"DROP DATABASE IF EXISTS {TEST_DATABASE}")
    apply_ddl(TEST_DATABASE)
    # A second run must be a no-op (idempotent DDL)
    apply_ddl(TEST_DATABASE)
    yield get_clickhouse_client(TEST_DATABASE)
    admin.command(f"DROP DATABASE IF EXISTS {TEST_DATABASE}")


@pytest.fixture(autouse=True)
def clear_zone_cache():
    """Each test resolves time zones against the real server."""
    svc._known_time_zones.clear()


def add_activity(client, external_id, rows):
    """Insert (languageId, ts, result) learning actions for one user."""
    data = [[external_id, lang, "word_review", 0, ts, result] for lang, ts, result in rows]
    client.insert(LEARNING_ACTIVITY_TABLE, data, ACTIVITY_COLUMNS)


def add_minutes(client, external_id, rows, platform="ios"):
    """Insert (languageId, minuteTs) app-usage minutes for one user."""
    data = [[external_id, lang, ts, platform, "1.0.0"] for lang, ts in rows]
    client.insert(APP_USAGE_MINUTE_TABLE, data, MINUTE_COLUMNS)


def practise(client, external_id, language_id, ts, result=NOT_GRADED, minutes=DEFAULT_DAILY_GOAL_MINUTES):
    """Add a session from `ts` on: MIN_DAILY_ACTIONS actions and `minutes` distinct minutes."""
    add_activity(client, external_id, [(language_id, ts, result)] * MIN_DAILY_ACTIONS)
    add_minutes(client, external_id, [(language_id, ts + i * SECONDS_PER_MINUTE) for i in range(minutes)])


def merge_minutes(client):
    """Force the ReplacingMergeTree merge so duplicate collapsing is observable."""
    client.command(f"OPTIMIZE TABLE {APP_USAGE_MINUTE_TABLE} FINAL")


def active_dates(summary):
    """ISO dates marked active in last7Days."""
    return [d["date"] for d in summary["last7Days"] if d["active"]]


def test_ddl_creates_all_tables(client):
    tables = {row[0] for row in client.query("SHOW TABLES").result_rows}

    assert tables == EXPECTED_TABLES
    assert len([p for p in list_ddl_files() if creates_table(p.read_text())]) == len(EXPECTED_TABLES)
    key = client.query(
        "SELECT sorting_key FROM system.tables WHERE database = {db:String} AND name = {t:String}",
        parameters={"db": TEST_DATABASE, "t": APP_USAGE_MINUTE_TABLE},
    ).result_rows[0][0]
    assert key == APP_USAGE_MINUTE_KEY


def test_dst_spring_and_local_00_30(client):
    user = 101
    # 2026-03-29: Berlin switches CET -> CEST; both 00:30-local rows are the previous UTC day
    practise(client, user, LANG, utc("2026-03-28 10:00"), CORRECT)
    practise(client, user, LANG, utc("2026-03-28 23:30"), CORRECT)
    practise(client, user, LANG, utc("2026-03-29 22:30"), WRONG)

    summary = build_summary(client, user, LANG, BERLIN, "monday", utc("2026-03-30 10:00"))

    assert active_dates(summary) == ["2026-03-28", "2026-03-29", "2026-03-30"]
    assert summary["currentStreak"] == 3
    assert summary["activeToday"] is True
    assert summary["minutesToday"] == DEFAULT_DAILY_GOAL_MINUTES
    assert summary["last7Days"][0]["date"] == "2026-03-24"
    assert len(summary["last7Days"]) == WEEK_LENGTH_DAYS
    # Week starts Monday 2026-03-30: only the WRONG answer is in this week
    assert summary["accuracy"] == 0.0
    assert summary["minutesThisWeek"] == DEFAULT_DAILY_GOAL_MINUTES


def test_same_rows_in_utc_land_on_utc_days(client):
    user = 101
    summary = build_summary(client, user, LANG, DEFAULT_TIME_ZONE, "monday", utc("2026-03-30 10:00"))

    assert active_dates(summary) == ["2026-03-28", "2026-03-29"]
    assert summary["activeToday"] is False
    assert summary["currentStreak"] == 2
    assert summary["minutesToday"] == 0


def test_dst_autumn(client):
    user = 102
    # 2026-10-25: Berlin switches CEST -> CET; 00:30 local is 22:30 UTC before, 23:30 UTC after
    practise(client, user, LANG, utc("2026-10-24 22:30"), CORRECT)
    practise(client, user, LANG, utc("2026-10-25 23:30"), CORRECT)

    summary = build_summary(client, user, LANG, BERLIN, "monday", utc("2026-10-26 12:00"))

    assert active_dates(summary) == ["2026-10-25", "2026-10-26"]
    assert summary["currentStreak"] == 2
    assert summary["activeToday"] is True


def test_duplicate_minutes_count_once(client):
    user = 103
    minute = utc("2026-05-10 08:15")
    add_minutes(client, user, [(LANG, minute)])
    add_minutes(client, user, [(LANG, minute), (LANG, utc("2026-05-10 08:16"))])

    summary = build_summary(client, user, LANG, BERLIN, "monday", utc("2026-05-10 12:00"))
    assert summary["minutesToday"] == 2

    # After the merge collapses the duplicate row the count is unchanged
    merge_minutes(client)
    merged = build_summary(client, user, LANG, BERLIN, "monday", utc("2026-05-10 12:00"))
    assert merged["minutesToday"] == 2


def test_minute_from_three_platforms_counts_once(client):
    user = 107
    minute = utc("2026-05-10 08:15")
    # The learner answers the bot with the phone and the desktop open in the same minute
    for platform in ("telegram", "ios", "web"):
        add_minutes(client, user, [(LANG, minute)], platform)
    now = utc("2026-05-10 12:00")
    assert build_summary(client, user, LANG, BERLIN, "monday", now)["minutesToday"] == 1

    # Still one minute once the merge collapsed the rows
    merge_minutes(client)
    assert build_summary(client, user, LANG, BERLIN, "monday", now)["minutesToday"] == 1


def test_goal_change_keeps_earlier_days(client):
    user = 108
    # 12 minutes on three local days; the goal is raised to 20 on the last one
    for day in ("2026-05-08", "2026-05-09", "2026-05-10"):
        practise(client, user, LANG, utc(f"{day} 08:00"), minutes=12)
    now = utc("2026-05-10 12:00")
    raised = [DailyGoal(date(2026, 5, 10), 20)]

    assert build_summary(client, user, LANG, BERLIN, "monday", now)["currentStreak"] == 3
    summary = build_summary(client, user, LANG, BERLIN, "monday", now, raised)
    assert active_dates(summary) == ["2026-05-08", "2026-05-09"]
    assert summary["currentStreak"] == 2
    assert summary["activeToday"] is False


def test_streak_reads_minutes_beyond_the_current_week(client):
    user = 109
    # Twenty consecutive days: minutes older than last7Days must be read too
    for offset in range(20):
        practise(client, user, LANG, utc("2026-05-01 08:00") + offset * 24 * 60 * SECONDS_PER_MINUTE)

    assert build_summary(client, user, LANG, BERLIN, "monday", utc("2026-05-20 12:00"))["currentStreak"] == 20


def test_minutes_only_day_is_not_active(client):
    user = 103
    summary = build_summary(client, user, LANG, BERLIN, "monday", utc("2026-05-10 12:00"))

    assert summary["activeToday"] is False
    assert summary["currentStreak"] == 0
    assert summary["accuracy"] is None


def test_streak_ending_yesterday(client):
    user = 104
    for day in ("2026-06-06", "2026-06-08", "2026-06-09"):
        practise(client, user, LANG, utc(f"{day} 09:00"))

    summary = build_summary(client, user, LANG, BERLIN, "monday", utc("2026-06-10 09:00"))

    assert summary["currentStreak"] == 2
    assert summary["activeToday"] is False
    assert summary["accuracy"] is None


def test_language_isolation(client):
    user = 105
    now = utc("2026-07-15 12:00")
    practise(client, user, LANG, utc("2026-07-15 08:00"), CORRECT)
    before = build_summary(client, user, LANG, BERLIN, "monday", now)

    # Heavy activity in another language must not move the first language's numbers
    practise(client, user, OTHER_LANG, utc("2026-07-14 08:00"), WRONG)
    practise(client, user, OTHER_LANG, utc("2026-07-15 09:00"), WRONG, minutes=15)
    after = build_summary(client, user, LANG, BERLIN, "monday", now)
    other = build_summary(client, user, OTHER_LANG, BERLIN, "monday", now)

    assert after == before
    assert after["currentStreak"] == 1
    assert after["accuracy"] == 1.0
    assert after["minutesToday"] == DEFAULT_DAILY_GOAL_MINUTES
    assert after["actionsToday"] == MIN_DAILY_ACTIONS
    assert other["currentStreak"] == 2
    assert other["accuracy"] == 0.0
    assert other["minutesToday"] == 15


def test_language_isolation_survives_merge(client):
    user = 106
    now = utc("2026-08-20 12:00")
    minute = utc("2026-08-20 08:00")
    # The same minute in two languages must stay two rows after the merge
    add_minutes(client, user, [(LANG, minute), (OTHER_LANG, minute)])
    merge_minutes(client)

    first = build_summary(client, user, LANG, BERLIN, "monday", now)
    other = build_summary(client, user, OTHER_LANG, BERLIN, "monday", now)

    assert first["minutesToday"] == 1
    assert other["minutesToday"] == 1


def test_unknown_zone_falls_back_to_utc(client):
    user = 101
    summary = build_summary(client, user, LANG, "Mars/Olympus", "monday", utc("2026-03-30 10:00"))

    assert summary["timeZone"] == DEFAULT_TIME_ZONE
    assert active_dates(summary) == ["2026-03-28", "2026-03-29"]


def read_sections(client, external_id):
    """(app, section) of one user's minutes, oldest first, one row per minute (FINAL)."""
    return client.query(READ_SECTIONS_SQL, parameters={"user": external_id}).result_rows


def test_last_written_section_names_the_minute(client):
    user = 204
    minute = utc("2026-09-01 10:00")
    now = utc("2026-09-01 12:00")
    # The same minute is sent twice: first as a video, then as a chat
    for section in ("video", "chat"):
        client.insert(APP_USAGE_MINUTE_TABLE, [[user, LANG, minute, "web", "", "desktop", section]], SECTION_COLUMNS)

    assert read_sections(client, user) == [("desktop", "chat")]
    assert build_summary(client, user, LANG, BERLIN, "monday", now)["minutesToday"] == 1

    # The merge keeps the same row and the same count
    merge_minutes(client)
    assert read_sections(client, user) == [("desktop", "chat")]
    assert build_summary(client, user, LANG, BERLIN, "monday", now)["minutesToday"] == 1


def test_minute_without_section_reads_empty(client):
    user = 205
    add_minutes(client, user, [(LANG, utc("2026-09-01 10:00"))])

    assert read_sections(client, user) == [(NO_SECTION, NO_SECTION)]


def read_levels(client, external_id):
    """(materialLevel, learnerLevel, score, result) of one user's rows, oldest first."""
    return client.query(READ_LEVELS_SQL, parameters={"user": external_id}).result_rows


def test_levels_and_score_round_trip(client):
    user = 201
    client.insert(
        LEARNING_ACTIVITY_TABLE,
        [[user, LANG, "quiz", 7, utc("2026-09-01 10:00"), CORRECT, "B1", "A2", 85]],
        LEVEL_COLUMNS,
    )

    assert read_levels(client, user) == [("B1", "A2", 85, CORRECT)]


def test_row_without_levels_reads_empty(client):
    user = 202
    client.insert(LEARNING_ACTIVITY_TABLE, [[user, LANG, "dictation", 0, utc("2026-09-01 10:00"), NOT_GRADED]], ACTIVITY_COLUMNS)

    assert read_levels(client, user) == [(NO_LEVEL, NO_LEVEL, None, NOT_GRADED)]


def test_rows_inserted_before_alter_files_stay_empty():
    user = 203
    admin = get_clickhouse_client()
    admin.command(f"DROP DATABASE IF EXISTS {UPGRADE_DATABASE}")
    admin.command(f"CREATE DATABASE {UPGRADE_DATABASE}")
    try:
        # Build the schema without the ALTER files (005, 006): only the CREATE TABLE files
        legacy = get_clickhouse_client(UPGRADE_DATABASE)
        for path in list_ddl_files():
            if creates_table(path.read_text()):
                legacy.command(path.read_text())
        legacy.insert(LEARNING_ACTIVITY_TABLE, [[user, LANG, "dictation", 0, utc("2026-09-01 10:00"), CORRECT]], ACTIVITY_COLUMNS)
        add_minutes(legacy, user, [(LANG, utc("2026-09-01 10:00"))])

        # Apply the full ddl/ (adds the columns) and read the old rows back
        apply_ddl(UPGRADE_DATABASE)
        upgraded = get_clickhouse_client(UPGRADE_DATABASE)

        assert read_levels(upgraded, user) == [(NO_LEVEL, NO_LEVEL, None, CORRECT)]
        assert read_sections(upgraded, user) == [(NO_SECTION, NO_SECTION)]
    finally:
        admin.command(f"DROP DATABASE IF EXISTS {UPGRADE_DATABASE}")


@pytest.mark.parametrize("offset, activity_type", list(enumerate(NEW_ACTIVITY_TYPES)))
def test_new_type_day_counts_like_dictation_day(client, offset, activity_type):
    new_user = 210 + offset
    dictation_user = 220 + offset
    ts = utc("2026-09-10 09:00")
    now = utc("2026-09-10 18:00")
    new_rows = [[new_user, LANG, activity_type, 0, ts, NOT_GRADED, "B2", "B1", 60]] * MIN_DAILY_ACTIONS
    dictation_rows = [[dictation_user, LANG, "dictation", 0, ts, NOT_GRADED]] * MIN_DAILY_ACTIONS
    client.insert(LEARNING_ACTIVITY_TABLE, new_rows, LEVEL_COLUMNS)
    client.insert(LEARNING_ACTIVITY_TABLE, dictation_rows, ACTIVITY_COLUMNS)
    for user in (new_user, dictation_user):
        add_minutes(client, user, [(LANG, ts + i * SECONDS_PER_MINUTE) for i in range(DEFAULT_DAILY_GOAL_MINUTES)])

    new_summary = build_summary(client, new_user, LANG, BERLIN, "monday", now)
    dictation_summary = build_summary(client, dictation_user, LANG, BERLIN, "monday", now)

    assert new_summary == dictation_summary
    assert new_summary["activeToday"] is True
    assert new_summary["currentStreak"] == 1


TASK_CASES = [
    ([("sr-answer", CORRECT, 9)], 0),
    ([("sr-answer", CORRECT, 7), ("sr-answer", WRONG, 3)], 1),
    ([("sr-answer", CORRECT, 30)], 3),
    ([("sr-answer", CORRECT, 5), ("read-aloud", NOT_GRADED, 5)], 1),
    ([("chat-exchange", NOT_GRADED, 3), ("chat-hint-exchange", NOT_GRADED, 2)], 1),
    ([("grammar-exercise", CORRECT, 6), ("grammar-exercise", WRONG, 4)], 1),
    ([("grammar-exercise", NOT_GRADED, 1)], 1),
    ([("quiz", CORRECT, 1), ("dictation", NOT_GRADED, 1), ("letter-writing", CORRECT, 1)], 3),
    ([("a-type-added-later", NOT_GRADED, 1)], 1),
]


@pytest.mark.parametrize("offset, groups, tasks", [(i, *case) for i, case in enumerate(TASK_CASES)])
def test_small_actions_count_in_batches(client, offset, groups, tasks):
    user = 300 + offset
    # The same rows on two local days; the first one starts at 00:30 local, the previous UTC day
    for ts in (utc("2026-11-10 23:30"), utc("2026-11-12 12:00")):
        data = [[user, LANG, kind, 0, ts, result] for kind, result, rows in groups for _ in range(rows)]
        client.insert(LEARNING_ACTIVITY_TABLE, data, ACTIVITY_COLUMNS)
        add_minutes(client, user, [(LANG, ts + i * SECONDS_PER_MINUTE) for i in range(DEFAULT_DAILY_GOAL_MINUTES)])

    summary = build_summary(client, user, LANG, BERLIN, "monday", utc("2026-11-12 18:00"))

    # Today and the past day follow the same count
    marked = tasks >= MIN_DAILY_ACTIONS
    assert summary["actionsToday"] == tasks
    assert summary["activeToday"] is marked
    assert active_dates(summary) == (["2026-11-11", "2026-11-12"] if marked else [])
    assert summary["currentStreak"] == (2 if marked else 0)
    # Accuracy is still counted per row
    graded = [(result, rows) for _, result, rows in groups if result != NOT_GRADED]
    total = sum(rows for _, rows in graded)
    assert summary["accuracy"] == (sum(rows for result, rows in graded if result == CORRECT) / total if total else None)
