import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
sys.path.insert(0, os.path.join(HERE, "..", "..", "hive-queue-audit", "src"))

import hive_direct_write as hdw  # noqa: E402
import hive_queue_audit  # noqa: E402

TOKEN = "tok_" + "Z9" * 12          # synthetic; never a real credential


class FakeTransport(hdw.HiveTransport):
    """Scripted Hive: `script` is a list of replies/exceptions consumed per add_memory call."""

    def __init__(self, script=None, healthy=True):
        self.script = list(script or [])
        self.healthy = healthy
        self.calls = []
        self.health_calls = 0

    def health(self):
        self.health_calls += 1
        return self.healthy

    def add_memory(self, entry):
        self.calls.append(dict(entry))
        step = self.script.pop(0) if self.script else {"status": "saved", "id": 100 + len(self.calls)}
        if isinstance(step, Exception):
            raise step
        return step


def entry(**kw):
    e = {"content": "[team:harbor] [agent:volt] 2026-12-02: direct write test.", "agent": "volt",
         "kind": "note", "tier": "transient", "importance": 0.3, "tags": ["project:test"], "team": "harbor"}
    e.update(kw)
    return e


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = hdw.Store(self.tmp.name)
        self.addCleanup(self.store.close)
        self.sleeps = []
        self.t = [1_000_000.0]

    def writer(self, transport, **kw):
        return hdw.DirectWriter(transport, self.store, sleep=self.sleeps.append,
                                clock=lambda: self.t[0], rng=lambda: 0.5, **kw)

    def count(self, table, where="1=1"):
        return self.store.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0]


class TestValidation(Base):
    def test_bad_tier_is_dead_lettered_and_never_sent(self):
        tr = FakeTransport()
        r = self.writer(tr).write(entry(tier="high"))
        self.assertEqual((r.outcome, r.reason), ("dead", "tier"))
        self.assertEqual(tr.calls, [])
        self.assertEqual(tr.health_calls, 0)
        self.assertEqual(self.count("dead_letter"), 1)
        self.assertEqual(self.count("queue"), 0)

    def test_string_importance_is_dead_lettered(self):
        r = self.writer(FakeTransport()).write(entry(importance="high"))
        self.assertEqual((r.outcome, r.reason), ("dead", "importance"))

    def test_importance_range_empty_content_and_tags(self):
        w = self.writer(FakeTransport())
        self.assertEqual(w.write(entry(importance=1.5)).reason, "importance")
        self.assertEqual(w.write(entry(content="   ")).reason, "content-empty")
        self.assertEqual(w.write(entry(tags="a,b")).reason, "tags")
        self.assertEqual(w.write("not a dict").reason, "bad-entry")

    def test_secret_shaped_is_refused_and_never_persisted(self):
        secret = "api_key=" + "A1b2C3d4" * 3
        tr = FakeTransport()
        r = self.writer(tr).write(entry(content="note " + secret))
        self.assertEqual((r.outcome, r.reason), ("dead", "secret-shaped"))
        self.assertEqual(tr.calls, [])
        row = self.store.conn.execute("SELECT * FROM dead_letter").fetchone()
        self.assertIsNone(row["content"])
        self.assertNotIn(secret, json.dumps(dict(row)))
        self.assertEqual(self.count("queue"), 0)
        for line in self.store.conn.iterdump():       # nothing anywhere in the DB
            self.assertNotIn(secret, line)

    def test_defaults_fill_in(self):
        tr = FakeTransport()
        self.writer(tr).write({"content": "hello"})
        sent = tr.calls[0]
        self.assertEqual((sent["agent"], sent["kind"], sent["tier"], sent["importance"]),
                         ("fleet", "note", "transient", 0.5))


