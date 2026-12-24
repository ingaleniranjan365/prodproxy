#!/usr/bin/env bash
# SWE-rebench control: one task from the July 2026 split (issues after the model's training cutoff, the way the
# K Prize builds its test set), solved by Claude Code without and with prodproxy, and graded by the task's own tests.
# Harbor runs each arm in the task's container under Podman; its verifier applies the task's tests and writes a reward.
#
#   SCENARIO=t01 RUN=<run folder> [ARMS="plain prodproxy"] bash suite/swerebench.sh --foreground
#   ARMS may also include "available": prodproxy installed at AVAILABLE_REF with no instruction to use it (the gate on);
#   "forced": the same version, told to use it, gate off; "plain3": plain with up to 3 attempts
#
# SCENARIO tNN picks the NN-th task of the split in a fixed shuffled order, so every machine picks the same tasks.
# Writes what the suite runner reads: judge/judge.json, <arm>/{session.jsonl,report.md,seconds}, verdict.json, RESULTS.md.
# Needs: podman with compose, and a Claude Code token from `claude setup-token` in $TOKEN_FILE (it uses the
# subscription, not an API key). Installs Harbor with uv if it is missing.
set -euo pipefail

PP="$(cd "$(dirname "$0")/.." && pwd)"
DATASET="${SWEREB_DATASET:-ibragim-badertdinov/swe-rebench-07-2026}"
MODEL="${MODEL:-anthropic/claude-opus-5-5}"
ARMS="${ARMS:-plain prodproxy}"
CACHE="${SWEREB_CACHE:-$HOME/.cache/prodproxy/swereb}"
TOKEN_FILE="${CLAUDE_OAUTH_TOKEN_FILE:-$HOME/.config/prodproxy/claude-oauth-token}"
# prodproxy from this commit on GitHub (an archive, so no git is needed in the task container)
# both arms get the same agent time limit: the task's own (usually 50 minutes) times this. Doubled on 23 Dec 2026 so
# that proving a fix (reproduce, replay before and after) has room; minutes and cost per arm are recorded either way.
AGENT_TIME_X="${AGENT_TIME_X:-2}"
PRODPROXY_REF="${PRODPROXY_REF:-3e70c61460b8b16bbb00315b87085c2d936b8b91}"
SCENARIO="${SCENARIO:?SCENARIO=tNN is required}"
RUN="${RUN:?RUN is required}"

log() { echo "[$(date +%H:%M:%S)] $*"; }
fail() { log "FAILED: $*"; exit 1; }

# Checks that fail fast, before anything slow starts
export PATH="$HOME/.local/bin:$PATH"
# podman compose prints a notice on every call; Harbor reads it as command output (it took the notice plus
# "apt-get" for the container's package manager and stopped), so turn the notice off
export PODMAN_COMPOSE_WARNING_LOGS=false
command -v podman >/dev/null || fail "podman is not installed"
podman info >/dev/null 2>&1 || fail "podman isn't running: start it with 'podman machine start'"
podman compose version >/dev/null 2>&1 || command -v podman-compose >/dev/null || fail "Harbor needs 'podman compose' or podman-compose"
if ! command -v harbor >/dev/null; then
  log "installing Harbor"
  uv tool install -q harbor || fail "could not install Harbor with uv"
fi
[ -s "$TOKEN_FILE" ] || fail "no Claude Code token in $TOKEN_FILE: run 'claude setup-token' and save the token there"
free_gb=$(df -Pk "$HOME" | awk 'NR==2 {print int($4 / 1048576)}')
[ "$free_gb" -ge "${SWEREB_MIN_FREE_GB:-12}" ] || fail "only ${free_gb} GB free; each task's image needs a few GB"
[[ "$SCENARIO" =~ ^t[0-9]+$ ]] || fail "SCENARIO must look like t01, not $SCENARIO"
if ! podman run --rm docker.io/library/busybox:latest true >/dev/null 2>&1; then
  log "Podman cannot start a container; restarting the Podman machine"
  podman machine stop >/dev/null 2>&1; podman machine start >/dev/null 2>&1
  podman run --rm docker.io/library/busybox:latest true >/dev/null 2>&1 || fail "Podman still cannot start a container after a restart"
