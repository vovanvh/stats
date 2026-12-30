# My-Stats - General Project Description

## Overview

My-Stats is a FastAPI-based statistics tracking service designed to collect and store statistics data in ClickHouse database. The service includes YouTube transcript fetching capabilities with optional Tor proxy support for anonymized requests. The project is containerized using Docker and provides both development and production deployment configurations.

## Project Purpose

The service serves as a backend API for:
1. Collecting and storing statistics data (language learning statistics based on word repetition patterns)
2. Fetching YouTube video transcripts in multiple languages
3. Managing transcript retrieval with proxy support for rate-limiting avoidance

## Technology Stack

### Core Technologies
- **Python 3.11**: Primary programming language
- **FastAPI**: Modern, high-performance web framework for building APIs
- **Uvicorn**: ASGI server for development
- **Gunicorn**: Production-grade WSGI HTTP server with Uvicorn workers
- **Pydantic**: Data validation using Python type annotations
- **ClickHouse**: Column-oriented database for analytics and statistics storage

### Additional Libraries
- **youtube-transcript-api**: YouTube transcript fetching
- **requests[socks]**: HTTP library with SOCKS proxy support
- **pysocks**: SOCKS proxy implementation
- **clickhouse-connect**: ClickHouse database client
- **pydantic-settings**: Settings management from environment variables

### Infrastructure
- **Docker**: Containerization platform
- **Docker Compose**: Multi-container orchestration
- **Tor Proxy (dperson/torproxy)**: Anonymous proxy service

## Project Structure

```
my-stats/
├── app/                          # Application package
│   ├── config.py                 # Configuration management
│   ├── database.py               # ClickHouse database client setup
│   ├── routers/                  # FastAPI routers (stats, activity_summary, scrape, youtube, tor)
│   └── services/                 # Query logic (activity_summary)
├── ddl/                          # Versioned ClickHouse DDL (applied by scripts/apply_ddl.py)
├── docker/                       # Docker configurations
│   └── python/
│       ├── dev/                  # Development Dockerfile
│       │   └── Dockerfile
│       └── prod/                 # Production Dockerfile
│           └── Dockerfile
├── scripts/                      # Deployment scripts
│   ├── apply_ddl.py              # Applies ddl/*.sql in name order
│   ├── deploy.sh                 # Production deploy
│   └── start.sh                  # Production startup script
├── tests/                        # pytest suites (see docs/testing.md)
├── main.py                       # FastAPI application entry point
├── requirements.txt              # Production dependencies
├── requirements-dev.txt          # Development dependencies
├── .env.example                  # Development environment template
├── .env.prod.example             # Production environment template
├── docker-compose.yaml           # Base Docker Compose configuration
├── docker-compose.dev.yaml       # Development Docker Compose
└── docker-compose.prod.yaml      # Production Docker Compose
```

## Architecture

### Application Architecture

The application follows a modular architecture with clear separation of concerns:

```
┌─────────────────────────────────────────────────────┐
│                   FastAPI Application                │
│                      (main.py)                       │
├─────────────────────────────────────────────────────┤
│  ┌──────────────┐  ┌──────────────┐  ┌──────────┐  │
│  │   Config     │  │   Database   │  │  Routes  │  │
│  │  (app/)      │  │   (app/)     │  │ (main.py)│  │
│  └──────────────┘  └──────────────┘  └──────────┘  │
└─────────────────────────────────────────────────────┘
           ↓                ↓                 ↓
    ┌──────────────┐  ┌────────────┐  ┌─────────────┐
    │ Environment  │  │ ClickHouse │  │  YouTube    │
    │  Variables   │  │  Database  │  │   API       │
    └──────────────┘  └────────────┘  └─────────────┘
                                              ↓
                                      ┌──────────────┐
                                      │  Tor Proxy   │
                                      │  (Optional)  │
                                      └──────────────┘
```

### Deployment Architecture

The service runs in a Docker containerized environment with two main services:

1. **Tor Proxy Container**: Provides SOCKS5 proxy for anonymized requests
2. **FastAPI Server Container**: Main application server

Both containers communicate through a Docker network (`devnetwork`).

## Detailed Component Description

### 1. Configuration Management (`app/config.py`)

**Purpose**: Centralized configuration management using Pydantic settings.

**Key Features**:
- Environment-based configuration using `pydantic-settings`
- Type-safe configuration with validation
- Default values for all settings
- Case-sensitive configuration keys

**Configuration Groups**:

#### Application Settings
- `APP_NAME`: Application identifier (default: "my-stats")
- `APP_VERSION`: Application version (default: "1.0.0")
- `APP_ENV`: Environment (production/development)
- `DEBUG`: Debug mode flag

#### ClickHouse Database Settings
- `CLICKHOUSE_HOST`: Database host (default: "v_clickhouse_new")
- `CLICKHOUSE_PORT`: Database port (default: 8123)
- `CLICKHOUSE_USERNAME`: Database username
- `CLICKHOUSE_PASSWORD`: Database password
- `CLICKHOUSE_DATABASE`: Database name (default: "default")
- `CLICKHOUSE_SECURE`: SSL connection flag

