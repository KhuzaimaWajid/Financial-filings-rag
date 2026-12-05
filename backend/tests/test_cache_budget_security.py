import pytest

from app.answer.budget import BudgetExceeded, RateLimited, TokenBudget, UserRateLimiter
from app.answer.cache import AnswerCache, CachedAnswer, make_cache_key, normalize_question
from app.answer.kv import InMemoryKV
from app.auth import security
from app.config import CORPUS_VERSION_KEY
from app.ratelimit import InMemoryTokenBucket
from app.search.queryparse import SearchFilters


class Clock:
    def __init__(self, now=1_700_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


# ------------------------------------------------------------------ cache

def key(question="What did Apple say?", filters=None, **kw):
    base = dict(model="m1", prompt_version="v1", top_k=5, corpus_version="1")
    base.update(kw)
    return make_cache_key(question, filters or SearchFilters(), True, **base)


def test_equivalent_questions_share_a_key():
    assert key("What did Apple say?") == key("  what did   APPLE say ?? ")
    assert normalize_question("Hello,  World?!") == "hello, world"


@pytest.mark.parametrize(
    "change",
    [
        dict(question="What did Microsoft say?"),
        dict(filters=SearchFilters(("AAPL",), (), ())),
        dict(model="m2"),
        dict(prompt_version="v2"),
        dict(top_k=8),
        dict(corpus_version="2"),
    ],
)
def test_anything_that_changes_the_answer_changes_the_key(change):
    assert key(**change) != key()


def test_cache_roundtrip_ttl_and_corpus_version():
    clock = Clock()
    kv = InMemoryKV(clock=clock)
    cache = AnswerCache(kv, ttl_seconds=60)
    assert cache.corpus_version() == "0"
    kv.incrby(CORPUS_VERSION_KEY, 1, 10**6)
    assert cache.corpus_version() == "1"

    entry = CachedAnswer("Answer [1].", False, [1], [42], [{"n": 1}], {"passed": True}, ["note"])
    assert cache.get("k") is None
    cache.put("k", entry)
    assert cache.get("k") == entry
    clock.now += 61
    assert cache.get("k") is None


def test_corrupt_cache_entry_is_a_miss():
    kv = InMemoryKV()
    kv.set("k", "{not json", 60)
    assert AnswerCache(kv).get("k") is None
    kv.set("k2", '{"unexpected": 1}', 60)
    assert AnswerCache(kv).get("k2") is None


# ------------------------------------------------------------------ budget and rate limit

def test_token_budget_blocks_after_the_limit_and_resets_at_midnight_utc():
    clock = Clock(now=1_700_000_000.0)  # 2023-11-14 22:13:20 UTC
    budget = TokenBudget(InMemoryKV(clock=clock), daily_limit=1000, clock=clock)
    budget.check(1)
    assert budget.charge(1, 600) == 600
    budget.check(1)
    budget.charge(1, 500)  # one request may overshoot...
    with pytest.raises(BudgetExceeded) as err:  # ...but the next is refused
        budget.check(1)
    assert err.value.used == 1100 and err.value.limit == 1000
    assert 0 < err.value.resets_in <= 86400 and err.value.resets_in == pytest.approx(6400, abs=5)
    budget.check(2)  # other users unaffected
    clock.now += 2 * 3600  # past midnight UTC
    budget.check(1)
    assert budget.used(1) == 0


def test_charging_zero_or_negative_tokens_changes_nothing():
    budget = TokenBudget(InMemoryKV(), 100)
    assert budget.charge(1, 0) == 0 and budget.charge(1, -5) == 0


def test_user_rate_limit_allows_a_burst_then_refuses_with_retry_after():
    clock = Clock(now=100.0)
    limiter = UserRateLimiter(InMemoryTokenBucket(clock=clock), per_minute=60, burst=3)
    for _ in range(3):
        limiter.check(7)
    with pytest.raises(RateLimited) as err:
        limiter.check(7)
    assert err.value.retry_after == pytest.approx(1.0, abs=1e-6)
    limiter.check(8)  # separate user, separate bucket
    clock.now += 1.0
    limiter.check(7)


# ------------------------------------------------------------------ security

def test_password_hash_roundtrip_and_salting():
    h1, h2 = security.hash_password("correct horse"), security.hash_password("correct horse")
    assert h1 != h2 and h1.startswith("scrypt$")
    assert security.verify_password("correct horse", h1) and security.verify_password("correct horse", h2)
    assert not security.verify_password("Correct horse", h1)


@pytest.mark.parametrize("stored", ["", "plaintext", "bcrypt$1$2$3$4$5", "scrypt$x$8$1$AAAA$AAAA", "scrypt$16384$8$1$!!$!!"])
def test_verify_password_rejects_malformed_hashes_without_raising(stored):
    assert security.verify_password("pw", stored) is False


def test_token_roundtrip_expiry_and_tamper_detection():
    secret = "s" * 40
    token = security.create_token(7, "a@b.co", secret, ttl_minutes=5)
    claims = security.decode_token(token, secret)
    assert claims["sub"] == "7" and claims["email"] == "a@b.co"

    with pytest.raises(security.InvalidToken):
        security.decode_token(token, "t" * 40)  # wrong secret
    with pytest.raises(security.InvalidToken):
        security.decode_token(token[:-2] + "xx", secret)  # tampered signature
    expired = security.create_token(7, "a@b.co", secret, ttl_minutes=1, now=1_000.0)
    with pytest.raises(security.InvalidToken):
        security.decode_token(expired, secret)
    with pytest.raises(security.InvalidToken):
        security.decode_token("not.a.token", secret)


def test_email_helpers():
    assert security.normalize_email("  Jane@Corp.COM ") == "jane@corp.com"
    assert security.is_valid_email("jane@corp.com")
    assert not security.is_valid_email("jane@corp") and not security.is_valid_email("no at sign@x.com")
