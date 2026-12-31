#!/usr/bin/env bash
# The GPU job case on real replicas. The preflight runs the job before its fixes (job-before.sh) and after them
# (job-after.sh), each on a spot copy of the job's machine: the same Deep Learning VM image, an e2-standard-8, no GPU.
# Both start at once; then the judge reads the two reports.
#
#   PF_JOB_BUCKET=<bucket with the job's code.tgz> REPORT_BUCKET=<bucket for the reports> bash examples/gpujob/experiment.sh
#
# Cost: two spot machines for about 10 to 20 minutes each, usually a few cents in all. At most $0.42: the on-demand
# price for 45 minutes each, the most a spot machine can cost, after which Google deletes them. Each replica also
# deletes itself when its report is up. Needs gcloud signed in to the project that owns both buckets.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PP="$(cd "$HERE/../.." && pwd)"
: "${PF_JOB_BUCKET:?set PF_JOB_BUCKET to the bucket that holds the code of the job, gs://BUCKET/live/v2/code.tgz}"
REPORT_BUCKET="${REPORT_BUCKET:-$PF_JOB_BUCKET}"
export PF_JOB_BUCKET

cd "$PP"
uv run prodproxy preflight run "$HERE/before.yaml" "$HERE/after.yaml" --bucket "$REPORT_BUCKET" --yes || true
RUN="$(ls -t "$PP/.prodproxy/preflight" | head -1)"
OUT="$HERE/results/$RUN"
mkdir -p "$OUT/before" "$OUT/after"
for n in before after; do
  gcloud storage cp "gs://$REPORT_BUCKET/preflight/$RUN/job-$n/*" "$OUT/$n/" > /dev/null 2>&1 \
    || echo "no report for job-$n yet: prodproxy preflight report $RUN"
done
python3 "$HERE/judge.py" "$OUT/before/report.json" "$OUT/after/report.json" --out "$OUT/verdict.json"
