# Testing

pytest suites under `tests/`. Every suite uses a router-only FastAPI app, so `main.py` (Playwright, Tor) is
never imported.

## Commands

The dev image may lack the dev dependencies; install them first.

```bash
# Unit suites (stubbed ClickHouse client)
docker exec krys-stats sh -c 'pip install -q -r requirements-dev.txt && python -m pytest -q tests'

# Unit + integration against the dev ClickHouse (v_clickhouse_new on devnetwork)
docker exec krys-stats sh -c 'STATS_IT=1 python -m pytest -q tests'
```

The integration suite creates the database `stats_test`, applies `ddl/` through `scripts/apply_ddl.py` (twice,
to prove it is idempotent) and drops the database afterwards; the upgrade case does the same with `stats_test_upgrade`. Without `STATS_IT=1` it is skipped.

## Suites

### `tests/test_page_content.py` — main text of a scraped page (saved pages in `tests/fixtures/scrape/`, no network)
- A saved Wikipedia article with a simulated donation appeal (in `#siteNotice`, a named notice block, a dialog, an unknown container) gives exactly the article; Readability alone gives the appeal.
- The same with a named notice block on a page without `<main>` or `role="main"`.
- The Wikipedia article without the appeal, a news page, a blog page, a short article and a short article with a comment thread give exactly the text of plain Readability.
- A short article below `MAIN_TEXT_MIN_SHARE` keeps its text, without menu, footer and comments: in `<article>`, without it, next to a long comment thread.
- A short post in a block named `paywall` is not replaced by the comments or the menu.
- A comment thread that is the only `<article>` of the page never replaces a short post.
- A short article whose own block is named like comments (class or id) is not replaced by a longer teaser.
- Comments nested in each other are not taken for the article.
- Nested `banner` or `comment` blocks do not multiply the work (characters read are counted, no timing).
- A page wrapper named after its banner is not removed.
- Six saved short Wikipedia articles, for which Readability gives "From Wikipedia, the free encyclopedia" or a line of the appearance menu: the text is the article, without menus, facts box and link boxes; with the appeal (site notice, named block, unknown container) it is the same text.
- Two saved Wikipedia articles whose wrong text was the title (the first sentence repeats it) or one paragraph of several sections: the text is the article.
- A title in a heading, plain element, paragraph, page header or caption is not the article, although the first sentence repeats it; a sentence in a heading, caption or list of sources is not either.
- A wiki article is taken whole instead of a box, one section or a line left out of the print; an article that is only a list is found, and coordinates marked like an article are not taken.
- One paragraph of an article is replaced by the article when most paragraphs right beside it are missing.
- Side parts (each role of `SIDE_ROLES`), `hidden` parts and teaser articles are left out; an answer of Readability taken from a side part is refused.
- Text outside `<main>` is replaced by the article, unless it is more than twice as long.
- A short post without `<p>` (text, line breaks, list) is not replaced by longer paragraphs beside it.
- Which lines read as text: a sentence in several scripts, also before quotes and source marks, or a long line.
- A short post in `<main>` next to teaser articles or longer text stays, also without a paragraph and in a block named `paywall`; text beside it must be clearly longer.
- One `<article>` below a stray line is the article; a menu line is replaced by any longer article and stays when nothing is longer.
- An article in several blocks is taken whole; neighbour blocks without a line break become separate lines.
- An error in the checks keeps the Readability text.
- Empty or broken HTML does not raise; an XML declaration does not stop the checks.

### `tests/test_scrape.py` — `GET /scrape` (stubbed Playwright, no browser, no network)
- `statusCode` and `challengeHeader` come from the last document response of the main frame: a normal page, a Cloudflare and an AWS check, a redirect, a check that passed by itself; both null without a document response.
- A response of an iframe, of a sub-resource, or one that cannot be read is ignored.
- A 403 page is returned after one attempt, without a new exit IP.
- A timeout is still retried `_MAX_SCRAPE_ATTEMPTS` times with a new exit IP and ends as a 504.
- The main text is extracted off the event loop.
- `extract_main_content` gives the same texts in parallel threads as one by one.

