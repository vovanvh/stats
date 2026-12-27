from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers import activity_summary as router_module
from app.services import activity_summary as svc
from app.services.activity_summary import (
    ACTIVITY_SQL,
    CALENDAR_SQL,
    DEFAULT_DAILY_GOAL_MINUTES,
    DEFAULT_TIME_ZONE,
    MIN_DAILY_ACTIONS,
    MINUTES_SQL,
    STREAK_LOOKBACK_DAYS,
    TIME_ZONE_SQL,
    WEEK_LENGTH_DAYS,
    WEEK_START_MODES,
    DailyGoal,
    build_summary,
    compute_streak,
    goal_for_day,
)

TODAY = date(2026, 3, 26)  # a Thursday
MONDAY = date(2026, 3, 23)
SUNDAY = date(2026, 3, 22)
NOW_TS = 1774540800
ZONE = "Europe/Berlin"
UNKNOWN_ZONE = "Mars/Olympus"
# Read lower bound returned by the stubbed calendar query
FROM_TS = 100
RAISED_GOAL_MINUTES = 20


def days_back(n: int) -> date:
    """Local day `n` days before TODAY."""
    return TODAY - timedelta(days=n)


def make_client(activity_rows=(), minute_rows=(), zone_known=True, week_start=MONDAY):
    """Stub ClickHouse client answering each summary query with canned rows."""
    client = MagicMock()

    def query(sql, parameters=None):
        # Route each statement to its canned result set
        result = MagicMock()
        if sql == TIME_ZONE_SQL:
            result.result_rows = [(1 if zone_known else 0,)]
        elif sql == CALENDAR_SQL:
            result.result_rows = [(TODAY, week_start, FROM_TS)]
        elif sql == ACTIVITY_SQL:
            result.result_rows = list(activity_rows)
        elif sql == MINUTES_SQL:
            result.result_rows = list(minute_rows)
        else:
            raise AssertionError(f"unexpected SQL: {sql}")
        return result

    client.query.side_effect = query
    return client


def full_day(day, minutes=DEFAULT_DAILY_GOAL_MINUTES, actions=MIN_DAILY_ACTIONS):
    """(activity row, minute row) of one day; by default exactly at both limits."""
    return (day, actions, 0, 0), (day, minutes)


def summarize(days, goals=(), **client_options):
    """Summary of `full_day` pairs with the given goal history."""
    client = make_client([day[0] for day in days], [day[1] for day in days], **client_options)
    return build_summary(client, 1, 2, ZONE, "monday", NOW_TS, goals)


@pytest.fixture(autouse=True)
def clear_zone_cache():
    """Each test starts with an empty time-zone cache."""
    svc._known_time_zones.clear()
    yield
    svc._known_time_zones.clear()


# --- compute_streak ---------------------------------------------------------


def test_streak_ending_today():
    assert compute_streak({TODAY, days_back(1), days_back(2)}, TODAY) == 3


def test_streak_ending_yesterday():
    assert compute_streak({days_back(1), days_back(2)}, TODAY) == 2


def test_streak_is_zero_when_neither_today_nor_yesterday_is_active():
    assert compute_streak({days_back(2), days_back(3)}, TODAY) == 0


def test_streak_stops_at_first_gap():
    assert compute_streak({TODAY, days_back(1), days_back(3)}, TODAY) == 2


def test_streak_is_capped_at_lookback():
    active = {days_back(n) for n in range(STREAK_LOOKBACK_DAYS + 10)}
    assert compute_streak(active, TODAY) == STREAK_LOOKBACK_DAYS


# --- goal_for_day -----------------------------------------------------------


def test_goal_for_day_uses_the_newest_goal_already_started():
    goals = [DailyGoal(days_back(5), 30), DailyGoal(days_back(2), 60)]

    assert goal_for_day(goals, days_back(6)) == DEFAULT_DAILY_GOAL_MINUTES
    assert goal_for_day(goals, days_back(5)) == 30
    assert goal_for_day(goals, days_back(3)) == 30
    assert goal_for_day(goals, days_back(2)) == 60
    assert goal_for_day(goals, TODAY) == 60


def test_goal_for_day_without_goals_is_the_default():
    assert goal_for_day([], TODAY) == DEFAULT_DAILY_GOAL_MINUTES


# --- the rule of a marked day -----------------------------------------------


@pytest.mark.parametrize(
    "minutes, actions, marked",
    [(10, 3, True), (10, 2, False), (9, 3, False), (0, 50, False), (200, 0, False)],
)
def test_day_needs_the_default_goal_and_three_actions(minutes, actions, marked):
    summary = summarize([full_day(TODAY, minutes, actions)])

    assert summary["activeToday"] is marked
    assert summary["last7Days"][-1]["active"] is marked
    assert summary["currentStreak"] == (1 if marked else 0)