class TestDirectPath(Base):
    def test_success_first_try_no_staging(self):
        tr = FakeTransport([{"status": "saved", "id": 2782}])
        r = self.writer(tr).write(entry())
        self.assertEqual((r.outcome, r.attempts, r.hive_id), ("written", 1, 2782))
        self.assertEqual(self.sleeps, [])
        self.assertEqual(self.count("queue"), 0)
        self.assertEqual(self.count("direct_writes", "outcome='written'"), 1)

    def test_transient_then_success_retries_with_backoff(self):
        tr = FakeTransport([hdw.TransientError("HTTP 503"), hdw.TransientError("EMBEDDER DOWN"),
                            {"status": "saved", "id": 7}])
        r = self.writer(tr).write(entry())
        self.assertEqual((r.outcome, r.attempts, r.hive_id), ("written", 3, 7))
        self.assertEqual(self.sleeps, [0.5, 1.0])               # exponential, jitter centred (rng=0.5)
        self.assertEqual(self.count("queue"), 0)

    def test_backoff_is_capped(self):
        p = hdw.RetryPolicy(max_attempts=10, base_delay=1.0, max_delay=4.0, jitter=0.0)
        self.assertEqual([p.delay(i) for i in (1, 2, 3, 4, 5)], [1.0, 2.0, 4.0, 4.0, 4.0])

    def test_retries_exhausted_stages_as_fallback(self):
        tr = FakeTransport([hdw.TransientError("timeout")] * 4)
        r = self.writer(tr, policy=hdw.RetryPolicy(max_attempts=4)).write(entry())
        self.assertEqual((r.outcome, r.attempts), ("staged", 4))
        self.assertIn("retries-exhausted", r.reason)
        self.assertEqual(len(tr.calls), 4)
        self.assertEqual(len(self.sleeps), 3)                    # no sleep after the last attempt
        self.assertEqual(self.count("queue", "status='queued'"), 1)
        self.assertEqual(self.count("dead_letter"), 0)

    def test_unhealthy_hive_skips_retries_and_stages(self):
        tr = FakeTransport(healthy=False)
        r = self.writer(tr).write(entry())
        self.assertEqual((r.outcome, r.attempts), ("staged", 0))
        self.assertEqual(tr.calls, [])
        self.assertEqual(self.sleeps, [])

    def test_health_is_cached_within_ttl_then_reprobed(self):
        tr = FakeTransport()
        w = self.writer(tr)
        w.write(entry(content="one"))
        w.write(entry(content="two"))
        self.assertEqual(tr.health_calls, 1)
        self.t[0] += 60
        w.write(entry(content="three"))
        self.assertEqual(tr.health_calls, 2)

    def test_permanent_error_dead_letters_without_retry(self):
        tr = FakeTransport([hdw.PermanentError("HTTP 422")])
        r = self.writer(tr).write(entry())
        self.assertEqual((r.outcome, r.reason, r.attempts), ("dead", "rejected", 1))
        self.assertEqual(self.sleeps, [])
        self.assertEqual(self.count("queue"), 0)

    def test_auth_failure_stages_never_dead_letters(self):
        tr = FakeTransport([hdw.AuthError("HTTP 401")])
        r = self.writer(tr).write(entry())
        self.assertEqual(r.outcome, "staged")
        self.assertIn("auth-failed", r.reason)
        self.assertEqual(len(tr.calls), 1)
        self.assertEqual(self.count("dead_letter"), 0)

    def test_hive_skipped_or_rejected_reply_is_dead_letter(self):
        r = self.writer(FakeTransport([{"status": "skipped", "reason": "secret_detected"}])).write(entry())
        self.assertEqual((r.outcome, r.reason), ("dead", "hive-skipped"))
        r = self.writer(FakeTransport([{"status": "rejected", "reason": "invalid_signature"}])).write(entry(content="two"))
        self.assertEqual((r.outcome, r.reason), ("dead", "hive-rejected"))

    def test_deduped_reply_counts_as_written(self):
        r = self.writer(FakeTransport([{"status": "deduped", "id": 55, "match": "exact"}])).write(entry())
        self.assertEqual((r.outcome, r.hive_id), ("deduped", 55))
        self.assertEqual(self.count("queue"), 0)

    def test_retry_after_ambiguous_timeout_cannot_duplicate(self):
        # timeout, then the Hive answers "deduped": same content, one logical write
        tr = FakeTransport([hdw.TransientError("timeout"), {"status": "deduped", "id": 9, "match": "exact"}])
        r = self.writer(tr).write(entry())
        self.assertEqual((r.outcome, r.attempts, r.hive_id), ("deduped", 2, 9))
        self.assertEqual(tr.calls[0]["content"], tr.calls[1]["content"])

    def test_staging_is_idempotent_on_normalized_content(self):
        w = self.writer(FakeTransport(healthy=False))
        a = w.write(entry(content="Same   memory"))
        b = w.write(entry(content="same memory"))
        self.assertEqual((a.outcome, b.outcome), ("staged", "already_staged"))
        self.assertEqual(a.queue_id, b.queue_id)
        self.assertEqual(self.count("queue"), 1)


