"""prodproxy preflight: run a job's setup on a cheap copy of the machine it's meant for, before the real run.

A job that runs on a rented machine (a training run on a GPU VM, a container on Cloud Run) usually fails first on
its setup: a compiler the image doesn't have, a download that comes back incomplete, a flag the binary doesn't take.
On the real machine each failure costs a full start, and only the first one shows, because the job stops there. The
preflight runs the same setup on a replica (same image, no GPU, a few cents), keeps going after each failure, and
checks the rest of the setup independently, so one run lists them all with the log lines that explain them.

    prodproxy preflight init JOB.sh [--scan OTHER.sh ...] [--image-family F --image-project P | --docker-image I]
    prodproxy preflight run PLAN.yaml [PLAN2.yaml ...] [--backend gce|docker|local] [--bucket B] [--max-usd 0.5] [--yes]
    prodproxy preflight report RUN_ID

init drafts PLAN.yaml from the job script: its setup steps in order, and what is left out (GPU waits, uploads, the
job's real work, steps that run only on a condition). Read it before running: the steps are what the replica runs.
The replica side is preflight_runner.py; this file drafts plans, prices and starts replicas, and fetches reports.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import yaml

from . import preflight_runner

RUNNER = Path(preflight_runner.__file__)
# On-demand prices in us-central1, rounded up, US$ an hour (https://cloud.google.com/compute/vm-instance-pricing).
# A spot machine never costs more than on-demand, so these give the worst case; spot is usually a third or less.
HOURLY = {"e2-standard-2": 0.068, "e2-standard-4": 0.135, "e2-standard-8": 0.27, "e2-standard-16": 0.54,
          "e2-highmem-4": 0.182, "e2-highmem-8": 0.363, "n2-standard-4": 0.195, "n2-standard-8": 0.39}
DISK_GB_MONTH = 0.04  # standard persistent disk: it doesn't count against the SSD quota
DEFAULT_ZONES = ["us-central1-a", "us-central1-b", "us-central1-c", "us-east1-b", "us-west1-b"]

SETUP = {"apt", "apt-get", "aptitude", "dnf", "yum", "apk", "zypper", "pip", "pip3", "uv", "conda", "mamba",
         "micromamba", "npm", "yarn", "pnpm", "git", "curl", "wget", "tar", "unzip", "cmake", "make", "ninja", "meson",
         "cp", "mv", "ln", "chmod", "chown", "touch", "mkdir", "install", "./configure", "source", "."}
ENV_WORDS = {"export", "cd", "umask", "ulimit", "declare", "local", "readonly", "unset", "alias", "shopt"}
CONTROL = {"set", "trap", "exec", "exit", "return", "wait", "sleep"}
PREFIXES = {"nice", "nohup", "time", "sudo", "env", "stdbuf", "ionice", "taskset"}


# ---------------------------------------------------------------- drafting a plan from a job script

def _split_top(s: str, seps: tuple) -> list:
    """Splits shell text at separators that sit outside quotes, $(...), (...) and {...}."""
    parts, cur, depth, q, i = [], [], 0, "", 0
    while i < len(s):
        c = s[i]
        if q:
            cur.append(c)
            if c == "\\" and q == '"' and i + 1 < len(s):
                cur.append(s[i + 1])
                i += 2
                continue
            if c == q:
                q = ""
            i += 1
            continue
        if c in "'\"":
            q = c
        elif c == "\\" and i + 1 < len(s):
            cur.append(c + s[i + 1])
            i += 2
            continue
        elif c in "({":
            depth += 1
        elif c in ")}":
            depth -= 1
        elif depth == 0:
            hit = next((sep for sep in seps if s.startswith(sep, i)), None)
            if hit and not (hit == "&" and (s.startswith("&&", i) or s[i - 1:i] in (">", "&") or
                                            s.startswith("&>", i))):
                parts.append("".join(cur).strip())
                parts.append(hit)
                cur = []
                i += len(hit)
                continue
        cur.append(c)
        i += 1
    parts.append("".join(cur).strip())
    return [p for p in parts if p != ""]


def _strip_comment(line: str) -> str:
    q = ""
    for i, c in enumerate(line):
        if q:
            if c == q:
                q = ""
        elif c in "'\"":
            q = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t;"):
            return line[:i].rstrip()
    return line.rstrip()


def _logical_lines(text: str) -> list:
    out, cur = [], ""
    for raw in text.splitlines():
        line = _strip_comment(raw) if not cur else _strip_comment(raw).lstrip()
        if raw.rstrip().endswith("\\") and not raw.lstrip().startswith("#"):
            cur += _strip_comment(raw.rstrip()[:-1].rstrip()) + " "
            continue
        out.append(cur + line)
        cur = ""
    if cur:
        out.append(cur)
    return [l for l in out if l.strip() and not l.strip().startswith("#!")]


def _depth_change(line: str) -> int:
    """How much a line opens or closes multi-line constructs: (...), {...}, if/fi, loops/done, case/esac."""
    d, q, word = 0, "", ""
    for i, c in enumerate(line + " "):
        if q:
            if c == q:
                q = ""
            continue
        if c in "'\"":
            q = c
            continue
        if c.isalnum() or c == "_":
            word += c
            continue
        if word:
            prev = line[:i - len(word)].rstrip()[-1:] if i - len(word) > 0 else ""
            if prev in ("", ";", "&", "|", "(", "{") or prev == "\n":
                if word in ("if", "case", "for", "while", "until"):
                    d += 1
                elif word in ("fi", "esac", "done"):
                    d -= 1
            word = ""
        if c in "({":
            d += 1  # $( and ${ too: their closing ) and } are counted
        elif c in ")}":
            d -= 1
    return d


def _statements(text: str) -> list:
    """The script's top-level statements: multi-line blocks (subshells, functions, if, loops) stay whole."""
    out, buf, depth = [], [], 0
    for line in _logical_lines(text):
        buf.append(line)
        depth += _depth_change(line)
        if depth <= 0:
            out.append("\n".join(buf))
            buf, depth = [], 0
    if buf:
        out.append("\n".join(buf))
    return out