#### Tor Proxy Settings
- `USE_TOR_PROXY`: Enable/disable Tor proxy (default: True)
- `TOR_PROXY_HOST`: Proxy hostname (default: "tor-proxy")
- `TOR_PROXY_PORT`: Proxy port (default: 9050)

**Implementation Details**:
- Uses `os.getenv()` to read environment variables
- Allows extra fields for flexibility
- Single `settings` instance exported for application-wide use

### 2. Database Management (`app/database.py`)

**Purpose**: ClickHouse database client initialization and management.

**Key Features**:
- Lazy client initialization
- Configuration-driven connection parameters
- Singleton pattern through function-based access

**Function**: `get_clickhouse_client(database=None)`
- Creates and returns ClickHouse client instance
- `database` overrides `CLICKHOUSE_DATABASE` (DDL runner, integration tests)
- Uses settings from configuration
- Supports secure and non-secure connections

**Connection Parameters**:
- Host and port from configuration
- Username/password authentication
- Database selection
- Optional SSL/TLS support

### 3. Main Application (`main.py`)

**Purpose**: FastAPI application with API endpoints and business logic.

#### Custom Route Class

**SlashInsensitiveAPIRoute**
- Custom route class for handling trailing slashes
- Normalizes paths by removing trailing slashes
- Provides logging for path matching
- Ensures consistent URL handling

**Implementation**:
```python
class SlashInsensitiveAPIRoute(APIRoute):
    def matches(self, scope):
        path = scope["path"]
        if path != "/" and path.endswith("/"):
            scope["path"] = path.rstrip("/")
        return super().matches(scope)
```

#### Data Models

**StatItem** (Pydantic Model)
Represents individual statistics entry for language learning:
- `language`: Language ID
- `translationLanguage`: Translation language ID
- `wordId`: Word identifier
- `externalId`: External reference ID
- `interval`: Learning interval
- `repetitions`: Number of repetitions
- `lastRes`: Last result score
- `timestampAdded`: Creation timestamp
- `timestampUpdated`: Last update timestamp
- `nextStartTS`: Next review timestamp
- `type`: Statistics type

**StatData** (Pydantic Model)
Batch statistics submission:
- `table`: Target table name
- `data`: List of StatItem objects

#### Middleware

**Request Logging Middleware**
- Logs all incoming HTTP requests
- Format: `>>> {METHOD} {PATH}`
- Executes before request processing
- Non-blocking implementation

#### API Endpoints

##### 1. Health Check Endpoint
```
GET /health
```
**Purpose**: Service health monitoring

**Response**:
```json
{
  "status": "healthy"
}
```

**Use Cases**:
- Container health checks
- Load balancer monitoring
- Service availability verification

##### 2. Tor Proxy Test Endpoint
```
GET /test-tor
```
**Purpose**: Verify Tor proxy functionality

**Logic**:
1. Makes direct request to httpbin.org/ip (without proxy)
2. Makes proxied request through Tor (if enabled)
3. Compares IP addresses to verify proxy is working

**Response (Tor Enabled)**:
```json
{
  "tor_enabled": true,
  "tor_proxy": "tor-proxy:9050",
  "direct_ip": "xx.xx.xx.xx",
  "proxied_ip": "yy.yy.yy.yy",
  "tor_working": true
}
```

**Response (Tor Disabled)**:
```json
{
  "tor_enabled": false,
  "direct_ip": "xx.xx.xx.xx"
}
```

**Error Handling**:
- Returns error message if test fails
- Includes Tor enabled status in error response

##### 3. Statistics Collection Endpoint
```
POST /stats/
```
**Purpose**: Store rows of any table in ClickHouse (generic "table + rows" writer)

**Request Body**:
```json
{
  "table": "LikeDislikeStats",
  "data": [
    { "id": 12345, "module": "translator", "type": 0, "value": 1 }
  ]
}
```
`data` is a non-empty list of plain objects; `vocabularySR` rows (`language`, `translationLanguage`, `wordId`,
`externalId`, `interval`, `repetitions`, `lastRes`, `timestampAdded`, `timestampUpdated`, `nextStartTS`,
`type`) go through the same path.

**Logic**:
1. Validates `table` (stripped, must match `^[A-Za-z_][A-Za-z0-9_]*$`) and every column key with the same pattern
2. Extracts sorted column names and row values using `extract_columns_and_data()` (missing keys → `None`)
3. Inserts data into the ClickHouse table
4. Returns success status

**Errors**:
- `422` — missing/empty/invalid table name, empty `data`, or an invalid column key
- `500` — ClickHouse insert failed; body `{"detail": "ClickHouse insert into '<table>' failed: <reason>"}`

**Response**:
```json
{
  "status": "success"
}
```

**Helper Function**: `extract_columns_and_data(rows: list[dict]) -> tuple[list[str], list[list]]`
- Extracts union of all column names from rows
- Creates sorted list of column names
- Builds data matrix with consistent column ordering
- Handles missing columns by inserting `None` values