class TestDrainAndReconcile(Base):
    def test_drain_replays_queue_through_direct_path(self):
        w = self.writer(FakeTransport(healthy=False))
        w.write(entry(content="one"))
        w.write(entry(content="two"))
        tr = FakeTransport([{"status": "saved", "id": 11}, {"status": "deduped", "id": 12}])
        res = self.writer(tr).drain()
        self.assertEqual((res["drained"], res["still_queued"]), (2, 0))
        rows = self.store.conn.execute("SELECT status, hive_id, imported_at FROM queue ORDER BY id").fetchall()
        self.assertEqual([(r[0], r[1]) for r in rows], [("imported", 11), ("imported", 12)])
        self.assertTrue(all(r[2] for r in rows))

    def test_drain_stops_when_hive_unhealthy(self):
        self.writer(FakeTransport(healthy=False)).write(entry(content="one"))
        tr = FakeTransport(healthy=False)
        res = self.writer(tr).drain()
        self.assertEqual((res["drained"], res["still_queued"], res["stopped"]), (0, 1, "hive-unhealthy"))
        self.assertEqual(tr.calls, [])

    def test_drain_failed_replay_stays_queued(self):
        self.writer(FakeTransport(healthy=False)).write(entry(content="one"))
        tr = FakeTransport([hdw.TransientError("x")] * 4)
        res = self.writer(tr).drain()
        self.assertEqual((res["drained"], res["still_queued"]), (0, 1))
        self.assertEqual(self.count("queue", "status='queued'"), 1)

    def test_drain_moves_hive_refused_row_to_dead_letter(self):
        self.writer(FakeTransport(healthy=False)).write(entry(content="one"))
        tr = FakeTransport([{"status": "rejected", "reason": "invalid_signature"}])
        res = self.writer(tr).drain()
        self.assertEqual(res["still_queued"], 0)
        self.assertEqual(self.count("dead_letter"), 1)
        self.assertEqual(self.count("queue"), 0)

    def test_reconcile_reports_numbers_and_drift(self):
        w = self.writer(FakeTransport())
        w.write(entry(content="a"))
        w.write(entry(content="b"))
        w.write(entry(content="c", tier="nope"))
        w2 = self.writer(FakeTransport(healthy=False))
        w2.write(entry(content="d"))
        rec = hdw.reconcile(self.store, clock=lambda: self.t[0])
        self.assertEqual((rec["direct_written"], rec["staged"], rec["dead_lettered"]), (2, 1, 1))
        self.assertEqual((rec["queue_pending"], rec["queue_imported"], rec["dead_letter_open"]), (1, 0, 1))
        self.assertTrue(rec["drift"])
        self.assertIn("direct 2 | staged 1 | pending 1", rec["line"])
        self.assertIn("DRIFT", rec["line"])
        # drain, then only the dead-letter remains
        self.writer(FakeTransport()).drain()
        rec = hdw.reconcile(self.store, clock=lambda: self.t[0])
        self.assertEqual((rec["queue_pending"], rec["queue_imported"]), (0, 1))

    def test_reconcile_clean_is_in_sync_and_flags_stale(self):
        self.writer(FakeTransport()).write(entry())
        rec = hdw.reconcile(self.store, clock=lambda: self.t[0])
        self.assertFalse(rec["drift"])
        self.assertIn("in sync", rec["line"])
        self.writer(FakeTransport(healthy=False)).write(entry(content="stuck"))
        rec = hdw.reconcile(self.store, stale_hours=6, clock=lambda: self.t[0] + 7 * 3600)
        self.assertEqual(rec["stale_pending"], 1)

    def test_fallback_rows_pass_hive_queue_audit(self):
        w = self.writer(FakeTransport(healthy=False))
        w.write(entry(content="one"))
        w.write(entry(content="two", tier="project", importance=0.8, tags=["a", "b"]))
        findings, stats = hive_queue_audit.audit(self.store.db_path, payload_dir=self.tmp.name)
        fails = [f.as_dict() for f in findings if f.level == "FAIL"]
        self.assertEqual(fails, [])
        self.assertEqual(stats["rows"], 2)
        # and after a drain the imported rows still pass the import-state check
        self.writer(FakeTransport()).drain()
        findings, _ = hive_queue_audit.audit(self.store.db_path, payload_dir=self.tmp.name)
        self.assertEqual([f for f in findings if f.level == "FAIL"], [])


