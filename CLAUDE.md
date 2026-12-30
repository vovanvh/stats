## General instructions

1. If it is not just a simple answer to a simple question, **use plan mode always**.
2. If it is just a simple answer to a simple question, answer briefly.
3. Always add multiline comments (with short 1–3 lines descriptions) for all valuable methods like controller actions,
  services, repository methods, listeners, consumers in the code you are writing.
4. Always add a one-line short comment to every logical block of the code you are writing.
5. After every change to the project that adds, removes, or meaningfully alters a feature, update the **Features**
   section below. Each feature entry must follow this format:
   - A short title as a `### N. Title` heading
   - A description of 20–30 lines covering what the feature does, how it works internally, any important design
     decisions, and notable constraints or limitations
   - A `Main files:` line at the end listing the relevant source files as `@path/to/file` links (Claude Code format)

---

## Features

### 1. Web Scraping with Stealth Playwright

A fully headless browser scraper built on Playwright's async Chromium engine. Accepts any public URL and returns
structured data: full HTML, plain text content, extracted main article body (via Mozilla's Readability algorithm),
Open Graph / meta tag metadata, final resolved URL after redirects, and optionally a full-page base64 PNG screenshot.

Anti-detection is handled by `playwright-stealth`, which injects init scripts before navigation to patch all
JavaScript automation signals that Cloudflare and similar WAFs fingerprint — `navigator.webdriver`, plugin lists,
`navigator.userAgentData`, WebGL vendor strings, and ~15 other properties. Without this, headless Chromium is
reliably blocked by Cloudflare-protected sites.

Concurrency is capped at 3 simultaneous Chromium instances via an `asyncio.Semaphore` to prevent resource
exhaustion under burst traffic. Each attempt creates and fully tears down its own browser → context → page chain.
Navigation uses a three-phase strategy: commit on `domcontentloaded` (which fires reliably even when a
sub-resource — ad/tracker/long-poll — hangs and `load` never does), then wait up to `_LOAD_STATE_BUDGET_MS`
(10s) for a full `load` non-fatally, then attempt `networkidle` with a 5-second grace period to let late
client-side JS settle (important for SPAs). Only the `domcontentloaded` commit uses the request `timeout`
and can fail the attempt; the `load` and `networkidle` waits never hard-fail. This replaced an earlier
`wait_until="load"` strategy that hung for the full timeout on sites whose `load` event never fires.
An optional `waitForSelector` parameter allows callers to wait for a specific DOM element before extraction.

To absorb flaky residential exit IPs, a single request now retries up to `_MAX_SCRAPE_ATTEMPTS` (3) times.
A single attempt is isolated in `_perform_scrape_attempt`, which owns its full browser lifecycle and lets
`PlaywrightTimeout` / proxy-connection errors propagate. The endpoint loops over attempts and, before each
retry (paid proxy only), calls `rotate_session()` to generate a new session ID so the next attempt resolves
a fresh exit IP via `get_playwright_proxy`. This moves retry logic server-side so callers issue a single
request instead of retrying themselves against the same stuck IP. Timeouts and proxy errors are retryable;
any other exception fails fast with 500. Once all attempts are exhausted the endpoint returns 504 (all
timed out) or 503 (all proxy failures). Note the worst-case latency is `_MAX_SCRAPE_ATTEMPTS × timeout`
(up to ~90s with the 30000ms default), and because the session ID is global, rotation during one request
also changes the exit IP for concurrent requests.

The main text (`mainContent`) comes from `extract_main_content` in `app/services/page_content.py` (VBM-982). It removes
the MediaWiki site notice (`SITE_NOTICE_IDS`, the Wikipedia donation appeal) and runs Readability. A text of at least
`MAIN_TEXT_MIN_SHARE` (0.2) of the visible page text is trusted. A shorter one is checked: first Readability runs again
without notice blocks (dialogs, `NOTICE_TOKENS` in an id or class) and wins when the old text came from such a block; then the
text is checked against the part the page marks as main (`main` / `article` / `role=main` / `itemprop=articleBody`), read
without menus, wiki boxes, hidden parts (`SIDE_TAGS`, `SIDE_ROLES`, `SIDE_TOKENS`) and teaser articles. It stays when it is the
article (`_holds_article`): it holds a whole paragraph that reads as text (ends like a sentence, or `TEXT_LINE_MIN_LENGTH`), or,
for a post without `<p>`, such a line that is not a heading, a caption or a source. A line found only inside a paragraph proves
nothing: the first sentence often repeats the page title. In a wiki article (`mw-parser-output`) the text needs
`ARTICLE_MIN_PARAGRAPH_SHARE` (0.8) of the paragraphs; elsewhere it is a piece when it has less than half of the paragraphs right
beside its own. Otherwise the wiki article, or the lowest element with 0.8 of the paragraphs, is taken. The size it needs:
`MAIN_TEXT_MIN_GAIN` (2) times more text outside links; only more text when the old one is a menu line, a title or a source; at
least half of the old one for a wiki article or when the old one lies outside `<main>`. `_TextIndex` reads a tree once, so nested
blocks cost linear time. Link text does not count for Readability results, so a menu never wins,
and reader comments are never a candidate; a block named like a discussion that holds the main text is the article and stays
(VBM-984). Nothing better, or an error in the checks: the Readability text stays. The full
page text is never returned as the main text. An appeal under an unknown name is not found inside the article
element, and one outside `<main>` stays when it is more than twice as long as the article; a main text of at least 0.2 of the
page that is only a part of a long article is kept. A page without a marked main part is checked for notices only.
It runs in a thread (`asyncio.to_thread`), because one page may need up to 3 Readability runs.

The reply also reports what the site answered (VBM-984): `statusCode` and `challengeHeader` (`"name: value"` of
`cf-mitigated` or `x-amzn-waf-action`) of the last document response of the main frame, both null when unknown. This
service only reports: a page answered with 403 is returned after one attempt, without a retry or a new exit IP, and
my-nest-voc decides whether it is a bot check (`src/modules/shared/scraper/bot-check.ts`).

Tests: `tests/test_page_content.py` (saved pages, no network), `tests/test_scrape.py` (stubbed Playwright).

Main files: @app/routers/scrape.py, @app/services/page_content.py, @app/proxy.py

---

### 2. YouTube Transcript Fetching

Two endpoints for retrieving YouTube video data without using the official YouTube Data API or API key.
Uses the `youtube-transcript-api` library routed through the configured proxy to avoid YouTube IP bans.

- `GET /yt?videoId=&language=` — fetches the full transcript for a specific video in the requested language,
  returned as a list of timed text segments (`text`, `start`, `duration`).
- `GET /yt-list?videoId=` — lists all available transcript tracks for a video, including language code,
  whether the track is auto-generated by YouTube, and whether it can be translated.

Both endpoints share the same proxy selection logic (`isFree` flag), error classification (connection errors
return 503, YouTube IP bans return 429 with a hint to rotate the proxy identity), and client factory
`get_youtube_api_client`. When an IP ban is hit, the error message links the caller directly to the
`POST /proxy/new-identity` endpoint to get a new exit IP.

Both endpoints share `_run_with_rotation`, which retries up to `_MAX_YT_ATTEMPTS` (3) times on the paid proxy.
Before each retry it calls `rotate_session()`, and the client is rebuilt each attempt, so a dead or blocked
residential exit node (e.g. FloppyData's `Tunnel connection failed: 504 Gateway Time-out`) no longer fails every
request until someone rotates by hand. Retryable errors (`_is_retryable`) are `requests` `ConnectionError`/`Timeout`
(incl. `ProxyError`) and `RequestBlocked`/`IpBlocked`. Anything else (no transcript, video unavailable) fails fast
with 404. Tor gets a single attempt. `_to_error_response` maps the final error to 429 (blocked), 503 (connection) or 404.
The synchronous `requests` call runs in `asyncio.to_thread`, so retries never block the event loop or `/health`.
As with scraping, the session ID is global, so a rotation also changes the exit IP for concurrent requests.

Every error answer is `{"detail": "<text>", "reason": "<code>"}` (VBM-593); `detail` keeps the old text, `reason` is a
`YtErrorReason` value. `_to_error_response` first matches `_LIBRARY_ERROR_REASONS` by type, so a mapped library error
is always a 404 even when its text contains `429` / `Connection` / `timeout`: `VideoUnavailable` → `video_unavailable`,
`TranscriptsDisabled` → `transcripts_disabled`, `NoTranscriptFound` → `no_transcript` (`/yt` only), `AgeRestricted` →
`age_restricted`, `InvalidVideoId` → `invalid_video_id`, `VideoUnplayable` → `video_unplayable` (private,
members-only, upcoming live, geo-blocked; the cause is in `detail`). A `VideoUnplayable` whose `reason` or a
`sub_reasons` item contains one of `_REMOVED_VIDEO_CAUSE_MARKERS` (case-insensitive: removed by the uploader or for a
policy, copyright claim, terminated account) answers `video_unavailable` instead (VBM-597). Then the unchanged checks give 429 `request_blocked` and 503
`connection_error`; everything else is 404 `other`. Callers may treat the first five codes as definitive (never retry);
`video_unplayable`, `other`, `request_blocked`, `connection_error` and a missing `reason` are not. A library bump that
adds an error class is caught by the completeness test in `tests/test_youtube.py`.

`GET /yt-list` also returns `original_language_code` (VBM-499). Auto-dubbed videos expose one auto-generated
caption track per dubbed audio track, all alike and sorted alphabetically, so a caller taking the first one gets a
machine translation. `youtube-transcript-api` 1.2.3 makes a single innertube `/youtubei/v1/player` request and keeps
only `captions`; `_AudioTrackAwareFetcher` (a `TranscriptListFetcher` subclass installed by `get_youtube_api_client`,
private API — re-check `_extract_captions_json` on a version bump) also keeps `streamingData.adaptiveFormats`, so no
second YouTube request is made. `resolve_original_language_code` picks the `audioTrack` with `audioIsDefault` and
without `isAutoDubbed` (else the only non-dubbed one), takes the language part of its id (`en-US.4` → `en-US`) and
strips the region (`en`); a video without audio-track metadata resolves to its single auto-generated caption track.
The result is `null` when undetermined or when no listed caption track has that language.

Tests: `tests/test_youtube.py` (router-only app, stubbed client and rotation).

Main files: @app/routers/youtube.py, @app/proxy.py

---

### 3. Statistics Ingestion into ClickHouse

A single `POST /stats/` endpoint that bulk-inserts rows into any ClickHouse table. The request body carries the
target `table` and `data`, a non-empty list of plain row objects (`List[Dict[str, Any]]`), so one path serves
`vocabularySR` (spaced-repetition state), `LikeDislikeStats` (`{id, module, type, value}`), `learningActivity`
(`{externalId, languageId, activityType, entityId, ts, result, materialLevel, learnerLevel, score}`, written by
my-nest-voc `LearningActivityService`) and any future table. Columns a row omits get their ClickHouse default.

The table name (stripped) and every column key must match `IDENTIFIER_PATTERN` (`^[A-Za-z_][A-Za-z0-9_]*$`);
otherwise the request is rejected with 422. Column ordering is the sorted union of all row keys; a key missing
from a row is sent as `None`. The insert passes `wait_for_async_insert=1` (`INSERT_SETTINGS`): the server runs with
`async_insert = 1`, and my-nest-voc reads the activity summary right after an awaited heartbeat write, so the endpoint
must answer only once the rows are readable. The price is the flush wait inside each write. A failed ClickHouse insert returns 500 with
`detail: "ClickHouse insert into '<table>' failed: <reason>"`.

Tests: `tests/test_stats.py` (router-only app, stubbed ClickHouse client) — commands in `docs/testing.md`.

Main files: @app/routers/stats.py, @app/database.py

---

### 4. Proxy Infrastructure

A unified proxy layer that all features (scraper, YouTube, proxy test) share. Supports two modes selected
by an `isFree` boolean flag present on every endpoint:

- **Paid residential proxies** — five providers are supported: BrightData, Oxylabs, SmartProxy, IPRoyal,
  FloppyData. The active provider is selected via the `PROXY_PROVIDER` env var. Each provider has its own
  session ID username format (e.g. FloppyData: `user-{u}-type-residential-session-{id}-country-{cc}-rotation-{min}`).
  A global session ID (`_current_session_id`) keeps the same exit IP across requests until rotated.
- **Tor** — SOCKS5 proxy via a containerized Tor instance (currently commented out in docker-compose).

Two management endpoints live under `/proxy`:

- `GET /proxy/test` — hits `httpbin.org/ip` twice (direct and through proxy) and returns both IPs plus a
  `proxy_working` boolean to confirm the proxy is actually masking the server's real address.
- `POST /proxy/new-identity` — for paid proxies: generates a new UUID session ID so the next request uses
  a different residential IP (instant). For Tor: sends `SIGNAL NEWNYM` to the Tor control port (port 9051)
  to request a new circuit, then verifies the new exit IP.

For Playwright specifically, `get_playwright_proxy()` formats credentials as separate `username`/`password`
fields because Playwright ignores credentials embedded in the server URL.

Main files: @app/proxy.py, @app/routers/tor.py, @app/config.py

---

### 5. Activity Summary and Versioned ClickHouse DDL

`POST /stats/activity-summary` answers "what is this user's streak and practice time" for one
`(externalId, languageId)` in the caller's IANA time zone. Body: `{externalId, languageId, timeZone, weekStart?,
dailyGoals?}` (`weekStart` = `monday` default or `sunday`, anything else 422; `dailyGoals` = the user's goal history
`[{fromDate: 'YYYY-MM-DD', minutes}]` in any order, default empty). Response: `currentStreak`, `activeToday`,
`last7Days` (7 entries `{date, active, minutes}`, oldest first), `minutesToday`, `goalMinutes`, `actionsToday`,
`actionsGoal`, `minutesThisWeek`, `accuracy` and `timeZone` (the zone actually used).

All calendar math runs in ClickHouse: one query returns local today, `toStartOfWeek(today, mode)` and the
local-midnight lower bound as epoch seconds; the activity (also by type and result) and minutes queries group by `toDate(ts, tz)`, so
00:30 local counts on the local day and DST shifts are handled by the server's tzdata. Python turns
rows into tasks, walks the streak and sums days. All SQL uses server-side parameters (`{name:Type}`).

- A day is active (marked) with ≥ `MIN_DAILY_ACTIONS` (3) tasks **and** at least that day's goal in
  practice minutes (VBM-908). `last7Days`, `activeToday` and the streak all use `find_marked_days`.
- `goal_for_day` takes the newest goal starting on or before the day, so a change never rewrites earlier days; a day
  before the first goal uses `DEFAULT_DAILY_GOAL_MINUTES` (10). An older caller without `dailyGoals` gets the default
  goal on every day. my-nest-voc owns the setting and its limits: keep the default in sync with its
  `DAILY_GOAL_DEFAULT_MINUTES`.
- `actionsToday` and the marked days count tasks, not rows (VBM-998): `ACTION_BATCH_SIZES` rows of a small action make one
  task (`sr-answer`, `read-aloud` and a checked `grammar-exercise` answer 10, `chat-exchange` and `chat-hint-exchange`
  5); any other type, also one added later, and an ungraded `grammar-exercise` row (a finished drill or dialogue) is a
  whole task. `count_units` adds up whole-number parts (`UNITS_PER_TASK` per task) and the day's total is rounded down.
  The rule covers every day that is read, also past ones. The settings text of front-main and mini-app repeats the 10
  and the 5.
- Minutes come from `appUsageMinute` with `uniqExact(minuteTs)`, so duplicate rows count once, also when the bot
  (`platform` = `telegram`), the phone and the desktop send the same minute.
- Streak = consecutive active days ending today or yesterday, else 0; capped at `STREAK_LOOKBACK_DAYS` (365),
  which is also how far back activity and minutes are read.
- `accuracy` = rows with `result = 1` / rows with `result >= 0` over the current week, `null` with no graded rows.
- An unknown zone (not in `system.time_zones`, cached per process) silently falls back to `UTC`.
- Constants: `WEEK_LENGTH_DAYS`, `STREAK_LOOKBACK_DAYS`, `DEFAULT_DAILY_GOAL_MINUTES`, `MIN_DAILY_ACTIONS`, `ACTION_BATCH_SIZES`,
  `DEFAULT_BATCH_SIZE`, `UNITS_PER_TASK`, `DEFAULT_TIME_ZONE`, `WEEK_START_MODES`, `DEFAULT_WEEK_START`, table names — all in
  `app/services/activity_summary.py`.

Schema lives in `ddl/NNN_<table>.sql` (idempotent `CREATE TABLE IF NOT EXISTS`, unqualified names):
`vocabularySR`, `LikeDislikeStats` (snapshots of the hand-made tables), `appUsageMinute`
(`ReplacingMergeTree ORDER BY (externalId, languageId, minuteTs)`, so a merge never collapses one language's minute
into another's) and `learningActivity` (`MergeTree ORDER BY (externalId, ts)`, `result` -1 n/a / 0 wrong / 1 correct).
`ddl/005_learningActivity_levels.sql` (VBM-585) is an `ALTER TABLE learningActivity ADD COLUMN IF NOT EXISTS` file:
`materialLevel` and `learnerLevel` (`LowCardinality(String) DEFAULT ''`, CEFR label `A1`..`C2`, `''` = unknown) and
`score` (`Nullable(UInt8)`, 0–100, `NULL` = not scored). Rows written before it, or without these keys, read `''`,
`''`, `NULL`. The activity summary ignores these columns; it reads `activityType` and `result` to count tasks.
`ddl/006_appUsageMinute_app_section.sql` (VBM-926) adds `app` (`desktop` | `mini-app` | `bot`) and `section` (`home`,
`reading`, `listening`, `video`, `audio`, `read-aloud`, `dictation`, `writing`, `grammar`, `words`, `chat`, `other`) to
`appUsageMinute`, both `LowCardinality(String) DEFAULT ''` (`''` = unknown). my-nest-voc owns and checks both lists.
They are not in the sorting key: a minute has one section and the last written row survives. Read them with
`FROM appUsageMinute FINAL`; without `FINAL` a minute sent twice can show two rows until a merge. The activity summary
ignores both columns.
`scripts/apply_ddl.py [--database NAME]` creates the database if missing and applies the files in name order, then
compares the `system.tables.sorting_key` of every `CREATE TABLE` file's table with its `ORDER BY` and exits non-zero
on a mismatch (`IF NOT EXISTS` would otherwise keep a stale table silently; drop it and re-run); `ALTER` files are
skipped by that check. `scripts/deploy.sh` runs it on every prod deploy (`krys-stats-prod`), so `ddl/` must stay
additive and idempotent: a new column is an `ALTER ... ADD COLUMN IF NOT EXISTS` file, never a destructive `ALTER`
(there is no applied-file tracking). Deploy a new column here before the writer that sends it.
Writers must send `DateTime` columns as unix epoch seconds through `POST /stats/`.

Tests: `tests/test_activity_summary.py` (stubbed client), `tests/test_apply_ddl.py` (sorting-key guard, ALTER files) and
`tests/integration/test_activity_summary_clickhouse.py` (real ClickHouse, `STATS_IT=1`, DST / 00:30 /
duplicate-minute / language-isolation fixtures, also after `OPTIMIZE ... FINAL`; levels / score round-trip, the last
written section of a minute and upgrade of rows older than the `ALTER` files) — see `docs/testing.md`.

Main files: @app/routers/activity_summary.py, @app/services/activity_summary.py, @scripts/apply_ddl.py, @ddl/
