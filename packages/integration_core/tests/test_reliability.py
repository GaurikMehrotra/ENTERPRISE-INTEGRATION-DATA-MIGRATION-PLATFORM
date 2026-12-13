import asyncio
import time

import pytest

from integration_core import (ErrorCategory, PermanentError, RateLimitedError, ReplayPolicy, RetryPolicy,
                              TransientError, classify_exception, make_idempotency_key, retry_async)
from integration_core.sync import (BatchDeduplicator, InMemoryIdempotencyStore, TokenBucket, chunked,
                                   classify_outcome_destination, parse_retry_after)


def flaky(failures):
    state = {"n": 0}

    async def fn():
        state["n"] += 1
        if state["n"] <= len(failures):
            raise failures[state["n"] - 1]
        return "ok"
    return fn, state


def run_retry(fn, policy, **kw):
    sleeps = []

    async def fake_sleep(s):
        sleeps.append(s)
    result = asyncio.run(retry_async(fn, policy, sleep=fake_sleep, **kw))
    return result, sleeps


def test_retries_transient_until_success():
    fn, st = flaky([TransientError("503"), TransientError("503")])
    (res, attempts), sleeps = run_retry(fn, RetryPolicy(max_attempts=5, base_delay=0.1))
    assert res == "ok" and attempts == 3 and len(sleeps) == 2


def test_retry_budget_is_bounded():
    fn, st = flaky([TransientError("x")] * 10)
    with pytest.raises(TransientError) as ei:
        run_retry(fn, RetryPolicy(max_attempts=3, base_delay=0))
    assert st["n"] == 3 and ei.value.details["attempts"] == 3


def test_permanent_errors_are_not_retried():
    fn, st = flaky([PermanentError("400")])
    with pytest.raises(PermanentError):
        run_retry(fn, RetryPolicy(max_attempts=5))
    assert st["n"] == 1


def test_retry_after_is_honoured_and_capped():
    fn, _ = flaky([RateLimitedError("429", retry_after=7)])
    _, sleeps = run_retry(fn, RetryPolicy(max_attempts=2, base_delay=0.01))
    assert sleeps == [7]
    fn, _ = flaky([RateLimitedError("429", retry_after=10_000)])
    _, sleeps = run_retry(fn, RetryPolicy(max_attempts=2, max_retry_after=30))
    assert sleeps == [30]


def test_backoff_grows_exponentially_and_respects_max_delay():
    p = RetryPolicy(base_delay=1, multiplier=2, max_delay=5, jitter="none")
    assert [p.backoff(a) for a in (1, 2, 3, 4)] == [1, 2, 4, 5]
    pj = RetryPolicy(base_delay=1, multiplier=2, max_delay=100, jitter="full")
    assert all(0 <= pj.backoff(3) <= 4 for _ in range(50))


def test_timeout_is_classified_and_retried():
    calls = {"n": 0}

    async def slow():
        calls["n"] += 1
        await asyncio.sleep(1)
    with pytest.raises(Exception) as ei:
        run_retry(slow, RetryPolicy(max_attempts=2, base_delay=0), timeout=0.01)
    assert calls["n"] == 2 and classify_exception(ei.value).category == ErrorCategory.TIMEOUT


def test_parse_retry_after():
    assert parse_retry_after("5") == 5
    assert parse_retry_after(None) is None
    assert parse_retry_after("nonsense") is None


def test_idempotency_key_is_deterministic_and_scoped():
    k = dict(tenant_id="t1", connector_id="c", entity="e", external_id="1", discriminator="h")
    assert make_idempotency_key(**k) == make_idempotency_key(**k)
    assert make_idempotency_key(**k) != make_idempotency_key(**{**k, "tenant_id": "t2"})
    assert make_idempotency_key(**k) != make_idempotency_key(**{**k, "discriminator": "h2"})


def test_idempotency_store_claim_complete_release():
    async def go():
        s = InMemoryIdempotencyStore()
        assert await s.claim("k") and not await s.claim("k")
        await s.release("k")
        assert await s.claim("k")                  # released claims can be retried
        await s.complete("k", {"ok": 1})
        assert not await s.claim("k")              # completed claims are permanent
    asyncio.run(go())


def test_batch_deduplicator():
    d = BatchDeduplicator()
    assert d.check("1", "h") == "new"
    assert d.check("1", "h") == "identical"
    assert d.check("1", "h2") == "changed"


def test_chunked():
    assert list(chunked(range(5), 2)) == [[0, 1], [2, 3], [4]]
    with pytest.raises(ValueError):
        list(chunked([1], 0))


def test_token_bucket_limits_rate():
    async def go():
        b = TokenBucket(rate_per_sec=20, burst=1)
        t = time.monotonic()
        for _ in range(5):
            await b.acquire()
        return time.monotonic() - t
    assert asyncio.run(go()) >= 0.15


def test_replay_policy():
    p = ReplayPolicy(max_replays=2)
    assert p.is_eligible(ErrorCategory.TRANSIENT)[0]
    assert p.is_eligible(ErrorCategory.RATE_LIMITED, 1)[0]
    assert not p.is_eligible(ErrorCategory.TRANSIENT, 2)[0]          # budget exhausted
    assert not p.is_eligible(ErrorCategory.TARGET_REJECTED)[0]
    assert not p.is_eligible(ErrorCategory.VALIDATION)[0]             # data errors are reprocessed, not replayed


def test_destinations():
    assert classify_outcome_destination(ErrorCategory.VALIDATION) == "quarantine"
    assert classify_outcome_destination(ErrorCategory.MALFORMED) == "quarantine"
    assert classify_outcome_destination(ErrorCategory.TRANSIENT) == "dead_letter"
    assert classify_outcome_destination(ErrorCategory.CONFLICT) == "conflict"


def test_classify_exception_hides_internal_details():
    err = classify_exception(RuntimeError("password=hunter2 at /srv/app.py line 3"))
    assert err.category == ErrorCategory.INTERNAL and "hunter2" not in err.safe_message