### `tests/test_stats.py` — `POST /stats/`
- `LikeDislikeStats` and `vocabularySR` rows are inserted with sorted columns.
- Arbitrary table and column names are accepted; the table name is stripped.
- Missing / empty / qualified / injected table names, bad column keys and empty `data` are 422.
- The insert waits for the async flush (`wait_for_async_insert`), so the rows are readable once it answers.
- An insert failure is a 500 carrying the ClickHouse message.

### `tests/test_youtube.py` — `/yt`, `/yt-list` retry with proxy rotation and error reasons (stubbed client)
- A `ProxyError` (gateway 504 tunnel failure) is retried on a rotated session and then succeeds.
- `ProxyError` on every attempt is a 503 after `_MAX_YT_ATTEMPTS` attempts with `_MAX_YT_ATTEMPTS - 1` rotations.
- `IpBlocked` is retried on a rotated session; `IpBlocked` / `RequestBlocked` on every attempt is a 429 `request_blocked`; the 503s carry `connection_error`.
- A non-retryable error (`VideoUnavailable`) is a 404 after one attempt, no rotation.
- On both endpoints each mapped library error (`VideoUnavailable`, `TranscriptsDisabled`, `NoTranscriptFound`, `AgeRestricted`, `InvalidVideoId`, `VideoUnplayable`) is a 404 with its `reason` and `detail == str(exc)` after one attempt, no rotation.
- `YouTubeDataUnparsable`, `PoTokenRequired`, `YouTubeRequestFailed` (403) and a plain `ValueError` are a 404 `other` on both endpoints.
- `IpBlocked` is a 429 `request_blocked` and `ProxyError` a 503 `connection_error` on both endpoints.
- A `VideoUnavailable` whose video id contains `429` is still a 404 `video_unavailable`.
- On both endpoints a `VideoUnplayable` removed for good (by the uploader, Terms of Service, copyright claim, terminated account, a `sub_reasons` "blocked it on copyright grounds", an upper-case cause) is a 404 `video_unavailable`; private, members-only, upcoming live, geo-blocked (incl. country copyright block) and a `None` cause stay `video_unplayable`.
- `_REMOVED_VIDEO_CAUSE_MARKERS` holds unique, non-empty lower-case fragments.
- Every `CouldNotRetrieveTranscript` subclass of the pinned library matches at most one mapped class and resolves to exactly one code.
- `isFree=true` gets a single attempt, no rotation.
- `/yt-list` returns the mapped track list after a retry.
- `/yt-list` returns `original_language_code` (`en` for a stub client without audio-track metadata and a single generated track).
- `resolve_original_language_code`: default non-dubbed audio track wins (duplicate bitrates ignored); single non-dubbed track as fallback; no audio tracks → the single generated caption track, undetermined with two; a default track that is itself auto-dubbed → `None`; an original without a caption track → `None`.
- `/yt-list` reads the fetcher's `adaptive_formats` and reports the original language of a dubbed video.
- `get_youtube_api_client` installs `_AudioTrackAwareFetcher` and the pinned library still exposes `_extract_captions_json`.
- `_AudioTrackAwareFetcher._extract_captions_json` keeps `streamingData.adaptiveFormats` and returns the captions JSON.