##### 3a. Activity Summary Endpoint
```
POST /stats/activity-summary
```
**Purpose**: Streak, local-day activity, practice minutes and weekly accuracy for one user and language

**Request Body**:
```json
{ "externalId": 42, "languageId": 1, "timeZone": "Europe/Berlin", "weekStart": "monday",
  "dailyGoals": [{ "fromDate": "2026-03-01", "minutes": 20 }] }
```
`weekStart` is `monday` (default) or `sunday`; any other value is a 422. `dailyGoals` is the goal history in any order;
without it every day uses 10 minutes.

**Response**:
```json
{
  "currentStreak": 3,
  "activeToday": true,
  "last7Days": [{ "date": "2026-03-24", "active": false, "minutes": 0 }],
  "minutesToday": 12,
  "goalMinutes": 20,
  "actionsToday": 2,
  "actionsGoal": 3,
  "minutesThisWeek": 40,
  "accuracy": 0.75,
  "timeZone": "Europe/Berlin"
}
```
`last7Days` always has 7 entries (today-6 .. today, oldest first). `timeZone` is the zone actually used.

**Logic** (`app/services/activity_summary.py`):
1. `timeZone` is checked against `system.time_zones` (cached per process); unknown → `UTC`
2. ClickHouse computes local today, the week start (`toStartOfWeek`) and the local-midnight lower bounds
3. `learningActivity` of (externalId, languageId) is grouped by `toDate(ts, tz)`, type and result; a day is active with
   at least 3 tasks and that day's practice goal reached (VBM-908). 10 rows of `sr-answer`, `read-aloud` or checked
   `grammar-exercise` answers, or 5 of `chat-exchange` / `chat-hint-exchange`, make one task; every other row is one task.
   Parts add up and the day's total (`actionsToday`) is rounded down, on every day that is read (VBM-998)
4. `appUsageMinute` is grouped by `toDate(minuteTs, tz)` with `uniqExact(minuteTs)`, so duplicate minutes count once
   (the table key includes `languageId`, so merges never collapse minutes across languages)
5. Streak = consecutive active days ending today or yesterday, capped at `STREAK_LOOKBACK_DAYS` (365)
6. `accuracy` = `correct / graded` over the current week (`result = 1` / `result >= 0`), `null` when nothing is graded

**Errors**:
- `422` — missing field, invalid `weekStart` or invalid goal
- `500` — a ClickHouse read failed; body `{"detail": "ClickHouse activity summary failed: <reason>"}`

##### 3b. ClickHouse Schema (`ddl/`)
Versioned, idempotent DDL, applied in name order: `001_vocabularySR.sql`, `002_LikeDislikeStats.sql`,
`003_appUsageMinute.sql`, `004_learningActivity.sql` create the tables; `005_learningActivity_levels.sql` (`materialLevel`,
`learnerLevel`, `score`) and `006_appUsageMinute_app_section.sql` (`app`, `section`) add columns to them. Production: `scripts/deploy.sh` runs
`docker exec krys-stats-prod python scripts/apply_ddl.py` after every container restart, so new tables and columns appear on deploy.
Locally (dev container `krys-stats`) apply by hand:
```bash
docker exec krys-stats python scripts/apply_ddl.py                 # default database
docker exec krys-stats python scripts/apply_ddl.py --database NAME # any other database (created if missing)
```
Every file is re-run on every deploy, so only additive, idempotent files belong in `ddl/`: `CREATE TABLE IF NOT EXISTS`
for a new table, `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` for a new column, never a destructive `ALTER` (there is no
applied-file tracking). Deploy a new column here before the writer that sends it.
After applying, the runner compares the `system.tables.sorting_key` of every `CREATE TABLE` file's table with its
`ORDER BY` (`ALTER` files are skipped) and exits non-zero on a mismatch (`<table>: sorting key '<actual>' differs from ddl '<expected>'; DROP TABLE and re-run`).
`appUsageMinute` is keyed `(externalId, languageId, minuteTs)`. One-off migration for any environment created before
VBM-244's fix (old key `(externalId, minuteTs)`, no writers yet, so nothing is lost):
```bash
docker exec v_clickhouse_new clickhouse-client -q "DROP TABLE default.appUsageMinute"
docker exec krys-stats python scripts/apply_ddl.py
```
`appUsageMinute.app` (`desktop`, `mini-app`, `bot`) and `appUsageMinute.section` (`reading`, `video`, `chat`, `words`, ...)
say where a minute came from; `''` = unknown. my-nest-voc owns and checks both lists. They are not in the sorting key:
the last written row of a minute survives. Raw readers use `FINAL`, or a minute sent twice can show two rows until a merge:
```sql
SELECT app, section, count() AS minutes FROM appUsageMinute FINAL WHERE externalId = 42 GROUP BY app, section
```
`DateTime` columns (`minuteTs`, `ts`) must be sent to `POST /stats/` as unix epoch seconds; an ISO string fails the insert.

##### 4. YouTube Transcript Endpoint
```
GET /yt?videoId={video_id}&language={language_code}
```
**Purpose**: Fetch YouTube video transcript in specified language

