"""The RentCast gate is tested only with fake HTTP transports: no live calls, no key."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from agent.db.connection import connect, migrate
from agent.providers import rentcast as rc

CFG = {"hard_limit_requests": 50, "per_run_limit": 100, "retries": 0, "allow_paid_overage": False}


class Counter:
    def __init__(self, status=200):
        self.calls, self.status, self.keys = 0, status, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        self.keys.append(request.headers.get("X-Api-Key"))
        return httpx.Response(self.status, json=[{"id": self.calls}], headers={"X-Total-Count": "1"})


def _client(conn, tmp_path, transport, cfg=CFG, now=None, allowed=lambda: None):
    gate = rc.UsageGate(conn, cfg, now=now)
    return rc.RentCastClient(conn, gate, tmp_path / "raw", "env", allowed, transport=httpx.MockTransport(transport)), gate


@pytest.fixture
def db(tmp_path):
    c = connect(tmp_path / "t.sqlite")
    migrate(c)
    return c


@pytest.fixture(autouse=True)
def fake_key(monkeypatch):
    monkeypatch.setenv("RENTCAST_API_KEY", "fake-key-for-tests")


def test_request_51_is_never_sent(db, tmp_path):
    t = Counter()
    client, gate = _client(db, tmp_path, t)
    for i in range(50):
        client.sale_listings("Honolulu", "HI", offset=i)  # distinct params: no cache hits
    assert t.calls == 50 and gate.remaining() == 0
    with pytest.raises(rc.UsageLimitReached):
        client.sale_listings("Honolulu", "HI", offset=999)
    assert t.calls == 50  # blocked before sending
    assert db.execute("SELECT COUNT(*) FROM api_usage WHERE status='blocked'").fetchone()[0] == 1


def test_failures_count_and_are_not_retried(db, tmp_path):
    t = Counter(status=500)
    client, gate = _client(db, tmp_path, t)
    with pytest.raises(httpx.HTTPStatusError):
        client.sale_listings("Honolulu", "HI")
    assert t.calls == 1 and gate.used() == 1
    assert tuple(db.execute("SELECT status, http_status FROM api_usage").fetchone()) == ("error", 500)


def test_limit_persists_across_runs(db, tmp_path):
    t = Counter()
    client, _ = _client(db, tmp_path, t)
    for i in range(30):
        client.sale_listings("Honolulu", "HI", offset=i)
    db.close()
    db2 = connect(tmp_path / "t.sqlite")  # a later run, new connection
    client2, gate2 = _client(db2, tmp_path, t)
    assert gate2.remaining() == 20
    for i in range(20):
        client2.sale_listings("Honolulu", "HI", offset=100 + i)
    with pytest.raises(rc.UsageLimitReached):
        client2.sale_listings("Honolulu", "HI", offset=500)
    assert t.calls == 50


def test_rolling_window_frees_old_requests_only_after_31_days(db, tmp_path):
    t = Counter()
    start = datetime(2027, 1, 1, tzinfo=timezone.utc)
    clock = {"now": start}
    client, gate = _client(db, tmp_path, t, now=lambda: clock["now"])
    for i in range(50):
        client.sale_listings("Honolulu", "HI", offset=i)
    clock["now"] = start + timedelta(days=30)  # a new calendar month, but within 31 days: still blocked
    with pytest.raises(rc.UsageLimitReached):
        client.sale_listings("Honolulu", "HI", offset=1000)
    clock["now"] = start + timedelta(days=31, minutes=1)
    assert gate.remaining() == 50


def test_per_run_limit_and_cache(db, tmp_path):
    t = Counter()
    client, _ = _client(db, tmp_path, t, cfg={**CFG, "per_run_limit": 2})
    client.sale_listings("Honolulu", "HI")
    body, _, cached = client.sale_listings("Honolulu", "HI")  # same request today: from saved response
    assert cached and t.calls == 1
    client.sale_listings("Honolulu", "HI", offset=1)
    with pytest.raises(rc.UsageLimitReached, match="per-run"):
        client.sale_listings("Honolulu", "HI", offset=2)
    assert t.calls == 2


def test_kill_switch_and_overage_block_before_reserving(db, tmp_path):
    t = Counter()

    def stop():
        raise RuntimeError("kill switch")
    client, gate = _client(db, tmp_path, t, allowed=stop)
    with pytest.raises(RuntimeError):
        client.sale_listings("Honolulu", "HI")
    client2, _ = _client(db, tmp_path, t, cfg={**CFG, "allow_paid_overage": True})
    with pytest.raises(rc.UsageLimitReached):
        client2.sale_listings("Honolulu", "HI", offset=3)
    assert t.calls == 0 and gate.used() == 0


def test_key_never_stored(db, tmp_path):
    t = Counter()
    client, _ = _client(db, tmp_path, t)
    client.sale_listings("Honolulu", "HI")
    assert t.keys == ["fake-key-for-tests"]
    dump = "\n".join(str(tuple(r)) for r in db.execute("SELECT * FROM api_usage"))
    saved = "".join(p.read_text() for p in (tmp_path / "raw").rglob("*.json"))
    assert "fake-key-for-tests" not in dump and "fake-key-for-tests" not in saved


def test_missing_key_fails_before_counting(db, tmp_path, monkeypatch):
    monkeypatch.delenv("RENTCAST_API_KEY")
    t = Counter()
    client, gate = _client(db, tmp_path, t)
    with pytest.raises(rc.MissingKey):
        client.sale_listings("Honolulu", "HI")
    assert gate.used() == 0 and t.calls == 0