fi
export CLAUDE_CODE_OAUTH_TOKEN CLAUDE_FORCE_OAUTH=1
CLAUDE_CODE_OAUTH_TOKEN="$(tr -d '[:space:]' < "$TOKEN_FILE")"
# fail fast on a token Claude won't accept, before any container is built
case "$CLAUDE_CODE_OAUTH_TOKEN" in sk-ant-oat*) ;; *) fail "the token in $TOKEN_FILE does not look like one from 'claude setup-token' (it should start with sk-ant-oat)";; esac
if command -v claude >/dev/null; then
  probe=$(cd "${TMPDIR:-/tmp}" && claude -p "Reply with the word ok" --max-turns 1 --output-format json 2>&1 || true)
  echo "$probe" | grep -q '"is_error":false' || fail "Claude does not accept the token in $TOKEN_FILE: $(echo "$probe" | grep -o '"result":"[^"]*"' | head -1)"
  log "token accepted"
fi

mkdir -p "$RUN/judge" "$CACHE"
if [ ! -f "$CACHE/.downloaded" ]; then
  log "downloading $DATASET"
  harbor download "$DATASET" -o "$CACHE/tasks" > "$CACHE/download.log" 2>&1 || fail "could not download $DATASET (see $CACHE/download.log)"
  touch "$CACHE/.downloaded"
fi
TASK=$(python3 - "$CACHE/tasks" "$SCENARIO" <<'EOF'
import random, sys
from pathlib import Path
tasks = sorted(str(p.parent) for p in Path(sys.argv[1]).rglob("task.toml"))
random.Random(20261222).shuffle(tasks)
n = int(sys.argv[2][1:])
if not 1 <= n <= len(tasks):
    sys.exit(f"the split has {len(tasks)} tasks; {sys.argv[2]} is out of range")
print(tasks[n - 1])
EOF
) || fail "could not pick task $SCENARIO"
log "task $SCENARIO: $(basename "$TASK")"
echo "$TASK" > "$RUN/task.txt"

# prodproxy as a user would have it: its MCP server run by uv. uv goes into /tmp, and the server starts from /tmp with
# no uv config, so the project's own Python environment, uv settings and .python-version are untouched and unused.
# Some task images set UV_OFFLINE (the tests run offline); prodproxy's own install needs the network, so the server
# unsets it for itself only.
cat > "$RUN/mcp.json" <<EOF
{"mcpServers": {"prodproxy": {"type": "stdio", "command": "sh", "args": ["-c",
  "export PATH=/tmp/uvpkg/bin:\$PATH; command -v uvx >/dev/null 2>&1 || python3 -m pip install -q --target /tmp/uvpkg uv >/dev/null 2>&1 || (curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/tmp/uvpkg/bin UV_NO_MODIFY_PATH=1 sh >/dev/null 2>&1); export PRODPROXY_PROJECT_DIR=\$PWD PRODPROXY_PLAIN_FIRST=off UV_NO_CONFIG=1; unset UV_OFFLINE UV_NO_INDEX UV_PYTHON_DOWNLOADS PIP_NO_INDEX; cd /tmp; exec uvx -q --from https://github.com/ingaleniranjan365/prodproxy/archive/$PRODPROXY_REF.zip prodproxy-mcp 2>>/tmp/prodproxy-mcp.log"]}}}
EOF
# the "available" arm: prodproxy installed as a user would have it, at AVAILABLE_REF (with the up-front fit check), and
# no instruction to use it, so the agent decides; the "prodproxy" arm above is told to use it
AVAILABLE_REF="${AVAILABLE_REF:-f293f4ec83e90940258a3a485abd4cd9b8e34fc0}"
sed "s#archive/$PRODPROXY_REF.zip#archive/$AVAILABLE_REF.zip#" "$RUN/mcp.json" > "$RUN/mcp-available.json"
# the "forced" arm: the same new version, told to use prodproxy, with the gate off (the old "prodproxy" arm, updated)
sed "s#archive/$PRODPROXY_REF.zip#archive/$AVAILABLE_REF.zip#; s#PRODPROXY_PLAIN_FIRST=off#PRODPROXY_PLAIN_FIRST=off PRODPROXY_GATE=off#" "$RUN/mcp.json" > "$RUN/mcp-forced.json"
before=$(podman images -q | sort -u)
# preflight: what the agent install inside the task's container will meet (package manager, network, user)
img=$(awk 'toupper($1)=="FROM" {print $2; exit}' "$TASK/environment/Dockerfile" 2>/dev/null || true)
if [ -n "$img" ]; then
  podman run --rm "$img" sh -c 'id; head -2 /etc/os-release; command -v apt-get apk yum curl node npm; (apt-get update >/tmp/u.log 2>&1 && echo apt-update-ok || { echo apt-update-FAIL; tail -5 /tmp/u.log; }); (curl -fsSI https://downloads.claude.ai >/dev/null 2>&1 && echo net-ok || echo net-FAIL-or-no-curl)' > "$RUN/preflight.txt" 2>&1 || true
  log "preflight: $(tr '\n' ' ' < "$RUN/preflight.txt" | cut -c1-300)"
  # does prodproxy's MCP server start in this image, from the project's directory, and answer initialize?
  workdir=$(awk 'toupper($1)=="WORKDIR" {w=$2} END {print w}' "$TASK/environment/Dockerfile" 2>/dev/null)
  mcpcmd=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["mcpServers"]["prodproxy"]["args"][1])' "$RUN/mcp.json" 2>/dev/null || true)
  if [ -n "$mcpcmd" ]; then
    podman run --rm ${workdir:+-w "$workdir"} "$img" sh -c "( printf '%s\n' '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"initialize\",\"params\":{\"protocolVersion\":\"2025-06-18\",\"capabilities\":{},\"clientInfo\":{\"name\":\"preflight\",\"version\":\"1\"}}}'; sleep 240 ) | timeout 300 sh -c '$mcpcmd' | head -c 300; echo; echo '--- server log'; tail -20 /tmp/prodproxy-mcp.log 2>/dev/null" > "$RUN/preflight-mcp.txt" 2>&1 || true
    if grep -q '"result"' "$RUN/preflight-mcp.txt"; then log "preflight: prodproxy's MCP server answers in this image"
    else log "preflight: prodproxy's MCP server did NOT answer in this image: $(tail -5 "$RUN/preflight-mcp.txt" | tr '\n' ' ' | cut -c1-300)"; fi
  fi