**Query Parameters**:
- `videoId`: YouTube video identifier (11 characters)
- `language`: Language code (e.g., "en", "es", "fr")

**Logic**:
1. Logs request details (video ID and language)
2. Logs Tor proxy usage if enabled
3. Creates SOCKS5 proxy configuration
4. Calls YouTubeTranscriptApi with proxy settings
5. Returns transcript data

**Proxy Configuration**:
```python
proxies = {
    'http': f'socks5://{settings.TOR_PROXY_HOST}:{settings.TOR_PROXY_PORT}',
    'https': f'socks5://{settings.TOR_PROXY_HOST}:{settings.TOR_PROXY_PORT}'
}
```

**Response**:
```json
{
  "transcript": [
    {
      "text": "Hello world",
      "start": 0.0,
      "duration": 2.5
    },
    {
      "text": "This is a transcript",
      "start": 2.5,
      "duration": 3.0
    }
  ]
}
```

**Error Handling** (body `{"detail": "<text>", "reason": "<code>"}`):
- IP blocked on every attempt (429): `request_blocked`
- Proxy or network failure on every attempt, paid proxy or Tor (503): `connection_error`
- Not found (404): `video_unavailable`, `transcripts_disabled`, `no_transcript`, `age_restricted`, `invalid_video_id`, `video_unplayable` or `other`
- A video removed for good (by the uploader, or for a policy, copyright or account-termination reason) answers 404 `video_unavailable`, not `video_unplayable` (VBM-597)
- Logs all errors for debugging

##### 5. Available Transcripts Endpoint
```
GET /yt-list?videoId={video_id}
```
**Purpose**: List all available transcript languages for a video

**Query Parameters**:
- `videoId`: YouTube video identifier

**Logic**:
1. Logs request with video ID
2. Logs Tor proxy usage if enabled
3. Fetches available transcripts through proxy
4. Transforms transcript objects to JSON-serializable format

**Response**:
```json
{
  "available_transcripts": [
    {
      "language": "English",
      "language_code": "en",
      "is_generated": false,
      "is_translatable": true
    },
    {
      "language": "Spanish",
      "language_code": "es",
      "is_generated": true,
      "is_translatable": false
    }
  ]
}
```

**Error Handling** (body `{"detail": "<text>", "reason": "<code>"}`):
- IP blocked on every attempt (429): `request_blocked`
- Proxy or network failure on every attempt (503): `connection_error`
- Not found (404): `video_unavailable`, `transcripts_disabled`, `age_restricted`, `invalid_video_id`, `video_unplayable` or `other`
- A video removed for good (by the uploader, or for a policy, copyright or account-termination reason) answers 404 `video_unavailable`, not `video_unplayable` (VBM-597)
- Detailed logging for troubleshooting

### 4. Docker Configuration

#### Development Dockerfile (`docker/python/dev/Dockerfile`)

**Build Strategy**: Single-stage build optimized for development

**Key Features**:
- Based on `python:3.11-slim`
- Installs development dependencies
- Volume mounting for live code updates
- No optimization for image size
- Includes debugging tools

**Build Steps**:
1. Set working directory to `/app`
2. Configure Python environment variables
3. Install system dependencies (gcc for compilation)
4. Install Python dependencies from requirements-dev.txt
5. Copy project files
6. Expose port 8000
7. Run uvicorn with hot-reload

**Environment Variables**:
- `PYTHONDONTWRITEBYTECODE=1`: Prevents .pyc file creation
- `PYTHONUNBUFFERED=1`: Ensures real-time logging
- `PYTHONPATH=/app`: Sets Python import path

#### Production Dockerfile (`docker/python/prod/Dockerfile`)

**Build Strategy**: Multi-stage build for optimized image size

**Stage 1: Builder**
- Compiles Python packages into wheels
- Includes build dependencies
- Creates `/app/wheels` directory with compiled packages

**Stage 2: Runtime**
- Minimal runtime image
- Installs only pre-compiled wheels
- Non-root user execution for security
- Health check configuration

**Security Features**:
- Non-root user (`app:app`)
- Minimal system dependencies
- No build tools in final image
- Proper file permissions

**Build Steps**:
1. Create non-root user and group
2. Install runtime dependencies (curl, netcat)
3. Copy and install pre-built wheels
4. Copy application code with proper ownership
5. Copy and configure startup script
6. Create directories for static/media files
7. Switch to non-root user
8. Configure health check
9. Set startup command

**Health Check**:
```dockerfile
HEALTHCHECK --interval=30s --timeout=30s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:80/health || exit 1
```

#### Production Startup Script (`scripts/start.sh`)

**Purpose**: Production server initialization with Gunicorn

**Features**:
- Dynamic worker calculation based on CPU cores
- Configurable resource limits
- Production-grade settings

**Worker Configuration**:
```bash
WEB_CONCURRENCY = CPU_CORES * WORKERS_PER_CORE
WEB_CONCURRENCY = min(WEB_CONCURRENCY, MAX_WORKERS)
```