def _program(cmd: str) -> tuple:
    """(program, words) of a simple command, past env assignments and prefixes such as nice."""
    try:
        words = shlex.split(cmd, posix=True)
    except ValueError:
        words = cmd.split()
    i = 0
    while i < len(words) and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[i]) or words[i] in PREFIXES):
        i += 1
    return (words[i] if i < len(words) else ""), words[i:]


def _strip_exit_handler(stmt: str) -> str:
    """`cmd || { say "failed"; exit; }` -> `cmd`: the preflight keeps going, so exit handlers go."""
    parts = _split_top(stmt, ("||",))
    keep = [parts[0]]
    for i in range(1, len(parts), 2):
        alt = parts[i + 1] if i + 1 < len(parts) else ""
        if re.search(r"(^|[;{\s])(exit|return)(\s|;|$|\})", alt):
            continue
        keep += ["||", alt]
    return " ".join(keep)


def _is_upload(cmd: str, gs_vars: set) -> bool:
    prog, w = _program(cmd)
    if prog == "gcloud" and w[1:2] == ["storage"] and w[2:3] and w[2] in ("cp", "mv", "rsync"):
        last = w[-1]
    elif prog == "gsutil" and any(x in ("cp", "mv", "rsync") for x in w[1:3]):
        last = w[-1]
    else:
        return False
    return last.startswith("gs://") or any(last.startswith(f"${v}") or last.startswith(f"${{{v}}}") for v in gs_vars)


