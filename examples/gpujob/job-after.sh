#!/bin/bash
# Runs on the rented machine from start to end, without anybody watching. Google deletes the machine at the end of the time box,
# whatever happens here. Every step leaves its result in the bucket, so a second try skips what's done.
exec > /var/log/job.log 2>&1
set -uxo pipefail
meta() { curl -sf -H Metadata-Flavor:Google "http://metadata.google.internal/computeMetadata/v1/instance/$1"; }
OUT=gs://$(meta attributes/bucket)/live/$(meta attributes/version); END=$(meta attributes/end)
BASE=$(meta attributes/base || true); BASE=${BASE:-Qwen/Qwen2.5-1.5B-Instruct}  # the model it starts from
RESERVE=$(meta attributes/reserve || true); RESERVE=${RESERVE:-1500}           # seconds kept at the end for the file, the test and the stored answers
ROOM=$(meta attributes/room || true); ROOM=${ROOM:-4000}                       # tokens of examples behind one copy of the rules: less for a bigger model
export HOME=/root HF_HOME=/opt/hf PATH=/root/.local/bin:$PATH
mkdir -p /opt/job/live/run && cd /opt/job
say() { echo "$(date +%T) $*" | tee -a said.txt; gcloud storage cp -q said.txt "$OUT/said.txt"; }
left() { echo $(( END - $(date +%s) )); }
SAVE=/opt/job/live/run/ckpt.pt  # how far the training got; a new machine carries on from it if Google takes this one back
( while sleep 30; do
    gcloud storage cp -q /var/log/job.log "$OUT/job.log"
    if [ "$SAVE" -nt /opt/job/sent ]; then touch -r "$SAVE" /opt/job/sending && gcloud storage cp -q "$SAVE" "$OUT/ckpt.pt" && mv /opt/job/sending /opt/job/sent; fi
  done ) &
leave() {
  gcloud storage cp /var/log/job.log "$OUT/job.log"
  gcloud compute instances delete "$(meta name)" --zone "$(basename "$(meta zone)")" --quiet || shutdown -h now
}
trap leave EXIT

say "starting with $BASE, $(( $(left) / 60 )) minutes left"
gcloud storage cp "$OUT/code.tgz" . && tar xzf code.tgz || { say "no code"; exit; }
curl -LsSf https://astral.sh/uv/install.sh | sh
uv venv -q --python 3.12 /opt/train && uv pip install -q --python /opt/train/bin/python torch transformers peft accelerate bitsandbytes httpx pyyaml gguf sentencepiece cmake ninja || { say "install failed"; exit; }
until nvidia-smi; do sleep 5; done

# llama.cpp for this GPU, built on the side while the GPU trains, so that the test and the stored answers don't run on the processor.
# The image has a C compiler but no C++ one, so g++ comes first. When the model is made already (a second try), the build gets every core
# No web UI: the server runs with --no-webui, and its download from Hugging Face failed the build once (assets missing)
git clone -q --depth 1 --branch b12389 https://github.com/ggml-org/llama.cpp /opt/llama.cpp
J=2; gcloud storage ls "$OUT/model.gguf" > /dev/null 2>&1 && J=$(nproc)
( export PATH=/usr/local/cuda/bin:/opt/train/bin:$PATH DEBIAN_FRONTEND=noninteractive
  for _ in 1 2 3 4; do apt-get -o DPkg::Lock::Timeout=600 -q update && break; sleep 15; done
  apt-get -o DPkg::Lock::Timeout=600 -yq install g++-12 || apt-get -o DPkg::Lock::Timeout=600 -yq install g++
  CXX=$(command -v g++-12 || command -v g++); export CXX CUDAHOSTCXX=$CXX   # nvcc compiles the host side with it too, so it's named for both
  nice cmake -S /opt/llama.cpp -B /opt/llama.cpp/build -G Ninja -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=89 -DCMAKE_CUDA_HOST_COMPILER="$CXX" \
    -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_USE_PREBUILT_UI=OFF \
  && nice cmake --build /opt/llama.cpp/build --target llama-server -j "$J" ) > /var/log/build.log 2>&1 &
BUILD=$!
cd live

