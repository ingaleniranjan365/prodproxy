"""Local evidence: prodproxy for a project with no production or staging signals.

With production's traces, logs or metrics, prodproxy learns what production does and replays it against a replica.
Without them it does the same loop on what can be observed locally: otel-attach attaches OpenTelemetry to the service
(no code changes), the agent writes a scenario that reproduces the issue (HTTP requests to the running service, and
commands such as the failing test), and prodproxy runs that scenario before and after the fix, with traces and logs.
Everything it reports is marked as local evidence, never as production data.

The scenario lives in .prodproxy/scenario.yaml:

  requests:                 # sent to the running service, `repeat` times each, `concurrency` at a time
    - method: POST
      path: /api/orders
      json: {"sku": "A1", "qty": 2}
      expect_status: 201    # a number or a list; default: any 2xx
      expect_contains: '"status":"created"'
      expect_not_contains: error
  repeat: 10
  concurrency: 4
  commands:                 # run in the project, once per replay, with OpenTelemetry attached where the language allows
    - run: pytest tests/test_orders.py -k duplicate
      expect_exit: 0
      timeout_s: 600
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import yaml

# An archive URL, not git+https: uv installs it without git, which slim containers often lack.
OTEL_ATTACH = "uvx -q --from https://github.com/ingaleniranjan365/otel-attach/archive/refs/heads/main.zip otel-attach"
SIGNAL_KINDS = ("jaeger", "opensearch", "elasticsearch", "loki", "prometheus", "collector")
SCENARIO = ".prodproxy/scenario.yaml"
EVIDENCE = "local: a run on this machine, not production data"


def otel_attach_cmd() -> str:
    return os.environ.get("PRODPROXY_OTEL_ATTACH") or OTEL_ATTACH


def is_local(answers: dict) -> bool:
    return answers.get("mode") == "local"


def signals_in(project: Path) -> list[str]:
    """The observability this repository points at (a Jaeger, OpenSearch, Prometheus...). None: local evidence."""
    from .discover import scan
    try:
        obs = scan(project, "").get("observability") or {}
    except Exception:
        return []
    return [k for k in SIGNAL_KINDS if obs.get(k)]


def detect(project: Path) -> dict | None:
    """otel-attach's detection: services, languages, entry points, how each is started, ports."""
    try:
        r = subprocess.run(f"{otel_attach_cmd()} detect {shlex.quote(str(project.resolve()))}", shell=True, cwd=project, capture_output=True, text=True, timeout=600)
        return json.loads(r.stdout) if r.returncode == 0 else None
    except (subprocess.TimeoutExpired, json.JSONDecodeError):
        return None


def _pick(services: list[dict]) -> dict | None:
    """The service most likely to be the one to run: one with a port, at the root, with a run hint."""
    if not services:
        return None
    return sorted(services, key=lambda s: (s.get("main_port") is None, s.get("path") != ".", not s.get("run_hint")))[0]


def draft(project: Path, detected: dict | None) -> tuple[dict, list[str]]:
    """A complete answers file for local evidence, with no open questions. Every guess is listed in `notes`."""
    services = (detected or {}).get("services") or []
    svc = _pick(services)
    name = (svc or {}).get("name") or project.resolve().name
    notes = ["No production or staging signals found in this repository: prodproxy works from local evidence. "
             "If production has observability elsewhere, call discover_project to connect it instead."]
    a: dict = {"mode": "local", "service": {"name": name, "repo": "."}, "logs": {"mode": "local"},
               "privacy": {"mode": "off"}, "approval": {"policy": "read-only"}}
    if svc and svc.get("main_port") and svc.get("run_hint"):
        cwd = svc.get("path") or "."
        a["replica"] = {"cwd": cwd, "start": svc["run_hint"], "port": svc["main_port"], "health": "tcp",
                        "tracing": {"agent": "otel-attach", "language": svc.get("language"), "service": svc["name"], "service_name": svc["name"]}}
        notes.append(f"Service {svc['name']} ({svc.get('language')}): started with `{svc['run_hint']}` on port "
                     f"{svc['main_port']}, guessed by otel-attach from {', '.join(svc.get('evidence', [])[:3]) or 'the build files'}. "
                     "If the command needs a build first or has placeholders, set replica.build and replica.start.")
        if svc.get("other_entries"):
            notes.append(f"Other entry points: {', '.join(svc['other_entries'][:4])}.")
    else:
        a["replica"] = {"cwd": ".", "kind": "none",
                        "tracing": {"agent": "otel-attach", "language": (services[0].get("language") if services else None)}}
        notes.append("No long-running service with a port was found (a library, a CLI, a compiler...): the scenario's "
                     "commands, such as the failing test, are what prodproxy runs, with OpenTelemetry where the language allows.")
    a["load"] = {"mode": "scenario", "scenario": SCENARIO}
    return a, notes


