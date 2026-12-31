"""preflight: a job's setup on a copy of its target shows every setup failure in one run.

A simulated target with gcc but no C++ compiler, an nvcc stand-in that, like the real one, builds with -ccbin's compiler
or by default with gcc for the host side and g++ to link, and a small CMake project whose download step fails the way
llama.cpp's web UI download did. The plan before the fixes must show all three failures the GPU job hit on four real tries; the plan
after them, none. Needs cmake, ninja and a C/C++ compiler on this machine (the C++ one is hidden from the target).
Also: plans drafted from the real job scripts, the stand-ins for uploads, failure lines, the cost guard."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "examples" / "gpujob"))
from prodproxy import preflight as pf  # noqa: E402
from prodproxy import preflight_runner as runner  # noqa: E402
import judge  # noqa: E402

CASE = ROOT / "examples" / "gpujob"

# ---- 1. plans drafted from the real job, before and after its fixes
for name in ("before", "after"):
    plan = pf.draft((CASE / f"job-{name}.sh").read_text(), f"job-{name}.sh", {"small.sh": (CASE / "small.sh").read_text()})
    runs = [s["run"] for s in plan["steps"]]
    kinds = {s.get("kind") for s in plan["steps"]}
    assert {"cmake-configure", "cmake-build"} <= kinds, kinds
    cfg = next(s["run"] for s in plan["steps"] if s.get("kind") == "cmake-configure")
    assert cfg.startswith("nice cmake -S /opt/llama.cpp") and "-DGGML_CUDA=ON" in cfg and "--build" not in cfg, cfg
    assert any(r.startswith("git clone") and "llama.cpp" in r for r in runs)
    assert any("uv pip install" in r and "cmake ninja" in r for r in runs)
    assert any(r.startswith("gcloud storage cp \"$OUT/code.tgz\"") for r in runs)
    assert not any("say \"" in r and "()" not in r for r in runs), "a status message is not setup"
    why_of = {n["run"].splitlines()[0]: n["why"] for n in plan["not_run"]}
    assert why_of["until nvidia-smi; do sleep 5; done"] == "waits for the GPU"
    assert "uploads" in pf.classify('gcloud storage cp -r run/adapter run/log.json "$OUT/"', {"OUT"})[1]
    assert pf.classify('gcloud storage cp "$OUT/code.tgz" .', {"OUT"})[0] == "setup", "a download is setup"
    if name == "after":
        assert why_of['gcloud storage cp data/eval-small.json "$OUT/"'].startswith("uploads")
    assert any(r.startswith("if ! gcloud storage cp \"$OUT/model.gguf\"") and "condition" in w for r, w in why_of.items())
    assert any(r.startswith("trap leave EXIT") for r in why_of)
    assert {"--ctx-size", "--no-webui", "--slot-save-path"} <= set(plan["binaries"]["/opt/llama.cpp/build/bin/llama-server"]), plan["binaries"]
    assert plan["python"]["interpreter"] == "/opt/train/bin/python"
    assert "/opt/job/live/models.py" in plan["python"]["scripts"]
    if name == "after":
        assert "-DCMAKE_CUDA_HOST_COMPILER=\"$CXX\"" in cfg and "-DLLAMA_USE_PREBUILT_UI=OFF" in cfg, cfg
        assert any(r.startswith("apt-get") and "install g++-12" in r for r in runs)
        assert any(r.startswith("for _ in 1 2 3 4; do apt-get") for r in runs), "a one-line setup loop is a step"
        assert "export CXX CUDAHOSTCXX=$CXX" in runs
    # the YAML a person reads parses back to the same steps
    tmp = Path(tempfile.mkdtemp(prefix="pf-yaml-"))
    (tmp / f"job-{name}.sh").write_text((CASE / f"job-{name}.sh").read_text())
    (tmp / "p.yaml").write_text(pf.to_yaml(plan))
    back = pf.load_plan(tmp / "p.yaml")
    assert [s["run"] for s in back["steps"]] == runs and not back["_job_changed"]
    (tmp / f"job-{name}.sh").write_text("echo changed\n")
    assert pf.load_plan(tmp / "p.yaml")["_job_changed"]

# the committed plans are the drafts, with only the metadata filled in
for name in ("before", "after"):
    committed = pf.load_plan(CASE / f"{name}.yaml")
    drafted = pf.draft((CASE / f"job-{name}.sh").read_text(), f"job-{name}.sh", {"small.sh": (CASE / "small.sh").read_text()})
    assert [s["run"] for s in committed["steps"]] == [s["run"] for s in drafted["steps"]], name
    assert committed["target"]["gce"]["metadata"]["bucket"] == "${PF_JOB_BUCKET}"

# ---- 2. failure lines
cm = ("-- Detecting C compile features - done\nCMake Error at CMakeLists.txt:2 (project):\n  No CMAKE_CXX_COMPILER could be "
      "found.\n\n  Tell CMake where to find the compiler by setting either the environment\n\n-- Configuring incomplete\n")
w = runner.why(cm)
assert w[0].startswith("CMake Error") and "No CMAKE_CXX_COMPILER could be found." in w and \
    not any(x.startswith("-- Configuring") for x in w[:3]), w
assert runner.why("ok\nall good\n") == ["ok", "all good"]

# ---- 3. the stand-ins: uploads to a bucket and deleting the machine don't run; downloads do
tmp = Path(tempfile.mkdtemp(prefix="pf-shim-"))
real, shims = tmp / "real", tmp / "shims"
real.mkdir()
shims.mkdir()
(real / "gcloud").write_text("#!/bin/sh\necho REAL gcloud \"$@\"\n")
(real / "gcloud").chmod(0o755)
(shims / "gcloud").write_text(runner.SHIM_UPLOAD)
(shims / "gcloud").chmod(0o755)
env = {"PATH": f"{shims}:{real}:/usr/bin:/bin", "PF_SHIMS": str(shims)}
def g(*a):
    r = subprocess.run([str(shims / "gcloud"), *a], env=env, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr
assert "REAL gcloud storage cp gs://b/live/v2/code.tgz ." in g("storage", "cp", "gs://b/live/v2/code.tgz", ".")[1]
rc, out = g("storage", "cp", "-q", "said.txt", "gs://b/live/v2/said.txt")
assert rc == 0 and "upload not run on the replica" in out and "REAL" not in out, out
rc, out = g("compute", "instances", "delete", "vm", "--quiet")
assert rc == 0 and "not run on the replica" in out and "REAL" not in out, out

# ---- 4. the cost guard and the replica's machine
plan = pf.load_plan(CASE / "before.yaml")
usd, why_ = pf.worst_case(plan)
assert usd == 0.21 and "on-demand" in why_, (usd, why_)
cmd = pf.gce_command(plan, "pf-x", "us-central1-a", "proj", {"startup-script": "s.sh", "pf-plan": "p.json"})
for flag in ("SPOT", "DELETE", "45m", "pd-standard", "app=prodproxy-preflight", "e2-standard-8"):
    assert flag in cmd, (flag, cmd)
assert not any("nvidia" in c and "install" in c for c in cmd), "no GPU driver on the replica"
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    assert pf.main(["run", str(CASE / "before.yaml"), str(CASE / "after.yaml"), "--bucket", "b", "--max-usd", "0.3"]) == 1
assert "refused" in buf.getvalue() and "$0.42" in buf.getvalue(), buf.getvalue()
with contextlib.redirect_stdout(io.StringIO()):
    assert pf.main(["run", str(CASE / "before.yaml"), "--bucket", "b", "--dry-run"]) == 0

# ---- 5. through the command line, from a relative folder: folders carry over, a failure doesn't stop the run,
# and an upload to a bucket is skipped
d = Path(tempfile.mkdtemp(prefix="pf-cli-"))
(d / "job.sh").write_text("echo x\n")
(d / "p.yaml").write_text(
    f"name: demo\njob: job.sh\nsteps:\n- run: mkdir -p {d}/w && cd {d}/w\n- run: echo hi > hi.txt\n"
    "- run: gcloud storage cp hi.txt gs://not-a-bucket/hi.txt\n- run: 'false'\n- run: pwd > where.txt\n"
    "not_run: []\nlimits: {max_minutes: 5, max_usd: 0.1}\n")
here = os.getcwd()
os.chdir(d)
try:
    with contextlib.redirect_stdout(io.StringIO()) as out:
        assert pf.main(["run", "p.yaml", "--backend", "local", "--yes"]) == 3  # one failure
finally:
    os.chdir(here)
assert (d / "w" / "hi.txt").exists() and (d / "w" / "where.txt").read_text().strip() == str(d / "w"), out.getvalue()
rep = json.loads(next(d.glob(".prodproxy/preflight/*/demo/out/report.json")).read_text())
assert [f["status"] for f in rep["findings"] if f["check"] == "step"] == ["pass", "pass", "pass", "fail", "pass"], rep
log3 = next(d.glob(".prodproxy/preflight/*/demo/out/logs/step-3.log")).read_text()
assert "upload not run on the replica" in log3, log3

# ---- 6. the simulated target: every setup failure in one run, before the fixes; none after
need = [t for t in ("cmake", "ninja", "gcc", "g++") if not shutil.which(t)]
if need:
    print(f"test_preflight: ok (simulated target skipped: needs {', '.join(need)})")
    sys.exit(0)
T = Path(tempfile.mkdtemp(prefix="pf-sim-"))
TOOLS = ("gcc cc cmake ninja sh bash env uname sed grep cat rm mkdir cp mv ls ln dirname basename tr cut head tail sort "
         "uniq wc find xargs readlink realpath true false test expr date sleep touch chmod id ar ld as nm objcopy "
         "objdump ranlib strip").split()
NVCC = ("#!/bin/sh\n# stands in for nvcc: like the real one, it builds with -ccbin's compiler, or with its default: gcc for the\n"
        "# host side and g++ to link\nhost=\"\"\n"
        "while [ $# -gt 0 ]; do case \"$1\" in -ccbin|--compiler-bindir) host=\"$2\"; shift;; esac; shift; done\n"
        "if [ -n \"$host\" ]; then sh -c \"$host --version\" > /dev/null || { echo \"# --error 0x7f --\"; exit 1; }\n"
        "else sh -c \"gcc --version\" > /dev/null && sh -c \"g++ --version\" > /dev/null || { echo \"# --error 0x7f --\"; exit 1; }; fi\n")


def target(name: str) -> Path:
    """A copy of the image: the tools a build needs and a C compiler, but no C++ compiler."""
    b = T / name / "bin"
    b.mkdir(parents=True)
    for t in TOOLS:
        p = shutil.which(t)
        if p:
            os.symlink(p, b / t)
    (b / "nvcc").write_text(NVCC)
    (b / "nvcc").chmod(0o755)
    return b


proj = T / "fakellama"
proj.mkdir()
(proj / "CMakeLists.txt").write_text(
    "cmake_minimum_required(VERSION 3.18)\nproject(fakellama C CXX)\noption(GGML_CUDA \"\" OFF)\n"
    "option(LLAMA_USE_PREBUILT_UI \"\" ON)\n"
    "add_custom_target(fake-ui-assets ALL COMMAND ${CMAKE_COMMAND} -DHF_ENABLED=${LLAMA_USE_PREBUILT_UI} "
    "-P ${CMAKE_CURRENT_SOURCE_DIR}/ui-assets.cmake)\nadd_executable(fake-server server.cpp)\n"
    "set_target_properties(fake-server PROPERTIES RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin)\n"
    "add_dependencies(fake-server fake-ui-assets)\n")
# like llama.cpp b12389's scripts/ui-assets.cmake with the prebuilt download on, when the archive has index.html only
(proj / "ui-assets.cmake").write_text(
    "if(HF_ENABLED)\n  message(FATAL_ERROR \"UI: current asset files:\\n    index.html\\nUI: missing required "
    "asset(s):\\n    manifest.webmanifest\\n    sw.js\")\nelse()\n  message(STATUS \"UI: embedded 0 assets\")\nendif()\n")
(proj / "server.cpp").write_text("#include <cstdio>\n#include <cstring>\nint main(int c, char **v) { if (c > 1 && "
                                 "!strcmp(v[1], \"--help\")) std::puts(\"--ctx-size N\\n--no-webui\"); return 0; }\n")
HIDE = "-DCMAKE_FIND_USE_CMAKE_SYSTEM_PATH=OFF"  # so CMake only finds compilers on the target's PATH
b1, b2 = target("before"), target("after")
before = {"name": "before", "steps": [
    {"run": f"cmake -S {proj} -B {T}/w1/build -G Ninja -DGGML_CUDA=ON {HIDE}", "kind": "cmake-configure"},
    {"run": f"cmake --build {T}/w1/build", "kind": "cmake-build"}],
    "lookahead": {"install_cxx": f"ln -sf {shutil.which('g++')} {b1}/g++-12 && echo {b1}/g++-12"},  # apt-get install g++-12
    "binaries": {f"{T}/w1/build/bin/fake-server": ["--no-webui"]}}
after = {"name": "after", "build": "full", "steps": [
    {"run": f"ln -sf {shutil.which('g++')} {b2}/g++-12"},  # apt-get install g++-12
    {"run": "CXX=$(command -v g++-12 || command -v g++)"},
    {"run": "export CXX CUDAHOSTCXX=$CXX"},
    {"run": f'cmake -S {proj} -B {T}/w2/build -G Ninja -DGGML_CUDA=ON -DCMAKE_CUDA_HOST_COMPILER="$CXX" '
            f'-DLLAMA_USE_PREBUILT_UI=OFF {HIDE}', "kind": "cmake-configure"},
    {"run": f"cmake --build {T}/w2/build", "kind": "cmake-build"}],
    "binaries": {f"{T}/w2/build/bin/fake-server": ["--no-webui", "--ctx-size"]}}
reports = {}
for name, plan, box in (("before", before, b1), ("after", after, b2)):
    (T / f"{name}.json").write_text(json.dumps(plan))
    subprocess.run([sys.executable, str(runner.__file__), str(T / f"{name}.json"), str(T / f"out-{name}")],
                   env={"PATH": str(box), "HOME": str(T)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=600)
    reports[name] = json.loads((T / f"out-{name}" / "report.json").read_text())
rb, ra = reports["before"], reports["after"]
assert rb["failures"] == 4, runner.text_report(rb)  # the configure, nvcc as it is, nvcc past it, the download step
nv = [f for f in rb["findings"] if f["check"] == "nvcc"]
assert len(nv) == 2 and all(f["status"] == "fail" and "g++: not found" in " ".join(f["why"]) for f in nv), nv
assert "installed (the fix for the missing compiler) but not named for nvcc" in nv[1]["name"], nv[1]
assert any(f["check"] == "image" and f["status"] == "warn" for f in rb["findings"]), "no C++ compiler as delivered"
la = next(f for f in rb["findings"] if f["check"] == "lookahead")
assert la["status"] == "info" and "on the replica only" in la["why"][0], la
assert ra["failures"] == 0, runner.text_report(ra)
assert any(f["check"] == "binary" and f["status"] == "pass" for f in ra["findings"]), runner.text_report(ra)
v = judge.judge(rb, ra)
assert v["verdict"] == "pass" and not v["before_missing"] and not v["after_still_has"], v
assert judge.judge(ra, ra)["verdict"] == "fail"  # a fixed job can't stand in for the broken one
# ---- what the first run on the real image taught (31 Dec)
# the job reads its deadline, bucket and version with no fallback: a plan must give the replica all three
assert pf.needed_metadata((CASE / "job-before.sh").read_text()) == ["bucket", "version", "end"]
for name in ("before", "after"):
    assert '"end": "4102444800"' in (CASE / f"{name}.yaml").read_text()
# llama.cpp lists every asset file before it says which ones are missing: the cause must still reach the report
block = ("CMake Error at /opt/llama.cpp/scripts/ui-assets.cmake:137 (message):\n  UI: current asset files:\n"
         + "".join(f"  _app/immutable/assets/f{i}.js\n" for i in range(40))
         + "  UI: missing required asset(s):\n\n    bundle[hash].js\n    workbox[hash].js\n\nCall Stack (most recent call first):\n")
w = runner.why(block)
assert "UI: missing required asset(s):" in w and "bundle[hash].js" in w and len(w) <= 10, w
# and the judge knows that error by where it's raised, if a report keeps only the listing
cut = {"findings": [{"check": "build-steps", "name": "ui", "status": "fail",
                     "why": ["CMake Error at /opt/llama.cpp/scripts/ui-assets.cmake:137 (message):", "UI: current asset files:"]}]}
assert "web UI download incomplete" in judge.found(cut)
print("test_preflight: ok")