**Gunicorn Parameters**:
- `--bind 0.0.0.0:80`: Listen on all interfaces, port 80
- `--workers $WEB_CONCURRENCY`: Dynamic worker count
- `--worker-class uvicorn.workers.UvicornWorker`: ASGI worker
- `--worker-connections $WORKER_CONNECTIONS`: Concurrent connections per worker
- `--timeout $TIMEOUT`: Request timeout (60s default)
- `--keep-alive $KEEP_ALIVE`: Connection keep-alive (5s default)
- `--graceful-timeout $GRACEFUL_TIMEOUT`: Graceful shutdown timeout (120s default)
- `--forwarded-allow-ips="*"`: Trust all proxies (for load balancers)

**Environment Variables**:
- `WORKERS_PER_CORE`: Workers per CPU core (default: 1)
- `MAX_WORKERS`: Maximum worker limit (default: 16)
- `WORKER_CONNECTIONS`: Connections per worker (default: 1000)
- `TIMEOUT`: Request timeout in seconds (default: 60)
- `KEEP_ALIVE`: Keep-alive timeout (default: 5)
- `GRACEFUL_TIMEOUT`: Graceful shutdown timeout (default: 120)

### 5. Docker Compose Configuration

#### Base Configuration (`docker-compose.yaml`)

**Services**:

1. **Tor Service**
   - Image: `dperson/torproxy`
   - Container name: `tor-proxy`
   - Exposes SOCKS5 proxy on port 9050
   - Always restart policy
   - Connected to `devnetwork`

2. **Server Service**
   - Image: `vovanvh/voca:stats-dev`
   - Container name: `krys-stats`
   - Command: `uvicorn main:app --host 0.0.0.0 --port 8000 --reload`
   - Volume mounts current directory to `/app`
   - Depends on Tor service
   - Environment variables from `.env` file
   - Exposes port 8000

**Network**:
- External network: `devnetwork`
- Shared between services
- Enables service discovery by container name

#### Production Configuration (`docker-compose.prod.yaml`)

**Differences from Development**:

1. **Server Configuration**
   - Image: `vovanvh/voca:stats-prod`
   - Container name: `krys-stats-prod`
   - Command: `/start.sh` (Gunicorn with multiple workers)
   - No volume mounts (code in image)
   - Environment from `.env.prod`

2. **Resource Limits**
   - CPU: 0.5 cores
   - Memory: 512MB
   - Prevents resource exhaustion

3. **Health Check**
   - Test: `curl -f http://localhost:80/health`
   - Interval: 30 seconds
   - Timeout: 10 seconds
   - Retries: 3
   - Start period: 40 seconds

4. **No Port Exposure**
   - Ports not published to host
   - Service accessed through reverse proxy/load balancer

#### Development Configuration (`docker-compose.dev.yaml`)

**Features**:
- Same as base configuration
- Uses development Dockerfile
- Volume mounting for live reload
- Port 8000 exposed
- Reload on file changes

## Data Flow Diagrams

### Statistics Collection Flow

```
Client Request
    ↓
POST /stats/
    ↓
Validate with StatData model (table + column identifiers; 422 on failure)
    ↓
Extract columns and data
    ↓
Get ClickHouse client
    ↓
Insert into table (500 with ClickHouse detail on failure)
    ↓
Return success response
```

### YouTube Transcript Flow

```
Client Request
    ↓
GET /yt?videoId=xxx&language=en
    ↓
Check Tor proxy settings
    ↓
Create proxy configuration
    ↓
YouTubeTranscriptApi.get_transcript()
    ↓         ↓
    ↓     Tor Proxy (optional)
    ↓         ↓
    ↓     YouTube API
    ↓         ↓
Parse transcript
    ↓
Return JSON response
```

## Environment Configuration

### Development Environment (`.env.example`)

**Application Settings**:
- Debug mode enabled
- Development environment
- Port 8000

**Database**:
- ClickHouse host: `v_clickhouse_new`
- Non-secure connection
- Default database

**Security**:
- Development JWT secret
- Permissive CORS (localhost)

### Production Environment (`.env.prod.example`)

**Key Differences**:
- Debug mode disabled
- Port 80
- Shorter token expiration (15 min vs 30 min)
- Restricted CORS origins
- Production log level (WARNING vs INFO)
- Gunicorn worker configuration
- Resource limits

## Security Considerations

### Implemented Security Measures

1. **Non-root Container Execution**
   - Production containers run as `app` user
   - Limits privilege escalation risks

2. **Environment Variable Management**
   - Sensitive data in environment files
   - Example files without secrets
   - `.gitignore` includes environment files

3. **Resource Limits**
   - CPU and memory constraints in production
   - Prevents DoS through resource exhaustion

4. **Health Checks**
   - Automated container health monitoring
   - Automatic restart on failure

5. **Request Validation**
   - Pydantic models for input validation
   - Type checking at runtime
   - Automatic error responses for invalid data

6. **Proxy Isolation**
   - Tor proxy in separate container
   - Network isolation through Docker networks

### Security Recommendations