### `tests/test_activity_summary.py` — activity summary (stubbed client)
- `compute_streak`: ends today, ends yesterday, 0 when neither is active, stops at a gap, capped at `STREAK_LOOKBACK_DAYS`.
- `goal_for_day`: the newest goal already started; the default before the first goal and without goals.
- The rule: 10 minutes + 3 tasks mark a day at the default goal; 10 + 2, 9 + 3, actions only and minutes only do not.
- A raised goal keeps earlier days marked; a lowered goal does not mark them; of two goals on one day the last wins, in any order.
- The streak stays alive from yesterday while today is not marked yet.
- `goalMinutes`, `actionsToday` and `actionsGoal` of today; zero actions without activity.
- Actions and minutes are both read from the lookback bound.
- Tasks in batches: 9 / 10 / 19 / 30 words, words + Read aloud phrases, chat messages with and without a hint, checked grammar answers, an ungraded grammar row, one quiz / dictation / letter, an unknown type, tenths + a fifth.
- Ten tenths of mixed types are exactly one task in every order, nine are none; each batch size divides `UNITS_PER_TASK`.
- `actionsToday`, day dots, `activeToday` and the streak use the same count, also on a past day.
- `accuracy` counts rows, not tasks.
- `accuracy` is null without graded answers and counts only the current week.
- `last7Days` has `WEEK_LENGTH_DAYS` entries, oldest first, with per-day `active` / `minutes`.
- `minutesThisWeek` follows `weekStart` (monday vs sunday).
- A minutes-only day is not active.
- The calendar query receives the `WEEK_START_MODES` mode and `STREAK_LOOKBACK_DAYS`.
- An unknown zone falls back to `UTC` in every query; zone lookups are cached.
- Endpoint: default `weekStart`, default goal without `dailyGoals`, goal history applied, reported fallback zone, 422 on missing fields / bad `weekStart` / bad goal, 500 with detail on a ClickHouse error.

### `tests/test_apply_ddl.py` — DDL sorting-key guard (stubbed client)
- `expected_sorting_key` handles a bare `ORDER BY id` and a whitespace-normalised tuple key; no `ORDER BY` raises.
- `table_name` reads the table of a `CREATE TABLE IF NOT EXISTS` statement.
- The repo's `appUsageMinute` file is keyed `externalId, languageId, minuteTs`.
- `verify_sorting_keys` passes on a match and raises on a stale key or a missing table.
- `creates_table` tells a `CREATE TABLE` file from an `ALTER TABLE` file.
- The repo's `learningActivity_levels` file is an `ALTER` adding three columns with `ADD COLUMN IF NOT EXISTS`.
- The repo's `appUsageMinute_app_section` file is an `ALTER` adding two columns the same way.
- Exactly one `CREATE TABLE` file creates `appUsageMinute`.
- `verify_sorting_keys` skips `ALTER` files; `apply_ddl` still runs them, in name order.

### `tests/integration/test_activity_summary_clickhouse.py` — real ClickHouse (`STATS_IT=1`)
- `ddl/` creates exactly the four tables on a fresh database (one per `CREATE TABLE` file); `appUsageMinute` is keyed `externalId, languageId, minuteTs`.
- DST spring (`Europe/Berlin`, 2026-03-29): 00:30-local rows land on the local day; streak, minutes, accuracy.
- The same rows read in `UTC` land on the UTC days.
- DST autumn (2026-10-25): 00:30-local rows before and after the switch land on the local days.
- The same `minuteTs` inserted twice counts once, before and after `OPTIMIZE ... FINAL`.
- The same minute from `telegram`, `ios` and `web` counts once, before and after `OPTIMIZE ... FINAL`.
- A goal raised from the default to 20 keeps earlier 12-minute days and leaves today open.
- A 20-day streak counts minutes older than `last7Days`.
- A minutes-only day is not active; accuracy is null.
- Streak ending yesterday.
- Language isolation: rows in language 2 never change language 1 numbers.
- Language isolation survives a merge: the same `minuteTs` in two languages is still one minute each after `OPTIMIZE ... FINAL`.
- Unknown zone falls back to `UTC`.
- A minute written twice reads the `app` and `section` of the last write with `FINAL` and counts once, before and after `OPTIMIZE ... FINAL`.
- A minute without `app` and `section` reads `''`, `''`.
- A `learningActivity` row with `materialLevel`, `learnerLevel` and `score` reads them back unchanged, next to `result`.
- A row without them reads `''`, `''`, `NULL`.
- Rows inserted before the `ALTER` files `005` and `006` (database `stats_test_upgrade`, dropped afterwards) read `''`, `''`, `NULL` (levels, score) and `''`, `''` (app, section) once `ddl/` is applied.
- A day whose actions are `quiz`, `mistake-practice` or ungraded `grammar-exercise` rows gives the same summary as a day of `dictation` rows.
- Batches on real rows: the same rows today and at 00:30 local on a past day give the same tasks, marks and streak; accuracy stays per row.