def write(project: Path) -> dict:
    """Draft and write .prodproxy/answers.yaml for local evidence. Returns the file and what was guessed."""
    project = project.resolve()
    detected = detect(project)
    answers, notes = draft(project, detected)
    out = project / ".prodproxy"
    out.mkdir(exist_ok=True)
    gi = out / ".gitignore"
    if not gi.exists():
        gi.write_text("# prodproxy's working files\nmcp/\n*.db\n*.log\n.env\n")
    target = out / "answers.yaml"
    target.write_text("# Drafted by prodproxy: no production or staging signals found, so it works from local evidence.\n"
                      + "".join(f"#  - {n}\n" for n in notes) + "\n" + yaml.safe_dump(answers, sort_keys=False, width=140))
    sc = project / SCENARIO
    if not sc.exists():
        sc.write_text("# What reproduces the issue: write it from the issue before the 'before' replay (format: prodproxy/local.py).\n"
                      "requests: []\nrepeat: 10\nconcurrency: 4\ncommands: []\n")
    return {"answers_file": str(target), "mode": "local", "scenario_file": str(sc), "notes": notes,
            "detected": [{k: s.get(k) for k in ("name", "language", "frameworks", "run_hint", "main_port")}
                         for s in (detected or {}).get("services", [])][:5],
            "otel_attach": "ok" if detected is not None else "could not run otel-attach (uv and network needed); no traces"}