1. **Database Security**
   - Change default ClickHouse credentials
   - Enable secure connections in production
   - Use database user with minimal privileges

2. **API Security**
   - Implement authentication for /stats/ endpoint
   - Add rate limiting
   - Enable CORS restrictions
   - Use JWT tokens (infrastructure present)

3. **Container Security**
   - Regular base image updates
   - Vulnerability scanning
   - Secrets management (Docker secrets, Vault)

4. **Network Security**
   - Use reverse proxy (nginx, traefik)
   - Enable HTTPS/TLS
   - Firewall rules
   - Private Docker network in production

## Tor Proxy Integration

### Purpose
- Anonymize YouTube API requests
- Avoid rate limiting
- Bypass geographic restrictions
- Distribute requests across exit nodes
- Rotate IP addresses to bypass blocks

### Architecture

The project uses a containerized Tor proxy with advanced features:

**Docker Image**: `osminogin/tor-simple:latest` (updated from dperson/torproxy)
**SOCKS5 Port**: 9050 (for application traffic)
**Control Port**: 9051 (for programmatic control)
**Configuration**: Custom `torrc` file with optimized settings

### Configuration Files

#### torrc (Tor Configuration)
```
SocksPort 0.0.0.0:9050          # SOCKS5 proxy for applications
ControlPort 0.0.0.0:9051        # Control port for API
HashedControlPassword ...        # Authentication for control port
ExitNodes {US},{GB},{CA},...    # Prefer specific countries
StrictNodes 0                    # Allow fallback
CircuitBuildTimeout 60          # Performance tuning
MaxCircuitDirtiness 600         # Circuit lifetime
```

#### Docker Compose
```yaml
tor:
  image: osminogin/tor-simple:latest
  ports:
    - "9050:9050"  # SOCKS5 proxy
    - "9051:9051"  # Control port
  volumes:
    - ./torrc:/etc/tor/torrc:ro  # Custom config
```

### Application Configuration

**Environment Variables**:
- `USE_TOR_PROXY`: Enable/disable Tor (default: True)
- `TOR_PROXY_HOST`: Tor hostname (default: "tor-proxy")
- `TOR_PROXY_PORT`: SOCKS5 port (default: 9050)

**SOCKS5 Implementation**:
The application patches `requests.Session.__init__` to inject SOCKS5 proxies into all HTTP sessions created by youtube-transcript-api:

```python
def patched_session_init(self, *args, **kwargs):
    original_session_init(self, *args, **kwargs)
    if proxies:
        self.proxies.update(proxies)
```

This ensures all HTTP requests (including those from third-party libraries) properly use SOCKS5 protocol instead of raw HTTP.

### Country-Specific Exit Nodes

The Tor configuration prefers exit nodes from countries with:
- Reliable infrastructure
- Less aggressive YouTube blocking
- Good bandwidth

**Configured Countries**:
- 🇺🇸 United States (US)
- 🇬🇧 United Kingdom (GB)
- 🇨🇦 Canada (CA)
- 🇦🇺 Australia (AU)
- 🇩🇪 Germany (DE)
- 🇳🇱 Netherlands (NL)
- 🇫🇷 France (FR)
- 🇸🇪 Sweden (SE)

**Fallback Behavior**: If preferred nodes are unavailable, Tor automatically falls back to any available exit node (`StrictNodes 0`).

### IP Rotation Features

#### Automatic Rotation
- New circuits created approximately every 10 minutes
- Different destinations use different circuits
- Guard node remains constant for 2-3 months (security)

#### Manual Rotation
**Endpoint**: `POST /tor/new-identity`

**Purpose**: Force immediate circuit change when current exit node is blocked

**Authentication**: Control port password (configured in torrc)

**Rate Limit**: ~1 request per 10 seconds (Tor limitation)

**Response**:
```json
{
  "status": "success",
  "message": "New Tor identity requested...",
  "new_exit_ip": "185.220.101.16",
  "note": "Tor rate-limits this request..."
}
```

**Implementation**:
```python
# Connect to Tor control port
s.connect((settings.TOR_PROXY_HOST, 9051))
s.send(b'AUTHENTICATE "password"\r\n')
s.send(b'SIGNAL NEWNYM\r\n')  # Request new identity
```

### API Endpoints

#### Test Tor Connection
```
GET /test-tor
```
Verifies Tor proxy is working by comparing direct IP vs proxied IP.

**Response**:
```json
{
  "tor_enabled": true,
  "tor_proxy": "tor-proxy:9050",
  "direct_ip": "123.45.67.89",
  "proxied_ip": "185.220.101.16",
  "tor_working": true
}
```

#### Request New Identity
```
POST /tor/new-identity
```
Forces Tor to switch to a new circuit and exit IP.

**Use Cases**:
- Current exit node blocked by YouTube
- Need fresh IP for rate limit reset
- Testing with different geographic locations

**Client Integration** (NestJS example):
```typescript
// Before retrying failed request
await axios.post('http://krys-stats:8000/tor/new-identity');
await sleep(2000); // Wait for circuit establishment
// Retry request with new IP
```

