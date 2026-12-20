# Run the demo yourself

A coding agent gets a production ticket and prodproxy. It reproduces the bug in a replica, finds the root cause, fixes it
and replays the same incident to prove the fix. This page is the whole recipe. A person can follow it, and so can an AI
coding agent: hand it this file.

What you need: a laptop with 16 GB of memory, [Podman](https://podman.io) (or Docker) with Compose,
[uv](https://docs.astral.sh/uv/), git, and Claude Code (or another MCP-capable coding agent). About an hour, most of it builds.

## 1. Get both repositories side by side

```bash
mkdir -p ~/prodproxy-demo && cd ~/prodproxy-demo
git clone https://github.com/ingaleniranjan365/prodproxy
git clone -b prodproxy-demo https://github.com/ingaleniranjan365/opentelemetry-demo
```

The `prodproxy-demo` branch of the shop is "production" for this demo. On top of the upstream commit
`f9caaaf` it has three commits:

- **Laptop adjustments:** checkout gets 80 MB, since built from source it needs more than the demo's 20 MB, and the
  collector drops its Docker-socket receiver, which rootless Podman can't serve.
- **Amazon-style "payment pending" orders in checkout**, with a flaw in the retry job. Finding the flaw is the
  agent's job; `examples/otel-demo/bugs/README.md` in prodproxy describes it if you want the answer first.
- **OpenSearch with its security plugin on**, so logs need a login, as in a real production setup. The collector and
  Grafana sign in as admin; prodproxy gets its own read-only login in step 4.

<details><summary>Prefer the upstream shop? Apply the same changes yourself</summary>

```bash
git clone https://github.com/open-telemetry/opentelemetry-demo && cd opentelemetry-demo
git checkout f9caaafac03460fa1b046223bfdd4496c0944774
git apply ../prodproxy/examples/otel-demo/bugs/payment-pending.patch
sed -i.bak '/^  checkout:/,/^  [a-z]/{s/memory: 20M/memory: 80M/;s/GOMEMLIMIT=16MiB/GOMEMLIMIT=64MiB/;}' compose.yaml
sed -i.bak 's/receivers: \[docker_stats, /receivers: [/' src/otel-collector/otelcol-config.yml src/otel-collector/otelcol-config-full.yml
git fetch https://github.com/ingaleniranjan365/opentelemetry-demo prodproxy-demo && git cherry-pick d0a62a7 31226ec   # OpenSearch security
```
</details>

## 2. Start the shop (minimal mode) and build checkout with the bug

```bash
C="podman compose --env-file .env --env-file .env.override -f compose.yaml -f compose.observability.yaml -f compose.extras.yaml"
cd opentelemetry-demo
$C up -d --no-build
$C build checkout && $C build frontend          # one at a time: `up --build` rebuilds the whole shop
$C up -d --no-deps --no-build checkout frontend
```

(In zsh, `$C` doesn't split into words: write the command out, or run `setopt sh_word_split` first.)

Open http://localhost:8080 for the shop, /jaeger/ui for traces, /loadgen/ for the shoppers and /feature/ for the flags.
Set the load generator to 15 users.

## 3. Cause the incident

In http://localhost:8080/feature/, switch `paymentUnreachable` **on** for about a minute, then **off**.

That is a short payment-gateway outage. Watch checkout in Jaeger: orders go "payment pending" and checkouts stall for
about 8 seconds, and they keep stalling after the gateway is back. The outage is now in production's traces.

Start step 4 within about 30 minutes: the demo's Jaeger keeps only the newest 25,000 traces in memory.

## 4. Hand the ticket to a coding agent

```bash
cd ../prodproxy && uv sync
export PRODPROXY_LOGS_PASSWORD="$(openssl rand -base64 24)"   # prodproxy's own login to the shop's logs; keep this shell
bash examples/otel-demo/opensearch-readonly.sh                    # creates it, then checks: a search works, a delete is refused
claude    # once: sign in with /login, then /exit
bash examples/otel-demo/agent-run.sh            # Claude Code, headless, prodproxy over MCP, logged
tail -f .prodproxy/agent/agent-run.log
```

The agent gets only the ticket ("checkout hangs and orders show payment pending after a payment outage") and these tools:
prodproxy's MCP tools, reading and editing the shop's code, `git diff` and `git status`. Expect about 20 minutes.
The demo goes straight to prodproxy (`PRODPROXY_PLAIN_FIRST=advise`). On your own bugs, the agent first asks whether
to go ahead with prodproxy or try a normal fix: see [PLAIN_FIRST.md](PLAIN_FIRST.md).

To drive it yourself instead, connect prodproxy to your agent ([MCP.md](MCP.md)), open `opentelemetry-demo` and give it
the same ticket, with the answers file `examples/otel-demo/checkout.answers.yaml`. Set `PRODPROXY_PLAIN_FIRST=advise`
in the server's environment, or the agent will first ask you whether to go ahead with prodproxy.

## 5. What you should see

- **Reproduced:** the replica's "before" replay stalls at about 8 s (p95), with production's outage replayed in front of
  payment. The harness log shows the outage switching on and off.
- **Production logs:** CONTEXT.md lists checkout's log lines around the outage. The "Payment gateway busy after ~8000
  ms … payment pending" line rose during the outage and stayed high after payment came back, and prodproxy flags that
  as the service not recovering on its own. The login is shown as read-only verified.
- **Root cause, from the replica's traces:** the pending-payment retry job holds every payment-gateway slot for its whole
  batch, so new checkouts wait the full 8 s for a slot and go pending without reaching the gateway.
- **Proven fix:** after the agent's change, the same outage and load give p95 under a second, and the replica's
  "payment pending" lines drop away in the "after" replay.

Our run, for comparison, is in [OTEL_DEMO_CHECKOUT.md](OTEL_DEMO_CHECKOUT.md) (milestone 3): p95 8,034 ms before,
478 ms after.

## Reset

```bash
cd ~/prodproxy-demo/opentelemetry-demo
git checkout -- .                               # drop the agent's fix: the bug is back, ready for another run
$C down                                          # or stop the shop
```
