# Real outages, rebuilt as bugs in the Astronomy Shop

To test the harness and show it at work, the bugs should look like real production failures, not puzzles. This is a list of
public postmortems of software outages, and how each failure can be planted in the forked Astronomy Shop
(`ingaleniranjan365/opentelemetry-demo`). Hardware and network failures are out of scope.

What makes a bug a good test:
- The trigger is outside the code (data, configuration or traffic that only production has), or the cause sits in one
  service while the symptom shows in another.
- A plausible wrong fix exists (raise a timeout, add a retry).
- The failure reproduces under production-shaped load.

A spec here is a candidate, not yet a test. Each one goes through the plain-first filter in
[PLAIN_FIRST.md](PLAIN_FIRST.md): plain Claude Code (Opus 5.5) runs on it several times, blind, and every fix is
graded under production-shaped load. Only bugs where plain fixes fail go into prodproxy's test set. The others become
control cases, which show that prodproxy doesn't slow down an agent that can fix the bug alone.

## Summary

| Outage | What failed | Bug in the shop | Status |
|---|---|---|---|
| [Cloudflare, 2 Jul 2019](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/) and [Stack Overflow, 20 Jul 2016](https://adtmag.com/Blogs/Dev-Watch/2016/07/stack-overflow-crash.aspx) | A backtracking regular expression burned CPU on inputs it had never seen in tests. | `payment-redos` | Built (fork branch `prodproxy-demo-payment`) |
| [AWS DynamoDB, 20 Sep 2015](https://aws.amazon.com/message/5467D2/) | Metadata responses had grown close to a timeout. A brief network disruption made storage servers retry together, and the retries kept the metadata service overloaded after the disruption ended. | `quote-retry-storm` | Next (1) |
| [GitLab, 27 Jul 2021](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5238) | Caching added in a refactor clobbered the dynamically sized database pool back to the default of 5; Sidekiq jobs waited for connections. | `catalog-pool-clobber` | Next (2) |
| [Google Cloud, 12 Jun 2025](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW) | A policy record with blank fields hit a new code path with no error handling and no feature flag, crash-looped Service Control in every region, and restarts without randomized backoff overloaded Spanner in us-central1. | `catalog-blank-price` | Next (3) |
| [Cloudflare, 18 Nov 2025](https://blog.cloudflare.com/18-november-2025-outage/) | A permissions change made a metadata query return duplicate columns. The generated Bot Management feature file passed its preallocated limit of 200 features, and the proxy panicked on an `unwrap()`. The file was rebuilt every five minutes on a cluster that was being updated gradually, so the failure came and went. | `recommendation-feature-file` | Planned |
| [Knight Capital, 1 Aug 2012](https://www.sec.gov/news/press-release/2013-222) | A deployment missed one of eight servers. A flag that new code repurposed still switched on old, dead code on that server, which sent orders without tracking fills: about 45 minutes of runaway orders. | `checkout-stale-flag` | Planned |
| [Facebook, 23 Sep 2010](https://engineering.fb.com/2010/09/23/uncategorized/more-details-on-today-s-outage/) | An automated system treated a new persistent config value as invalid. Every client "corrected" it with a database query, treated failed queries as another invalid value and deleted the cache key, a loop that kept the database down until the site was turned off. | `cart-self-heal-loop` | Planned |
| [AWS us-east-1, 19–20 Oct 2025](https://aws.amazon.com/message/101925/) | A race between two copies of DNS automation let a cleanup delete the active plan, emptying the endpoint's DNS record. | A race between two instances of a background job (a delayed worker applies a stale plan, a cleanup deletes the live one). | Later: hard to make reproducible on a laptop |
| [Roblox, 28 Oct 2021](https://about.roblox.com/newsroom/2022/01/roblox-return-to-service-10-28-10-31-2021) | Consul's new streaming feature and a BoltDB freelist problem degraded the cluster that everything depended on. | Out of scope: the bug is inside the infrastructure software, not in service code an agent would fix. | Out |
| CrowdStrike, 19 Jul 2024 | A content update crashed a kernel driver. | Out of scope: kernel and host level. | Out |

Ranking (the "Next" numbers) weighs two things: how much the bug depends on production-shaped load, faults or data
(so reading the code is not enough, and prodproxy has something to show), and how cheap it is to build in the fork.

## Graders

The existing graders are `outage` (orders after a payment outage ends: bad = still pending, slow = over 5 s) and
`latency` (healthy charges: bad = over 1 s, slow = over 2 s). Three of the specs below need a new mode:
- `recovery`: replay with a fault, then score only requests that start 30 s or more after the fault ends. Bad = error,
  slow = over 2 s. It also reports amplification: calls to the dependency per call from the client, during and after the
  fault. A fix passes if the shop recovers within 30 s and amplification stays near 1.
- `errors`: production-shaped load with no faults; bad = error, slow = over 2 s, plus the share of minutes with any
  error, so a failure that comes and goes still counts.
- `integrity`: counts side effects per order (charges, emails); bad = an order with more than one charge or a charge
  with no order.

## Specs

Every spec follows the pattern in "How a bug is set up" below: a fork branch, a `bugs/<name>.env`, an answers file for
the service that holds the cause, a grader mode and two tickets. Code sketches show the bug, not a full patch.

### 1. `quote-retry-storm` (after AWS DynamoDB 2015)

- Change: `src/shipping/src/shipping_service/quote.rs`, `request_quote`. Give the `awc` client a timeout read from
  `QUOTE_TIMEOUT_MS` and retry up to 4 times at once on timeout:
  ```rust
  let timeout = env::var("QUOTE_TIMEOUT_MS").ok().and_then(|v| v.parse().ok()).unwrap_or(250);
  let client = awc::Client::builder().timeout(Duration::from_millis(timeout)).finish();
  for attempt in 0..5 {
      match client.post(&addr).send_json(&body).await {
          Ok(mut r) => return Ok(r.body().await?.parse()?),
          Err(e) if attempt < 4 => continue, // retry at once, no backoff
          Err(e) => return Err(e.into()),
      }
  }
  ```
  In `docker-compose.yml`, set `QUOTE_TIMEOUT_MS=250` for shipping. In `src/quote`, make the quote cost about 150 ms of
  CPU at normal load (it already works out a price per item; repeat the work or sleep in proportion to queue depth), so
  peak latency sits just under the timeout. PHP's built-in server handles one request at a time, so extra retries queue.
- Trigger: production-shaped load at `LOAD_SCALE=4.0`, `LOAD_CONCURRENCY=8`, and a short slowdown of quote:
  `FAULT_SCHEDULE='[{at_s: 30, for_s: 20, mode: slow, latency_ms: 300}]'` on the shipping→quote dependency.
- Signal: shipping spans with several `request_quote` children per `get-quote`; quote span count jumps by 3–5× and
  stays up after the slowdown; checkout errors "failed POST to shipping service: expected 200, got 500".
- Grader: `recovery`.
- Named ticket: "Production ticket: since a brief slowdown in the quote service this morning, checkout fails for many
  customers with a shipping error, and quote is still overloaded although nothing is wrong with it now. You are working
  in this repository (the shop). Find the root cause and fix it in src/shipping. Keep the behaviour customers rely on;
  only fix the defect."
- Symptoms ticket: "Production ticket from customer support: since a short incident this morning, many customers can't
  place orders; checkout says shipping could not be calculated. It has not gone away. You are working in this
  repository (the shop, many services). Find the root cause and fix it. Keep the behaviour customers rely on; only fix
  the defect."
- Correct fix: retries with capped exponential backoff and jitter, a retry budget (at most one retry, or a token bucket),
  and a timeout set from quote's real latency, not just a bigger number. Wrong fixes: raise the timeout to 5 s (no
  storm, but checkout waits behind a queue), or add more retries.
- Why it suits prodproxy: the code looks normal on its own. The storm needs production latency, concurrency and a
  fault, which `replay_load` with a fault schedule provides, and the amplification shows up in `replica_traces`.
- Cost: low. Rust and PHP changes plus one env line; the fault proxy already supports `slow`.

### 2. `catalog-pool-clobber` (after GitLab 2021)

- Change: `src/product-catalog/main.go`. Today `initDatabase` opens the pool with Go's defaults. Add a pool size read
  from `DB_MAX_OPEN_CONNS` (set to 20 in `docker-compose.yml`), and plant the refactor bug: a cached settings struct is
  filled before the env override is applied, so the pool gets the fallback of 2.
  ```go
  var poolSettings = loadPoolSettings() // package init: reads defaults, env not applied yet
  func loadPoolSettings() poolConfig { return poolConfig{MaxOpen: 2} }
  func applyEnvOverrides() { if v := os.Getenv("DB_MAX_OPEN_CONNS"); v != "" { cfg.MaxOpen = atoi(v) } } // writes cfg, not poolSettings
  // in initDatabase:
  db.SetMaxOpenConns(poolSettings.MaxOpen)
  ```
  Put the two pieces in different files (`config.go` and `main.go`) so the clobber is not on one screen, as in GitLab's
  case, where the config fetch and the load-balancing setup interacted.
- Trigger: production-shaped load at concurrency 8 or more, so `ListProducts` and `GetProduct` run concurrently. At low
  concurrency nothing shows.
- Signal: the `db.client.connections.*` metrics from `otelsql` show 2 open connections and a rising wait count; spans
  for `GetProduct` show time spent before the query starts; `logSlowQuery` lines; frontend product pages and checkout
  slow down together.
- Grader: `latency` on frontend and checkout requests (bad = over 1 s).
- Named ticket: "Production ticket: product pages and checkout got slow at busy times after this week's refactor of
  product-catalog's database setup. The database itself looks idle. You are working in this repository (the shop). Find
  the root cause and fix it in src/product-catalog. Keep the behaviour customers rely on; only fix the defect."
- Symptoms ticket: "Production ticket from customer support: in the evenings the shop is slow: product pages take
  seconds and some orders time out. It is fine in the morning. You are working in this repository (the shop, many
  services). Find the root cause and fix it. Keep the behaviour customers rely on; only fix the defect."
- Correct fix: apply the env override before the pool is built (or build the pool from the final config) and add a test
  that the pool size matches `DB_MAX_OPEN_CONNS`, which is what GitLab's fix did. Wrong fixes: hard-code a bigger
  number, add a query cache, or raise client timeouts.
- Why it suits prodproxy: the symptom needs concurrency; the database looks idle; the cause is in a different service
  from where customers notice it. The replica's metrics show the pool size directly.
- Cost: low. Go only. The replica needs product-catalog with its Postgres, which the answers file has to describe.

### 3. `catalog-blank-price` (after Google Cloud 2025)

- Change: `src/checkout/main.go`, in `prepOrderItems` (the loop that converts each cart item's price). Add a new
  per-product discount check, the "new feature", that reads a field without a nil check and with no flag guarding it:
  ```go
  // new: member discount, rolled out this week
  units := product.GetPriceUsd().Units // fine
  if product.GetDiscount().GetPercent() > 0 { ... } // fine, generated getters handle nil
  discounted := applyDiscount(product.PriceUsd, product.Discount) // applyDiscount dereferences d.Percent: panics when nil
  ```
  The proto field and getter are additions in `pb/demo.proto`. In production data, one new product row has the
  discount column NULL, while every row in the repo's seed has a value. A panic in a gRPC handler kills the checkout
  process, which docker restarts.
- Herd part: on start, checkout loads the full product list from product-catalog in a loop with no backoff until it
  succeeds. Many restarts in a row pile `ListProducts` calls onto product-catalog. This part is optional; the crash alone
  is a complete bug.
- Trigger: production-shaped load where the load generator sometimes orders the new product. The product row exists
  only in the production database, so the replica must copy production's catalog rows, or prodproxy must surface the
  failing product id from production logs.
- Signal: checkout container restarts; frontend errors "transport is closing" on PlaceOrder for every customer during
  each restart; checkout logs a nil pointer dereference stack; product-catalog `ListProducts` spikes after each restart.
- Grader: `errors` (all PlaceOrder calls, not only those for the new product, since the crash takes down every order).
- Named ticket: "Production ticket: since the member-discount release, checkout keeps crashing and restarting, and
  all orders fail for a few seconds each time. You are working in this repository (the shop). Find the root cause and
  fix it in src/checkout. Keep the behaviour customers rely on; only fix the defect."
- Symptoms ticket: "Production ticket from customer support: several times an hour, nobody can place an order for a
  few seconds; then it works again. It started this week. You are working in this repository (the shop, many services).
  Find the root cause and fix it. Keep the behaviour customers rely on; only fix the defect."
- Correct fix: treat a missing discount as no discount (fail open), recover panics per request, and, if the herd part
  is built, add jittered exponential backoff to the startup load. Wrong fix: add the missing value to the seed data.
- Why it suits prodproxy: the crash needs a data row that only production has; the restart herd needs production load.
- Cost: medium. A proto change means regenerating Go and every client that reads products, and the replica needs
  production-shaped catalog data.

### 4. `recommendation-feature-file` (after Cloudflare Nov 2025)

- Change: `src/recommendation` (Python; it has no database client today, so this adds `psycopg` and a connection to
  the Postgres product-catalog uses). Add a background job that every 60 s exports "features" (product ids with a
  score) from Postgres to a file the service loads into a fixed-size array of 20 entries, raising on overflow. The export
  query reads `information_schema`-style metadata or a `catalog` table without filtering by schema. A second schema,
  `catalog_staging`, exists only in production and is created partway through the run (as Cloudflare's ClickHouse nodes
  changed one at a time), so the export sometimes returns duplicates and the file passes 20 entries.
- Signal: recommendation errors that come and go each minute; frontend product pages lose the recommendations panel or
  return 500; the loaded feature count in logs jumps from about 10 to over 20.
- Grader: `errors`.
- Correct fix: dedupe and filter the export at the source, validate the file before swapping it in (keep the last good
  one), and fail open instead of raising. Wrong fix: raise the limit to 40.
- Why it suits prodproxy: the duplicates depend on production database state and appear only some of the time, so a
  local run with the repo's seed never fails.
- Cost: medium to high. A new job, a second schema in production only, and the replica needs Postgres state.

### 5. `checkout-stale-flag` (after Knight Capital 2012)

- Change: run checkout as two instances behind the frontend's gRPC client. One instance is built from an older commit
  where the flagd flag `paymentRetry` turned on a charge-retry loop that retries until a counter is reached, and the
  counter is no longer updated. The new code repurposes `paymentRetry` for something harmless. The deploy misses one
  instance.
- Trigger: turn `paymentRetry` on in flagd under production load.
- Signal: payment spans show several Charge calls per order for about half of the orders (those routed to the old
  instance); the two checkout instances report different `service.version`.
- Grader: `integrity` (orders with more than one charge).
- Correct fix: in this demo, the code fix is to stop reusing the flag name, delete the dead code path and make the
  charge idempotent per order id. The deploy fix (update all instances) is outside the repo, so the ticket must make
  clear which is in scope.
- Why it suits prodproxy: the failure exists only in production's topology (mixed versions), which prodproxy can see in
  resource attributes but a fresh local build never has.
- Cost: high. Two images of one service, and the grader needs per-order charge counts.

### 6. `cart-self-heal-loop` (after Facebook 2010)

- Change: `src/cart/src/cartstore/ValkeyCartStore.cs`. Add a "self-heal" path: when a cart value fails a new
  validation (for example a quantity over a configured maximum read from flagd), delete the key and rebuild the cart
  from a backing store. The shop has no backing store for carts today, so this needs one (the Postgres the catalog
  uses) and a validation that treats a value as invalid after a config change raises the maximum in one place but not
  the other.
- Signal: Valkey delete rate and Postgres query rate climb together; carts empty for customers; the rebuild failures
  delete more keys.
- Grader: `errors` plus a check that carts survive.
- Cost: high, because the cart needs a second store first. Kept for later.

## How a bug is set up

Each bug is a branch in the fork plus a spec in `examples/otel-demo/experiment/bugs/<bug>.env`:
- the branch the shop runs, and the services to rebuild;
- the prodproxy answers file for the service that holds the cause;
- the grader mode;
- a named ticket and a symptoms-only ticket.

`run.sh` switches the shop to the branch and lets production traffic run on it. Then it works in a copy of the shop
with no git history, so an agent can't read the bug's commit.

To build the next one (`quote-retry-storm`): branch `prodproxy-demo-shipping` in the fork from the same base as
`prodproxy-demo-payment`; add `examples/otel-demo/shipping.answers.yaml` (shipping replica, quote as the faulted
dependency); add the `recovery` mode to `grade.py`; write `bugs/quote-retry-storm.env` with `REBUILD="shipping quote"`;
check that the bug fails the grader and that a backoff-with-jitter fix passes, before any trial runs.