### Monitoring and Troubleshooting

#### Log Messages

**Successful Operation**:
```
[YT] Using Tor proxy: tor-proxy:9050
[TOR] Requesting new identity via control port
[TOR] New identity requested successfully
```

**Previous Issues (Now Fixed)**:
```
[warn] Socks version 71 not recognized  # Fixed: Proper SOCKS5 implementation
[warn] At least one protocol...         # Fixed: Updated Tor version
```

#### Health Checks

1. **Test Tor connectivity**: `GET /test-tor`
2. **View Tor logs**: `docker logs tor-proxy`
3. **View application logs**: `docker logs krys-stats`

#### Common Issues

**YouTube 404 Errors**: Exit node is blocked
- **Solution**: Call `/tor/new-identity` to get new IP
- **Prevention**: Implement retry logic in client

**Control Port Errors**: Control port not accessible
- **Solution**: Verify torrc configuration and port 9051 is exposed

**SOCKS Protocol Errors**: Outdated configuration
- **Solution**: Ensure using latest code with Session patching

### Security Considerations

**Control Port Authentication**:
- Password-protected (HashedControlPassword in torrc)
- Not exposed publicly (Docker network only)
- Changed from default

**SOCKS Port**:
- Only accessible within Docker network
- Not exposed to public internet
- Proper SOCKS5 protocol implementation

**Exit Node Selection**:
- Geographic diversity
- Automatic rotation
- No strict node enforcement (fallback allowed)

### Performance Characteristics

**Latency**: Additional 200-2000ms per request (Tor routing overhead)
**Throughput**: Depends on exit node capacity
**Circuit Establishment**: 1-5 seconds for new circuits
**IP Rotation**: ~10 minutes automatic, instant manual (rate-limited)

### Upgrade Path (January 2026)

**Previous Implementation**:
- Image: `dperson/torproxy` (outdated)
- No control port
- No country selection
- HTTP-to-SOCKS protocol issues

**Current Implementation**:
- Image: `osminogin/tor-simple:latest`
- Control port enabled (9051)
- Country-specific exit nodes
- Proper SOCKS5 protocol support
- Manual IP rotation API

See [tor-proxy.md](tor-proxy.md) for complete technical documentation.

## Deployment Procedures

### Development Deployment

```bash
# 1. Create external network (first time only)
docker network create devnetwork

# 2. Copy and configure environment
cp .env.example .env
# Edit .env with your settings

# 3. Start services
docker-compose -f docker-compose.dev.yaml up -d

# 4. View logs
docker-compose logs -f server

# 5. Access API
curl http://localhost:8000/health
```

### Production Deployment

```bash
# 1. Create external network (first time only)
docker network create devnetwork

# 2. Configure production environment
cp .env.prod.example .env.prod
# Edit .env.prod with production settings

# 3. Build production image
docker-compose -f docker-compose.prod.yaml build

# 4. Start services
docker-compose -f docker-compose.prod.yaml up -d

# 5. Verify health
docker-compose ps
docker-compose logs server

# 6. Access API (internal port 80)
docker exec krys-stats-prod curl http://localhost:80/health
```

### Updates and Maintenance

```bash
# Pull latest code
git pull

# Rebuild containers
docker-compose -f docker-compose.prod.yaml build --no-cache

# Restart services (zero-downtime with multiple workers)
docker-compose -f docker-compose.prod.yaml up -d

# Check logs
docker-compose logs --tail=100 -f
```

## Monitoring and Logging

### Log Sources

1. **Application Logs**
   - Request logging middleware
   - API endpoint logs
   - Tor proxy usage logs
   - Error logs

2. **Gunicorn Logs**
   - Access logs (stdout)
   - Error logs (stderr)
   - Worker management logs

3. **Container Logs**
   - Docker container stdout/stderr
   - Health check results

### Log Format

**Request Logs**:
```
>>> GET /health
>>> POST /stats/
[YT] Getting transcript for video abc123 in language en
[YT] Using Tor proxy: tor-proxy:9050
```

**Error Logs**:
```
[YT] Connection error (possibly Tor-related): Connection timeout
[YT] Error: Video not found
```

### Monitoring Endpoints

1. **Health Check**: `GET /health`
   - Container health monitoring
   - Load balancer checks

2. **Tor Test**: `GET /test-tor`
   - Proxy functionality verification
   - IP comparison

## Performance Considerations

### Production Optimizations

1. **Multi-worker Configuration**
   - Dynamic worker count based on CPU cores
   - Uvicorn workers for async support
   - Configurable worker connections

2. **Resource Management**
   - CPU and memory limits
   - Connection pooling in ClickHouse client
   - Keep-alive connections

3. **Docker Optimizations**
   - Multi-stage builds (smaller images)
   - Wheel-based installation (faster startup)
   - Minimal base image

### Scalability Options

1. **Horizontal Scaling**
   - Multiple container instances
   - Load balancer distribution
   - Shared ClickHouse database

2. **Vertical Scaling**
   - Increase CPU/memory limits
   - More workers per container
   - Higher connection limits