def classify(stmt: str, gs_vars: set) -> tuple:
    """(kind, reason) for one statement. Kinds: env, setup, configure, build, skip."""
    s = stmt.strip()
    first = s.split(None, 1)[0] if s else ""
    if "\n" in s or re.match(r"^(if|for|while|until|case)\b", s):
        if re.match(r"^(for|while|until)\b.*\bdone\s*$", s) and "\n" not in s:
            if "nvidia-smi" in s:
                return "skip", "waits for the GPU"
            body = re.sub(r"^.*?\bdo\b|\bdone\s*$", " ", s)  # a one-line loop: setup if its body is setup
            inner = [classify(p, gs_vars)[0] for p in _split_top(body, (";", "&&", "||")) if p not in (";", "&&", "||")
                     and not re.match(r"^(break|continue|sleep\b|true|:)", p.strip())]
            if inner and all(k in ("setup", "env") for k in inner):
                return "setup", ""
        if re.match(r"^\w+\s*\(\)\s*\{", s) or re.match(r"^function\s+\w+", s):
            return "env", ""
        return "skip", "runs only on a condition, or loops: uncomment its setup lines in steps to check them"
    if re.match(r"^\w+\s*\(\)\s*\{", s) or re.match(r"^function\s+\w+", s):
        return "env", ""  # a function definition runs nothing
    if "nvidia-smi" in s:
        return "skip", "waits for the GPU"
    if "$!" in s:
        return "skip", "refers to a background job"
    if first in CONTROL:
        return "skip", "shell control: the preflight keeps going after failures and handles exits itself"
    if _is_upload(s, gs_vars) or re.search(r"\bgcloud compute instances delete\b|\bshutdown\b", s):
        return "skip", "uploads to the job's bucket or deletes the machine: never from the replica"
    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=\S*(\s+[A-Za-z_][A-Za-z0-9_]*=\S*)*$", s) or first in ENV_WORDS:
        return "env", ""
    parts = [p for p in _split_top(s, ("&&", "||", "|")) if p not in ("&&", "||", "|")]
    kinds = []
    for p in parts:
        prog, w = _program(p)
        base = prog.rsplit("/", 1)[-1] if prog.startswith("/") else prog
        if base in ("cmake",):
            if "--build" in w:
                kinds.append("build")
            elif not ({"-P", "-E", "--install", "--version"} & set(w)):
                kinds.append("configure")
            else:
                kinds.append("setup")
        elif base in ("make", "ninja", "meson") or base in SETUP:
            if base == "curl" and re.search(r"metadata\.google\.internal|127\.0\.0\.1|localhost", p):
                kinds.append("job")
            else:
                kinds.append("setup")
        elif base in ("gcloud", "gsutil") and not _is_upload(p, gs_vars):
            kinds.append("setup")
        elif re.match(r"^python[\d.]*$", base) and w[1:3] and w[1] == "-m" and w[2] in ("venv", "pip", "ensurepip"):
            kinds.append("setup")
        elif base in ("sh", "bash") and len(parts) > 1:
            kinds.append("setup")  # curl ... | sh
        elif re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", p) or base in ENV_WORDS:
            kinds.append("env")
        else:
            kinds.append("job")
    if "job" in kinds:
        return "skip", "the job's real work (or needs the target's GPU): add it to steps if it's setup"
    if "configure" in kinds:
        return "configure", ""
    if "build" in kinds:
        return "build", ""
    return ("setup" if "setup" in kinds else "env"), ""


def _unwrap_group(stmt: str) -> str | None:
    """`( a; b ) > log 2>&1 &` -> "a\\nb", or None when it isn't a subshell group."""
    s = stmt.strip()
    if not s.startswith("("):
        return None
    depth, q = 0, ""
    for i, c in enumerate(s):
        if q:
            if c == q:
                q = ""
            continue
        if c in "'\"":
            q = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return s[1:i]
    return None


def _python_refs(cmd: str, pyvars: dict) -> list:
    out = []
    for m in re.finditer(r"(\$\{?PYTHON\}?|\$\{PYTHON:-[^}]*\}|(?:/[\w.-]+)+/python[\d.]*|\bpython[\d.]*)\s+([\w./-]+\.py)\b", cmd):
        interp = m.group(1)
        if interp.startswith("$"):
            interp = pyvars.get("PYTHON", "")
        out.append((interp, m.group(2)))
    return out


def needed_metadata(job_text: str) -> list:
    """The metadata attributes a job reads with no fallback (no `||` after the read): a replica must be given them,
    or the job fails there for a reason the real machine doesn't have."""
    out = []
    for line in job_text.splitlines():
        for m in re.finditer(r"attributes/([A-Za-z0-9_-]+)", line):
            if "||" not in line[m.end():] and m[1] not in out:
                out.append(m[1])
    return out


