import json
from datetime import date

import pytest
import requests

from app.edgar.client import (
    EdgarClient,
    PermanentEdgarError,
    ThrottledError,
    TransientEdgarError,
)
from app.edgar.fetcher import (
    UserAgentError,
    build_document_url,
    fiscal_year_from_period,
    pad_cik,
    parse_company_tickers,
    parse_submissions,
    select_fiscal_window,
    validate_user_agent,
)
from app.ratelimit import InMemoryTokenBucket, RateLimiter

UA = "Jane Analyst jane.analyst@acme-research.com"


# ---------------------------------------------------------------- user agent

def test_user_agent_validation():
    assert validate_user_agent(UA) == UA
    for bad in ["", "Mozilla/5.0", "jane@acme-research.com", "Jane Analyst", "Jane Analyst jane@example.com"]:
        with pytest.raises(UserAgentError):
            validate_user_agent(bad)


# ---------------------------------------------------------------- helpers

def test_pad_cik_and_urls():
    assert pad_cik(320193) == "0000320193"
    assert (
        build_document_url(320193, "0000320193-25-000079", "aapl-20250927.htm")
        == "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/aapl-20250927.htm"
    )


@pytest.mark.parametrize(
    "period,expected",
    [
        (date(2025, 9, 27), 2025),   # Apple, September year-end
        (date(2024, 12, 31), 2024),
        (date(2025, 6, 30), 2025),
        (date(2025, 2, 1), 2024),    # 52/53-week retailer: year ended Feb 1 2025
        (date(2025, 1, 26), 2024),
        (date(2025, 3, 31), 2025),
    ],
)
def test_fiscal_year_heuristic(period, expected):
    assert fiscal_year_from_period(period) == expected


SUBMISSIONS = {
    "filings": {
        "recent": {
            "accessionNumber": ["0000320193-25-000079", "0000320193-25-000050", "0000320193-24-000123", "0000320193-24-000100", "0000320193-23-000106"],
            "form": ["10-K", "10-Q", "10-K", "10-K/A", "10-K"],
            "filingDate": ["2025-10-31", "2025-08-01", "2024-11-01", "2024-12-15", "2023-11-03"],
            "reportDate": ["2025-09-27", "2025-06-28", "2024-09-28", "2024-09-28", ""],
            "primaryDocument": ["aapl-20250927.htm", "aapl-20250628.htm", "aapl-20240928.htm", "aapl-20240928a.htm", "aapl-20230930.htm"],
        }
    }
}


def test_parse_submissions_keeps_only_annual_forms():
    refs = parse_submissions(SUBMISSIONS, 320193)
    assert [(r.form_type, r.fiscal_year, r.accession_no) for r in refs] == [
        ("10-K", 2025, "0000320193-25-000079"),
        ("10-K", 2024, "0000320193-24-000123"),
        ("10-K/A", 2024, "0000320193-24-000100"),
        ("10-K", 2023, "0000320193-23-000106"),  # no reportDate -> from filing date (Nov 2023)
    ]
    assert refs[0].url.endswith("/000032019325000079/aapl-20250927.htm")
    assert refs[0].period_end == date(2025, 9, 27) and refs[3].period_end is None


def test_parse_submissions_tolerates_ragged_and_empty_payloads():
    assert parse_submissions({}, 1) == []
    ragged = {"filings": {"recent": {"accessionNumber": ["a"], "form": ["10-K"], "filingDate": ["2025-01-01"], "primaryDocument": []}}}
    assert parse_submissions(ragged, 1) == []


def test_select_fiscal_window_keeps_latest_years_and_amendments():
    refs = parse_submissions(SUBMISSIONS, 320193)
    window = select_fiscal_window(refs, 2)
    assert {r.fiscal_year for r in window} == {2025, 2024}
    assert len(window) == 3  # 10-K 2025, 10-K 2024, 10-K/A 2024
    assert window[0].fiscal_year == 2025