def attach_wrapper(project: Path, service: str = "") -> str | None:
    """otel-attach in host mode, exporting to prodproxy's trace store: the wrapper that runs a command with OpenTelemetry."""
    svc = f" --service {service}" if service else ""
    r = subprocess.run(f"{otel_attach_cmd()} attach {shlex.quote(str(project.resolve()))} --mode host --without jaeger,prometheus,opensearch,grafana --force{svc}",
                       shell=True, cwd=project, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        return None
    w = sorted(project.glob(".observability/**/run-with-otel.sh"))
    return str(w[0]) if w else None


def _cache() -> Path:
    return Path(os.environ.get("PRODPROXY_CACHE") or Path.home() / ".cache" / "prodproxy") / "otel"


def _ensure_python(project: Path) -> Path | None:
    """OpenTelemetry for Python in prodproxy's cache, outside the project and its environment. A sitecustomize.py on
    PYTHONPATH appends it to sys.path (after the project's own packages, so their versions win) and starts the
    auto-instrumentation; if anything fails there, the command runs untraced rather than breaking."""
    probe = subprocess.run("python3 -c 'import sys, importlib.metadata as m\n"
                           "try: api = m.version(\"opentelemetry-api\")\nexcept Exception: api = \"\"\n"
                           "print(\"%d.%d\" % sys.version_info[:2], api)'", shell=True, cwd=project,
                           capture_output=True, text=True).stdout.split()
    v, api = (probe + ["unknown", ""])[:2] if probe else ("unknown", "")
    # the project's own opentelemetry-api wins on sys.path, so the SDK must be the release that goes with it:
    # SDK 1.N pairs with the distro and instrumentations 0.(N+21)bX
    base = _cache() / f"python{v}-api{api or 'none'}"
    lib, boot = base / "lib", base / "boot"
    if not (boot / "sitecustomize.py").exists():
        py = "python3"
        pkgs = "opentelemetry-distro opentelemetry-exporter-otlp-proto-http"
        if api.count(".") >= 1 and api.split(".")[0] == "1" and api.split(".")[1].isdigit():
            n = int(api.split(".")[1])
            pkgs = (f"'opentelemetry-sdk=={api}' 'opentelemetry-exporter-otlp-proto-http=={api}' "
                    f"'opentelemetry-distro>=0.{n + 21}b0,<0.{n + 22}' 'opentelemetry-instrumentation>=0.{n + 21}b0,<0.{n + 22}'")
        r = subprocess.run(f"{py} -m pip install -q --disable-pip-version-check --target {lib} {pkgs} || "
                           f"uv pip install -q --python {py} --target {lib} {pkgs}", shell=True, cwd=project,
                           capture_output=True, text=True, timeout=900)
        if r.returncode != 0:
            return None
        # instrumentations for the libraries this project actually has (requests, httpx, fastapi, sqlalchemy...)
        q = subprocess.run(f"{py} -c \"import sys; sys.path.append('{lib}'); from opentelemetry.instrumentation.bootstrap import run; "
                           f"sys.argv=['b','-a','requirements']; run()\"", shell=True, cwd=project, capture_output=True,
                           text=True, timeout=300)
        extra = " ".join(x for x in q.stdout.split() if x.startswith("opentelemetry-"))
        if extra:
            subprocess.run(f"{py} -m pip install -q --disable-pip-version-check --target {lib} {extra} || "
                           f"uv pip install -q --python {py} --target {lib} {extra}", shell=True, cwd=project,
                           capture_output=True, text=True, timeout=900)
        boot.mkdir(parents=True, exist_ok=True)
        (boot / "sitecustomize.py").write_text(
            "import sys\n"
            f"sys.path.append({str(lib)!r})\n"
            "try:\n"
            "    from opentelemetry.instrumentation.auto_instrumentation import initialize\n"
            "    initialize()\n"
            "except Exception as e:  # never break the command being observed\n"
            "    sys.stderr.write(f'prodproxy: running without OpenTelemetry ({type(e).__name__}: {e})\\n')\n")
    return boot


def _ensure_node(project: Path) -> Path | None:
    """Node's auto-instrumentations in prodproxy's cache, outside the project's node_modules and package.json."""
    base = _cache() / "node"
    pkg = base / "node_modules" / "@opentelemetry" / "auto-instrumentations-node"
    if not (pkg / "package.json").exists():
        base.mkdir(parents=True, exist_ok=True)
        r = subprocess.run("npm install --silent --no-audit --no-fund --prefix . @opentelemetry/api "
                           "@opentelemetry/auto-instrumentations-node", shell=True, cwd=base, capture_output=True,
                           text=True, timeout=900)
        if r.returncode != 0:
            return None
    # the file the package's "./register" export points at (dist/register.cjs today, register.js in older releases)
    try:
        exp = json.loads((pkg / "package.json").read_text()).get("exports", {}).get("./register")
        rel = exp if isinstance(exp, str) else (exp.get("require", {}).get("default") if isinstance(exp.get("require"), dict)
                                               else exp.get("require") or exp.get("default"))
    except (OSError, json.JSONDecodeError, AttributeError):
        rel = None
    for cand in ([rel] if rel else []) + ["register.js", "build/src/register.js"]:
        if (pkg / cand).exists():
            return (pkg / cand).resolve()
    return None


def traced(project: Path, language: str | None, cmd: str, env: dict, service_name: str = "") -> tuple[str, str]:
    """`cmd` with OpenTelemetry attached for its language, exporting to the endpoint already in env (prodproxy's trace
    store). Changes nothing in the project: Python and Node get OpenTelemetry from prodproxy's cache (~/.cache/prodproxy/otel), Java gets
    otel-attach's wrapper (the OpenTelemetry Java agent). Returns the command and a note on what was attached."""
    env.setdefault("OTEL_SERVICE_NAME", service_name or project.name)
    env.update({"OTEL_TRACES_EXPORTER": "otlp", "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
                "OTEL_METRICS_EXPORTER": "none", "OTEL_LOGS_EXPORTER": env.get("OTEL_LOGS_EXPORTER", "none"),
                "OTEL_BSP_SCHEDULE_DELAY": "500"})
    lang = (language or "").lower()
    if lang == "python":
        boot = _ensure_python(project)
        if boot:
            env["PYTHONPATH"] = f"{boot}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else str(boot)
            env.update({"OTEL_PYTHON_LOG_CORRELATION": "true", "OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED": "true"})
            return cmd, "python: OpenTelemetry auto-instrumentation, installed outside the project"
        return cmd, "python: could not install OpenTelemetry (pip or uv and network needed); running untraced"
    if lang in ("node", "javascript", "typescript"):
        reg = _ensure_node(project)
        if reg:
            env["NODE_OPTIONS"] = f"{env.get('NODE_OPTIONS', '')} --require {reg}".strip()
            return cmd, "node: OpenTelemetry auto-instrumentations, installed outside the project"
        return cmd, "node: could not install the auto-instrumentations (npm and network needed); running untraced"
    if lang in ("java", "kotlin", "scala"):
        w = attach_wrapper(project)
        if w:
            return f"bash {w} {cmd}", "java: the OpenTelemetry Java agent, through otel-attach's wrapper"
        return cmd, "java: otel-attach could not write its wrapper; running untraced"
    return cmd, f"{lang or 'unknown language'}: no automatic instrumentation; running untraced (an SDK in the code still exports)"


def load_scenario(project: Path, answers: dict) -> dict:
    p = project / (answers.get("load", {}).get("scenario") or SCENARIO)
    if not p.exists():
        return {}
    return yaml.safe_load(p.read_text()) or {}


def _expect(req: dict, status: int, body: str) -> str | None:
    want = req.get("expect_status")
    if want is None:
        if not 200 <= status < 300:
            return f"status {status}, expected 2xx"
    elif status not in (want if isinstance(want, list) else [want]):
        return f"status {status}, expected {want}"
    if req.get("expect_contains") and str(req["expect_contains"]) not in body:
        return f"body lacks {req['expect_contains']!r}"
    if req.get("expect_not_contains") and str(req["expect_not_contains"]) in body:
        return f"body contains {req['expect_not_contains']!r}"
    return None


def _send(base: str, req: dict) -> tuple[bool, float, dict | None]:
    t = time.perf_counter()
    try:
        r = httpx.request(req.get("method", "GET"), base + req.get("path", "/"), headers=req.get("headers"),
                          json=req.get("json"), content=req.get("body"), timeout=float(req.get("timeout_s", 30)))
        why = _expect(req, r.status_code, r.text)
        ms = (time.perf_counter() - t) * 1000
        return why is None, ms, None if why is None else {"request": f"{req.get('method', 'GET')} {req.get('path', '/')}",
                                                          "why": why, "body": r.text[:300]}
    except httpx.HTTPError as e:
        return False, (time.perf_counter() - t) * 1000, {"request": f"{req.get('method', 'GET')} {req.get('path', '/')}",
                                                         "why": f"{type(e).__name__}: {e}"}


def run_scenario(project: Path, answers: dict, port: int | None, trace_endpoint: str) -> dict:
    """Run the scenario once: its requests against the service, then its commands. Same keys as a production replay
    (requests, ok, error_rate, latency_ms), plus failures and commands, all marked as local evidence."""
    sc = load_scenario(project, answers)
    reqs, cmds = sc.get("requests") or [], sc.get("commands") or []
    if not reqs and not cmds:
        return {"evidence": EVIDENCE, "requests": 0, "ok": 0, "error_rate": None,
                "scenario_error": f"{SCENARIO} has no requests and no commands: write what reproduces the issue first"}
    out: dict = {"evidence": EVIDENCE}
    if reqs:
        if not port:
            out["scenario_error"] = "the scenario has requests but no service is running (replica.kind is none)"
        else:
            base = f"http://127.0.0.1:{port}"
            jobs = [r for r in reqs for _ in range(int(sc.get("repeat", 10)))]
            with ThreadPoolExecutor(max_workers=int(sc.get("concurrency", 4))) as ex:
                res = list(ex.map(lambda r: _send(base, r), jobs))
            lat = sorted(ms for _, ms, _ in res)
            pick = lambda p: round(lat[min(len(lat) - 1, int(round(p * (len(lat) - 1))))]) if lat else None
            ok = sum(1 for good, _, _ in res if good)
            fails = [f for _, _, f in res if f]
            out.update({"requests": len(res), "ok": ok, "error_rate": round(1 - ok / len(res), 3) if res else None,
                        "latency_ms": {"p50": pick(.5), "p95": pick(.95), "max": round(lat[-1]) if lat else None},
                        "failures": fails[:5], "failure_count": len(fails)})
    results = []
    t = answers.get("replica", {}).get("tracing") or {}
    for c in cmds:
        run = c["run"] if isinstance(c, dict) else str(c)
        c = c if isinstance(c, dict) else {}
        env = {**os.environ, "OTEL_EXPORTER_OTLP_ENDPOINT": trace_endpoint, "OTEL_LOGS_EXPORTER": "otlp"}
        cmd, note = (traced(project, t.get("language"), run, env, t.get("service_name") or answers.get("service", {}).get("name", ""))
                     if c.get("traced", True) else (run, "untraced (traced: false)"))
        t0 = time.time()
        try:
            r = subprocess.run(cmd, shell=True, cwd=project, env=env, capture_output=True, text=True, timeout=int(c.get("timeout_s", 600)))
            code, text = r.returncode, (r.stdout + r.stderr)
        except subprocess.TimeoutExpired as e:
            code, text = None, f"timed out after {c.get('timeout_s', 600)}s: {(e.stdout or b'')[-1000:]!r}"
        why = None
        if code != int(c.get("expect_exit", 0)):
            why = f"exit {code}, expected {c.get('expect_exit', 0)}"
        elif c.get("expect_output_contains") and str(c["expect_output_contains"]) not in text:
            why = f"output lacks {c['expect_output_contains']!r}"
        results.append({"run": run, "ok": why is None, "why": why, "exit": code, "seconds": round(time.time() - t0, 1),
                        "tracing": note, "output_tail": text[-1500:]})
    if results:
        out["commands"] = results
        if not reqs:
            ok = sum(1 for x in results if x["ok"])
            out.update({"requests": len(results), "ok": ok, "error_rate": round(1 - ok / len(results), 3)})
    return out
