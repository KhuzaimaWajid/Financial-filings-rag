import os
import shutil
import socket
import subprocess
import tempfile
import time

import pytest

from app.ratelimit import (
    TOKEN_BUCKET_LUA,
    InMemoryTokenBucket,
    RateLimiter,
    RateLimitTimeout,
)


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def make(rate=7.0, capacity=2.0):
    clock = FakeClock()
    backend = InMemoryTokenBucket(clock=clock.time)
    limiter = RateLimiter(backend, "k", rate, capacity, sleep=clock.sleep, rng=lambda: 0.0)
    return clock, backend, limiter


def test_burst_up_to_capacity_then_wait():
    _, _, limiter = make()
    assert limiter.try_acquire() == 0.0
    assert limiter.try_acquire() == 0.0
    wait = limiter.try_acquire()
    assert wait == pytest.approx(1 / 7, rel=1e-6)


def test_refill_over_time():
    clock, _, limiter = make()
    limiter.try_acquire(), limiter.try_acquire()
    clock.now += 1.0  # a full second: refills to capacity (2), not 7
    assert limiter.try_acquire() == 0.0
    assert limiter.try_acquire() == 0.0
    assert limiter.try_acquire() > 0.0


def test_never_exceeds_sec_cap_in_any_one_second_window():
    """Defaults (rate 7, burst 2) must stay <= 9 requests in ANY 1-second window."""
    clock, _, limiter = make(rate=7.0, capacity=2.0)
    stamps = []
    for _ in range(300):
        limiter.acquire()
        stamps.append(clock.now)
    lo = 0
    worst = 0
    for hi in range(len(stamps)):
        while stamps[hi] - stamps[lo] >= 1.0:
            lo += 1
        worst = max(worst, hi - lo + 1)
    assert worst <= 9 < 10
    # and it is not needlessly slow: 300 requests take about 300/7 seconds
    assert 40 < stamps[-1] - stamps[0] < 46


def test_acquire_timeout_raises():
    clock, _, limiter = make(rate=1.0, capacity=1.0)
    limiter.acquire()
    with pytest.raises(RateLimitTimeout):
        limiter.acquire(timeout=0.2)


def test_shared_block_makes_everyone_wait():
    clock, backend, limiter = make()
    other = RateLimiter(backend, "k", 7.0, 2.0, sleep=clock.sleep, rng=lambda: 0.0)
    limiter.block(30.0)
    start = clock.now
    other.acquire()
    assert clock.now - start >= 30.0
    # a shorter block never shortens an existing one
    limiter.block(60.0)
    limiter.block(1.0)
    assert limiter.try_acquire() == pytest.approx(60.0, abs=1e-6)


def test_independent_keys_do_not_interfere():
    clock, backend, _ = make(rate=1.0, capacity=1.0)
    a = RateLimiter(backend, "user:1", 1.0, 1.0, sleep=clock.sleep)
    b = RateLimiter(backend, "user:2", 1.0, 1.0, sleep=clock.sleep)
    assert a.try_acquire() == 0.0 and b.try_acquire() == 0.0
    assert a.try_acquire() > 0.0


def test_invalid_parameters_rejected():
    backend = InMemoryTokenBucket()
    with pytest.raises(ValueError):
        RateLimiter(backend, "k", 0, 1)
    with pytest.raises(ValueError):
        RateLimiter(backend, "k", 1, 0.5)


# --- the Lua script, executed by a real redis-server ---------------------------------

needs_redis = pytest.mark.skipif(
    not (shutil.which("redis-server") and shutil.which("redis-cli")),
    reason="redis-server / redis-cli not installed",
)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def redis_cli():
    port = _free_port()
    proc = subprocess.Popen(
        ["redis-server", "--port", str(port), "--save", "", "--appendonly", "no", "--bind", "127.0.0.1"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    script = tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False)
    script.write(TOKEN_BUCKET_LUA)
    script.close()

    def run(*args: str) -> str:
        out = subprocess.run(["redis-cli", "-p", str(port), *args], capture_output=True, text=True, timeout=10)
        return out.stdout.strip()

    try:
        for _ in range(50):
            if run("ping") == "PONG":
                break
            time.sleep(0.1)
        else:
            pytest.skip("redis-server did not start")

        def take(key="b", rate="10", capacity="2", cost="1") -> float:
            return float(run("--eval", script.name, key, key + ":block", ",", rate, capacity, cost))

        run.take = take  # type: ignore[attr-defined]
        yield run
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        os.unlink(script.name)


@needs_redis
def test_lua_script_burst_then_wait_then_refill(redis_cli):
    take = redis_cli.take
    assert take() == 0.0
    assert take() == 0.0
    wait = take()
    assert 0.0 < wait <= 0.1  # rate 10/s -> 0.1 s per token
    time.sleep(0.25)
    assert take() == 0.0  # refilled


@needs_redis
def test_lua_script_cooldown_key_blocks_everyone(redis_cli):
    take = redis_cli.take
    redis_cli("set", "b:block", "1", "px", "1500")
    wait = take()
    assert 1.0 < wait <= 1.5
    redis_cli("del", "b:block")
    assert take() == 0.0


@needs_redis
def test_lua_script_never_exceeds_rate_under_load(redis_cli):
    """Fire as fast as possible for ~1.2 s; tokens granted must match rate*time + burst."""
    take = redis_cli.take
    granted = 0
    start = time.monotonic()
    while time.monotonic() - start < 1.2:
        if take(rate="20", capacity="2") == 0.0:
            granted += 1
    elapsed = time.monotonic() - start
    assert granted <= 2 + 20 * elapsed + 1
    assert granted >= 10  # and it does hand tokens out