def test_parse_company_tickers():
    payload = {
        "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
        "1": {"cik_str": "789019", "ticker": "msft", "title": "MICROSOFT CORP"},
        "2": {"bad": "row"},
    }
    got = parse_company_tickers(payload)
    assert set(got) == {"AAPL", "MSFT"}
    assert got["MSFT"].cik == 789019 and got["AAPL"].name == "Apple Inc."


# ---------------------------------------------------------------- client

class FakeResponse:
    def __init__(self, status=200, content=b"ok", headers=None):
        self.status_code = status
        self.content = content
        self.headers = headers or {}


class FakeSession:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers, timeout))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, s):
        self.sleeps.append(s)
        self.now += s


def make_client(script, **kwargs):
    clock = Clock()
    backend = InMemoryTokenBucket(clock=clock.time)
    limiter = RateLimiter(backend, "sec", 7.0, 2.0, sleep=clock.sleep, rng=lambda: 0.0)
    session = FakeSession(script)
    client = EdgarClient(UA, limiter, session, sleep=clock.sleep, rng=lambda: 0.0, **kwargs)
    return client, session, clock, limiter


def test_client_sends_identifying_headers_and_returns_body():
    client, session, _, _ = make_client([FakeResponse(200, b'{"a": 1}')])
    assert client.get_json("https://data.sec.gov/x") == {"a": 1}
    _, headers, timeout = session.calls[0]
    assert headers["User-Agent"] == UA and "gzip" in headers["Accept-Encoding"] and timeout == 30.0


def test_client_refuses_to_start_without_valid_user_agent():
    with pytest.raises(UserAgentError):
        EdgarClient("python-requests/2.0", RateLimiter(InMemoryTokenBucket(), "k", 1, 1))


def test_every_request_takes_a_token_from_the_shared_bucket():
    client, session, clock, _ = make_client([FakeResponse()] * 5)
    for _ in range(5):
        client.get_bytes("u")
    # 5 requests with burst 2 at 7/s: the last three had to wait
    assert clock.now == pytest.approx(3 / 7, rel=1e-6)


def test_5xx_is_retried_with_exponential_backoff_then_succeeds():
    client, session, clock, _ = make_client([FakeResponse(503), FakeResponse(502), FakeResponse(200, b"done")])
    assert client.get_bytes("u") == b"done"
    assert len(session.calls) == 3
    assert [round(s, 3) for s in clock.sleeps if s >= 1.0] == [1.0, 2.0]


def test_network_errors_are_retried_then_raise_transient():
    boom = requests.ConnectionError("down")
    client, session, _, _ = make_client([boom] * 3, max_retries=2)
    with pytest.raises(TransientEdgarError):
        client.get_bytes("u")
    assert len(session.calls) == 3


@pytest.mark.parametrize("status", [429, 403])
def test_throttle_starts_shared_cooldown_and_raises(status):
    client, session, clock, limiter = make_client([FakeResponse(status, headers={"Retry-After": "120"})])
    with pytest.raises(ThrottledError) as err:
        client.get_bytes("u")
    assert err.value.retry_after == 120.0
    assert len(session.calls) == 1  # no hammering after being told to back off
    assert limiter.try_acquire() == pytest.approx(120.0, abs=1e-6)  # every worker now waits


def test_throttle_without_retry_after_uses_default_cooldown():
    client, _, _, limiter = make_client([FakeResponse(429)], throttle_cooldown=45.0)
    with pytest.raises(ThrottledError):
        client.get_bytes("u")
    assert limiter.try_acquire() == pytest.approx(45.0, abs=1e-6)


def test_404_is_permanent_and_not_retried():
    client, session, _, _ = make_client([FakeResponse(404)])
    with pytest.raises(PermanentEdgarError):
        client.get_bytes("u")
    assert len(session.calls) == 1


def test_invalid_json_is_permanent():
    client, _, _, _ = make_client([FakeResponse(200, b"<html>not json</html>")])
    with pytest.raises(PermanentEdgarError):
        client.get_json("u")