def test_raised_goal_keeps_earlier_days_marked():
    # Twelve minutes every day; the goal goes from the default to 20 today
    days = [full_day(days_back(n), 12) for n in range(7)]
    summary = summarize(days, [DailyGoal(TODAY, RAISED_GOAL_MINUTES)])

    assert [day["active"] for day in summary["last7Days"]] == [True] * 6 + [False]
    assert summary["activeToday"] is False
    assert summary["currentStreak"] == 6
    assert summary["goalMinutes"] == RAISED_GOAL_MINUTES


def test_lowered_goal_does_not_mark_earlier_days():
    days = [full_day(TODAY, 12), full_day(days_back(1), 12)]
    summary = summarize(days, [DailyGoal(days_back(5), RAISED_GOAL_MINUTES), DailyGoal(TODAY, 10)])

    assert summary["activeToday"] is True
    assert summary["currentStreak"] == 1


def test_last_goal_of_the_same_day_wins_in_any_order():
    # The history may arrive unsorted; two goals starting today resolve to the later entry
    goals = [DailyGoal(TODAY, 60), DailyGoal(days_back(3), 30), DailyGoal(TODAY, 10)]
    summary = summarize([full_day(TODAY, 10)], goals)

    assert summary["goalMinutes"] == 10
    assert summary["activeToday"] is True


def test_streak_is_alive_from_yesterday_until_today_is_marked():
    # Today has minutes and one action only, so it is still open
    days = [full_day(TODAY, 4, 1), full_day(days_back(1)), full_day(days_back(2))]
    summary = summarize(days)

    assert summary["currentStreak"] == 2
    assert summary["activeToday"] is False


def test_progress_fields_of_today():
    summary = summarize([full_day(TODAY, 7, 2)])

    assert summary["minutesToday"] == 7
    assert summary["goalMinutes"] == DEFAULT_DAILY_GOAL_MINUTES
    assert summary["actionsToday"] == 2
    assert summary["actionsGoal"] == MIN_DAILY_ACTIONS


def test_no_activity_today_reports_zero_actions():
    assert summarize([])["actionsToday"] == 0


def test_minutes_and_actions_are_read_from_the_lookback_bound():
    client = make_client()
    build_summary(client, 1, 2, ZONE, "monday", NOW_TS)

    from_ts = {
        call.args[0]: call.kwargs["parameters"]["fromTs"]
        for call in client.query.call_args_list
        if call.args[0] in (ACTIVITY_SQL, MINUTES_SQL)
    }
    assert from_ts == {ACTIVITY_SQL: FROM_TS, MINUTES_SQL: FROM_TS}


# --- build_summary ----------------------------------------------------------


def test_accuracy_is_null_without_graded_answers():
    summary = summarize([full_day(TODAY)])

    assert summary["accuracy"] is None
    assert summary["activeToday"] is True


def test_accuracy_counts_only_this_week():
    rows = [(TODAY, 4, 3, 4), (MONDAY, 2, 1, 2), (days_back(5), 10, 0, 10)]
    summary = build_summary(make_client(activity_rows=rows), 1, 2, ZONE, "monday", NOW_TS)

    assert summary["accuracy"] == pytest.approx(4 / 6)


def test_last_7_days_has_week_length_entries_oldest_first():
    summary = summarize([full_day(days_back(6), 5, 0), full_day(days_back(1))])
    last7 = summary["last7Days"]

    assert len(last7) == WEEK_LENGTH_DAYS
    assert last7[0] == {"date": days_back(6).isoformat(), "active": False, "minutes": 5}
    assert last7[-2] == {"date": days_back(1).isoformat(), "active": True, "minutes": DEFAULT_DAILY_GOAL_MINUTES}
    assert last7[-1]["date"] == TODAY.isoformat()
    assert summary["currentStreak"] == 1
    assert summary["activeToday"] is False


def test_week_minutes_follow_week_start():
    minutes = [(TODAY, 10), (MONDAY, 5), (SUNDAY, 7)]

    monday = build_summary(make_client(minute_rows=minutes), 1, 2, ZONE, "monday", NOW_TS)
    sunday = build_summary(
        make_client(minute_rows=minutes, week_start=SUNDAY), 1, 2, ZONE, "sunday", NOW_TS
    )

    assert monday["minutesToday"] == 10
    assert monday["minutesThisWeek"] == 15
    assert sunday["minutesThisWeek"] == 22


def test_minutes_only_day_is_not_active():
    summary = build_summary(make_client(minute_rows=[(TODAY, 3)]), 1, 2, ZONE, "monday", NOW_TS)

    assert summary["activeToday"] is False
    assert summary["currentStreak"] == 0
    assert summary["minutesToday"] == 3


def test_calendar_uses_week_mode_and_named_constants():
    client = make_client()
    build_summary(client, 1, 2, ZONE, "sunday", NOW_TS)

    calendar_params = next(
        c.kwargs["parameters"] for c in client.query.call_args_list if c.args[0] == CALENDAR_SQL
    )
    assert calendar_params["weekMode"] == WEEK_START_MODES["sunday"]
    assert calendar_params["lookback"] == STREAK_LOOKBACK_DAYS
    assert calendar_params["tz"] == ZONE