def draft(job_text: str, job_name: str, scans: dict | None = None, target: dict | None = None,
          name: str = "") -> dict:
    """A preflight plan for a job script: its setup steps, what is left out and why, binaries, Python scripts."""
    scans = scans or {}
    gs_vars = {m.group(1) for m in re.finditer(r"\b([A-Za-z_]\w*)=[\"']?gs://", job_text)}
    assigns = {}
    for t in [job_text] + list(scans.values()):
        for m in re.finditer(r"(?<![\w$])([A-Z_][A-Z0-9_]*)=(/[^\s;\"']+)", t):
            assigns.setdefault(m.group(1), m.group(2))
    steps, not_run = [], []
    cwd = "/"
    py_refs = []
    calls = []  # (cwd, statement) of the job's work, to find the scanned scripts it runs

    def track_cd(stmt):
        nonlocal cwd
        for p in _split_top(stmt, ("&&", ";", "||")):
            prog, w = _program(p)
            if prog == "cd" and len(w) > 1 and "$" not in w[1]:
                cwd = w[1] if w[1].startswith("/") else str(Path(cwd, w[1]))

    def add(stmt):
        stmt = stmt.strip()
        if "\n" not in stmt and not re.match(r"^(if|for|while|until|case)\b|^\(", stmt):
            stmt = _strip_exit_handler(stmt).strip()  # only for a simple one-line statement, never inside a block
        if not stmt:
            return
        group = _unwrap_group(stmt)
        if group is not None and re.search(r"\b(cmake|apt-get|apt|pip|uv|make|ninja|git|curl|wget)\b", group) \
                and not re.match(r"^\s*while\b", group):
            for inner in _statements(group):
                add(inner)  # a subshell that sets up: its statements become steps (its exports carry on here)
            return
        if group is None and "\n" not in stmt and not re.match(r"^(for|while|until)\b", stmt):
            pieces = [p for p in _split_top(stmt, (";",)) if p != ";"]
            if len(pieces) > 1:
                for p in pieces:
                    add(p)
                return
        kind, reason = classify(stmt, gs_vars)
        if kind == "configure":
            chain = _split_top(stmt, ("&&",))
            cfg = [p for p in chain if p != "&&"]
            if len(cfg) > 1 and any(classify(p, gs_vars)[0] == "build" for p in cfg):
                for p in cfg:
                    k, _ = classify(p, gs_vars)
                    steps.append({"run": p, **({"kind": "cmake-configure"} if k == "configure" else
                                              {"kind": "cmake-build"} if k == "build" else {})})
                track_cd(stmt)
                return
            steps.append({"run": stmt, "kind": "cmake-configure"})
        elif kind == "build":
            steps.append({"run": stmt, "kind": "cmake-build"})
        elif kind in ("setup", "env"):
            steps.append({"run": stmt})
        else:
            not_run.append({"run": stmt, "why": reason})
            calls.append((cwd, stmt))
        for interp, script in _python_refs(stmt, assigns):
            py_refs.append((interp, script if script.startswith("/") else str(Path(cwd, script))))
        track_cd(stmt)

    for stmt in _statements(job_text):
        add(stmt)
    binaries = {}
    for fname, text in scans.items():
        base = Path(fname).name
        where = next((c for c, s in calls if re.search(r"(^|[\s/])" + re.escape(base) + r"\b", s)), cwd)
        for interp, script in _python_refs(text, assigns):
            py_refs.append((interp or assigns.get("PYTHON", ""), script if script.startswith("/") else
                            str(Path(where, script))))
        for line in _logical_lines(text):
            m = re.match(r'^\s*"?(\$\{(\w+)(?::-[^}]*)?\}|[\w./-]*)/([\w.-]+)"?\s', line)
            if not m or m.group(3).endswith((".sh", ".py")):
                continue
            var, binname = m.group(2), m.group(3)
            path = (assigns.get(var, "") + "/" + binname) if var and var in assigns else (
                m.group(1) + "/" + binname if m.group(1) and not m.group(1).startswith("$") else binname)
            flags = sorted(set(re.findall(r"(?<![\w-])(--[a-z][a-z0-9-]*)", line)))
            if flags:
                binaries[path] = flags
    interps = [i for i, _ in py_refs if i]
    interp = max(set(interps), key=interps.count) if interps else ""
    scripts = sorted({s for _, s in py_refs})
    plan = {"name": name or Path(job_name).stem, "job": job_name,
            "job_sha256": hashlib.sha256(job_text.encode()).hexdigest(), "target": target or {},
            "workdir": "/", "steps": steps, "not_run": not_run, "build": "steps-only", "binaries": binaries,
            "python": {"interpreter": interp, "scripts": scripts}, "limits": {"max_minutes": 45, "max_usd": 0.5}}
    return plan


def _lit(s: str, indent: str) -> str:
    return "|-\n" + "\n".join(indent + l for l in s.splitlines())