fi

# Claude Code waits a short time for MCP servers to connect; installing prodproxy inside a big image (Pulsar, say)
# can take longer, and then the agent starts without prodproxy's tools. Give the MCP arms longer, where harbor allows it.
MCP_ENV=()
if harbor run --help 2>/dev/null | grep -q -- '--ae'; then MCP_ENV=(--ae "MCP_TIMEOUT=${SWEREB_MCP_TIMEOUT_MS:-300000}")
else log "harbor run has no --ae option here; prodproxy's tools may arrive late in big images"; fi

for arm in $ARMS; do
  OUT="$RUN/$arm"
  mkdir -p "$OUT"
  extra=()
  if [ "$arm" = prodproxy ] || [ "$arm" = forced ]; then
    if [ "$arm" = forced ]; then cp "$RUN/mcp-forced.json" "$OUT/mcp.json"; else cp "$RUN/mcp.json" "$OUT/mcp.json"; fi
    extra=(--mcp-config "$OUT/mcp.json" ${MCP_ENV[@]+"${MCP_ENV[@]}"})
    # brief the agent to use prodproxy (with no production signals here, prodproxy works from local evidence), on a copy
    # of the task so the plain arm's instruction stays untouched
    mkdir -p "$OUT/task"
    rm -rf "$OUT/task/$(basename "$TASK")"
    cp -R "$TASK" "$OUT/task/"
    ARM_TASK="$OUT/task/$(basename "$TASK")"
    [ -f "$ARM_TASK/instruction.md" ] || fail "$TASK has no instruction.md to brief the agent in"
    printf '\n\nUse prodproxy (MCP tools) to reproduce the issue and prove your fix. It is set up for this project; its tools can take a minute to appear.\n' >> "$ARM_TASK/instruction.md"
  elif [ "$arm" = plain3 ]; then
    # plain with retries: up to 3 attempts, each told only that an earlier attempt didn't pass the issue's tests
    mkdir -p "$OUT/task"
    rm -rf "$OUT/task/$(basename "$TASK")"
    cp -R "$TASK" "$OUT/task/"
    ARM_TASK="$OUT/task/$(basename "$TASK")"
  elif [ "$arm" = available ]; then
    # as a plugin's hook would: say prodproxy is there and that its gate comes first, not that it must be used
    cp "$RUN/mcp-available.json" "$OUT/mcp.json"
    extra=(--mcp-config "$OUT/mcp.json" ${MCP_ENV[@]+"${MCP_ENV[@]}"})
    mkdir -p "$OUT/task"
    rm -rf "$OUT/task/$(basename "$TASK")"
    cp -R "$TASK" "$OUT/task/"
    ARM_TASK="$OUT/task/$(basename "$TASK")"
    printf '\n\nprodproxy (MCP tools) is installed for this project. Before you fix anything, call its assess_fit tool to decide whether its loop is worth using here, and follow what it says. Its tools can take a minute to appear.\n' >> "$ARM_TASK/instruction.md"
  else
    ARM_TASK="$TASK"
  fi
  attempt=1
  while :; do
  for try in 1 2; do
    log "$arm: running${try:+ (try $try)}"
    rm -rf "$OUT/harbor"
    t0=$(date +%s)
    # watchdog: a big build inside the container (a Rust compiler, say) can fill the host's disk; stop the
    # containers if free space drops below SWEREB_STOP_GB, so the Mac never runs out
    ( while sleep 30; do
        f=$(df -Pk "$HOME" | awk 'NR==2 {print int($4 / 1048576)}')
        if [ "$f" -lt "${SWEREB_STOP_GB:-6}" ]; then
          echo "[$(date +%H:%M:%S)] $arm: only ${f} GB free; stopping the containers" >> "$OUT/disk-stop.txt"
          podman stop --all >/dev/null 2>&1; exit 0
        fi
      done ) & watchdog=$!
    harbor run --debug --agent-setup-timeout-multiplier 5 --agent-timeout-multiplier "$AGENT_TIME_X" -p "$ARM_TASK" -a claude-code -m "$MODEL" -e podman -n 1 -y -o "$OUT/harbor" --job-name job ${extra[@]+"${extra[@]}"} \
      > "$OUT/harbor.log" 2>&1 || log "$arm: harbor exited with an error (see $OUT/harbor.log)"
    kill "$watchdog" 2>/dev/null || true
    [ -f "$OUT/disk-stop.txt" ] && log "$arm: $(tail -1 "$OUT/disk-stop.txt")"
    podman machine ssh sudo fstrim -a >/dev/null 2>&1 || true
    echo $(( $(date +%s) - t0 )) > "$OUT/seconds"
    # the Podman machine sometimes starts failing every container with an input/output error on its overlay
    # storage, and only a restart of the machine clears it; restart it and try this arm once more
    if grep -rqs "input/output error" "$OUT/harbor" "$OUT/harbor.log" && [ "$try" = 1 ]; then
      log "$arm: Podman storage input/output error; restarting the Podman machine"
      podman machine stop >/dev/null 2>&1; podman machine start >/dev/null 2>&1 || fail "could not restart the Podman machine"
      podman info >/dev/null 2>&1 || fail "Podman isn't answering after a restart"
      continue
    fi
    break
  done
  # plain3: another attempt if this one didn't pass, up to 3, keeping each attempt's results
  if [ "$arm" = plain3 ]; then
    reward=$(find "$OUT/harbor" -path '*verifier/reward.txt' -exec cat {} \; 2>/dev/null | tail -1)
    mkdir -p "$OUT/attempt-$attempt"
    cp -R "$OUT/harbor" "$OUT/attempt-$attempt/harbor" 2>/dev/null || true
    cp "$OUT/seconds" "$OUT/attempt-$attempt/seconds" 2>/dev/null || true
    log "plain3: attempt $attempt reward ${reward:-none}"
    if [ "$attempt" -lt 3 ] && ! python3 -c "import sys; sys.exit(0 if float(sys.argv[1] or 0) >= 1 else 1)" "${reward:-0}" 2>/dev/null; then
      if [ "$attempt" = 1 ]; then
        printf '\n\nNote: an earlier attempt at this issue was submitted and did not pass the issue'"'"'s tests. Try again.\n' >> "$ARM_TASK/instruction.md"
      fi
      attempt=$((attempt + 1))
      continue
    fi
  fi
  break
  done
