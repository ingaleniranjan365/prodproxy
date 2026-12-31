"""prodproxy preflight, the part that runs on the replica: the job's setup steps in order, then independent checks.

    python3 preflight_runner.py PLAN.json OUT_DIR

The replica is a copy of the job's target (same image, no GPU). Every step runs, even after one fails, and every
check runs on its own, so one run lists every setup failure with the log lines that explain it. Stdlib only and
Python 3.8+, because it runs on the target's own Python with nothing installed. Writes OUT_DIR/report.json and
OUT_DIR/report.txt; step logs go to OUT_DIR/logs.

Checks, in order:
  image       what the image has before any step: C, C++ and CUDA compilers, cmake, ninja, python3
  step N      the job's setup steps, each in a fresh bash that carries over the previous steps' variables and folder
  nvcc        for each CUDA configure: nvcc builds a small .cu with the host compiler that build would use
  lookahead   a configure that failed on a missing compiler runs again in a scratch folder with one installed (the
              one matching the image's gcc), on the replica only, to see what the job would hit next; for a CUDA
              build nvcc is tried first with that compiler installed but not named
  build-steps the build's own download and generate steps (Ninja custom commands), each run alone, keep going
  full-build  everything compiled, keep going (only with build: full)
  binary      binaries the job calls accept the flags it passes (when they were built here)
  python      the job's Python scripts compile and their imports are installed
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SKIP_VARS = ("BASH[A-Z_]*|EUID|PPID|SHELLOPTS|UID|GROUPS|RANDOM|SRANDOM|SECONDS|LINENO|HISTCMD|FUNCNAME|PIPESTATUS|"
             "DIRSTACK|OPTIND|OPTARG|PWD|OLDPWD|SHLVL|_|COMP_WORDBREAKS|EPOCHREALTIME|EPOCHSECONDS|PF_[A-Z_]*|__pf_rc")

# Commands that only make sense on the real target. The stand-ins sit first on PATH during the job's steps.
SHIM_UPLOAD = r'''#!/bin/bash
# prodproxy preflight stand-in: the job's uploads and machine deletion don't run on the replica; the rest does
name=$(basename "$0")
real=""
IFS=: read -ra dirs <<< "$PATH"
for d in "${dirs[@]}"; do [ "$d" = "$PF_SHIMS" ] && continue; [ -x "$d/$name" ] && { real="$d/$name"; break; }; done
last="${!#}"
if [ "$name" = gcloud ] && [ "${1:-} ${2:-} ${3:-}" = "compute instances delete" ]; then
  echo "preflight: not run on the replica: $name $*" >&2; exit 0
fi
if { [ "$name" = gcloud ] && [ "${1:-}" = storage ] && [[ "${2:-}" =~ ^(cp|mv|rsync)$ ]]; } || \
   { [ "$name" = gsutil ] && [[ "${1:-}" =~ ^(cp|mv|rsync)$|^-m$ ]]; }; then
  case "$last" in gs://*) echo "preflight: upload not run on the replica: $name $*" >&2; exit 0 ;; esac
fi
[ -n "$real" ] || { echo "$name: command not found" >&2; exit 127; }
exec "$real" "$@"
'''
SHIM_NOOP = '''#!/bin/sh
echo "preflight: not run on the replica: $(basename "$0") $*" >&2
exit 0
'''
SHIM_NVIDIA_SMI = '''#!/bin/sh
echo "preflight: no GPU on this replica; nvidia-smi stands in and succeeds so the job's GPU waits end" >&2
exit 0
'''
SHIM_CMAKE = r'''#!/bin/bash
# prodproxy preflight: records what cmake was asked to do (folder, arguments, environment), then runs the real one
real=""
IFS=: read -ra dirs <<< "$PATH"
for d in "${dirs[@]}"; do [ "$d" = "$PF_SHIMS" ] && continue; [ -x "$d/cmake" ] && { real="$d/cmake"; break; }; done
[ -n "$real" ] || { echo "cmake: command not found" >&2; exit 127; }
if [ -n "${PF_RECORD:-}" ]; then
  n="$PF_RECORD/$(date +%s%N)-$$"
  { printf '%s\0' "$PWD" "$real" "${PF_STEP:-}"; printf '%s\0' "$@"; } > "$n.argv"
  env -0 > "$n.env"
fi
exec "$real" "$@"
'''

STEP_RUNNER = r'''#!/bin/bash
# one step of the job, in a fresh bash that carries over the earlier steps' variables, functions and folder
set +eu
S="$PF_OUT/state"
[ -f "$S/vars.sh" ] && source "$S/vars.sh" > /dev/null 2>&1
cd "$(cat "$S/cwd" 2>/dev/null || echo /)" 2>/dev/null || cd /
export PATH="$PF_SHIMS:${PATH//$PF_SHIMS:/}" PF_STEP="$1" PF_RECORD="$PF_OUT/cmake" PF_SHIMS PF_OUT
source "$PF_OUT/steps/$1.sh"
__pf_rc=$?
PATH="${PATH//$PF_SHIMS:/}"
{ declare -p 2>/dev/null | grep -vE '^declare -[a-zA-Z]*r' | grep -vE "^declare -[^ ]* ($PF_SKIPVARS)(=|$)"; declare -f; } > "$S/vars.next" 2>/dev/null
pwd > "$S/cwd.next"
exit $__pf_rc
'''

WHY = [r"CMake Error", r"No CMAKE_\w+_COMPILER", r"not found", r"[Ff]atal", r"\berror\b", r"^E: ", r"Error:",
       r"missing required", r"^FAILED:", r"No such file", r"Traceback", r"Exception", r"Could not", r"[Tt]imed? ?out"]
NOISE = re.compile(r"^(Copying|  Completed files|Average throughput|Updates are available|  \$ gcloud components)")


def why(text: str, limit: int = 10) -> list:
    """The lines of a log that explain a failure: CMake error blocks, 'not found', fatal and error lines."""
    lines = [l.rstrip() for l in text.splitlines()]
    out = []
    i = 0
    while i < len(lines) and len(out) < limit:
        l = lines[i]
        if NOISE.match(l):
            i += 1
            continue
        if "CMake Error" in l:
            out.append(l.strip())
            block, j = [], i + 1
            while j < len(lines):  # the indented message under it
                s = lines[j]
                if s.strip() and (not s[:1].isspace() or s.strip().startswith("Call Stack")):
                    break
                if s.strip():
                    block.append(s.strip())
                j += 1
            # its first lines, then the lines further down that name the cause: a long listing can sit in between
            pick, follow = block[:3], 0
            for s in block[3:]:
                if follow:
                    pick.append(s)
                    follow -= 1
                elif any(re.search(p, s) for p in WHY):
                    pick.append(s)
                    follow = 4 if "missing required" in s else 0  # and the names it lists
            out += [s for s in pick if s not in out][: max(0, limit - len(out))]
            i = j
            continue
        if any(re.search(p, l) for p in WHY) and l.strip() and l.strip() not in out:
            out.append(l.strip())
        i += 1
    if not out:
        out = [l.strip() for l in lines if l.strip() and not NOISE.match(l)][-5:]
    return [l[:220] for l in out[:limit]]


def sh(cmd, env=None, cwd=None, timeout=600, shell=False) -> tuple:
    """Runs a command; returns (exit code, output). A timeout or a missing program is an exit code too, not a crash."""
    try:
        r = subprocess.run(cmd, env=env, cwd=cwd, timeout=timeout, shell=shell, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, errors="replace")
        return r.returncode, r.stdout
    except subprocess.TimeoutExpired as e:
        out = e.stdout or ""
        if isinstance(out, bytes):
            out = out.decode(errors="replace")
        return 124, out + f"\npreflight: timed out after {timeout} s"
    except OSError as e:
        return 127, f"{e}"


class Runner:
    def __init__(self, plan: dict, out: Path):
        out = Path(out).resolve()  # absolute: steps change folders, and the step runner finds its files from anywhere
        self.plan, self.out = plan, out
        self.findings = []
        self.started = time.time()
        for d in ("logs", "shims", "cmake", "state", "steps", "scratch"):
            (out / d).mkdir(parents=True, exist_ok=True)
        self.shims = out / "shims"
        self.base_env = dict(os.environ)
        self.base_path = self.base_env.get("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")

    def add(self, check, name, status, why_lines=(), log="", command="", **extra):
        f = {"check": check, "name": name, "status": status, "why": list(why_lines)}
        if log:
            f["log"] = log
        if command:
            f["command"] = command[:400]
        f.update(extra)
        self.findings.append(f)
        return f

    def log(self, name: str, text: str) -> str:
        p = self.out / "logs" / name
        p.write_text(text)
        return f"logs/{name}"

    # ---- stand-ins ----
    def write_shims(self):
        for name, body in (("gcloud", SHIM_UPLOAD), ("gsutil", SHIM_UPLOAD), ("nvidia-smi", SHIM_NVIDIA_SMI),
                           ("cmake", SHIM_CMAKE), ("shutdown", SHIM_NOOP), ("reboot", SHIM_NOOP),
                           ("poweroff", SHIM_NOOP), ("halt", SHIM_NOOP)):
            p = self.shims / name
            p.write_text(body)
            p.chmod(0o755)

    # ---- 1. the image as delivered ----
    def image(self):
        path = self.base_path + ":/usr/local/cuda/bin"
        found, lines = {}, []
        for tool in ("cc", "gcc", "c++", "g++", "clang", "clang++", "nvcc", "cmake", "ninja", "make", "python3"):
            p = shutil.which(tool, path=path)
            found[tool] = p or ""
            if p:
                rc, o = sh([p, "--version"], timeout=20)
                first = next((l for l in o.splitlines() if l.strip()), "")
                lines.append(f"{tool}: {p} ({first.strip()[:80]})")
            else:
                lines.append(f"{tool}: not found")
        c = found["cc"] or found["gcc"] or found["clang"]
        cxx = found["c++"] or found["g++"] or found["clang++"]
        if c and not cxx:
            self.add("image", "compilers on the image as delivered", "warn",
                     ["a C compiler is here but no C++ compiler (no c++, g++ or clang++ on PATH): a C++ or CUDA build "
                      "fails unless the job installs one"] + lines)
        else:
            self.add("image", "compilers on the image as delivered", "info", lines)
        self.image_tools = found

    # ---- 2. the job's steps ----
    def steps(self):
        steps = self.plan.get("steps", [])
        (self.out / "state" / "cwd").write_text(self.plan.get("workdir", "/"))
        runner = self.out / "step.sh"
        runner.write_text(STEP_RUNNER)
        env = dict(self.base_env, PF_OUT=str(self.out), PF_SHIMS=str(self.shims), PF_SKIPVARS=SKIP_VARS)
        self.step_results = []
        for i, step in enumerate(steps, 1):
            kind = step.get("kind", "")
            body = step["run"]
            if kind == "cmake-build" and self.plan.get("build", "steps-only") != "full":
                self.add("step", f"step {i}", "skip", ["the build itself: build: steps-only runs its download and "
                         "generate steps alone instead (build-steps below); build: full compiles everything"],
                         command=body)
                self.step_results.append((i, step, None, ""))
                continue
            (self.out / "steps" / f"{i}.sh").write_text(body + "\n")
            t0 = time.time()
            rc, o = sh(["bash", str(runner), str(i)], env=env, timeout=int(step.get("timeout_s", 1800)))
            st = self.out / "state"
            for a, b in (("vars.next", "vars.sh"), ("cwd.next", "cwd")):
                if (st / a).exists() and (st / a).stat().st_size:
                    (st / a).replace(st / b)
            log = self.log(f"step-{i}.log", o)
            secs = round(time.time() - t0, 1)
            if rc == 0:
                self.add("step", f"step {i}", "pass", [], log=log, command=body, seconds=secs, kind=kind)
            else:
                self.add("step", f"step {i}", "fail", [f"exit {rc}"] + why(o), log=log, command=body, seconds=secs,
                         kind=kind)
            self.step_results.append((i, step, rc, o))

    # ---- what cmake was asked to do during the steps ----
    def cmake_calls(self) -> list:
        calls = []
        for p in sorted((self.out / "cmake").glob("*.argv")):
            parts = p.read_bytes().split(b"\0")
            parts = [x.decode(errors="replace") for x in parts]
            if parts and parts[-1] == "":
                parts = parts[:-1]
            cwd, real, step, args = parts[0], parts[1], parts[2], parts[3:]
            envp = p.with_suffix(".env")
            env = {}
            if envp.exists():
                for kv in envp.read_bytes().split(b"\0"):
                    if b"=" in kv:
                        k, v = kv.decode(errors="replace").split("=", 1)
                        env[k] = v
            env["PATH"] = ":".join(d for d in env.get("PATH", "").split(":") if d != str(self.shims))
            for k in [k for k in env if k.startswith("PF_")]:
                env.pop(k)
            configure = not (args[:1] and args[0] in ("--build", "-P", "-E", "--install", "--version", "--help")) \
                and not any(a in ("-P", "--build") for a in args)
            calls.append({"step": int(step) if step.isdigit() else 0, "cwd": cwd, "cmake": real, "args": args,
                          "env": env, "configure": configure})
        return calls

    @staticmethod
    def build_dir(call: dict) -> str:
        a = call["args"]
        for i, x in enumerate(a):
            if x == "-B" and i + 1 < len(a):
                return str(Path(call["cwd"], a[i + 1]))
            if x.startswith("-B") and len(x) > 2:
                return str(Path(call["cwd"], x[2:]))
        return call["cwd"]  # `cmake ..` style: the folder it was run in

    @staticmethod
    def defs(call: dict) -> dict:
        d = {}
        a = call["args"]
        for i, x in enumerate(a):
            v = None
            if x == "-D" and i + 1 < len(a):
                v = a[i + 1]
            elif x.startswith("-D") and len(x) > 2:
                v = x[2:]
            if v and "=" in v:
                k, val = v.split("=", 1)
                d[k.split(":")[0]] = val
        return d

    def is_cuda(self, call: dict, log: str) -> bool:
        d = self.defs(call)
        if any("CUDA" in k and v.upper() in ("ON", "1", "TRUE", "YES") for k, v in d.items()):
            return True
        return any(k.startswith("CMAKE_CUDA") for k in d) or "The CUDA compiler identification" in log

    # ---- 3. nvcc with the host compiler the build would use ----
    def nvcc(self, call: dict, env: dict = None, label: str = ""):
        """nvcc builds a small program (compile and link, as CMake's compiler check does) with the host compiler the
        build would use: CMAKE_CUDA_HOST_COMPILER or CUDAHOSTCXX when named, otherwise nvcc's default (g++)."""
        d, env = self.defs(call), env or call["env"]
        nv = d.get("CMAKE_CUDA_COMPILER") or env.get("CUDACXX") or shutil.which("nvcc", path=env.get("PATH", "")) \
            or ("/usr/local/cuda/bin/nvcc" if Path("/usr/local/cuda/bin/nvcc").exists() else "")
        host = "" if label else (d.get("CMAKE_CUDA_HOST_COMPILER") or env.get("CUDAHOSTCXX") or "")
        named = (f"{host} (named by the build)" if host else
                 "nvcc's default, g++ on PATH (the build names none: no CMAKE_CUDA_HOST_COMPILER or CUDAHOSTCXX)")
        name = label or f"nvcc for step {call['step']}'s CUDA build, host compiler: {named}"
        if not nv:
            self.add("nvcc", name, "fail", ["no nvcc: not on the build's PATH, not in /usr/local/cuda/bin, and not "
                                            "named by CMAKE_CUDA_COMPILER or CUDACXX"])
            return
        tmp = Path(tempfile.mkdtemp(dir=self.out / "scratch"))
        (tmp / "pf.cu").write_text("__global__ void pf_k(int *x) { x[0] = 1; }\nint main() { return 0; }\n")
        arch = d.get("CMAKE_CUDA_ARCHITECTURES", "").split(";")[0].split("-")[0]
        cmd = [nv, "pf.cu", "-o", "pf"] + ([f"-arch=sm_{arch}"] if arch.isdigit() else [])
        if host:
            cmd += ["-ccbin", host]
        rc, o = sh(cmd, env=env, cwd=str(tmp), timeout=300)
        log = self.log(f"nvcc-step-{call['step']}{'-lookahead' if label else ''}.log", " ".join(cmd) + "\n" + o)
        if rc == 0:
            self.add("nvcc", name, "pass", [], log=log, command=" ".join(cmd))
        else:
            self.add("nvcc", name, "fail", [f"exit {rc}"] + why(o), log=log, command=" ".join(cmd))
        return rc == 0

    # ---- 4. look ahead past a missing compiler ----
    def install_cxx(self) -> str:
        """Installs a C++ compiler on the replica only, and returns its path. Never on the developer's machine."""
        cmd = (self.plan.get("lookahead") or {}).get("install_cxx")
        if not cmd:
            if shutil.which("apt-get"):  # the C++ compiler that matches the image's gcc (g++-12 for gcc 12)
                ver = sh(["gcc", "-dumpversion"], env=dict(self.base_env), timeout=20)[1].strip().split(".")[0]
                pkg = f"g++-{ver}" if ver.isdigit() else "g++"
                cmd = ("export DEBIAN_FRONTEND=noninteractive; for _ in 1 2 3 4; do apt-get -o DPkg::Lock::Timeout=600 "
                       f"-q update && break; sleep 15; done; apt-get -o DPkg::Lock::Timeout=600 -yq install {pkg} "
                       "|| apt-get -o DPkg::Lock::Timeout=600 -yq install g++; "
                       f"command -v {pkg} || command -v g++")
            elif shutil.which("dnf"):
                cmd = "dnf install -y gcc-c++"
            elif shutil.which("apk"):
                cmd = "apk add --no-cache g++"
            else:
                return ""
        rc, o = sh(cmd, shell=True, timeout=900, env=dict(self.base_env))
        self.log("lookahead-install.log", f"{cmd}\n{o}")
        found = o.strip().splitlines()[-1].strip() if o.strip() else ""
        if found.startswith("/") and os.access(found, os.X_OK):
            return found  # a custom install command prints the compiler's path last
        return shutil.which("g++", path=self.base_path) or shutil.which("c++", path=self.base_path) or ""

    def lookahead(self, call: dict, log_text: str):
        missing_cxx = re.search(r"No CMAKE_CXX_COMPILER|CXX compiler identification is unknown", log_text)
        host_missing = re.search(r"CMakeDetermineCompilerId|compiler identification source file", log_text) and \
            re.search(r"g\+\+: not found|cc1plus|unsupported GNU version|host compiler", log_text)
        if not (missing_cxx or host_missing):
            return None
        cxx = self.install_cxx()
        if not cxx:
            self.add("lookahead", f"step {call['step']}'s configure, past the missing compiler", "skip",
                     ["no way to install a C++ compiler on this replica (no apt-get, dnf or apk)"])
            return None
        scratch = str(self.out / "scratch" / f"lookahead-{call['step']}")
        args, a = [], call["args"]
        i = 0
        while i < len(a):  # same arguments, scratch build folder
            if a[i] == "-B" and i + 1 < len(a):
                args += ["-B", scratch]
                i += 2
                continue
            args.append("-B" + scratch if a[i].startswith("-B") and len(a[i]) > 2 else a[i])
            i += 1
        if "-B" not in args and not any(x.startswith("-B") for x in args):
            args += ["-B", scratch]
        cuda = self.is_cuda(call, log_text)
        d = self.defs(call)
        if cuda and not (d.get("CMAKE_CUDA_HOST_COMPILER") or call["env"].get("CUDAHOSTCXX")):
            self.nvcc(call, env=dict(call["env"], CXX=cxx), label=(
                f"nvcc for step {call['step']}'s CUDA build, with {cxx} installed (the fix for the missing compiler) "
                "but not named for nvcc"))  # what the job hits next if it only installs a compiler
        if cuda:
            args = [x for x in args if not x.startswith("-DCMAKE_CUDA_HOST_COMPILER")] + [f"-DCMAKE_CUDA_HOST_COMPILER={cxx}"]
        env = dict(call["env"], CXX=cxx, **({"CUDAHOSTCXX": cxx} if cuda else {}))
        rc, o = sh([call["cmake"]] + args, env=env, cwd=call["cwd"], timeout=1800)
        log = self.log(f"lookahead-step-{call['step']}.log", o)
        what = (f"installed {cxx} on the replica only" + (" and named it for nvcc too" if cuda else "") +
                ", then configured again in a scratch folder")
        if rc == 0:
            self.add("lookahead", f"step {call['step']}'s configure, past the missing compiler", "info",
                     [what + ": it passes, so the build's later steps are checked below"], log=log)
            return {"dir": scratch, "env": env, "call": call}
        self.add("lookahead", f"step {call['step']}'s configure, past the missing compiler", "fail",
                 [what + ": it still fails, so the job would hit this next:"] + why(o), log=log)
        return None

    # ---- 5. the build's own download and generate steps, each alone ----
    def build_steps(self, bdir: str, env: dict, label: str):
        if not Path(bdir, "build.ninja").exists():
            self.add("build-steps", f"{label}: the build's download and generate steps", "skip",
                     [f"no build.ninja in {bdir}: only Ninja builds are checked this way"])
            return
        ninja = shutil.which("ninja", path=env.get("PATH", "")) or shutil.which("ninja")
        if not ninja:
            self.add("build-steps", f"{label}: the build's download and generate steps", "skip", ["no ninja on PATH"])
            return
        rc, o = sh([ninja, "-C", bdir, "-t", "targets", "all"], env=env, timeout=60)
        outs = []
        for line in o.splitlines():
            if ": " not in line:
                continue
            t, rule = line.rsplit(": ", 1)
            if rule.strip() != "CUSTOM_COMMAND" or t.endswith(".util") or re.search(r"(^|/)(install|test|package|"
                                                                                      r"list_install_components)", t):
                continue
            outs.append(t)
        if not outs:
            self.add("build-steps", f"{label}: the build's download and generate steps", "pass",
                     ["the build has none"])
            return
        rc, o = sh([ninja, "-C", bdir, "-k", "0"] + outs, env=env, timeout=1800)
        log = self.log(f"build-steps-{re.sub(r'[^A-Za-z0-9]+', '-', label)}.log", o)
        failed = re.findall(r"^FAILED: (?:\[code=\d+\] )?(\S+)", o, flags=re.M)
        if rc == 0:
            self.add("build-steps", f"{label}: the build's download and generate steps ({len(outs)})", "pass",
                     [], log=log)
            warned = [b.split("\n\n")[0] for b in o.split("CMake Warning")[1:]]
            if warned:  # a step that only warns, such as a download that failed and was skipped
                self.add("build-steps", f"{label}: warnings from the download and generate steps", "warn",
                         [("CMake Warning" + w).replace("\n", " ").replace("  ", " ")[:220] for w in warned[:4]],
                         log=log)
            return
        for t in failed or ["?"]:
            block = o.split(f"FAILED: ", 1)[-1] if t == "?" else o[o.find(t):]
            nxt = block.find("\nFAILED: ", 1)
            block = block[:nxt] if nxt > 0 else block
            name = Path(t).name
            self.add("build-steps", f"{label}: the build step {name}", "fail", why(block), log=log)

    def full_build(self, bdir: str, env: dict, label: str):
        rc, o = sh(["cmake", "--build", bdir, "--", "-k", "0"], env=env, timeout=int(self.plan.get("build_timeout_s", 3600)))
        log = self.log(f"full-build-{re.sub(r'[^A-Za-z0-9]+', '-', label)}.log", o)
        if rc == 0:
            self.add("full-build", f"{label}: everything compiled", "pass", [], log=log)
        else:
            self.add("full-build", f"{label}: everything compiled", "fail", why(o, 14), log=log)

    # ---- 6. binaries and their flags ----
    def binaries(self, env: dict):
        for path, flags in (self.plan.get("binaries") or {}).items():
            p = path if path.startswith("/") else shutil.which(path, path=env.get("PATH", ""))
            if not p or not Path(p).exists():
                why_ = ["not built in this preflight (build: steps-only); build: full builds it" if
                        self.plan.get("build", "steps-only") != "full" else "not there after the full build"]
                self.add("binary", f"{path} accepts {', '.join(flags)}", "skip" if
                         self.plan.get("build", "steps-only") != "full" else "fail", why_)
                continue
            rc, o = sh([p, "--help"], env=env, timeout=60)
            missing = [f for f in flags if not re.search(r"(^|[\s,|=\[])" + re.escape(f) + r"([\s,=\[]|$)", o, re.M)]
            log = self.log(f"binary-{Path(p).name}.log", o)
            if missing:
                self.add("binary", f"{p} accepts the job's flags", "fail",
                         [f"not in its --help: {', '.join(missing)}"], log=log)
            else:
                self.add("binary", f"{p} accepts the job's flags", "pass", [], log=log)

    # ---- 7. Python scripts the job runs ----
    def python(self, env: dict):
        spec = self.plan.get("python") or {}
        interp, scripts = spec.get("interpreter", ""), spec.get("scripts", [])
        if not scripts:
            return
        if not interp or not (Path(interp).exists() or shutil.which(interp, path=env.get("PATH", ""))):
            self.add("python", "the job's Python scripts", "fail" if interp else "skip",
                     [f"no interpreter at {interp}: the steps didn't create it" if interp else "no interpreter named"])
            return
        helper = self.out / "scratch" / "pf_imports.py"
        helper.write_text(IMPORTS_HELPER)
        for s in scripts:
            rc, o = sh([interp, str(helper), s], env=env, timeout=120)
            try:
                r = json.loads(o.strip().splitlines()[-1])
            except (ValueError, IndexError):
                r = {"error": o.strip()[-300:] or f"exit {rc}"}
            if r.get("error"):
                self.add("python", s, "fail", [r["error"]])
            elif r.get("missing"):
                self.add("python", s, "fail", [f"imports not installed for {interp}: {', '.join(r['missing'])}"])
            else:
                self.add("python", s, "pass", [])

    def env_after_steps(self) -> dict:
        """The environment the steps left: their exported variables, with the stand-ins off PATH."""
        st = self.out / "state" / "vars.sh"
        rc, o = sh(["bash", "-c", f"source {st} >/dev/null 2>&1; env -0"], env=dict(self.base_env), timeout=30)
        env = {}
        for kv in o.split("\0"):
            if "=" in kv:
                k, v = kv.split("=", 1)
                env[k] = v
        env["PATH"] = ":".join(d for d in env.get("PATH", self.base_path).split(":") if d != str(self.shims))
        return {k: v for k, v in env.items() if not k.startswith("PF_")} or dict(self.base_env)

    def run(self) -> dict:
        self.write_shims()
        self.image()
        self.steps()
        calls = self.cmake_calls()
        logs = {i: o for i, _, _, o in self.step_results}
        rcs = {i: rc for i, _, rc, _ in self.step_results}
        seen = set()
        configured = []
        for c in calls:
            if not c["configure"] or c["step"] in seen:
                continue
            seen.add(c["step"])
            text = logs.get(c["step"], "")
            if self.is_cuda(c, text):
                self.nvcc(c)
            if rcs.get(c["step"]) == 0:
                configured.append({"dir": self.build_dir(c), "env": c["env"], "label": f"step {c['step']}'s build"})
            else:
                la = self.lookahead(c, text)
                if la:
                    configured.append({"dir": la["dir"], "env": la["env"],
                                       "label": f"step {c['step']}'s build, past the missing compiler"})
        for b in configured:
            self.build_steps(b["dir"], b["env"], b["label"])
            if self.plan.get("build", "steps-only") == "full":
                self.full_build(b["dir"], b["env"], b["label"])
        env = self.env_after_steps()
        self.binaries(env)
        self.python(env)
        return self.report()

    def report(self) -> dict:
        fails = [f for f in self.findings if f["status"] == "fail"]
        warns = [f for f in self.findings if f["status"] == "warn"]
        rep = {"plan": self.plan.get("name", ""), "job": self.plan.get("job", ""),
               "job_sha256": self.plan.get("job_sha256", ""), "replica": self.plan.get("replica", {}),
               "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.started)),
               "minutes": round((time.time() - self.started) / 60, 1),
               "failures": len(fails), "warnings": len(warns), "findings": self.findings,
               "not_run": self.plan.get("not_run", [])}
        (self.out / "report.json").write_text(json.dumps(rep, indent=1))
        (self.out / "report.txt").write_text(text_report(rep))
        return rep


IMPORTS_HELPER = r'''
import ast, importlib.util, json, os, py_compile, sys
path = sys.argv[1]
try:
    py_compile.compile(path, doraise=True)
    tree = ast.parse(open(path).read(), path)
except Exception as e:
    print(json.dumps({"error": f"{type(e).__name__}: {e}"[:300]})); sys.exit(0)
here = os.path.dirname(os.path.abspath(path))
local = set()
d = here
for _ in range(4):  # modules that sit next to the script or in folders above it are the project's own
    for n in os.listdir(d):
        local.add(n[:-3] if n.endswith(".py") else n)
    d = os.path.dirname(d)
sys.path[:0] = [here]
names = set()
def top(body):  # the imports a script needs to start: module level, not inside try (optional) or functions
    for node in body:
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
        elif isinstance(node, ast.If) and "TYPE_CHECKING" not in ast.dump(node.test):
            top(node.body)
top(tree.body)
missing = sorted(n for n in names if n not in local and importlib.util.find_spec(n) is None)
print(json.dumps({"missing": missing}))
'''


def text_report(rep: dict) -> str:
    out = [f"prodproxy preflight: {rep.get('plan') or rep.get('job')}  ({rep['minutes']} min)",
           f"{rep['failures']} failure(s), {rep['warnings']} warning(s)", ""]
    for status, title in (("fail", "Failures"), ("warn", "Warnings")):
        fs = [f for f in rep["findings"] if f["status"] == status]
        if fs:
            out.append(title + ":")
            for f in fs:
                out.append(f"  [{f['check']}] {f['name']}")
                if f.get("command"):
                    out.append(f"      $ {f['command'].splitlines()[0][:160]}")
                for w in f["why"][:10]:
                    out.append(f"      {w}")
                if f.get("log"):
                    out.append(f"      log: {f['log']}")
            out.append("")
    ok = [f for f in rep["findings"] if f["status"] in ("pass", "info", "skip")]
    if ok:
        out.append("Passed, informational or skipped:")
        for f in ok:
            out.append(f"  {f['status']:5} [{f['check']}] {f['name']}" + (f" ({f['why'][0][:120]})" if f["why"] and
                                                                         f["status"] != "pass" else ""))
        out.append("")
    if rep.get("not_run"):
        out.append("In the job but not run here (they need the GPU, do the job's real work, or run only on a condition):")
        for n in rep["not_run"]:
            out.append(f"  - {str(n).splitlines()[0][:150]}")
    return "\n".join(out) + "\n"


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) != 2:
        print(__doc__)
        return 2
    plan = json.loads(Path(argv[0]).read_text())
    out = Path(argv[1])
    out.mkdir(parents=True, exist_ok=True)
    rep = Runner(plan, out).run()
    print(text_report(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