def to_yaml(plan: dict) -> str:
    """The plan as YAML with comments, so a person can read and edit it."""
    t = plan.get("target") or {}
    out = ["# prodproxy preflight: run this job's setup on a cheap copy of the machine it's meant for (same image, no GPU)",
           "# and check what the rest of the job needs, before the real run. Every step runs even if one before it failed.",
           f"# Drafted from {plan['job']} by `prodproxy preflight init`: read the steps and not_run before you run it.",
           f"name: {json.dumps(plan['name'])}",
           f"job: {json.dumps(plan['job'])}",
           f"job_sha256: {plan['job_sha256']}   # the job this plan was drafted from; run warns if it has changed since",
           "target:"]
    g = t.get("gce")
    if g:
        out += ["  gce:   # the replica: a spot machine from the job's image, deleted by Google at max_minutes",
                f"    project: {json.dumps(g.get('project', ''))}   # empty: gcloud's current project",
                f"    zones: {json.dumps(g.get('zones', DEFAULT_ZONES))}",
                f"    image_family: {json.dumps(g.get('image_family', ''))}",
                f"    image_project: {json.dumps(g.get('image_project', ''))}",
                f"    machine: {json.dumps(g.get('machine', 'e2-standard-8'))}   # no GPU: setup doesn't need one",
                f"    metadata: {json.dumps(g.get('metadata', {}))}   # what the job reads from the metadata server"]
    d = t.get("docker")
    if d:
        out += ["  docker:", f"    image: {json.dumps(d.get('image', ''))}"]
    if not g and not d:
        out += ["  gce: {image_family: \"\", image_project: \"\", machine: e2-standard-8, zones: [], metadata: {}}",
                "  # docker: {image: \"\"}"]
    out += [f"workdir: {json.dumps(plan.get('workdir', '/'))}",
            "steps:   # the job's setup, in order. A step's variables, functions and folder carry over to the next"]
    for s in plan["steps"]:
        out.append("- run: " + _lit(s["run"], "    "))
        if s.get("kind"):
            note = {"cmake-configure": "   # nvcc and the build's own download and generate steps are checked after it",
                    "cmake-build": "   # build: steps-only runs the build's download and generate steps alone instead"}
            out.append(f"  kind: {s['kind']}{note.get(s['kind'], '')}")
    out.append("not_run:   # in the job, left out of the replica, and why")
    for n in plan["not_run"]:
        first = n["run"].splitlines()[0]
        more = f" ... ({len(n['run'].splitlines())} lines)" if "\n" in n["run"] else ""
        out.append(f"- {json.dumps(first[:200] + more)}   # {n['why']}")
    out += [f"build: {plan.get('build', 'steps-only')}   # steps-only: configure, then the build's download and generate "
            "steps; full: compile everything too (slower)",
            "binaries:   # binaries the job runs, and the flags it passes them (checked when they're built here)"]
    for p, flags in (plan.get("binaries") or {}).items():
        out.append(f"  {json.dumps(p)}: {json.dumps(flags)}")
    if not plan.get("binaries"):
        out[-1] += " {}"
    py = plan.get("python") or {}
    out += ["python:   # scripts the job runs: they must compile and their imports must be installed",
            f"  interpreter: {json.dumps(py.get('interpreter', ''))}",
            f"  scripts: {json.dumps(py.get('scripts', []))}",
            f"limits: {json.dumps(plan.get('limits', {'max_minutes': 45, 'max_usd': 0.5}))}"]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- plans, prices, replicas

def load_plan(path: Path) -> dict:
    plan = yaml.safe_load(Path(path).read_text())
    plan.setdefault("name", Path(path).stem)
    plan["_path"] = str(path)
    job = Path(path).parent / plan.get("job", "")
    plan["_job_changed"] = bool(plan.get("job") and job.exists() and plan.get("job_sha256") and
                                hashlib.sha256(job.read_bytes()).hexdigest() != plan["job_sha256"])
    return plan


def worst_case(plan: dict) -> tuple:
    """(US$, explanation) for one replica, priced at on-demand, the most a spot machine can cost."""
    g = (plan.get("target") or {}).get("gce") or {}
    m = g.get("machine", "e2-standard-8")
    minutes = float((plan.get("limits") or {}).get("max_minutes", 45))
    rate = HOURLY.get(m, 0.6)
    disk = 100 * DISK_GB_MONTH / 730
    usd = round((rate + disk) * minutes / 60, 2)
    return usd, (f"{m} at most ${rate}/h (on-demand; spot is usually a third or less) + 100 GB standard disk, "
                 f"for at most {int(minutes)} minutes")


def runner_plan(plan: dict, backend: str) -> dict:
    p = {k: v for k, v in plan.items() if not k.startswith("_")}
    g = (plan.get("target") or {}).get("gce") or {}
    d = (plan.get("target") or {}).get("docker") or {}
    p["replica"] = {"backend": backend, "image": g.get("image_family") or d.get("image") or "this machine",
                    "machine": g.get("machine", "")}
    return p


