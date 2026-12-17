# Real outages, rebuilt as bugs in the Astronomy Shop

To test whether prodproxy helps, the bugs should look like real production failures, not puzzles. This is a short
list of public postmortems of software outages, and how each failure can be planted in the forked Astronomy Shop
(`ingaleniranjan365/opentelemetry-demo`). Hardware and network failures are out of scope.

What makes a bug a good test:
- The trigger is outside the code (data, configuration or traffic that only production has), or the cause sits in one
  service while the symptom shows in another.
- A plausible wrong fix exists (raise a timeout, add a retry).
- The failure reproduces under production-shaped load.

| Outage | What failed | In the shop | Status |
|---|---|---|---|
| [Cloudflare, 2 Jul 2019](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/) and [Stack Overflow, 20 Jul 2016](https://adtmag.com/Blogs/Dev-Watch/2016/07/stack-overflow-crash.aspx) | A backtracking regular expression burned CPU on inputs it had never seen in tests. | **`payment-redos`**: payment checks typed card numbers with a backtracking regex. One stored customer card (a pasted duplicate ending in an invisible character) takes seconds to check, and Node's single thread stalls every other charge meanwhile. Symptom: slow checkouts and payment errors for everyone. | Built (fork branch `prodproxy-demo-payment`) |
| [Cloudflare, 18 Nov 2025](https://blog.cloudflare.com/18-november-2025-outage/) | A permissions change made a query return duplicate rows, a generated feature file doubled in size, and the proxy crashed on a hard-coded size limit. | A generated rules file (shipping or tax rules served through flagd) gains duplicates from an upstream export; the service that loads it has a fixed capacity and fails closed. The obvious fix raises the limit; the real one dedupes at the source and fails open. | Planned |
| [Google Cloud, 12 Jun 2025](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW) | A policy record with blank fields hit an unguarded code path, crash-looped Service Control everywhere, and restarts without randomized backoff overloaded a dependency. | A catalog record with a blank field (a new product with no price) crashes checkout only when someone orders it. Clients restart and retry without jitter, so recovery overloads product-catalog. | Planned |
| [AWS DynamoDB, 20 Sep 2015](https://www.datacenterknowledge.com/archives/2015/09/24/heres-what-caused-sundays-amazon-cloud-outage) | Metadata responses had grown close to a timeout. A brief network blip made servers retry together, and the retries kept the service overloaded after the blip ended. | A client timeout in deployment config sits just above a dependency's normal latency at peak; it retries immediately with no backoff. A short slowdown tips it into a retry storm that outlasts the slowdown. The wrong fix raises the timeout or adds retries. | Planned |
| [Facebook, 23 Sep 2010](https://engineering.fb.com/2010/09/23/uncategorized/more-details-on-today-s-outage/) | Clients treated a valid configuration value as invalid, deleted it from cache and re-read the database, a feedback loop that kept the database down. | The cart service treats a value it can't parse as cache corruption, evicts it from Valkey and reloads from the store, so a bad value written once loops every client into the store. | Planned |
| [GitLab, 27 Jul 2021](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/5238) | A refactor's caching clobbered the dynamically sized database pool back to the default of 5, saturating it. | A service's connection pool size comes from config, but a refactor reads it before the config loads and falls back to a small default; it saturates only under concurrent load. | Planned |
| [AWS us-east-1, 19–20 Oct 2025](https://aws.amazon.com/message/101925/) | A race between two copies of DNS automation let a cleanup delete the active plan, emptying the endpoint's DNS record. | A race between two instances of a background job (a delayed worker applies a stale plan, a cleanup deletes the live one). Possible, but hard to make reproducible on a laptop. | Later |
| CrowdStrike, 19 Jul 2024 | A content update crashed a kernel driver. | Out of scope: kernel and host level. | Out |

## How a bug is set up

Each bug is a branch in the fork plus a spec in `examples/otel-demo/experiment/bugs/<bug>.env`:
- the branch the shop runs, and the services to rebuild;
- the prodproxy answers file for the service that holds the cause;
- the grader mode;
- a named ticket and a symptoms-only ticket.

`run.sh` switches the shop to the branch and lets production traffic run on it. Then it works in a copy of the shop
with no git history, so an agent can't read the bug's commit.