def test_unknown_zone_falls_back_to_utc():
    client = make_client(zone_known=False)
    summary = build_summary(client, 1, 2, UNKNOWN_ZONE, "monday", NOW_TS)

    assert summary["timeZone"] == DEFAULT_TIME_ZONE
    used_zones = {c.kwargs["parameters"]["tz"] for c in client.query.call_args_list if c.args[0] != TIME_ZONE_SQL}
    assert used_zones == {DEFAULT_TIME_ZONE}


def test_zone_lookup_is_cached():
    client = make_client()
    build_summary(client, 1, 2, ZONE, "monday", NOW_TS)
    build_summary(client, 1, 2, ZONE, "monday", NOW_TS)

    zone_calls = [c for c in client.query.call_args_list if c.args[0] == TIME_ZONE_SQL]
    assert len(zone_calls) == 1


# --- router -----------------------------------------------------------------


@pytest.fixture
def api():
    """Router-only app: avoids importing main.py (Playwright, Tor)."""
    app = FastAPI()
    app.include_router(router_module.router)
    return TestClient(app)


def stub_client(monkeypatch, client):
    """Make the router use the given stub client."""
    monkeypatch.setattr(router_module, "get_clickhouse_client", lambda: client)


def test_endpoint_returns_summary_with_default_week_start(api, monkeypatch):
    client = make_client(activity_rows=[(TODAY, 3, 1, 2)], minute_rows=[(TODAY, 12)])
    stub_client(monkeypatch, client)

    res = api.post("/stats/activity-summary", json={"externalId": 1, "languageId": 2, "timeZone": ZONE})

    assert res.status_code == 200
    body = res.json()
    assert body["currentStreak"] == 1
    assert body["minutesToday"] == 12
    # A caller that sends no dailyGoals gets the default goal
    assert body["goalMinutes"] == DEFAULT_DAILY_GOAL_MINUTES
    assert body["actionsToday"] == 3
    assert body["actionsGoal"] == MIN_DAILY_ACTIONS
    assert body["accuracy"] == 0.5
    assert body["timeZone"] == ZONE
    calendar_params = next(
        c.kwargs["parameters"] for c in client.query.call_args_list if c.args[0] == CALENDAR_SQL
    )
    assert calendar_params["weekMode"] == WEEK_START_MODES["monday"]


def test_endpoint_applies_the_goal_history(api, monkeypatch):
    days = [full_day(TODAY, 12), full_day(days_back(1), 12)]
    stub_client(monkeypatch, make_client([day[0] for day in days], [day[1] for day in days]))

    res = api.post("/stats/activity-summary", json={
        "externalId": 1, "languageId": 2, "timeZone": ZONE,
        "dailyGoals": [{"fromDate": TODAY.isoformat(), "minutes": RAISED_GOAL_MINUTES}],
    })

    assert res.status_code == 200
    body = res.json()
    assert body["goalMinutes"] == RAISED_GOAL_MINUTES
    assert body["activeToday"] is False
    assert body["currentStreak"] == 1


def test_endpoint_reports_fallback_zone(api, monkeypatch):
    stub_client(monkeypatch, make_client(zone_known=False))

    res = api.post(
        "/stats/activity-summary", json={"externalId": 1, "languageId": 2, "timeZone": UNKNOWN_ZONE}
    )

    assert res.status_code == 200
    assert res.json()["timeZone"] == DEFAULT_TIME_ZONE


@pytest.mark.parametrize(
    "body",
    [
        {"languageId": 2, "timeZone": ZONE},
        {"externalId": 1, "timeZone": ZONE},
        {"externalId": 1, "languageId": 2},
        {"externalId": 1, "languageId": 2, "timeZone": ZONE, "weekStart": "friday"},
        {"externalId": 1, "languageId": 2, "timeZone": ZONE, "dailyGoals": [{"fromDate": "x", "minutes": 10}]},
        {"externalId": 1, "languageId": 2, "timeZone": ZONE, "dailyGoals": [{"fromDate": "2026-03-01", "minutes": 0}]},
    ],
    ids=["no-externalId", "no-languageId", "no-timeZone", "bad-weekStart", "bad-goal-date", "zero-goal"],
)
def test_endpoint_rejects_bad_body(api, monkeypatch, body):
    client = make_client()
    stub_client(monkeypatch, client)

    res = api.post("/stats/activity-summary", json=body)

    assert res.status_code == 422
    client.query.assert_not_called()


def test_endpoint_returns_500_with_detail_on_clickhouse_error(api, monkeypatch):
    client = MagicMock()
    client.query.side_effect = RuntimeError("Table default.learningActivity doesn't exist")
    stub_client(monkeypatch, client)

    res = api.post("/stats/activity-summary", json={"externalId": 1, "languageId": 2, "timeZone": ZONE})

    assert res.status_code == 500
    assert "learningActivity doesn't exist" in res.json()["detail"]