# 1. The examples, made by an open model on this machine
if ! gcloud storage cp "$OUT/train.jsonl" "$OUT/picks.jsonl" run/; then
  uv venv -q --python 3.12 /opt/teacher && uv pip install -q --python /opt/teacher/bin/python vllm || { say "install failed"; exit; }
  /opt/teacher/bin/vllm serve openai/gpt-oss-20b --port 8000 --max-model-len 16384 --gpu-memory-utilization 0.92 --enable-prefix-caching > /var/log/teacher.log 2>&1 &
  TEACHER=$!
  for _ in $(seq 180); do curl -sf http://127.0.0.1:8000/health && break; kill -0 $TEACHER || break; sleep 5; done
  curl -sf http://127.0.0.1:8000/health || { tail -50 /var/log/teacher.log; say "the teacher didn't start"; exit; }
  say "the teacher is ready"
  /opt/train/bin/python train/data.py --out run --jds ../jds --picks ../picks.jsonl || { say "no examples"; exit; }
  kill $TEACHER; wait $TEACHER
  gcloud storage cp run/train.jsonl run/picks.jsonl "$OUT/"
fi
say "$(wc -l < run/train.jsonl) examples, $(wc -l < run/picks.jsonl) picks, $(( $(left) / 60 )) minutes left"

# 2. The training. It stops RESERVE seconds before the end, whatever is left. expandable_segments keeps the GPU's free memory in one piece
if ! gcloud storage cp "$OUT/model.gguf" run/; then
  if gcloud storage cp "$OUT/ckpt.pt" run/; then
    touch -r "$SAVE" /opt/job/sent
    say "found the last machine's save, so the training carries on from it"
  fi
  PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True /opt/train/bin/python train/train.py --base "$BASE" --data run --out run --room "$ROOM" --until $(( END - RESERVE )) 2>&1 \
    | tee run/train.log || { say "training failed: $(tail -1 run/train.log | cut -c1-200)"; exit; }
  gcloud storage cp -r run/adapter run/log.json "$OUT/"
  say "trained, $(( $(left) / 60 )) minutes left"
  /opt/train/bin/python /opt/llama.cpp/convert_hf_to_gguf.py run/merged --outtype q8_0 --outfile run/model.gguf || { say "converting failed"; exit; }
  gcloud storage cp run/model.gguf "$OUT/"
  rm -rf run/merged
fi

# 3. The test, with the file that the stored answers come from. Only on the GPU: on the processor a 7B model needs longer than the test
#    allows (v2's first try timed out while it read the rules). A failed step ends the job, so the machine is deleted at once
if ! wait $BUILD || [ ! -x /opt/llama.cpp/build/bin/llama-server ]; then
  tail -40 /var/log/build.log; gcloud storage cp /var/log/build.log "$OUT/build.log"
  WHY=$(grep -m1 -E 'fatal|error:|^E: |No CMAKE' /var/log/build.log || grep -m1 Error /var/log/build.log)
  say "the llama.cpp build failed: $(echo "$WHY" | cut -c1-150) (all of it in build.log)"; exit
fi
export LLAMA=/opt/llama.cpp/build/bin GPU_LAYERS=99 MODEL=run/model.gguf PYTHON=/opt/train/bin/python SMALL_WAIT=600 SMALL_VERSION=$(meta attributes/version)
{ ./small.sh prepare && ./small.sh && $PYTHON evals/run.py small; } 2>&1 | tee run/test.log \
  || { say "the test failed: $(grep -v '^+' run/test.log | tail -1 | cut -c1-150)"; exit; }
gcloud storage cp data/eval-small.json "$OUT/"
gcloud storage cp "$(dirname "$OUT")/live.json" run/old.json
say "test: $($PYTHON evals/gate.py data/eval-small.json run/old.json 2>&1 | tr '\n' ' ')"

# 4. The stored answers: the questions that visitors ask most, answered here once, so that nobody waits for the small model on the website
$PYTHON canned.py small 2>&1 | tee run/canned.log && gcloud storage cp data/canned-small.json "$OUT/" \
  || { say "the stored answers failed: $(grep -v '^+' run/canned.log | tail -1 | cut -c1-150)"; exit; }
say "stored answers: $($PYTHON canned.py --count data/canned-small.json)"
say "done"
