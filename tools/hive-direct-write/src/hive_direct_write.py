#!/usr/bin/env python3
"""hive-direct-write — health-checked direct write path into the Hive, with
retry, a failure-only staging fallback, a dead-letter table and a nightly
reconciliation report (TRK-0749, approved by Scotty Nov 28 2026).

Why
---
Hive-bound writes used to be *staged as files* (``~/workspace/hive-queue``)
and wait for a manual import drain, because the Hive import consumer broke
(TRK-0600).  This module makes the Hive write path direct:

    write(entry)
      1. validate against the ``memory_add_memory`` contract (tier, numeric
         importance 0..1, non-empty content, tags list).  Refuse
         credential-shaped content.  A defective entry is dead-lettered and
         NEVER sent or retried.
      2. check Hive health (``/healthz``, no auth).  Down -> straight to
         the staging fallback (no pointless retries).
      3. send via MCP ``tools/call add_memory`` with bounded exponential
         backoff + jitter.  Transient failures (connection, timeout,
         HTTP 429/5xx, ``EMBEDDER DOWN``) retry; permanent ones
         (HTTP 4xx other than 429, ``skipped``/``rejected`` replies,
         tool validation errors) do not.
      4. retries exhausted -> staging fallback (the legacy queue.db schema,
         plus a payload file, so ``hive-queue-audit`` and the existing
         import_queue still work).  The staging queue is now ONLY a failure
         fallback.
      5. ``drain`` replays queued rows through the same direct path once the
         Hive is healthy again.

``add_memory`` is idempotent on exact content (the Hive bumps ``seen_count``
instead of inserting twice), so retrying after an ambiguous timeout cannot
create duplicates.

``reconcile`` reports sync as NUMBERS (direct / staged / imported / pending /
dead-lettered) for the morning note, so drift is visible instead of
discovered by accident.

Secrets: the bearer token is read from the environment
(``QUANTUM_MEMORY_MCP_TOKEN``) only, is never logged, never put in an
exception message, and credential-shaped content is never persisted (a
dead-letter row for it keeps only a hash).

Exit codes (CLI): 0 ok, 1 entry staged/dead-lettered or drift found,
2 could not run (bad args / unreadable DB).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

VALID_TIERS = ("transient", "project", "durable")
STATUS_QUEUED, STATUS_IMPORTED = "queued", "imported"
DEFAULT_QUEUE_DIR = os.path.expanduser("~/workspace/hive-queue")
FALLBACK_SUBDIR = "direct-fallback"
TOKEN_ENV = "QUANTUM_MEMORY_MCP_TOKEN"
URL_ENV = "HIVE_MCP_URL"
DEFAULT_URL = "http://127.0.0.1:8083/mcp"

# Same narrow credential shapes hive-queue-audit / ingest use.
SECRET_PATTERNS = [
    re.compile(r"(?i)(password|passwd|api[_-]?key|client[_-]?secret|access[_-]?token|auth[_-]?token|bearer)\s*[:=]\s*[\"']?\S{6,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-[A-Za-z0-9]{20,}|AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    staged_at TEXT, payload_file TEXT, payload_code TEXT, entry_index INTEGER,
    content_summary TEXT, content TEXT, kind TEXT, tier TEXT, importance REAL,
    tags TEXT, agent TEXT, status TEXT, hive_id INTEGER, imported_at TEXT
);
CREATE TABLE IF NOT EXISTS dead_letter (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, content_hash TEXT NOT NULL, content TEXT,
    kind TEXT, tier TEXT, importance TEXT, tags TEXT, agent TEXT, team TEXT,
    reason TEXT NOT NULL, detail TEXT, attempts INTEGER NOT NULL DEFAULT 0,
    resolved INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS direct_writes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, content_hash TEXT NOT NULL,
    outcome TEXT NOT NULL,            -- written | staged | dead
    attempts INTEGER NOT NULL DEFAULT 0, hive_id INTEGER, detail TEXT
);
"""


# --------------------------------------------------------------------------
# errors / results
# --------------------------------------------------------------------------
class TransientError(Exception):
    """Worth retrying: connection, timeout, 429/5xx, embedder down."""


class PermanentError(Exception):
    """Retrying cannot help (4xx, tool refused the entry)."""