# --------------------------------------------------------------------------
# real HTTP: MCP streamable-HTTP flow against a local fake Hive
# --------------------------------------------------------------------------
class FakeHive:
    def __init__(self, token, sse=False, fail_first=0, embedder_down=False, healthy=True):
        self.token, self.sse, self.fail_first = token, sse, fail_first
        self.embedder_down, self.healthy = embedder_down, healthy
        self.requests, self.adds = [], []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # silence
                pass

            def _send(self, code, body, ctype="application/json", extra=None):
                data = body if isinstance(body, bytes) else body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                outer.requests.append(("GET", self.path, self.headers.get("Authorization")))
                if self.path == "/healthz":
                    self._send(200 if outer.healthy else 503, "ok" if outer.healthy else "degraded", "text/plain")
                else:
                    self._send(404, "")

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                msg = json.loads(self.rfile.read(n) or b"{}")
                outer.requests.append(("POST", msg.get("method"), self.headers.get("Authorization")))
                if self.headers.get("Authorization") != "Bearer " + outer.token:
                    return self._send(401, "{}")
                m = msg.get("method")
                if m == "initialize":
                    return self._reply(msg, {"protocolVersion": "2025-03-26", "capabilities": {}},
                                       {"Mcp-Session-Id": "sess-1"})
                if m == "notifications/initialized":
                    return self._send(202, "")
                if m == "tools/call":
                    if self.headers.get("Mcp-Session-Id") != "sess-1":
                        return self._send(404, "{}")
                    if outer.fail_first > 0:
                        outer.fail_first -= 1
                        return self._send(503, "{}")
                    if outer.embedder_down:
                        return self._reply(msg, {"isError": True, "content": [
                            {"type": "text", "text": "EMBEDDER DOWN — cannot store memory."}]})
                    args = msg["params"]["arguments"]
                    outer.adds.append(args)
                    res = {"status": "saved", "id": 4000 + len(outer.adds)}
                    return self._reply(msg, {"content": [{"type": "text", "text": json.dumps(res)}],
                                             "structuredContent": res, "isError": False})
                self._send(400, "{}")

            def _reply(self, msg, result, extra=None):
                body = json.dumps({"jsonrpc": "2.0", "id": msg.get("id"), "result": result})
                if outer.sse:
                    return self._send(200, f"event: message\ndata: {body}\n\n", "text/event-stream", extra)
                self._send(200, body, "application/json", extra)

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}/mcp"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class TestMcpHttp(Base):
    def hive(self, **kw):
        h = FakeHive(TOKEN, **kw)
        self.addCleanup(h.close)
        return h

    def test_full_flow_json_and_sse(self):
        for sse in (False, True):
            h = self.hive(sse=sse)
            tr = hdw.McpHttpTransport(url=h.url, token=TOKEN, timeout=5)
            self.assertTrue(tr.health())
            r = self.writer(tr).write(entry(content=f"flow sse={sse}"))
            self.assertEqual(r.outcome, "written", r)
            self.assertEqual(h.adds[0]["tier"], "transient")
            self.assertEqual(h.adds[0]["team"], "harbor")
            self.assertIn("initialize", [x[1] for x in h.requests])

    def test_transient_503_is_retried_over_real_http(self):
        h = self.hive(fail_first=2)
        r = self.writer(hdw.McpHttpTransport(url=h.url, token=TOKEN, timeout=5)).write(entry())
        self.assertEqual((r.outcome, r.attempts), ("written", 3))

    def test_embedder_down_retries_then_stages(self):
        h = self.hive(embedder_down=True)
        r = self.writer(hdw.McpHttpTransport(url=h.url, token=TOKEN, timeout=5),
                        policy=hdw.RetryPolicy(max_attempts=3)).write(entry())
        self.assertEqual((r.outcome, r.attempts), ("staged", 3))
        self.assertIn("EMBEDDER DOWN", r.reason)

    def test_bad_token_stages_and_never_leaks_token(self):
        h = self.hive()
        tr = hdw.McpHttpTransport(url=h.url, token="wrong-" + TOKEN, timeout=5)
        r = self.writer(tr).write(entry())
        self.assertEqual(r.outcome, "staged")
        self.assertIn("auth-failed", r.reason)
        blob = json.dumps(r.as_dict()) + "\n".join(self.store.conn.iterdump())
        self.assertNotIn("wrong-" + TOKEN, blob)
        self.assertNotIn(TOKEN, blob)

    def test_unhealthy_over_http_stages_without_posting(self):
        h = self.hive(healthy=False)
        r = self.writer(hdw.McpHttpTransport(url=h.url, token=TOKEN, timeout=5)).write(entry())
        self.assertEqual(r.outcome, "staged")
        self.assertEqual([x for x in h.requests if x[0] == "POST"], [])

    def test_connection_refused_is_transient(self):
        h = FakeHive(TOKEN)
        url = h.url
        h.close()
        tr = hdw.McpHttpTransport(url=url, token=TOKEN, timeout=2)
        self.assertFalse(tr.health())
        with self.assertRaises(hdw.TransientError):
            tr.add_memory(hdw.validate_entry(entry())[0])

    def test_redact_strips_bearer_and_token(self):
        self.assertNotIn(TOKEN, hdw.redact("boom " + TOKEN, TOKEN))
        self.assertNotIn("abc123", hdw.redact("Authorization: Bearer abc123", None))


