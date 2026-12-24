"""The project's own tests, run before and after a fix: a cheap check that the fix didn't break anything else.

detect() finds the commands a repository already uses (unit, and integration or end-to-end where they're separate);
run() runs them and pulls out the failing test names; regressions() compares two runs. Any test that passed before
and fails after is a regression, and a fix with regressions isn't proven.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

# Failing-test lines in the common runners' output, each with the test's name in group 1.
FAIL_PATTERNS = [
    re.compile(r"^FAILED (\S+)", re.M),                      # pytest -rf summary: FAILED tests/test_x.py::test_y
    re.compile(r"^ERROR (\S+::\S+)", re.M),                  # pytest collection/setup errors
    re.compile(r"^(?:FAIL|ERROR): (\S+ \(\S+\))", re.M),       # unittest: FAIL: test_x (pkg.T.test_x)
    re.compile(r"^\s*--- FAIL: (\S+)", re.M),                # go test
    re.compile(r"^test (\S+) \.\.\. FAILED", re.M),          # cargo test
    re.compile(r"^\s*●\s+(.+?)\s*$", re.M),                  # jest: ● Suite › test
    re.compile(r"^\s*(?:×|✗|✕)\s+(.+?)(?:\s+\d+ms)?\s*$", re.M),  # vitest/jest/mocha cross marks
    re.compile(r"^\[ERROR\]\s+(\S+\.\S+)(?::\d+)?\s", re.M),  # maven surefire: [ERROR]   FooTest.testBar:42
    re.compile(r"^(\S+) > (.+) FAILED$", re.M),              # gradle: FooTest > testBar FAILED
]


def _read(p: Path) -> str:
    try:
        return p.read_text(errors="replace")
    except OSError:
        return ""


def detect(project: Path) -> list[dict]:
    """[{run, kind}] for the tests this repository already runs, best guess first. kind: unit, integration, e2e."""
    p, cmds = Path(project), []

    def add(run, kind="unit"):
        if run not in [c["run"] for c in cmds]:
            cmds.append({"run": run, "kind": kind})

    pkg = p / "package.json"
    if pkg.is_file():
        try:
            scripts = json.loads(_read(pkg)).get("scripts", {})
        except json.JSONDecodeError:
            scripts = {}
        runner = "pnpm" if (p / "pnpm-lock.yaml").exists() else "yarn" if (p / "yarn.lock").exists() else "npm"
        for name in scripts:
            low = name.lower()
            if low in ("test", "test:unit", "unit"):
                add(f"{runner} run {name}", "unit")
            elif "integration" in low or low in ("test:int", "test:api"):
                add(f"{runner} run {name}", "integration")
            elif "e2e" in low or "end-to-end" in low:
                add(f"{runner} run {name}", "e2e")
    if (p / "pyproject.toml").is_file() or (p / "pytest.ini").is_file() or (p / "setup.cfg").is_file() or (p / "tests").is_dir():
        if any((p / d).is_dir() for d in ("tests", "test")) or "pytest" in _read(p / "pyproject.toml"):
            prefix = "uv run " if (p / "uv.lock").exists() else ""
            add(f"{prefix}python -m pytest -q -rf", "unit")
            for d in ("tests/integration", "tests/e2e", "integration_tests", "e2e"):
                if (p / d).is_dir():
                    add(f"{prefix}python -m pytest -q -rf {d}", "e2e" if "e2e" in d else "integration")
    if (p / "go.mod").is_file():
        add("go test ./...", "unit")
    if (p / "Cargo.toml").is_file():
        add("cargo test", "unit")
    if (p / "pom.xml").is_file():
        add(("./mvnw" if (p / "mvnw").exists() else "mvn") + " -q test", "unit")
        if "failsafe" in _read(p / "pom.xml"):
            add(("./mvnw" if (p / "mvnw").exists() else "mvn") + " -q verify", "integration")
    if (p / "build.gradle").is_file() or (p / "build.gradle.kts").is_file():
        g = "./gradlew" if (p / "gradlew").exists() else "gradle"
        add(f"{g} test", "unit")
        text = _read(p / "build.gradle") + _read(p / "build.gradle.kts")
        if "integrationTest" in text:
            add(f"{g} integrationTest", "integration")
    mk = _read(p / "Makefile")
    if re.search(r"^test:", mk, re.M) and not cmds:
        add("make test", "unit")
    if re.search(r"^(integration|e2e)[-_]?test\w*:", mk, re.M):
        name = re.search(r"^((?:integration|e2e)[-_]?test\w*):", mk, re.M).group(1)
        add(f"make {name}", "e2e" if name.startswith("e2e") else "integration")
    return cmds


def failing(output: str) -> list[str]:
    names = []
    for pat in FAIL_PATTERNS:
        for m in pat.finditer(output):
            n = " > ".join(g for g in m.groups() if g).strip()
            if n and n not in names and len(n) < 300:
                names.append(n)
    return names


def run(project: Path, cmds: list[dict], timeout_s: int = 1800) -> list[dict]:
    out = []
    for c in cmds:
        t0 = time.time()
        try:
            r = subprocess.run(c["run"], shell=True, cwd=project, capture_output=True, text=True, timeout=timeout_s)
            text, code = (r.stdout or "") + "\n" + (r.stderr or ""), r.returncode
        except subprocess.TimeoutExpired as e:
            text, code = (e.stdout or "") if isinstance(e.stdout, str) else "", None
        out.append({"run": c["run"], "kind": c.get("kind", "unit"), "exit": code, "ok": code == 0,
                    "seconds": round(time.time() - t0, 1), "failing": failing(text)[:200],
                    "tail": text[-1500:], "timed_out": code is None})
    return out


def regressions(before: list[dict], after: list[dict]) -> dict:
    """Tests that passed before and fail after; suites that went from green to red."""
    by = {b["run"]: b for b in before}
    new, red = [], []
    for a in after:
        b = by.get(a["run"])
        if b is None:
            continue
        new += [n for n in a["failing"] if n not in b["failing"]]
        if b["ok"] and not a["ok"]:
            red.append(a["run"])
    fixed = [n for b in before for n in b["failing"] if not any(n in a["failing"] for a in after)]
    return {"new_failures": new, "suites_now_failing": red, "now_passing": fixed,
            "regressed": bool(new or red)}