class AuthError(Exception):
    """401/403: the entry is fine, the credential is not.  No retry, and the
    entry is staged (never dead-lettered) so nothing is lost."""


@dataclass
class Result:
    outcome: str                      # written | deduped | staged | dead | already_staged
    attempts: int = 0
    hive_id: Optional[int] = None
    reason: Optional[str] = None
    queue_id: Optional[int] = None
    dead_letter_id: Optional[int] = None

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v is not None}


def now_iso(clock: Callable[[], float] = time.time) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(clock()))


def normalize_content(content: str) -> str:
    return re.sub(r"\s+", " ", (content or "").strip().lower())


def content_hash(content: str) -> str:
    return hashlib.sha256(normalize_content(content).encode()).hexdigest()


def find_secret(content: str) -> bool:
    return any(p.search(content or "") for p in SECRET_PATTERNS)


def redact(text: str, token: Optional[str]) -> str:
    """Strip the bearer token (and any bearer-looking string) from text."""
    text = str(text)
    if token:
        text = text.replace(token, "[redacted]")
    return re.sub(r"(?i)bearer\s+\S+", "Bearer [redacted]", text)


# --------------------------------------------------------------------------
# entry validation (the memory_add_memory contract)
# --------------------------------------------------------------------------
def validate_entry(entry: dict) -> tuple[dict, Optional[tuple[str, str]]]:
    """Return (normalized_entry, None) or (entry, (reason, detail))."""
    if not isinstance(entry, dict):
        return {}, ("bad-entry", "entry must be an object")
    content = entry.get("content")
    if not isinstance(content, str) or not content.strip():
        return entry, ("content-empty", "content is empty")
    tier = entry.get("tier", "transient")
    if tier not in VALID_TIERS:
        return entry, ("tier", f"tier={tier!r} not in {list(VALID_TIERS)}")
    imp = entry.get("importance", 0.5)
    if isinstance(imp, bool) or not isinstance(imp, (int, float)):
        return entry, ("importance", f"importance={imp!r} is not a number")
    if not 0.0 <= float(imp) <= 1.0:
        return entry, ("importance", f"importance={imp} outside 0..1")
    tags = entry.get("tags", [])
    if tags is None:
        tags = []
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        return entry, ("tags", "tags must be a list of strings")
    agent = entry.get("agent") or "fleet"
    norm = {
        "content": content.strip(), "agent": str(agent),
        "kind": str(entry.get("kind") or "note"), "tier": tier,
        "importance": float(imp), "tags": list(tags),
        "team": entry.get("team") or None,
    }
    if find_secret(norm["content"]):
        return norm, ("secret-shaped", "content matches a credential pattern")
    return norm, None


# --------------------------------------------------------------------------
# transport: MCP over streamable HTTP (injectable for tests)
# --------------------------------------------------------------------------
class HiveTransport:
    """Interface: ``health() -> bool`` and ``add_memory(entry) -> dict``.

    ``add_memory`` returns the Hive's reply dict or raises TransientError /
    PermanentError.  Implementations must never put the token in a message.
    """

    def health(self) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def add_memory(self, entry: dict) -> dict:  # pragma: no cover - interface
        raise NotImplementedError