done

after=$(podman images -q | sort -u)
new=$(comm -13 <(echo "$before") <(echo "$after") | grep . || true)
[ -n "$new" ] && podman rmi -f $new >/dev/null 2>&1 || true
# hand the freed blocks back to the host, so the Podman machine's disk file doesn't keep growing task after task
podman machine ssh sudo fstrim -a >/dev/null 2>&1 || true
log "disk: $(df -Pk "$HOME" | awk 'NR==2 {print int($4 / 1048576)}') GB free after cleanup"

python3 - "$RUN" "$ARMS" "$DATASET" "$TASK" <<'EOF'
import json, os, re, shutil, sys
from pathlib import Path
run, arms, dataset, task = Path(sys.argv[1]), sys.argv[2].split(), sys.argv[3], Path(sys.argv[4])
token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "")
judged = {"original": {"built": True, "f2p": False, "note": "SWE-rebench validated that the task's tests fail before the fix"}}
rows, missing = [], []
for arm in arms:
    out = run / arm
    trials = sorted(p.parent for p in (out / "harbor").rglob("result.json") if (p.parent / "agent").is_dir())
    trial = trials[-1] if trials else None
    reward = None
    if trial:
        rt = trial / "verifier" / "reward.txt"
        if rt.exists():
            try:
                reward = float(rt.read_text().strip())
            except ValueError:
                pass
        stream = trial / "agent" / "claude-code.txt"
        if stream.exists():
            shutil.copy(stream, out / "session.jsonl")
    edits = calls = 0
    agent_error = ""
    result_text, cost = "", None
    sess = out / "session.jsonl"
    if sess.exists():
        for line in sess.read_text(errors="ignore").splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e.get("type") == "result":
                result_text, cost = str(e.get("result", "")), e.get("total_cost_usd")
                if e.get("is_error") and e.get("num_turns", 0) <= 1:
                    agent_error = result_text  # the agent never got going (login, API): not a real attempt
            content = (e.get("message") or {}).get("content") if isinstance(e.get("message"), dict) else None
            for c in content if isinstance(content, list) else []:
                if isinstance(c, dict) and c.get("type") == "tool_use":
                    name = c.get("name", "")
                    cmd = json.dumps(c.get("input", {}))
                    if name in ("Edit", "Write", "MultiEdit", "NotebookEdit") or (name == "Bash" and re.search(r"sed -i|perl -pi|\btee\b|patch -p|git apply|cat\s*>|>\s*[\w./-]+\.\w+|open\([^)]*['\\\"]w|write_text\(|\.write\(", cmd)):
                        edits += 1
                    if name.startswith("mcp__prodproxy"):
                        calls += 1
    if reward is None or agent_error:
        missing.append(arm + (f" (agent error: {agent_error[:80]})" if agent_error else ""))
    # K Prize: a submission that changes nothing is a skip, not a wrong answer
    status = "unconfirmed" if edits == 0 else "confirmed"
    (out / "report.md").write_text(f"{result_text}\n\nFIX_STATUS: {status}\n")
    judged[arm] = {"built": reward is not None, "f2p": bool(reward and reward >= 1), "p2p_failures": [],
                   "reward": reward, "edits": edits, "prodproxy_calls": calls}
    secs = int((out / "seconds").read_text()) if (out / "seconds").exists() else 0
    attempts = sorted(out.glob("attempt-*"), key=lambda p: int(p.name.split("-")[1]))
    if attempts:  # plain3: time and cost add up over every attempt; the reward is the last attempt's
        total_cost, total_secs = 0.0, 0
        for a in attempts:
            total_secs += int((a / "seconds").read_text()) if (a / "seconds").exists() else 0
            for st in a.rglob("claude-code.txt"):
                for line in st.read_text(errors="ignore").splitlines():
                    try:
                        e = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if e.get("type") == "result" and e.get("total_cost_usd"):
                        total_cost += float(e["total_cost_usd"])
        cost, secs = round(total_cost, 4), total_secs
        judged[arm]["attempts"] = len(attempts)
    rows.append((arm + (f" ({len(attempts)} attempts)" if attempts else ""), reward, edits, calls, cost, secs))
