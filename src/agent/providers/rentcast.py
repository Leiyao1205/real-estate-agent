"""RentCast client behind a hard usage gate.

RentCast bills $0.20 per request after the free 50 per month and has no spending cap of its own,
so every request goes through UsageGate:

* the attempt is written to api_usage BEFORE it is sent (failures and retries count);
* the count is taken over any rolling 31 days, so no billing month can exceed the limit,
  whatever day the account's month starts;
* a per-run limit caps a single command;
* no automatic retries;
* the kill switch and source approval are checked before each request;
* identical requests made earlier the same day are answered from the saved raw response.

The API key is never written to the database, logs, reports or the repository.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from ..db.connection import utcnow

BASE_URL = "https://api.rentcast.io/v1"
PROVIDER = "rentcast"
KEYRING_SERVICE = "real-estate-agent"
KEYRING_USER = "rentcast_api_key"
PROXY_PLACEHOLDER = "set-by-network-secret"  # the cloud proxy swaps this for the real key


class UsageLimitReached(RuntimeError):
    pass


class MissingKey(RuntimeError):
    pass


def get_api_key(auth: str) -> str:
    if auth == "proxy":
        return PROXY_PLACEHOLDER
    if auth == "keyring":
        try:
            import keyring
            key = keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
        except Exception:  # no usable keyring backend on this machine
            key = None
        if key:
            return key
        raise MissingKey("No RentCast key in the system keyring. Run `agent rentcast-set-key` (it asks for the key "
                         "without showing it) on the computer that runs the agent.")
    if auth == "env":
        key = os.environ.get("RENTCAST_API_KEY")
        if key:
            return key
        raise MissingKey("RENTCAST_API_KEY is not set.")
    raise ValueError(f"unknown auth method {auth!r}")


class UsageGate:
    def __init__(self, conn: sqlite3.Connection, cfg: dict[str, Any], job_id: int | None = None,
                 now: Callable[[], datetime] | None = None):
        self.conn = conn
        self.limit = int(cfg["hard_limit_requests"])
        self.per_run = int(cfg.get("per_run_limit", self.limit))
        self.allow_overage = bool(cfg.get("allow_paid_overage", False))
        self.job_id = job_id
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.used_this_run = 0

    def window_start(self) -> str:
        return (self.now() - timedelta(days=31)).isoformat(timespec="seconds")

    def used(self) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM api_usage WHERE provider=? AND created_at>=? AND status IN ('reserved','ok','error')",
            (PROVIDER, self.window_start())).fetchone()[0]

    def remaining(self) -> int:
        return max(0, self.limit - self.used())

    def reserve(self, endpoint: str, params: dict[str, Any]) -> int:
        """Record the attempt, or refuse. Done in one write transaction so two runs can't both take the last slot."""
        if self.allow_overage:
            raise UsageLimitReached("allow_paid_overage is true, but paid overage is not implemented; "
                                    "the owner must approve a budget first.")
        if self.used_this_run >= self.per_run:
            raise UsageLimitReached(f"per-run limit of {self.per_run} RentCast requests reached")
        if self.conn.in_transaction:
            self.conn.commit()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            used = self.used()
            if used >= self.limit:
                self.conn.execute(
                    "INSERT INTO api_usage (job_id, provider, endpoint, est_cost, status, request_params, created_at) "
                    "VALUES (?, ?, ?, 0, 'blocked', ?, ?)",
                    (self.job_id, PROVIDER, endpoint, json.dumps(params), self.now().isoformat(timespec="seconds")))
                self.conn.execute("COMMIT")
                raise UsageLimitReached(f"RentCast limit reached: {used} of {self.limit} requests used in the last "
                                        "31 days. No request was sent.")
            cur = self.conn.execute(
                "INSERT INTO api_usage (job_id, provider, endpoint, est_cost, status, request_params, created_at) "
                "VALUES (?, ?, ?, 0, 'reserved', ?, ?)",
                (self.job_id, PROVIDER, endpoint, json.dumps(params), self.now().isoformat(timespec="seconds")))
            self.conn.execute("COMMIT")
        except UsageLimitReached:
            raise
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        self.used_this_run += 1
        return cur.lastrowid

    def settle(self, usage_id: int, ok: bool, http_status: int | None) -> None:
        with self.conn:
            self.conn.execute("UPDATE api_usage SET status=?, http_status=? WHERE usage_id=?",
                              ("ok" if ok else "error", http_status, usage_id))


class RentCastClient:
    def __init__(self, conn: sqlite3.Connection, gate: UsageGate, raw_dir: Path, auth: str,
                 check_allowed: Callable[[], None], transport: httpx.BaseTransport | None = None):
        self.conn, self.gate, self.raw_dir, self.auth = conn, gate, raw_dir, auth
        self.check_allowed = check_allowed  # kill switch + source approval, called before every request
        self.transport = transport

    def _cache_path(self, endpoint: str, params: dict[str, Any]) -> Path:
        digest = hashlib.sha256(json.dumps([endpoint, sorted(params.items())]).encode()).hexdigest()[:16]
        day = datetime.now(timezone.utc).date().isoformat()
        return self.raw_dir / day / f"{endpoint.strip('/').replace('/', '_')}-{digest}.json"

    def get(self, endpoint: str, params: dict[str, Any]) -> tuple[Any, dict[str, str], bool]:
        """Returns (json body, selected headers, from_cache)."""
        cache = self._cache_path(endpoint, params)
        if cache.exists():
            saved = json.loads(cache.read_text(encoding="utf-8"))
            return saved["body"], saved["headers"], True
        self.check_allowed()
        key = get_api_key(self.auth)  # fail before reserving if there is no key
        usage_id = self.gate.reserve(endpoint, params)
        status = None
        try:
            with httpx.Client(base_url=BASE_URL, timeout=60, transport=self.transport,
                              headers={"X-Api-Key": key, "Accept": "application/json"}) as client:
                r = client.get(endpoint, params=params)
            status = r.status_code
            r.raise_for_status()
            body = r.json()
        except Exception:
            self.gate.settle(usage_id, False, status)
            raise
        self.gate.settle(usage_id, True, status)
        headers = {k: v for k, v in r.headers.items() if k.lower() == "x-total-count"}
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"endpoint": endpoint, "params": params, "retrieved_at": utcnow(),
                                     "headers": headers, "body": body}), encoding="utf-8")
        return body, headers, False

    def sale_listings(self, city: str, state: str, status: str = "Active", limit: int = 500, offset: int = 0,
                      property_type: str | None = None) -> tuple[list[dict[str, Any]], dict[str, str], bool]:
        params: dict[str, Any] = {"city": city, "state": state, "status": status, "limit": limit, "offset": offset}
        if property_type:
            params["propertyType"] = property_type
        return self.get("/listings/sale", params)

    def properties(self, city: str, state: str, sale_date_range: int | None = None, limit: int = 500,
                   offset: int = 0, property_type: str | None = None) -> tuple[list[dict[str, Any]], dict[str, str], bool]:
        params: dict[str, Any] = {"city": city, "state": state, "limit": limit, "offset": offset}
        if sale_date_range:
            params["saleDateRange"] = f"*:{sale_date_range}"
        if property_type:
            params["propertyType"] = property_type
        return self.get("/properties", params)