STARTUP = r'''#!/bin/bash
# prodproxy preflight on a replica: run the plan, upload the report, delete this machine
M=http://metadata.google.internal/computeMetadata/v1/instance
get() { curl -sf -H Metadata-Flavor:Google "$M/$1"; }
mkdir -p /var/pf && cd /var/pf || exit 1
get attributes/pf-runner > runner.py; get attributes/pf-plan > plan.json; REPORT=$(get attributes/pf-report)
GCLOUD=$(command -v gcloud || echo /usr/bin/gcloud)
timeout "$(get attributes/pf-seconds)" python3 runner.py plan.json /var/pf/out > runner.log 2>&1
[ -f out/report.json ] || printf '{"failures": 1, "warnings": 0, "findings": [{"check": "runner", "name": "the preflight itself", "status": "fail", "why": ["the runner stopped without a report: see runner.log"]}]}' > out/report.json
tar czf out/logs.tgz -C out logs 2>/dev/null
"$GCLOUD" storage cp runner.log out/report.txt out/logs.tgz "$REPORT/" > /dev/null 2>&1
"$GCLOUD" storage cp out/report.json "$REPORT/report.json"
"$GCLOUD" compute instances delete "$(get name)" --zone "$(basename "$(get zone)")" --quiet
'''


def gce_command(plan: dict, vm: str, zone: str, project: str, files: dict) -> list:
    """The gcloud command that starts one replica: spot, standard disk, no GPU driver, deleted at max_minutes."""
    g = plan["target"]["gce"]
    minutes = int((plan.get("limits") or {}).get("max_minutes", 45))
    meta_files = ",".join(f"{k}={v}" for k, v in files.items())
    return ["gcloud", "compute", "instances", "create", vm, "--project", project, "--zone", zone,
            "--machine-type", g.get("machine", "e2-standard-8"), "--image-family", g["image_family"],
            "--image-project", g["image_project"], "--boot-disk-type", "pd-standard",
            "--provisioning-model", "SPOT", "--instance-termination-action", "DELETE",
            "--max-run-duration", f"{minutes}m", "--scopes", "storage-rw,compute-rw",
            "--labels", "app=prodproxy-preflight", "--metadata-from-file", meta_files]


