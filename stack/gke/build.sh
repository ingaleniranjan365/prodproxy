#!/usr/bin/env bash
# Build the images in Cloud Build (no Docker on the laptop) and push them to Artifact Registry.
#
#   gke/build.sh            the CPU images: gateway, slm-lab, site, prodproxy   (~5 min, parallel)
#   gke/build.sh gpu        the GPU model server (pytorch + both base models baked in; ~20 min, ~8 GB)
#   gke/build.sh all
#
# Only what each image needs is staged and uploaded: never slm-lab/.env, labels, drafts or the raw JD folders.
# (The stub replays recorded outputs for the 20 test JDs, so data/dataset/layered_test.jsonl goes in; the registry is private.)
# The tag is written to gke/.tag; deploy.sh uses it.
set -euo pipefail
export PATH="$HOME/google-cloud-sdk/bin:$PATH"
HERE=$(cd "$(dirname "$0")" && pwd)
PROJECT=${PROJECT:?set PROJECT to your GCP project id}; REGION=${REGION:-us-central1}
LAB=${SLM_LAB_DIR:-$HOME/portfolio/slm-lab}; SITE=${SITE_DIR:-$HOME/portfolio/website}; PP=${PRODPROXY_DIR:-$HOME/portfolio/prodproxy}
REG=$REGION-docker.pkg.dev/$PROJECT/matchme
TAG=${TAG:-$(date +%Y%m%d-%H%M)}
WHAT=${1:-cpu}
B=$(mktemp -d); trap 'rm -rf "$B"' EXIT
GEN=runs/run-20261121-1721/out/Qwen2.5-0.5B; HEADS=runs/run-20261121-1807/out

stage_lab() {  # $1 = dest, $2 = "gpu" to include the trained adapters and heads
  mkdir -p "$1/data/dataset" "$1/$GEN" "$1/train"
  (cd "$LAB" && cp -R pyproject.toml uv.lock README.md slm_lab profile serve "$1/")
  find "$1" -name __pycache__ -prune -exec rm -rf {} +
  cp "$LAB/data/dataset/layered_test.jsonl" "$1/data/dataset/"
  cp "$LAB/$GEN/eval.json" "$1/$GEN/"
  if [ "${2:-}" = gpu ]; then
    cp "$LAB/train/train_layered.py" "$LAB/train/train_scorehead.py" "$1/train/"
    cp -R "$LAB/$GEN/adapter" "$1/$GEN/"
    for h in head-q05 head-q15; do mkdir -p "$1/$HEADS/$h"; cp -R "$LAB/$HEADS/$h"/{eval.json,head.pt,adapter} "$1/$HEADS/$h/"; done
  fi
}

steps=""
add() {  # add <image> <context dir>
  steps="$steps
  - id: $1
    name: gcr.io/cloud-builders/docker
    waitFor: ['-']
    args: ['build', '-t', '$REG/$1:$TAG', '-t', '$REG/$1:latest', '$2']"
  imgs="${imgs:-}
  - $REG/$1:$TAG
  - $REG/$1:latest"
}

if [ "$WHAT" = cpu ] || [ "$WHAT" = all ]; then
  # gateway
  mkdir -p "$B/gateway"; (cd "$LAB/gateway" && cp -R pom.xml src otel-agent.properties "$B/gateway/")
  cp "$HERE/images/gateway.Dockerfile" "$B/gateway/Dockerfile"; cp "$HERE/images/gateway-entrypoint.sh" "$B/gateway/entrypoint.sh"
  add match-gateway gateway
  # slm-lab (API, consumers, stub SLM server)
  stage_lab "$B/slm-lab"; cp "$HERE/images/slm-lab.Dockerfile" "$B/slm-lab/Dockerfile"
  add slm-lab slm-lab
  # site: Match me and Ask me on, pointed at /api on the same origin
  mkdir -p "$B/site/site"; (cd "$SITE" && cp index.html posts.js resume.pdf og.png "$B/site/site/")
  sed -i '' -e 's#<meta name="match-mode" content="off">#<meta name="match-mode" content="api">#' \
            -e 's#<meta name="ask-mode" content="off">#<meta name="ask-mode" content="api">#' \
            -e 's#<meta name="slm-api" content="[^"]*">#<meta name="slm-api" content="/api">#' "$B/site/site/index.html"
  grep -q '<meta name="ask-mode" content="api">' "$B/site/site/index.html" || { echo "site: ask-mode meta not found"; exit 1; }
  cp "$HERE/images/site.Dockerfile" "$B/site/Dockerfile"; cp "$HERE/images/site-nginx.conf" "$B/site/nginx.conf"
  add site site
  # prodproxy
  mkdir -p "$B/prodproxy"; (cd "$PP" && cp -R pyproject.toml uv.lock README.md prodproxy "$B/prodproxy/")
  find "$B/prodproxy" -name __pycache__ -prune -exec rm -rf {} +
  cp "$HERE/images/prodproxy.Dockerfile" "$B/prodproxy/Dockerfile"
  add prodproxy prodproxy
fi
if [ "$WHAT" = gpu ] || [ "$WHAT" = all ]; then
  stage_lab "$B/slm-server-gpu" gpu; cp "$HERE/images/slm-server-gpu.Dockerfile" "$B/slm-server-gpu/Dockerfile"
  add slm-server-gpu slm-server-gpu
  MACHINE="options: {machineType: E2_HIGHCPU_8, diskSizeGb: 120}"
fi

cat > "$B/cloudbuild.yaml" <<EOF
steps:$steps
images:$imgs
timeout: 3600s
${MACHINE:-}
EOF
echo "staged $(du -sh "$B" | cut -f1) for: $(grep -c 'id:' "$B/cloudbuild.yaml") image(s), tag $TAG"
gcloud builds submit "$B" --project "$PROJECT" --region "$REGION" --config "$B/cloudbuild.yaml" --suppress-logs
echo "$TAG" > "$HERE/.tag.$WHAT"
echo "built $WHAT: $TAG"
