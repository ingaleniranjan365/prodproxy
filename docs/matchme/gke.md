# Walkthrough: Match me on GKE

The local stack, moved to a small private GKE cluster (`matchme`, `<your-project>`, us-central1-a). Picture and verification
results: [gke-architecture.html](gke-architecture.html). Everything below runs from `~/portfolio/prodproxy/stack`.

## What changed from the local stack
- **The request path is synchronous.** `POST /match` → gateway → slm-lab `/v2/match`, which asks the model server for
  the score and the explanation *in parallel*. No Kafka hop and no Postgres polling while a visitor waits.
- **Kafka carries only work nobody waits for:**
  - `matchme.interactions` (one event per answered request, kept 7 days):
    - **dataset-sink**: interactions, new JDs to label, questions asked;
    - **shadow-scorer**: the 1.5B candidate head vs the live 0.5B head.
  - `otlp_spans` (kept 24 h): edge Collector → **otel-ingest** (Jaeger + span metrics) and **prodproxy**.
- **Ask me anything** (`POST /ask`):
  - Written and declined answers come back verbatim, with no model.
  - The model answers only what my notes cover.
  - Anything else gets "I haven't written about that yet".
  - It's on in the cluster's copy of the site and off on the public site (`<meta name="ask-mode">`).
- The explain-worker is gone. `apps.sh` (local) runs `sink` and `shadow` instead.

## 1. Bring it up (~3 min; the cluster and images already exist)
```bash
gke/cluster.sh up 2          # CPU pool to 2 spot nodes, deadline in 2 h
gke/deploy.sh                # applies everything, prints the site address (only your IP can open it)
gke/cluster.sh status
```
If your IP changed: `gke/cluster.sh allow-me`.

## 2. Use it
Open the printed address:
- Match me: paste a JD.
- Ask me: type a question in your own words (try one I've written about, one I haven't, and one about an employer's internals).

## 3. Look inside
```bash
gke/cluster.sh ui            # Grafana :3000 (login printed), Jaeger :16686, Prometheus :9090
kubectl -n observability port-forward svc/prodproxy 8088:8080     # prodproxy's own trace store, fed from Kafka
```
In Grafana there are three dashboards:
- **requests end to end**;
- **gateway JVM**;
- **async pipelines**: consumer lag, and shadow agreement between the candidate and the live head.

The async results are in Postgres:
```bash
kubectl -n data exec postgres-0 -- psql -U matchme -d matchme -c "select * from jd_candidates" -c "select * from questions" -c "select * from shadow_results"
```

## 4. Real models (GPU, time-boxed)
```bash
gke/cluster.sh gpu 60        # a spot L4 node for 60 min; traffic moves to the real models once they're loaded (~8 min)
gke/cluster.sh gpu-off       # back to the stub now
```

## 5. Off
```bash
gke/cluster.sh down          # 0 nodes, no load balancer; ~$1.50/month for disks and images remains
```
The `ops/deadline` CronJob does the same at the deadline, laptop on or off. The budget kill switch also zeroes node pools and
deletes load balancers at the $25 soft cap.

## Knobs
| What | Where |
|---|---|
| Rate limits | nginx `limit_req` (`gke/images/site-nginx.conf`); gateway `PER_IP_PER_MIN` |
| Daily caps | `DAILY_CAP_MATCH`, `DAILY_CAP_ASK` (`gke/k8s/30-apps.yaml`) |
| Explanation time budget | `EXPLAIN_BUDGET_S`: past it, the score comes back alone |
| Ask retrieval thresholds | `MIN_SCORE`, `MIN_COVER` in `slm-lab/slm_lab/ask.py` |
| Retention (replay window) | topic configs in the `kafka-topics` Job (`gke/k8s/10-data.yaml`) |
| Network flows | `gke/k8s/40-network-policies.yaml` |

## Checkpoint
- Run 1–3.
- Read [gke-architecture.html](gke-architecture.html).
- Say OK.

The public site is untouched, and Match me and Ask me stay off there.
