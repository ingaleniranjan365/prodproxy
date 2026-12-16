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
git clone https://github.com/open-telemetry/opentelemetry-demo
cd opentelemetry-demo && git checkout f9caaafac03460fa1b046223bfdd4496c0944774   # the commit the bug patch is made against
```

## 2. Plant the bug ("production" now has it)

```bash
git apply ../prodproxy/examples/otel-demo/bugs/payment-pending.patch
```

The patch adds Amazon-style "payment pending" orders to checkout, with a flaw in the retry job. What the flaw is, is the
agent's job to find; `examples/otel-demo/bugs/README.md` describes it if you want the answer first.

Two laptop adjustments:

```bash
# checkout built from source needs more than the demo's 20 MB
sed -i.bak '/^  checkout:/,/^  [a-z]/{s/memory: 20M/memory: 80M/;s/GOMEMLIMIT=16MiB/GOMEMLIMIT=64MiB/;}' compose.yaml
# rootless Podman: the collector can't read the Docker socket
sed -i.bak 's/docker_stats, //' src/otel-collector/otelcol-config.yml src/otel-collector/otelcol-config-full.yml
```

## 3. Start the shop (minimal mode) and build checkout with the bug

```bash
C="podman compose --env-file .env --env-file .env.override -f compose.yaml -f compose.observability.yaml -f compose.extras.yaml"
$C up -d --no-build
$C build checkout && $C build frontend          # one at a time: `up --build` rebuilds the whole shop
$C up -d --no-deps --no-build checkout frontend
```

(In zsh, `$C` doesn't split into words: write the command out, or run `setopt sh_word_split` first.)

Open http://localhost:8080 for the shop, /jaeger/ui for traces, /loadgen/ for the shoppers and /feature/ for the flags.
Set the load generator to 15 users.

## 4. Cause the incident

In http://localhost:8080/feature/, switch `paymentUnreachable` **on** for about a minute, then **off**.

That is a short payment-gateway outage. Watch checkout in Jaeger: orders go "payment pending" and checkouts stall for
about 8 seconds, and they keep stalling after the gateway is back. The outage is now in production's traces.

Start step 5 within about 30 minutes: the demo's Jaeger keeps only the newest 25,000 traces in memory.

## 5. Hand the ticket to a coding agent

```bash
cd ../prodproxy && uv sync
claude    # once: sign in with /login, then /exit
bash examples/otel-demo/agent-run.sh            # Claude Code, headless, prodproxy over MCP, logged
tail -f .prodproxy/agent/agent-run.log
```

The agent gets only the ticket ("checkout hangs and orders show payment pending after a payment outage") and these tools:
prodproxy's MCP tools, reading and editing the shop's code, `git diff` and `git status`. Expect about 20 minutes.

To drive it yourself instead, connect prodproxy to your agent ([MCP.md](MCP.md)), open `opentelemetry-demo` and give it
the same ticket, with the answers file `examples/otel-demo/checkout.answers.yaml`.

## 6. What you should see

- **Reproduced:** the replica's "before" replay stalls at about 8 s (p95), with production's outage replayed in front of
  payment. The harness log shows the outage switching on and off.
- **Root cause, from the replica's traces:** the pending-payment retry job holds every payment-gateway slot for its whole
  batch, so new checkouts wait the full 8 s for a slot and go pending without reaching the gateway.
- **Proven fix:** after the agent's change, the same outage and load give p95 under a second.

Our run, for comparison, is in [OTEL_DEMO_CHECKOUT.md](OTEL_DEMO_CHECKOUT.md) (milestone 3): p95 8,034 ms before,
478 ms after.

## Reset

```bash
cd ~/prodproxy-demo/opentelemetry-demo
git checkout -- src/checkout pb src/frontend    # drop the agent's fix (and the bug)
git apply ../prodproxy/examples/otel-demo/bugs/payment-pending.patch   # plant the bug again
$C down                                          # or stop the shop
```
