#!/usr/bin/env bash
# Render gke/k8s/*.yaml with this project's values and apply them, in dependency order. Idempotent.
#
#   gke/deploy.sh            apply everything (images: the tags in gke/.tag.cpu and gke/.tag.gpu)
#   gke/deploy.sh render     print the rendered manifests (nothing applied)
set -euo pipefail
export PATH="$HOME/google-cloud-sdk/bin:$PATH"
HERE=$(cd "$(dirname "$0")" && pwd)
export PROJECT=${PROJECT:?set PROJECT to your GCP project id} REGION=${REGION:-us-central1} ZONE=${ZONE:-us-central1-a} CLUSTER=${CLUSTER:-matchme}
export REG=$REGION-docker.pkg.dev/$PROJECT/matchme HUB=$REGION-docker.pkg.dev/$PROJECT/dockerhub
export TAG_CPU=$(cat "$HERE/.tag.cpu") TAG_GPU=$(cat "$HERE/.tag.gpu" 2>/dev/null || echo none)
export MY_IP=${MY_IP:-$(curl -s https://api.ipify.org)}
export CFG_HASH=$(cat "$HERE"/k8s/*.yaml | shasum | cut -c1-10)   # config changes roll the pods that mount it

render() {  # substitute ${VARS}; expand YAML aliases across documents (kubectl parses each document on its own)
  python3 - "$@" <<'PY'
import os, re, sys
for path in sys.argv[1:]:
    text = re.sub(r"\$\{(\w+)\}", lambda m: os.environ.get(m.group(1), m.group(0)), open(path).read())
    anchors = dict(re.findall(r"&(\w+) (\{[^\n]*\})", text))
    text = re.sub(r"&(\w+) (\{)", r"\2", text)
    text = re.sub(r"(- )\*(\w+)\s*$", lambda m: m.group(1) + anchors[m.group(2)], text, flags=re.M)
    sys.stdout.write(text.rstrip() + "\n---\n")
PY
}

if [ "${1:-}" = render ]; then render "$HERE"/k8s/*.yaml; exit 0; fi

gcloud container clusters get-credentials "$CLUSTER" --zone "$ZONE" --project "$PROJECT" >/dev/null 2>&1
echo "images: cpu $TAG_CPU, gpu $TAG_GPU; site allowed from $MY_IP"
render "$HERE/k8s/00-base.yaml" | kubectl apply -f - >/dev/null
# dashboards as code: the local stack's JSON (dashboards.py), minus the laptop one
DASH=()
for f in "$HERE"/../config/grafana/dashboards/*.json; do [[ "$f" == *laptop* ]] || DASH+=("--from-file=$f"); done
kubectl -n observability create configmap grafana-dashboards --dry-run=client -o yaml "${DASH[@]}" | kubectl apply -f - >/dev/null
for f in 10-data 40-network-policies 20-observability 30-apps 50-ops; do
  render "$HERE/k8s/$f.yaml" | kubectl apply -f - | grep -v unchanged || true
done
kubectl -n ops get configmap deadlines >/dev/null 2>&1 || \
  kubectl -n ops create configmap deadlines --from-literal=cluster_end=$(( $(date +%s) + 7200 )) --from-literal=gpu_end=0 >/dev/null
echo "waiting for rollouts..."
kubectl -n data rollout status statefulset/postgres --timeout=5m
kubectl -n data rollout status statefulset/kafka --timeout=5m
for d in otel-edge otel-ingest jaeger prometheus grafana prodproxy; do kubectl -n observability rollout status deploy/$d --timeout=5m; done
for d in slm-server-stub slm-lab gateway dataset-sink shadow-scorer edge; do kubectl -n matchme rollout status deploy/$d --timeout=6m; done
for _ in $(seq 1 60); do
  IP=$(kubectl -n matchme get service edge -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null); [ -n "$IP" ] && break; sleep 5
done
echo "site: http://${IP:-<pending>}   (only from $MY_IP)"