class McpHttpTransport(HiveTransport):
    def __init__(self, url: Optional[str] = None, token: Optional[str] = None,
                 timeout: float = 20.0, opener=None):
        self.url = (url or os.environ.get(URL_ENV) or DEFAULT_URL).rstrip("/")
        self._token = token if token is not None else os.environ.get(TOKEN_ENV)
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen
        self._session: Optional[str] = None
        self._rid = 0

    # -- helpers ----------------------------------------------------------
    def _base(self) -> str:
        return re.sub(r"/mcp$", "", self.url)

    def _headers(self, with_session: bool = True) -> dict:
        h = {"Content-Type": "application/json",
             "Accept": "application/json, text/event-stream"}
        if self._token:
            h["Authorization"] = "Bearer " + self._token
        if with_session and self._session:
            h["Mcp-Session-Id"] = self._session
        return h

    def _post(self, payload: dict, expect_reply: bool = True) -> Optional[dict]:
        data = json.dumps(payload).encode()
        req = urllib.request.Request(self.url, data=data, headers=self._headers(), method="POST")
        try:
            with self._open(req, timeout=self.timeout) as resp:
                sid = resp.headers.get("Mcp-Session-Id") if resp.headers else None
                if sid:
                    self._session = sid
                body = resp.read().decode("utf-8", "replace")
                ctype = (resp.headers.get("Content-Type") or "") if resp.headers else ""
        except urllib.error.HTTPError as e:
            code = e.code
            if code in (408, 425, 429) or code >= 500:
                raise TransientError(f"HTTP {code}") from None
            if code in (401, 403):
                raise AuthError(f"HTTP {code}") from None
            if code == 404 and self._session:
                self._session = None            # expired session: re-init on retry
                raise TransientError("HTTP 404 (session expired)") from None
            raise PermanentError(f"HTTP {code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            raise TransientError(redact(f"{type(e).__name__}", self._token)) from None
        if not expect_reply or not body.strip():
            return None
        return self._parse(body, ctype)

    @staticmethod
    def _parse(body: str, ctype: str) -> dict:
        if "text/event-stream" in ctype or body.lstrip().startswith(("event:", "data:")):
            last = None
            for line in body.splitlines():
                if line.startswith("data:"):
                    chunk = line[5:].strip()
                    if chunk:
                        last = chunk
            if last is None:
                raise TransientError("empty event stream")
            body = last
        try:
            return json.loads(body)
        except ValueError:
            raise TransientError("unparseable MCP reply") from None

    def _ensure_session(self) -> None:
        if self._session:
            return
        self._rid += 1
        reply = self._post({
            "jsonrpc": "2.0", "id": self._rid, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "hive-direct-write", "version": "1"}}})
        if not reply or "error" in reply:
            raise PermanentError("MCP initialize refused")
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"},
                   expect_reply=False)

    # -- interface --------------------------------------------------------
    def health(self) -> bool:
        req = urllib.request.Request(self._base() + "/healthz", method="GET")
        try:
            with self._open(req, timeout=min(self.timeout, 5.0)) as resp:
                return 200 <= resp.status < 300
        except Exception:  # noqa: BLE001 - any failure means "not healthy"
            return False

    def add_memory(self, entry: dict) -> dict:
        self._ensure_session()
        args = {k: entry[k] for k in ("content", "agent", "kind", "tier", "importance", "tags") if k in entry}
        if entry.get("team"):
            args["team"] = entry["team"]
        self._rid += 1
        reply = self._post({"jsonrpc": "2.0", "id": self._rid, "method": "tools/call",
                            "params": {"name": "add_memory", "arguments": args}})
        if reply is None:
            raise TransientError("no reply")
        if "error" in reply:
            msg = str((reply["error"] or {}).get("message", ""))
            if "EMBEDDER DOWN" in msg.upper():
                raise TransientError("EMBEDDER DOWN")
            raise PermanentError(redact(msg[:200], self._token))
        result = reply.get("result") or {}
        text = ""
        for part in result.get("content") or []:
            if isinstance(part, dict) and part.get("type") == "text":
                text += part.get("text", "")
        if result.get("isError"):
            if "EMBEDDER DOWN" in text.upper():
                raise TransientError("EMBEDDER DOWN")
            raise PermanentError(redact(text[:200], self._token) or "tool error")
        out = result.get("structuredContent")
        if not isinstance(out, dict):
            try:
                out = json.loads(text)
            except ValueError:
                raise TransientError("unparseable add_memory result") from None
        return out