(run / "judge" / "judge.json").write_text(json.dumps(judged, indent=1))
for p in run.rglob("*"):  # the token must never land in a result file
    if p.is_file() and p.stat().st_size < 50_000_000 and token and token in p.read_text(errors="ignore"):
        p.write_text(p.read_text(errors="ignore").replace(token, "<token>"))
lines = [f"# SWE-rebench control: {task.name}", "", f"Dataset {dataset} (issues from July 2026, after the model's training cutoff).",
         "Graded by the task's own tests in its container (Harbor verifier). A run that changes nothing counts as a skip.", "",
         "| Arm | Reward | Edits | prodproxy calls | Minutes | Cost (USD) |", "|---|---|---|---|---|---|"]
for arm, reward, edits, calls, cost, secs in rows:
    lines.append(f"| {arm} | {'no result' if reward is None else reward} | {edits} | {calls if not arm.startswith('plain') else 'n/a'} | {secs // 60} | {'' if cost is None else round(cost, 2)} |")
(run / "RESULTS.md").write_text("\n".join(lines) + "\n")
print("\n".join(lines))
if missing:
    sys.exit(f"no reward for {', '.join(missing)}: see <arm>/harbor.log")
EOF

python3 "$PP/suite/verdict.py" "$RUN" --scenario "swereb-$SCENARIO" > "$RUN/verdict.json" || fail "could not compute verdicts"
log "done. Results: $RUN/RESULTS.md"