class TestCli(Base):
    def run_cli(self, argv, transport):
        out = io.StringIO()
        rc = hdw.main(["--queue-dir", self.tmp.name] + argv, transport=transport, out=out)
        return rc, out.getvalue().strip()

    def test_write_drain_reconcile_cycle(self):
        f = os.path.join(self.tmp.name, "in.json")
        with open(f, "w") as fh:
            json.dump([entry(content="cli one"), entry(content="cli two")], fh)
        rc, out = self.run_cli(["write", f], FakeTransport(healthy=False))
        self.assertEqual(rc, 1)
        self.assertEqual([x["outcome"] for x in json.loads(out)], ["staged", "staged"])
        rc, out = self.run_cli(["reconcile"], FakeTransport())
        self.assertEqual(rc, 1)
        self.assertIn("pending 2", out)
        rc, out = self.run_cli(["drain"], FakeTransport())
        self.assertEqual((rc, json.loads(out)["drained"]), (0, 2))
        rc, out = self.run_cli(["reconcile", "--format", "json"], FakeTransport())
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["queue_imported"], 2)

    def test_health_command_and_bad_file(self):
        rc, out = self.run_cli(["health"], FakeTransport(healthy=True))
        self.assertEqual((rc, out), (0, "ok"))
        rc, out = self.run_cli(["health"], FakeTransport(healthy=False))
        self.assertEqual((rc, out), (1, "degraded"))
        rc, _ = self.run_cli(["write", "/nonexistent.json"], FakeTransport())
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