def _gcloud(*args, timeout=120) -> tuple:
    try:
        r = subprocess.run(["gcloud", *args], capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def start_gce(plan: dict, run_id: str, bucket: str, workdir: Path) -> dict:
    g = plan["target"]["gce"]
    project = g.get("project") or _gcloud("config", "get-value", "project")[1].strip().splitlines()[-1]
    report = f"gs://{bucket}/preflight/{run_id}/{plan['name']}"
    d = workdir / plan["name"]
    d.mkdir(parents=True, exist_ok=True)
    files = {"startup-script": d / "startup.sh", "pf-runner": d / "runner.py", "pf-plan": d / "plan.json",
             "pf-report": d / "report.uri", "pf-seconds": d / "seconds"}
    files["startup-script"].write_text(STARTUP)
    files["pf-runner"].write_text(RUNNER.read_text())
    files["pf-plan"].write_text(json.dumps(runner_plan(plan, "gce")))
    files["pf-report"].write_text(report)
    files["pf-seconds"].write_text(str(int((plan.get("limits") or {}).get("max_minutes", 45)) * 60 - 120))
    for k, v in (g.get("metadata") or {}).items():  # what the job reads from the metadata server, from files so
        p = d / f"meta-{k}"                          # commas and colons in values need no escaping
        val = os.path.expandvars(str(v))             # ${VAR}: from the environment, so plans hold no bucket names
        if "${" in val or re.search(r"\$[A-Za-z_]", val):
            return {"plan": plan["name"], "backend": "gce", "error": f"metadata {k}: set {val} in the environment"}
        if not val:
            return {"plan": plan["name"], "backend": "gce", "error": f"metadata {k}: the job reads it, give it a value"}
        p.write_text(val)
        files[k] = p
    vm = f"pf-{plan['name'][:30].lower()}-{run_id[-6:]}".replace("_", "-")
    vm = re.sub(r"[^a-z0-9-]", "-", vm)
    last = ""
    for zone in g.get("zones") or DEFAULT_ZONES:
        rc, out = _gcloud(*gce_command(plan, vm, zone, project, files)[1:], timeout=300)
        if rc == 0:
            return {"plan": plan["name"], "backend": "gce", "vm": vm, "zone": zone, "project": project, "report": report}
        last = out.strip().splitlines()[-1] if out.strip() else ""
    return {"plan": plan["name"], "backend": "gce", "error": f"no replica started in any zone: {last}"}


def start_docker(plan: dict, run_id: str, workdir: Path) -> dict:
    engine = shutil.which("docker") or shutil.which("podman")
    img = ((plan.get("target") or {}).get("docker") or {}).get("image")
    if not engine or not img:
        return {"plan": plan["name"], "backend": "docker", "error": "needs docker or podman, and target.docker.image"}
    d = workdir / plan["name"]
    d.mkdir(parents=True, exist_ok=True)
    (d / "runner.py").write_text(RUNNER.read_text())
    (d / "plan.json").write_text(json.dumps(runner_plan(plan, "docker")))
    (d / "start.sh").write_text(
        "command -v python3 >/dev/null || { echo 'preflight: python3 installed for the preflight itself'; "
        "(apt-get update -qq && apt-get install -yqq python3-minimal) || dnf install -y python3 || apk add python3; } "
        ">/pf/python-install.log 2>&1\npython3 /pf/runner.py /pf/plan.json /pf/out > /pf/runner.log 2>&1\n")
    secs = int((plan.get("limits") or {}).get("max_minutes", 45)) * 60
    log = open(d / "docker.log", "w")
    proc = subprocess.Popen(["timeout", str(secs), engine, "run", "--rm", "-v", f"{d}:/pf", img, "bash", "/pf/start.sh"],
                            stdout=log, stderr=subprocess.STDOUT)
    return {"plan": plan["name"], "backend": "docker", "pid": proc.pid, "report": str(d / "out")}


def run_local(plan: dict, workdir: Path) -> dict:
    """Runs the plan on this machine: for tests, and for a target that is this machine. Steps really run here."""
    d = workdir / plan["name"]
    d.mkdir(parents=True, exist_ok=True)
    (d / "plan.json").write_text(json.dumps(runner_plan(plan, "local")))
    secs = int((plan.get("limits") or {}).get("max_minutes", 45)) * 60
    subprocess.run([sys.executable, str(RUNNER), str(d / "plan.json"), str(d / "out")], timeout=secs,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"plan": plan["name"], "backend": "local", "report": str(d / "out")}


def fetch(entry: dict) -> dict | None:
    """The report of one replica, or None while it's still running."""
    if entry.get("error"):
        return {"failures": 1, "warnings": 0, "findings": [{"check": "replica", "name": "starting the replica",
                                                           "status": "fail", "why": [entry["error"]]}]}
    if entry["backend"] == "gce":
        rc, out = _gcloud("storage", "cat", f"{entry['report']}/report.json", timeout=60)
        if rc != 0:
            return None
        try:
            return json.loads(out[out.find("{"):])
        except ValueError:
            return None
    p = Path(entry["report"]) / "report.json"
    return json.loads(p.read_text()) if p.exists() else None


def runs_dir(project: Path) -> Path:
    return project / ".prodproxy" / "preflight"


def start(plans: list, backend: str, bucket: str = "", project_dir: Path = Path(".")) -> dict:
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    workdir = (runs_dir(project_dir) / run_id).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    entries = []
    for p in plans:
        if backend == "gce":
            entries.append(start_gce(p, run_id, bucket, workdir))
        elif backend == "docker":
            entries.append(start_docker(p, run_id, workdir))
        else:
            entries.append(run_local(p, workdir))
    minutes = max(int((p.get("limits") or {}).get("max_minutes", 45)) for p in plans)
    rec = {"run_id": run_id, "backend": backend, "started": time.time(), "deadline": time.time() + (minutes + 8) * 60,
           "entries": entries}
    (workdir / "run.json").write_text(json.dumps(rec, indent=1))
    return rec


def collect(rec: dict) -> dict:
    """{plan: report or None} for a started run."""
    return {e["plan"]: fetch(e) for e in rec["entries"]}


def load_run(run_id: str, project_dir: Path = Path(".")) -> dict:
    return json.loads((runs_dir(project_dir) / run_id / "run.json").read_text())


def summary(name: str, rep: dict) -> str:
    if "minutes" in rep:
        return preflight_runner.text_report(rep)
    lines = [f"prodproxy preflight: {name}", f"{rep.get('failures', 0)} failure(s)"]
    for f in rep.get("findings", []):
        lines.append(f"  [{f['check']}] {f['name']}: " + "; ".join(f.get("why", [])))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- command line

def main(argv: list) -> int:
    ap = argparse.ArgumentParser(prog="prodproxy preflight", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a_init = sub.add_parser("init", help="draft a plan from a job script")
    a_init.add_argument("job")
    a_init.add_argument("--scan", nargs="*", default=[], help="scripts the job runs, for binaries, flags and Python")
    a_init.add_argument("--image-family", default="")
    a_init.add_argument("--image-project", default="")
    a_init.add_argument("--machine", default="e2-standard-8")
    a_init.add_argument("--docker-image", default="")
    a_init.add_argument("--out", default="")
    a_run = sub.add_parser("run", help="run plans on replicas and print their reports")
    a_run.add_argument("plans", nargs="+")
    a_run.add_argument("--backend", default="gce", choices=["gce", "docker", "local"])
    a_run.add_argument("--bucket", default="", help="gce: a bucket of the project, for the reports")
    a_run.add_argument("--max-usd", type=float, default=0.0, help="refuse above this worst case (default: the plans' limits)")
    a_run.add_argument("--yes", action="store_true", help="don't ask before starting")
    a_run.add_argument("--no-wait", action="store_true", help="start the replicas and return; `report RUN_ID` later")
    a_run.add_argument("--dry-run", action="store_true", help="print what would start, start nothing")
    a_rep = sub.add_parser("report", help="the reports of a started run")
    a_rep.add_argument("run_id")
    a = ap.parse_args(argv)

    if a.cmd == "init":
        job = Path(a.job)
        target = {}
        if a.image_family:
            target["gce"] = {"image_family": a.image_family, "image_project": a.image_project, "machine": a.machine,
                             "zones": DEFAULT_ZONES, "metadata": {}}
        if a.docker_image:
            target["docker"] = {"image": a.docker_image}
        plan = draft(job.read_text(), job.name, {s: Path(s).read_text() for s in a.scan}, target)
        if "gce" in target:
            for name in needed_metadata(job.read_text()):
                target["gce"]["metadata"].setdefault(name, "")
        out = Path(a.out or job.with_suffix(".preflight.yaml"))
        out.write_text(to_yaml(plan))
        print(f"wrote {out}: {len(plan['steps'])} steps, {len(plan['not_run'])} left out. Read it, then: "
              f"prodproxy preflight run {out}")
        return 0

    if a.cmd == "report":
        rec = load_run(a.run_id)
        for name, rep in collect(rec).items():
            print(summary(name, rep) if rep else f"{name}: still running (deadline "
                  f"{time.strftime('%H:%M', time.localtime(rec['deadline']))})\n")
        return 0

    plans = [load_plan(Path(p)) for p in a.plans]
    for p in plans:
        if p["_job_changed"]:
            print(f"note: {p['job']} changed since {p['_path']} was drafted; run `prodproxy preflight init` again if "
                  "its setup changed")
    if a.backend == "gce":
        if not a.bucket:
            ap.error("gce needs --bucket: a bucket in the project for the reports")
        total, lines = 0.0, []
        for p in plans:
            usd, why_ = worst_case(p)
            total += usd
            lines.append(f"  {p['name']}: worst case ${usd:.2f}: {why_}")
        cap = a.max_usd or sum(float((p.get("limits") or {}).get("max_usd", 0.5)) for p in plans)
        print(f"{len(plans)} replica(s), worst case ${total:.2f} in all:\n" + "\n".join(lines))
        if total > cap:
            print(f"refused: more than ${cap:.2f}. Lower max_minutes or pick a smaller machine, or pass --max-usd")
            return 1
        if a.dry_run:
            for p in plans:
                print(" ".join(shlex.quote(x) for x in gce_command(p, "pf-NAME", "ZONE", "PROJECT", {
                    "startup-script": "startup.sh", "pf-runner": "runner.py", "pf-plan": "plan.json"})))
            return 0
        if not a.yes and input("start? [y/N] ").strip().lower() != "y":
            return 1
    elif a.backend == "local":
        print("local: the steps run on this machine, as they are. Use it for tests or a target that is this machine.")
        if not a.yes and input("run here? [y/N] ").strip().lower() != "y":
            return 1
    rec = start(plans, a.backend, a.bucket)
    print(f"run {rec['run_id']}: " + ", ".join(f"{e['plan']} " + (f"in {e['zone']}" if e.get("zone") else
                                                                   e.get("error", "started")) for e in rec["entries"]))
    if a.no_wait:
        print(f"reports later: prodproxy preflight report {rec['run_id']}")
        return 0
    done = {}
    while len(done) < len(rec["entries"]) and time.time() < rec["deadline"]:
        for name, rep in collect(rec).items():
            if rep and name not in done:
                done[name] = rep
                print("\n" + summary(name, rep))
        if len(done) < len(rec["entries"]):
            time.sleep(20)
    for e in rec["entries"]:
        if e["plan"] not in done:
            print(f"{e['plan']}: no report by the deadline; the replica deletes itself at max_minutes. "
                  f"Later: prodproxy preflight report {rec['run_id']}")
    return 0 if done and all(r.get("failures", 1) == 0 for r in done.values()) else 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
