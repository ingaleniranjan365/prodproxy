# Security and privacy: what reaches the agent from production

prodproxy reads production so a coding agent can see what really happened. That makes prodproxy the place where
production data could leak into an agent's context, a laptop's disk, or a replica. This page says what prodproxy does
about it, and what it doesn't.

## The rule

Production's raw data stays with prodproxy. The agent gets what it needs to reproduce and fix the bug: timings, rates,
error templates, dependency incidents, sizes, status codes, heap and CPU figures, trace ids. Anything personal or secret
reaches it only as a synthetic stand-in, or not at all.

```
production signals ──► prodproxy (MCP server, the developer's own access)
                         │  privacy layer: classify each field, replace personal values, drop secrets
                         │  optional review: the developer approves or drops each source
                         ▼
                       store, CONTEXT.md, tool answers, replays ──► the agent (sandboxed; can't read the raw files)
```

## The privacy layer (`prodproxy/privacy.py`)

Every finding from production passes through it before it is stored, written into CONTEXT.md or returned by a tool;
`production_logs` answers do too, and so does every file a replay script reads (it gets a synthesized copy under
`.prodproxy/mcp/sanitized/`, so the replica, and what the agent reads from it, never holds a real value).

Each field is classified by its name and its value:

| Class | Examples | What happens |
|---|---|---|
| safe | `latency_ms`, `status`, `http.route`, `heap_used_bytes`, `trace_id`, `service.name` | kept |
| identifier | `user_id`, `enduser.id`, `customer`, `session_id`, long numbers and UUIDs in URL paths | synthetic stand-in, same shape (9 digits stay 9 digits, a UUID stays a UUID) |
| contact | `email`, `phone`, email addresses anywhere in text | `user-1a2b3c4d@example.test`, `+1-555-01..` |
| person | `first_name`, `address`, `dob` | made-up names and values |
| network | `client_ip`, `X-Forwarded-For`, `client.address`, public IPs in text | documentation addresses (198.51.100.x, 203.0.113.x); private and loopback addresses are kept |
| payment | `card_number`, `iban`, Luhn-valid card numbers in text | test card numbers |
| secret | `password`, `Authorization`, `Cookie`, `api_key`, JWTs, bearer tokens, well-known key prefixes | removed (`<secret>`), never synthesized |

Stand-ins are consistent: the same real value always gets the same stand-in, in traces, logs, request logs, the replay
and staging rows. A user in a failing trace is the same (fake) user in the log line and in the replayed request, so
joins and correlations still work. Stand-ins come from a keyed hash; the key is `.prodproxy/privacy.key` (created on
first use, mode 600, git-ignored). Without the key a stand-in can't be traced back, and with a different key (another
project) the stand-ins differ.

The ledger records what was replaced (class, field, count), never values. CONTEXT.md has a Privacy section from it;
the review shows it.

Limits, stated plainly:

- Free text is scanned for shapes (emails, IPs, card numbers, tokens). A person's name inside a sentence can't be found
  that way. List free-text fields that may hold names under `privacy.drop`, or turn on review.
- A field with personal data under an unusual name (`sku_owner`) isn't recognised by name; values in it are still
  scanned. Name it under `privacy.sensitive`.
- Order ids, amounts and other business values are kept: they are usually what the bug turns on. Mark any that are
  sensitive in your domain.

## Settings (answers file)

```yaml
privacy:
  mode: synthesize      # synthesize (default) | mask (replace with <class> tokens) | off (keep values; recorded loudly)
  review: false         # true: the developer approves each source before the agent sees it
  keep: []              # field names to treat as safe
  sensitive: []         # field names to treat as identifiers
  drop: []              # field names to remove entirely
```

A source marked `synthetic: true` holds no production data, such as an otel-attach setup driven by its own load
generator, or staging seeded with made-up data. It passes through unchanged and is never held for review, so
reproducing an issue on purely synthetic data is always allowed.

## The developer's review (`privacy.review: true`)

After collecting (already through the privacy layer), prodproxy shows the developer what the agent would get, per
source: what it holds, how big, which fields were replaced and how often, and examples of stand-ins (never of real
values). The developer ticks the sources the agent may use; the rest are dropped. Every decision goes under Approvals.

The developer answers outside the agent, in one of two places:

- **The MCP client's own form** (MCP elicitation). Claude Code shows it as a dialog during the
  `collect_production_signals` call; the answer goes to prodproxy, not to the agent.
- **A terminal**, where the client has no forms: the agent tells the developer to run `prodproxy review --out
  .prodproxy/mcp`, which shows the same summary and asks source by source. The command refuses to run without a terminal
  (an agent's shell has none), and its decision is signed with the privacy key, so a decision file the agent writes
  itself is rejected, as is one for an earlier collection.

Staging reads under review ask the developer once per read, through the client's form.

## Staging data (`staging_data` tool)

Production signals say what happened; they rarely show what the data looks like, and business logic often turns on it.
A few staging rows next to production's signals often explain the bug. So prodproxy asks for staging explicitly:
`discover_project` asks whether there's a staging database for the service or for the pipeline that feeds it, and
`staging_data` (called with no arguments) tells the agent to ask the developer when none is configured.

```yaml
staging:
  databases:
    - name: orders-staging
      engine: postgres            # postgres or sqlite
      dsn_env: STAGING_ORDERS_DSN # in an environment variable, never in the file
      tables: [orders, order_events]
      row_limit: 200
      synthetic: false            # true if staging holds only made-up data
  pipelines:
    - name: nightly-orders-etl
      kind: airflow
      reads: [orders]
      writes: [orders_daily]
      notes: converts amounts to EUR at the day's first rate
```

Each read is one SELECT, in a read-only transaction with a 5 s statement timeout, capped at `row_limit`, from allowed
tables only; the login is proven read-only first. Rows pass through the privacy layer unless the database is marked
synthetic: staging databases are often copies of production.

## The sandbox (`prodproxy secure`)

prodproxy's MCP server runs outside Claude Code's sandbox, with the developer's access. `prodproxy secure` writes
`.claude/settings.json` so the agent can't go around it:

- Read and Edit deny rules for every raw production file the answers file names, the privacy key, the pending
  collection waiting for review, and the review decision file;
- Bash sandboxing on, with unsandboxed retries off and no silent fallback when the sandbox can't start;
- the same files and the credential variables the answers file names (`token_env`, `password_env`, `dsn_env`...)
  hidden from sandboxed commands;
- the network left to Claude Code's usual rules, so the agent can still reach the internet.

Claude Code's own documentation is clear that its Bash sandbox is not a security boundary on its own. For untrusted
repositories or prompts, run Claude Code itself in a container or VM as well; prodproxy's settings are a second layer,
not the only one.

## What prodproxy never does

- Write to production: every source is read-only, and logins are proven read-only before use (OpenSearch roles,
  database grants, SQLite opened read-only).
- Store credentials: the answers file names environment variables, never their values.
- Show the agent a raw production value, except where the developer set `privacy.mode: off` (recorded in CONTEXT.md).
