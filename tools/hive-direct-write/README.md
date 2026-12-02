# hive-direct-write

Health-checked **direct write path** into the Hive (Quantum Memory) with
automatic retry, a **failure-only staging fallback**, a **dead-letter**
table and a **reconciliation** report. TRK-0749 (idea: Cooper; approved by
Scotty in main chat, Nov 28 2026). Related: TRK-0600 (the broken import
consumer that created the staging queue).

Stdlib-only Python 3.10+. Experimental: not wired into any agent, cron or
service yet; nothing is deployed by this tool's presence.

## Flow

```
write(entry)
  validate  -- memory_add_memory contract; credential-shaped -> dead letter, never sent
  /healthz  -- down -> stage immediately (no retry storm); result cached 15 s
  add_memory (MCP streamable HTTP), up to 4 attempts, exp. backoff 0.5s..8s +/-25% jitter
     transient: connection, timeout, HTTP 408/425/429/5xx, "EMBEDDER DOWN", expired session
     auth:      HTTP 401/403 -> stage (the entry is fine; the credential is not), no retry
     permanent: other 4xx, Hive replies skipped/rejected -> dead letter, no retry
  retries exhausted -> stage in queue.db (legacy schema + payload file)
drain       -- replay staged rows through the same direct path when the Hive is healthy
reconcile   -- numbers for the morning note
```

`add_memory` folds an exact repeat into the existing row (`seen_count` bump),
so a retry after an ambiguous timeout cannot create a duplicate.

## Staging fallback = the legacy queue

Fallback rows go into `~/workspace/hive-queue/queue.db` (`queue` table, same
columns `hive-queue-audit` requires, plus a nullable `team`) with
`payload_file = direct-fallback/direct-<hash>.json`, so
`hive-queue-audit --payload-dir ~/workspace/hive-queue` is CLEAN on them and
the existing import path still works. Staging dedupes on normalized content.
New tables in the same DB: `dead_letter` (credential-shaped content is never
stored, only its hash) and `direct_writes` (outcome log feeding reconcile).

## Usage

```sh
export QUANTUM_MEMORY_MCP_TOKEN=...      # from the box secret / .env, never on a command line
export HIVE_MCP_URL=http://127.0.0.1:8083/mcp   # default

python3 src/hive_direct_write.py health
python3 src/hive_direct_write.py write entries.json     # file or '-' ; object or list of objects
python3 src/hive_direct_write.py drain [--limit N]
python3 src/hive_direct_write.py reconcile [--hours 24] [--stale-hours 6] [--format json]
```

Entry fields: `content` (required), `agent`, `kind`, `tier`
(`transient|project|durable`), `importance` (number 0..1), `tags` (list),
`team`.

Reconcile prints one line for the morning note, e.g.
`Hive sync (24h): direct 12 | staged 1 (pending 1, stale>6h: 0) | imported 40 | dead-letter open 0 | DRIFT`
Exit codes: `0` in sync / written, `1` staged/dead-lettered/drift,
`2` could not run.

## Security

The token comes only from `QUANTUM_MEMORY_MCP_TOKEN`; it is never logged,
never in exception text (`redact()`), never written to the DB.

## Tests

```sh
python3 -m unittest discover -s tests -v    # 33 tests
```

Covers validation, backoff schedule + cap, retry-then-success, exhaustion ->
staging, unhealthy short-circuit, health cache, permanent vs auth vs
transient classification, idempotent staging and retry, drain, reconcile
numbers, `hive-queue-audit` compatibility, and the real MCP-over-HTTP flow
(JSON and SSE replies, 503 retry, embedder-down, bad token, no token leak)
against a local fake Hive.

## Not done (needs Scotty/Cooper)

- Not run against the live Hive (:8083 on Tritium); no real writes were made.
- Not scheduled: the nightly `reconcile` -> morning-note step and replacing
  callers of the staging queue are deployment steps (Cooper/Scotty).
- Tags/`team` signature rules are enforced by the Hive; this tool passes them through.
