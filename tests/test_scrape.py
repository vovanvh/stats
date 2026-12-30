"""Unit tests for GET /scrape: a stubbed Playwright, no browser and no network."""
import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from playwright.async_api import TimeoutError as PlaywrightTimeout

from app.routers import scrape
from app.services.page_content import extract_main_content

FIXTURES = Path(__file__).parent / "fixtures" / "scrape"

URL = "https://site.test/article"
PAGE_HTML = "<html><head><title>T</title></head><body><p>The text of the page.</p></body></html>"
CLOUDFLARE_HEADER = {"cf-mitigated": "challenge", "server": "cloudflare"}


class FakePage:
    """A page that replays the given responses while it navigates."""

    def __init__(self, responses, goto_error=None):
        self.main_frame = object()
        self.url = URL
        self._responses = responses
        self._goto_error = goto_error
        self._listeners = []

    def on(self, event, listener):
        """Registers a response listener."""
        assert event == "response"
        self._listeners.append(listener)

    async def goto(self, *_, **__):
        """Hands every prepared response to the listeners."""
        for build in self._responses:
            for listener in self._listeners:
                listener(build(self))
        if self._goto_error:
            raise self._goto_error

    async def wait_for_load_state(self, *_, **__):
        """The page is always ready."""

    async def title(self):
        """Title of the page."""
        return "T"

    async def content(self):
        """HTML of the page."""
        return PAGE_HTML

    async def evaluate(self, _):
        """Visible text of the page."""
        return "The text of the page."


def document(status, headers=None, main_frame=True, navigation=True):
    """Builds a response of the main frame, or of another frame, or of a sub-resource."""
    return lambda page: SimpleNamespace(
        status=status,
        headers=headers or {},
        frame=page.main_frame if main_frame else object(),
        request=SimpleNamespace(is_navigation_request=lambda: navigation),
    )


def broken_response(_):
    """A response whose request cannot be read."""
    return SimpleNamespace(request=None)


@pytest.fixture
def scrape_page(monkeypatch):
    """Calls GET /scrape on a page with the given responses; answers the reply, the attempts and the rotations."""
    calls = SimpleNamespace(attempts=0, rotations=0)

    def rotate():
        calls.rotations += 1
        return "session"

    def run(responses, goto_error=None, **params):
        async def nothing(*_, **__):
            return None

        async def new_page():
            calls.attempts += 1
            return FakePage(responses, goto_error)

        async def new_context():
            return SimpleNamespace(new_page=new_page, close=nothing)

        async def launch(**_):
            return SimpleNamespace(new_context=new_context, close=nothing)

        async def start():
            return SimpleNamespace(chromium=SimpleNamespace(launch=launch), stop=nothing)

        monkeypatch.setattr(scrape, "async_playwright", lambda: SimpleNamespace(start=start))
        monkeypatch.setattr(scrape, "Stealth", lambda: SimpleNamespace(apply_stealth_async=nothing))
        monkeypatch.setattr(scrape, "get_playwright_proxy", lambda is_free: {"server": "stub"})
        monkeypatch.setattr(scrape, "rotate_session", rotate)

        # Router-only app: main.py is never imported
        app = FastAPI()
        app.include_router(scrape.router)
        return TestClient(app).get("/scrape", params={"url": URL, **params}), calls

    return run


@pytest.mark.parametrize("responses, status, header", [
    pytest.param([document(200)], 200, None, id="normal page"),
    pytest.param([document(403, CLOUDFLARE_HEADER)], 403, "cf-mitigated: challenge", id="Cloudflare check"),
    pytest.param([document(405, {"x-amzn-waf-action": "captcha"})], 405, "x-amzn-waf-action: captcha", id="AWS check"),
    pytest.param([document(301), document(200)], 200, None, id="redirect"),
    pytest.param([document(403, CLOUDFLARE_HEADER), document(200)], 200, None, id="check that passed by itself"),
    pytest.param([document(200), document(403, CLOUDFLARE_HEADER, main_frame=False)], 200, None, id="iframe"),
    pytest.param([document(200), document(403, CLOUDFLARE_HEADER, navigation=False)], 200, None, id="sub-resource"),
    pytest.param([document(200), broken_response], 200, None, id="unreadable response"),
    pytest.param([], None, None, id="no document response"),
])
def test_reports_the_last_document_answer_of_the_main_frame(scrape_page, responses, status, header):
    reply, _ = scrape_page(responses)

    assert reply.status_code == 200
    assert reply.json()["statusCode"] == status
    assert reply.json()["challengeHeader"] == header


def test_refused_page_is_one_attempt_without_a_new_ip(scrape_page):
    reply, calls = scrape_page([document(403, CLOUDFLARE_HEADER)])

    # The page is returned as it is; nothing tries to get around the check
    assert reply.json()["html"] == PAGE_HTML
    assert (calls.attempts, calls.rotations) == (1, 0)


def test_timeout_is_still_retried_with_a_new_ip(scrape_page):
    reply, calls = scrape_page([], goto_error=PlaywrightTimeout("slow"))

    assert reply.status_code == 504
    assert (calls.attempts, calls.rotations) == (scrape._MAX_SCRAPE_ATTEMPTS, scrape._MAX_SCRAPE_ATTEMPTS - 1)


def test_main_text_is_extracted_off_the_event_loop(scrape_page, monkeypatch):
    seen = {}

    def extract(html):
        # A thread with a running loop is the event loop itself
        try:
            asyncio.get_running_loop()
            seen["on_loop"] = True
        except RuntimeError:
            seen["on_loop"] = False
        seen["html"] = html
        return "Main text"

    monkeypatch.setattr(scrape, "extract_main_content", extract)
    reply, _ = scrape_page([document(200)])

    assert seen == {"on_loop": False, "html": PAGE_HTML}
    assert reply.json()["mainContent"] == "Main text"


def test_main_text_is_the_same_in_parallel_threads():
    # The same saved pages read one by one and at the same time: the helper must share no state
    pages = [path.read_text(encoding="utf-8") for path in sorted(FIXTURES.glob("*.html"))]
    expected = [extract_main_content(page) for page in pages]
    workers = 4
    barrier = threading.Barrier(workers)

    def read_all(_):
        barrier.wait()
        return [extract_main_content(page) for page in pages]

    with ThreadPoolExecutor(workers) as pool:
        assert list(pool.map(read_all, range(workers))) == [expected] * workers