# --------------------------------------------------------------------------
# the queue / dead-letter store
# --------------------------------------------------------------------------
class Store:
    def __init__(self, queue_dir: str = DEFAULT_QUEUE_DIR, db_path: Optional[str] = None):
        self.queue_dir = queue_dir
        self.db_path = db_path or os.path.join(queue_dir, "queue.db")
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._add_column_if_missing("queue", "team", "TEXT")
        self.conn.commit()

    def _add_column_if_missing(self, table: str, col: str, decl: str) -> None:
        cols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

    def close(self) -> None:
        self.conn.close()

    # -- staging fallback -------------------------------------------------
    def stage(self, entry: dict, clock=time.time) -> tuple[int, bool]:
        """Insert into the legacy queue (+ payload file).  Returns (id, created)."""
        h = content_hash(entry["content"])
        for r in self.conn.execute(
                "SELECT id, content FROM queue WHERE status = ?", (STATUS_QUEUED,)):
            if content_hash(r["content"]) == h:
                return r["id"], False
        rel = os.path.join(FALLBACK_SUBDIR, f"direct-{h[:16]}.json")
        full = os.path.join(self.queue_dir, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        payload = {k: entry.get(k) for k in ("content", "agent", "kind", "tier", "importance", "tags", "team")}
        tmp = full + ".tmp"
        with open(tmp, "w") as fh:
            json.dump([payload], fh)
        os.replace(tmp, full)
        cur = self.conn.execute(
            "INSERT INTO queue (staged_at, payload_file, payload_code, entry_index, content_summary,"
            " content, kind, tier, importance, tags, agent, status, hive_id, imported_at, team)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,?)",
            (now_iso(clock), rel, None, 0, entry["content"][:120], entry["content"],
             entry["kind"], entry["tier"], entry["importance"], json.dumps(entry["tags"]),
             entry["agent"], STATUS_QUEUED, entry.get("team")))
        self.conn.commit()
        return cur.lastrowid, True

    def mark_imported(self, qid: int, hive_id: Optional[int], clock=time.time) -> None:
        # queue rows marked imported need a hive id (hive-queue-audit import-state check);
        # a deduped reply always carries the existing id.
        self.conn.execute("UPDATE queue SET status=?, hive_id=?, imported_at=? WHERE id=?",
                          (STATUS_IMPORTED, hive_id, now_iso(clock), qid))
        self.conn.commit()

    def remove_queued(self, qid: int) -> None:
        self.conn.execute("DELETE FROM queue WHERE id=? AND status=?", (qid, STATUS_QUEUED))
        self.conn.commit()

    def queued(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM queue WHERE status=? ORDER BY id", (STATUS_QUEUED,)))

    # -- dead letter ------------------------------------------------------
    def dead_letter(self, entry: dict, reason: str, detail: str, attempts: int, clock=time.time) -> int:
        content = entry.get("content") if isinstance(entry, dict) else None
        keep = None if reason == "secret-shaped" else content   # never persist credential-shaped text
        tags = entry.get("tags") if isinstance(entry, dict) else None
        cur = self.conn.execute(
            "INSERT INTO dead_letter (ts, content_hash, content, kind, tier, importance, tags, agent, team,"
            " reason, detail, attempts) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (now_iso(clock), content_hash(content or ""), keep,
             _s(entry.get("kind")), _s(entry.get("tier")), _s(entry.get("importance")),
             json.dumps(tags) if isinstance(tags, list) else _s(tags),
             _s(entry.get("agent")), _s(entry.get("team")), reason, detail[:300], attempts))
        self.conn.commit()
        return cur.lastrowid

    def log(self, entry: dict, outcome: str, attempts: int, hive_id=None, detail=None, clock=time.time) -> None:
        self.conn.execute(
            "INSERT INTO direct_writes (ts, content_hash, outcome, attempts, hive_id, detail)"
            " VALUES (?,?,?,?,?,?)",
            (now_iso(clock), content_hash(entry.get("content", "") if isinstance(entry, dict) else ""),
             outcome, attempts, hive_id, (detail or "")[:200] or None))
        self.conn.commit()


def _s(v: Any) -> Optional[str]:
    return None if v is None else str(v)


# --------------------------------------------------------------------------
# the writer
# --------------------------------------------------------------------------
@dataclass
class RetryPolicy:
    max_attempts: int = 4
    base_delay: float = 0.5
    max_delay: float = 8.0
    jitter: float = 0.25               # +/- fraction of the delay

    def delay(self, attempt: int, rng=random.random) -> float:
        d = min(self.max_delay, self.base_delay * (2 ** (attempt - 1)))
        return max(0.0, d * (1 + self.jitter * (2 * rng() - 1)))


@dataclass
class DirectWriter:
    transport: HiveTransport
    store: Store
    policy: RetryPolicy = field(default_factory=RetryPolicy)
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.time
    rng: Callable[[], float] = random.random
    health_ttl: float = 15.0
    _health_at: float = -1e9
    _health_ok: bool = False

    def _healthy(self, force: bool = False) -> bool:
        t = self.clock()
        if not force and t - self._health_at < self.health_ttl:
            return self._health_ok
        self._health_ok = bool(self.transport.health())
        self._health_at = t
        return self._health_ok

    def write(self, entry: dict, *, _queue_id: Optional[int] = None) -> Result:
        norm, bad = validate_entry(entry)
        if bad:
            reason, detail = bad
            dl = self.store.dead_letter(norm if isinstance(norm, dict) else {}, reason, detail, 0, self.clock)
            self.store.log(norm if isinstance(norm, dict) else {}, "dead", 0, detail=reason, clock=self.clock)
            return Result("dead", 0, reason=reason, dead_letter_id=dl)

        if not self._healthy():
            return self._fallback(norm, 0, "hive-unhealthy", _queue_id)

        attempts, last = 0, "unknown"
        while attempts < self.policy.max_attempts:
            attempts += 1
            try:
                reply = self.transport.add_memory(norm)
            except AuthError as e:
                return self._fallback(norm, attempts, f"auth-failed: {e}", _queue_id)
            except PermanentError as e:
                return self._dead(norm, "rejected", str(e), attempts, _queue_id)
            except TransientError as e:
                last = str(e)
                if attempts < self.policy.max_attempts:
                    self.sleep(self.policy.delay(attempts, self.rng))
                    self._health_at = -1e9          # re-probe health before the next try
                continue
            status = (reply or {}).get("status")
            if status in ("saved", "deduped"):
                hid = reply.get("id")
                self.store.log(norm, "written", attempts, hive_id=hid, clock=self.clock)
                if _queue_id is not None:
                    self.store.mark_imported(_queue_id, hid, self.clock)
                return Result("written" if status == "saved" else "deduped", attempts, hive_id=hid)
            # skipped / rejected / anything else: the Hive refused this entry itself
            reason = f"hive-{status or 'no-status'}"
            detail = str((reply or {}).get("reason") or reply)[:200]
            return self._dead(norm, reason, detail, attempts, _queue_id)
        return self._fallback(norm, attempts, f"retries-exhausted: {last}", _queue_id)

    def _dead(self, norm: dict, reason: str, detail: str, attempts: int, queue_id: Optional[int]) -> Result:
        dl = self.store.dead_letter(norm, reason, detail, attempts, self.clock)
        self.store.log(norm, "dead", attempts, detail=reason, clock=self.clock)
        if queue_id is not None:                   # a replayed row the Hive refuses: move it out of the queue
            self.store.remove_queued(queue_id)
        return Result("dead", attempts, reason=reason, dead_letter_id=dl)

    def _fallback(self, norm: dict, attempts: int, why: str, queue_id: Optional[int]) -> Result:
        if queue_id is not None:                   # replaying an already-staged row: leave it queued
            return Result("staged", attempts, reason=why, queue_id=queue_id)
        qid, created = self.store.stage(norm, self.clock)
        self.store.log(norm, "staged", attempts, detail=why, clock=self.clock)
        return Result("staged" if created else "already_staged", attempts, reason=why, queue_id=qid)

    def drain(self, limit: Optional[int] = None) -> dict:
        """Replay queued fallback rows through the direct path.  Stops early
        if the Hive is unhealthy (no point hammering it)."""
        done = failed = 0
        for row in self.store.queued():
            if limit is not None and done + failed >= limit:
                break
            if not self._healthy(force=True):
                return {"drained": done, "still_queued": len(self.store.queued()), "stopped": "hive-unhealthy"}
            entry = {"content": row["content"], "agent": row["agent"], "kind": row["kind"],
                     "tier": row["tier"], "importance": row["importance"],
                     "tags": json.loads(row["tags"] or "[]"), "team": row["team"]}
            res = self.write(entry, _queue_id=row["id"])
            if res.outcome in ("written", "deduped"):
                done += 1
            else:
                failed += 1
        return {"drained": done, "still_queued": len(self.store.queued()), "stopped": None}


# --------------------------------------------------------------------------
# reconciliation (numbers for the morning note)
# --------------------------------------------------------------------------
def reconcile(store: Store, since_hours: float = 24.0, stale_hours: float = 6.0,
              clock: Callable[[], float] = time.time) -> dict:
    c = store.conn
    cutoff = now_iso(lambda: clock() - since_hours * 3600)
    stale_cut = now_iso(lambda: clock() - stale_hours * 3600)
    q = {r["status"]: r["n"] for r in c.execute("SELECT status, COUNT(*) n FROM queue GROUP BY status")}
    w = {r["outcome"]: r["n"] for r in c.execute(
        "SELECT outcome, COUNT(*) n FROM direct_writes WHERE ts >= ? GROUP BY outcome", (cutoff,))}
    dead_open = c.execute("SELECT COUNT(*) FROM dead_letter WHERE resolved=0").fetchone()[0]
    dead_recent = c.execute("SELECT COUNT(*) FROM dead_letter WHERE ts >= ?", (cutoff,)).fetchone()[0]
    stale = c.execute("SELECT COUNT(*) FROM queue WHERE status=? AND staged_at < ?",
                      (STATUS_QUEUED, stale_cut)).fetchone()[0]
    out = {
        "window_hours": since_hours,
        "direct_written": w.get("written", 0),
        "staged": w.get("staged", 0),
        "dead_lettered": w.get("dead", 0),
        "queue_pending": q.get(STATUS_QUEUED, 0),
        "queue_imported": q.get(STATUS_IMPORTED, 0),
        "queue_total": sum(q.values()),
        "dead_letter_open": dead_open,
        "dead_letter_window": dead_recent,
        "stale_pending": stale,
    }
    out["drift"] = bool(out["queue_pending"] or out["dead_letter_open"])
    out["line"] = (
        f"Hive sync ({since_hours:g}h): direct {out['direct_written']} | staged {out['staged']} | "
        f"pending {out['queue_pending']} (stale>{stale_hours:g}h: {stale}) | imported {out['queue_imported']} | "
        f"dead-letter open {dead_open}" + (" | DRIFT" if out["drift"] else " | in sync"))
    return out


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def _load_entries(path: str) -> list[dict]:
    with (sys.stdin if path == "-" else open(path)) as fh:
        obj = json.load(fh)
    return obj if isinstance(obj, list) else [obj]


def main(argv: Optional[list[str]] = None, transport: Optional[HiveTransport] = None, out=None) -> int:
    out = out or sys.stdout
    p = argparse.ArgumentParser(prog="hive_direct_write.py", description=__doc__.split("\n\n")[0])
    p.add_argument("--queue-dir", default=DEFAULT_QUEUE_DIR)
    p.add_argument("--db", default=None, help="queue.db path (default <queue-dir>/queue.db)")
    p.add_argument("--url", default=None, help=f"Hive MCP URL (default ${URL_ENV} or {DEFAULT_URL})")
    p.add_argument("--max-attempts", type=int, default=4)
    sub = p.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write", help="write entries from a JSON file ('-' = stdin)")
    w.add_argument("file")
    d = sub.add_parser("drain", help="replay staged fallback rows through the direct path")
    d.add_argument("--limit", type=int, default=None)
    r = sub.add_parser("reconcile", help="sync counts for the morning note")
    r.add_argument("--hours", type=float, default=24.0)
    r.add_argument("--stale-hours", type=float, default=6.0)
    r.add_argument("--format", choices=("text", "json"), default="text")
    sub.add_parser("health", help="probe the Hive /healthz")
    try:
        args = p.parse_args(argv)
    except SystemExit as e:
        return int(e.code or 2)

    try:
        store = Store(args.queue_dir, args.db)
    except (sqlite3.Error, OSError) as e:
        print(f"cannot open queue DB: {e}", file=sys.stderr)
        return 2
    tr = transport or McpHttpTransport(url=args.url)
    dw = DirectWriter(tr, store, policy=RetryPolicy(max_attempts=max(1, args.max_attempts)))
    try:
        if args.cmd == "health":
            ok = tr.health()
            print("ok" if ok else "degraded", file=out)
            return 0 if ok else 1
        if args.cmd == "write":
            try:
                entries = _load_entries(args.file)
            except (OSError, ValueError) as e:
                print(f"cannot read entries: {e}", file=sys.stderr)
                return 2
            results = [dw.write(e).as_dict() for e in entries]
            print(json.dumps(results), file=out)
            return 0 if all(x["outcome"] in ("written", "deduped") for x in results) else 1
        if args.cmd == "drain":
            res = dw.drain(args.limit)
            print(json.dumps(res), file=out)
            return 0 if res["still_queued"] == 0 else 1
        rec = reconcile(store, args.hours, args.stale_hours)
        print(json.dumps(rec) if args.format == "json" else rec["line"], file=out)
        return 1 if rec["drift"] else 0
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