3. **Database Scaling**
   - ClickHouse cluster
   - Separate read/write nodes
   - Sharding strategies

## API Usage Examples

### Health Check
```bash
curl http://localhost:8000/health
```

### Test Tor Connection
```bash
curl http://localhost:8000/test-tor
```

### Request New Tor Identity
```bash
# Force Tor to switch to a new circuit/IP
curl -X POST http://localhost:8000/tor/new-identity

# Example response:
# {
#   "status": "success",
#   "message": "New Tor identity requested. New circuit should be established within 1-2 seconds.",
#   "new_exit_ip": "185.220.101.16",
#   "note": "Tor rate-limits this request to approximately once per 10 seconds."
# }
```

### Submit Statistics
```bash
curl -X POST http://localhost:8000/stats/ \
  -H "Content-Type: application/json" \
  -d '{
    "table": "LikeDislikeStats",
    "data": [{ "id": 12345, "module": "translator", "type": 0, "value": 1 }]
  }'
```

### Activity Summary
```bash
curl -X POST http://localhost:8000/stats/activity-summary \
  -H "Content-Type: application/json" \
  -d '{ "externalId": 42, "languageId": 1, "timeZone": "Europe/Berlin" }'
```

### Get YouTube Transcript
```bash
curl "http://localhost:8000/yt?videoId=dQw4w9WgXcQ&language=en"
```

### List Available Transcripts
```bash
curl "http://localhost:8000/yt-list?videoId=dQw4w9WgXcQ"
```

## Troubleshooting Guide

### Common Issues

1. **Connection Refused to ClickHouse**
   - Verify ClickHouse is running
   - Check CLICKHOUSE_HOST configuration
   - Ensure network connectivity

2. **Tor Proxy Errors**
   - Check Tor container is running: `docker ps | grep tor`
   - Verify proxy settings in environment
   - Test connectivity: `curl http://localhost:8000/test-tor`
   - Check Tor logs: `docker logs tor-proxy`

3. **YouTube API Failures**
   - Verify video ID is correct
   - Check language code is valid
   - Review Tor proxy status
   - Check rate limiting

4. **Container Won't Start**
   - Check logs: `docker logs krys-stats`
   - Verify environment variables
   - Ensure network exists
   - Check port conflicts

5. **Health Check Failures**
   - Check application logs
   - Verify port 80 is accessible (production)
   - Test endpoint manually
   - Review resource limits

## Future Enhancements

### Recommended Features

1. **Authentication & Authorization**
   - JWT token implementation
   - User management
   - Role-based access control

2. **API Improvements**
   - Rate limiting
   - Request throttling
   - API versioning
   - OpenAPI documentation

3. **Monitoring & Observability**
   - Prometheus metrics
   - Grafana dashboards
   - Distributed tracing
   - Alert management

4. **Database Enhancements**
   - Connection pooling
   - Query optimization
   - Batch operations
   - Data retention policies

5. **Cache Layer**
   - Redis integration
   - Transcript caching
   - Response caching
   - Session management

6. **Error Handling**
   - Retry mechanisms
   - Circuit breakers
   - Fallback strategies
   - Better error messages

## Dependencies

### Production Requirements (`requirements.txt`)

```
annotated-types==0.7.0      # Type annotation support
anyio==4.9.0                # Async I/O library
click==8.2.0                # CLI utilities
fastapi==0.115.12           # Web framework
h11==0.16.0                 # HTTP/1.1 protocol
idna==3.10                  # Internationalized domain names
pydantic==2.11.4            # Data validation
pydantic_core==2.33.2       # Pydantic core
sniffio==1.3.1              # Async library detection
starlette==0.46.2           # ASGI framework (FastAPI dependency)
typing_extensions==4.13.2   # Type hints backport
uvicorn==0.34.2             # ASGI server
clickhouse-connect==0.8.17  # ClickHouse client
pydantic-settings==2.9.1    # Settings management
gunicorn==23.0.0            # Production WSGI server
numpy==2.2.6                # Numerical computing
youtube-transcript-api==1.1.0  # YouTube transcripts
requests[socks]==2.32.3     # HTTP library with SOCKS support
pysocks==1.7.1              # SOCKS proxy support
```

## Git Repository

### Recent Commits
- Add pysocks dependency for enhanced proxy support
- Refactor YouTube API proxy configuration
- Update Tor proxy to use 'tor-proxy' hostname
- Add Tor proxying functionality

### Branch Structure
- `main`: Primary development and production branch

## Conclusion

This project provides a robust, scalable, and production-ready API service for statistics collection and YouTube transcript retrieval. The architecture emphasizes:

- **Modularity**: Clear separation of concerns
- **Scalability**: Horizontal and vertical scaling support
- **Security**: Non-root execution, resource limits, input validation
- **Observability**: Comprehensive logging and health checks
- **Flexibility**: Environment-based configuration
- **Performance**: Multi-worker production setup
- **Privacy**: Optional Tor proxy integration

The Docker-based deployment ensures consistency across environments and simplifies operations, while the FastAPI framework provides modern async capabilities and automatic API documentation.
