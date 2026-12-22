"""Discovery first: read a project and draft prodproxy's answers file, so the developer only answers what can't be found.

    prodproxy discover --project . --service checkout        # or the discover_project MCP tool

It reads the repository, never the network: compose files (services, build contexts, ports, environment variable
names, the network), Dockerfiles, build files and languages, OpenTelemetry in code and config, the observability
stack it can see (Jaeger, Prometheus, OpenSearch, an OTel Collector), proto and OpenAPI files. From that it drafts
an answers file with every guess marked, plus the questions only the developer can answer (which service, where
production's signals really are, the read-only logins). Secrets are never copied: environment values that look like
credentials are passed through by name.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import yaml

from .sources import traces as tsrc

SKIP = {".git", ".venv", "venv", "node_modules", "__pycache__", "target", "build", "dist", ".gradle", ".idea", ".prodproxy",
        "vendor", ".next", ".cache"}
SECRETISH = re.compile(r"PASS|SECRET|TOKEN|KEY|CREDENTIAL|PRIVATE|AUTH", re.I)
LANGS = {"go.mod": "go", "pom.xml": "java", "build.gradle": "java", "build.gradle.kts": "kotlin", "build.sbt": "scala",
         "package.json": "node", "pyproject.toml": "python", "requirements.txt": "python", "Cargo.toml": "rust",
         "Gemfile": "ruby", "composer.json": "php"}
OBSERVABILITY = {"jaeger": ("jaeger",), "collector": ("otel-collector", "otelcol", "opentelemetry-collector"),
                 "prometheus": ("prometheus",), "opensearch": ("opensearch",), "elasticsearch": ("elasticsearch",),
                 "loki": ("loki",), "tempo": ("tempo",), "grafana": ("grafana",)}
VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::?-([^}]*))?\}")  # ${NAME}, ${NAME:-default} or ${NAME-default} in compose files


def _walk(root: Path, max_files: int = 20000):
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP and not d.startswith(".")]
        for f in filenames:
            n += 1
            if n > max_files:
                return
            yield Path(dirpath) / f


def _dotenv(root: Path) -> dict:
    env: dict[str, str] = {}
    for name in (".env", ".env.override"):
        p = root / name
        if p.exists():
            for line in p.read_text(errors="ignore").splitlines():
                m = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)", line)
                if m and not line.lstrip().startswith("#"):
                    env[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    for _ in range(3):  # values can refer to earlier ones: CART_ADDR=${CART_HOST}:${CART_PORT}
        env = {k: _sub(v, env) for k, v in env.items()}
    return env


def _sub(v, env: dict):
    """Resolve ${VAR} from the project's .env, the way compose does; unknown variables keep their default or stay as is."""
    if not isinstance(v, str):
        return v
    return VAR.sub(lambda m: env.get(m.group(1), m.group(2) if m.group(2) is not None else m.group(0)), v)


def _ports(spec, env: dict) -> list[int]:
    out = []
    for p in spec or []:
        if isinstance(p, dict):
            t = p.get("target")
        else:
            t = str(_sub(str(p), env)).split("/")[0].split(":")[-1]
        try:
            out.append(int(str(t).split("-")[0]))
        except (TypeError, ValueError):
            pass
    return out


def _env_names(spec, env: dict) -> dict:
    """Compose environment as {NAME: value or None}; values that look like secrets become None (passed through by name)."""
    items = spec.items() if isinstance(spec, dict) else [(e.split("=", 1) + [None])[:2] for e in (spec or [])]
    out = {}
    for k, v in items:
        k = str(k)
        if v is None:  # `- NAME`: compose passes NAME through from its environment, which includes .env
            v = env.get(k)
        out[k] = None if (v is None or SECRETISH.search(k)) else _sub(str(v), env)
    return out


def compose(root: Path) -> dict:
    """Services across the project's compose files (later files override earlier ones, like compose does)."""
    files = sorted({p for pat in ("compose*.y*ml", "docker-compose*.y*ml") for p in root.glob(pat)},
                   key=lambda p: (("override" in p.name), len(p.name)))
    env = _dotenv(root)
    services: dict[str, dict] = {}
    name, network = None, None
    for f in files:
        try:
            doc = yaml.safe_load(f.read_text()) or {}
        except yaml.YAMLError:
            continue
        name = doc.get("name") or name
        nets = doc.get("networks") or {}
        if isinstance(nets.get("default"), dict) and nets["default"].get("name"):
            network = _sub(nets["default"]["name"], env)
        for svc, spec in (doc.get("services") or {}).items():
            spec = spec or {}
            cur = services.setdefault(svc, {"files": []})
            cur["files"].append(f.name)
            if spec.get("image"):
                cur["image"] = _sub(spec["image"], env)
            if spec.get("container_name"):
                cur["container_name"] = _sub(spec["container_name"], env)
            b = spec.get("build")
            if b:
                ctx = b if isinstance(b, str) else b.get("context", ".")
                df = None if isinstance(b, str) else b.get("dockerfile")
                cur["build"] = {"context": _sub(ctx, env), "dockerfile": _sub(df, env) if df else None}
            if spec.get("ports"):
                cur["ports"] = _ports(spec["ports"], env)
            if spec.get("expose"):
                cur["expose"] = _ports(spec["expose"], env)
            if spec.get("environment"):
                cur.setdefault("environment", {}).update(_env_names(spec["environment"], env))
            if spec.get("depends_on"):
                d = spec["depends_on"]
                cur["depends_on"] = sorted(set(cur.get("depends_on", [])) | set(d if isinstance(d, list) else d.keys()))
    proj = name or root.resolve().name.lower()
    return {"files": [f.name for f in files], "project": proj, "network": network or f"{proj}_default", "services": services}


def _service_dir(root: Path, svc: dict) -> Path | None:
    b = svc.get("build") or {}
    if b.get("dockerfile"):
        df = (root / b.get("context", ".") / b["dockerfile"]).resolve()
        if not df.exists():
            df = (root / b["dockerfile"]).resolve()
        return df.parent if df.exists() else None
    if b.get("context"):
        return (root / b["context"]).resolve()
    return None


def _dockerfile(root: Path, svc: dict) -> str | None:
    b = svc.get("build") or {}
    for cand in ((root / b.get("context", ".") / b["dockerfile"]) if b.get("dockerfile") else None,
                 (root / b["dockerfile"]) if b.get("dockerfile") else None,
                 (root / b.get("context", ".") / "Dockerfile") if b else None):
        if cand and cand.exists():
            return os.path.relpath(cand.resolve(), root.resolve())
    return None


def _grep(paths, rx: re.Pattern, limit: int = 400_000) -> list[str]:
    hits = []
    for p in paths:
        try:
            if p.stat().st_size <= limit and rx.search(p.read_text(errors="ignore")):
                hits.append(str(p))
        except OSError:
            pass
    return hits


def scan(project: Path, service: str = "") -> dict:
    root = project.resolve()
    files = list(_walk(root))
    langs = sorted({LANGS[f.name] for f in files if f.name in LANGS})
    comp = compose(root)
    svcs = comp["services"]
    obs = {k: sorted(s for s in svcs if any(n in s.lower() or n in str(svcs[s].get("image", "")).lower() for n in names))
           for k, names in OBSERVABILITY.items()}
    obs = {k: v for k, v in obs.items() if v}
    app = [s for s, v in svcs.items() if v.get("build") and not any(s in v2 for v2 in obs.values())]
    protos = [os.path.relpath(f, root) for f in files if f.suffix == ".proto"][:10]
    openapi = [os.path.relpath(f, root) for f in files if re.match(r"(openapi|swagger).*\.(ya?ml|json)$", f.name, re.I)][:5]
    chosen = service if service in svcs else (app[0] if len(app) == 1 else "")
    info = {"project": str(root), "languages": langs, "compose": {k: comp[k] for k in ("files", "project", "network")},
            "app_services": app, "observability": obs, "proto_files": protos, "openapi_files": openapi,
            "service": service or chosen, "service_found_in_compose": bool(chosen)}
    if chosen:
        sv = svcs[chosen]
        sdir = _service_dir(root, sv) or root
        sfiles = [f for f in files if str(f).startswith(str(sdir))]
        info["service_detail"] = {
            "dir": os.path.relpath(sdir, root), "dockerfile": _dockerfile(root, sv), "image": sv.get("image"),
            "container_name": sv.get("container_name"), "ports": sv.get("ports") or sv.get("expose") or [],
            "environment": sv.get("environment", {}), "depends_on": sv.get("depends_on", []),
            "language": next((LANGS[f.name] for f in sfiles if f.name in LANGS), langs[0] if langs else None),
            "grpc": bool(_grep([f for f in sfiles if f.suffix in (".go", ".java", ".kt", ".py", ".ts", ".js", ".cs", ".rs")][:400],
                               re.compile(r"grpc\.NewServer|io\.grpc|grpc\.server\(|@grpc/grpc-js|Grpc\.AspNetCore|tonic::"))),
            "grpc_health_probe": bool(_grep([f for f in sfiles if f.name.startswith("Dockerfile")], re.compile(r"grpc_health_probe"))),
            "otel_sdk": bool(_grep([f for f in sfiles if f.suffix in (".go", ".java", ".kt", ".py", ".ts", ".js", ".cs", ".rs", ".mod", ".xml", ".toml", ".json")][:600],
                                   re.compile(r"go\.opentelemetry\.io|io\.opentelemetry|opentelemetry-sdk|@opentelemetry/sdk|OpenTelemetry\.|opentelemetry::"))),
            "http_health": next((m for m in ("/actuator/health", "/healthz", "/health", "/ready") if _grep(sfiles[:600], re.compile(re.escape(m)))), None),
        }
    elif not svcs:
        info["service_detail"] = {"dir": ".", "language": langs[0] if langs else None,
                                  "http_health": next((m for m in ("/actuator/health", "/healthz", "/health") if _grep(files[:800], re.compile(re.escape(m)))), None)}
    t = tsrc.detect(root)
    info["tracing"] = {"found": t["tracing_found"], "hints": {k: v[:3] for k, v in t["code_hints"].items()}}
    logs_index = _grep([f for f in files if f.suffix in (".yml", ".yaml") and "otel" in f.name.lower()], re.compile(r"logs_index:"))
    if logs_index:
        m = re.search(r"logs_index:\s*\"?([\w.-]+)", Path(logs_index[0]).read_text(errors="ignore"))
        info["logs_index"] = (m.group(1) + "-*") if m else None
    return info


def _rt() -> str:
    return "podman" if shutil.which("podman") else "docker"


def draft(info: dict) -> tuple[dict, list[str]]:
    """(answers, questions) from a scan. Every guess is something the developer can correct in the file."""
    rt = _rt()
    host = "host.containers.internal" if rt == "podman" else "host.docker.internal"
    no_compose = not info.get("compose", {}).get("files")
    svc = info.get("service") or (Path(info["project"]).name if no_compose else "my-service")
    d = info.get("service_detail") or {}
    obs = info.get("observability", {})
    q: list[str] = []
    a: dict = {"task": "TODO: what users see, since when, and the objective (reproduce, root-cause, fix, prove the fix)",
               "service": {"name": svc, "repo": d.get("dir", "."), "dependencies": [f"{x} (compose service)" for x in d.get("depends_on", [])]}}
    if not info.get("service") and not no_compose:
        q.append(f"Which service should prodproxy replicate? Candidates with a build in this repo: {info.get('app_services') or 'none found'}.")

    def port_of(name: str, port: int) -> str:
        return "{" + rt + "_port:" + name + ":" + str(port) + "}"

    if obs.get("jaeger"):
        j = obs["jaeger"][0]
        a["production_traces"] = {"mode": "jaeger", "base_url": f"http://{port_of(j, 16686)}", "service": svc,
                                  "operation": "TODO: the request operation users hit, e.g. oteldemo.CheckoutService/PlaceOrder",
                                  "lookback": "1h", "limit": 200, "incident_lookback": "6h"}
        q.append(f"Jaeger found locally ({j}). Is that where production's traces are, or is production's Jaeger elsewhere (URL)? "
                 "If its UI is served under a path (e.g. /jaeger/ui), add it to base_url.")
    else:
        q.append("Where are production's traces (Jaeger URL), if any? Without them prodproxy learns traffic from logs instead.")
    if obs.get("opensearch"):
        o = obs["opensearch"][0]
        a["logs"] = {"mode": "opensearch", "base_url": f"https://{port_of(o, 9200)}", "index": info.get("logs_index") or "TODO: e.g. otel-logs-*",
                     "service": svc, "user": "prodproxy", "password_env": "PRODPROXY_LOGS_PASSWORD", "insecure_tls": True, "lookback_hours": 6}
        q.append("Application logs: OpenSearch found. Create a login whose role can only read the log indexes, and export its password "
                 "as PRODPROXY_LOGS_PASSWORD (examples/otel-demo/opensearch-readonly.sh in prodproxy shows how). Is this production's OpenSearch?")
    elif obs.get("elasticsearch") or obs.get("loki"):
        q.append(f"Logs are in {'Elasticsearch' if obs.get('elasticsearch') else 'Loki'}, which prodproxy doesn't read yet. Can you export a sample to a JSON-lines file?")
    else:
        q.append("Where are production's application logs (OpenSearch, a file, OpenObserve)? prodproxy needs a read-only way in.")
        if not obs.get("jaeger"):
            a["logs"] = {"mode": "stated", "rate_rps": "TODO: requests per second in production",
                         "latency_ms": {"p50": "TODO", "p95": "TODO"},
                         "payload_bytes": {"p50": "TODO: typical request size", "p99": "TODO", "max": "TODO: the biggest you know of"},
                         "error_rate": "TODO", "symptoms": "TODO: what users see", "incidents": ["TODO: what happened, and when"]}
            q.append("No production observability found here. If production has none, or you'd rather not connect prodproxy to it, "
                     "describe production in logs (mode: stated): traffic, sizes, errors, what users see. prodproxy reproduces "
                     "the bug under those conditions, and marks them as stated, not measured. The replica can get its own "
                     "traces from otel-attach (replica.tracing.agent: otel-attach).")
    if obs.get("prometheus"):
        a["metrics"] = {"mode": "prometheus", "base_url": f"http://{port_of(obs['prometheus'][0], 9090)}",
                        "queries": [f'sum(rate(traces_span_metrics_calls_total{{service_name="{svc}"}}[5m])) by (span_name)']}
    a["approval"] = {"policy": "read-only"}

    ports = d.get("ports") or []
    cport = ports[0] if ports else None
    rport = 15000 + (cport or 0) % 1000 + 1
    if d.get("dockerfile"):
        image = f"localhost/prodproxy/{svc}-replica:dev"
        envs = []
        for k, v in (d.get("environment") or {}).items():
            if k.startswith("OTEL_"):
                continue
            envs.append(f"-e {k}" if v is None else f"-e {k}={v}")
        net = info["compose"]["network"]
        a["replica"] = {
            "cwd": ".",
            "build": f"{rt} build -t {image} -f {d['dockerfile']} .",
            "cleanup": f"{rt} rm -f {svc}-replica",
            "start": " ".join([f"{rt} run --rm --name {svc}-replica --network {net}", f"-p {{port}}:{cport}" if cport else "",
                               *envs, f"-e OTEL_SERVICE_NAME={svc}-replica -e OTEL_EXPORTER_OTLP_ENDPOINT=http://{host}:4318",
                               "-e OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf -e OTEL_LOGS_EXPORTER=otlp -e OTEL_METRICS_EXPORTER=none", image]).replace("  ", " "),
            "port": rport,
            "health": (f"cmd: {rt} exec {svc}-replica /bin/grpc_health_probe -addr=:{cport}" if d.get("grpc_health_probe") else
                       "tcp" if d.get("grpc") or not d.get("http_health") else d["http_health"]),
            "health_timeout_s": 120,
            "tracing": {"agent": "sdk" if d.get("otel_sdk") else ("java" if d.get("language") in ("java", "kotlin", "scala") else "sdk"), "bind": "0.0.0.0"},
        }
        if d.get("language") in ("java", "kotlin", "scala") and not d.get("otel_sdk"):
            a["replica"]["tracing"]["jar"] = "TODO: path to opentelemetry-javaagent.jar inside the image"
            q.append("The service is on the JVM without an OpenTelemetry SDK: add the OpenTelemetry Java agent to its image (or tell me where it is).")
        if any(v is None for v in (d.get("environment") or {}).values()):
            q.append("Some of the service's settings have no value in the repo or look like secrets, so the replica passes them through "
                     f"from your shell by name: {[k for k, v in d['environment'].items() if v is None]}. Export non-production values for "
                     "the ones it needs, or delete them from replica.start.")
        q.append(f"The replica runs as a container on the '{net}' network next to the real dependencies; check that this is the network your compose stack uses.")
    else:
        lang = d.get("language")
        start = {"python": "TODO: e.g. uv run uvicorn app.main:app --port {port}", "node": "PORT={port} npm start",
                 "java": "./mvnw spring-boot:run -Dspring-boot.run.arguments=--server.port={port}",
                 "go": "TODO: e.g. PORT={port} go run ."}.get(lang, "TODO: command to start the service on {port}")
        a["replica"] = {"cwd": d.get("dir", "."), "start": start, "port": 18080, "health": d.get("http_health") or "/healthz",
                        "tracing": {"agent": {"python": "python", "java": "java"}.get(lang, "sdk")}}
        q.append("How do you start the service locally? The replica's start command is a guess.")
    if d.get("grpc") or info.get("proto_files"):
        a["load"] = {"script": "TODO: a script that sends gRPC requests to $REPLICA_ADDR at $RPS for $DURATION_S seconds and prints a JSON summary "
                               "(examples/otel-demo/checkout_load.py in prodproxy is one)", "env": {"PROTO": (info.get("proto_files") or ["TODO"])[0]},
                     "scale": 1.0, "concurrency": 2}
        q.append("The service speaks gRPC: which request should the load send? prodproxy needs a small load script (or let your agent write one from the .proto).")
    else:
        a["load"] = {"path": "TODO: e.g. /api/orders", "method": "POST", "scale": 1.0, "concurrency": 2}
        if info.get("openapi_files"):
            q.append(f"Which endpoint should the load hit? OpenAPI spec found: {info['openapi_files'][0]}.")
        else:
            q.append("Which endpoint should the load hit, and with what body?")
    if obs.get("collector") or obs.get("jaeger"):
        a.setdefault("replica", {}).setdefault("faults", [])
        a["replica"]["faults"] = []  # filled in once an incident is known: see examples/otel-demo/checkout.answers.yaml
    # privacy: production values reach the agent only as synthetic stand-ins; review is the developer's choice
    a["privacy"] = {"mode": "synthesize", "review": False, "keep": [], "sensitive": [], "drop": []}
    q.append("Should you see what the agent will get from production before it gets it? Personal and secret values are "
             "replaced with synthetic stand-ins either way; with privacy.review: true you also approve or drop each source "
             "first. Fields that hold personal data under unusual names go under privacy.sensitive (or privacy.drop).")
    q.append("Is there a staging (non-production) database for this service, or for the data pipeline that feeds it? "
             "A few of its rows, next to production's signals, often explain business-logic bugs. prodproxy reads it "
             "read-only, through the same privacy layer: name it under staging.databases (the DSN in an environment "
             "variable) and its pipelines under staging.pipelines.")
    a["staging"] = {"databases": [], "pipelines": []}
    return a, q


def write_draft(project: Path, service: str = "") -> dict:
    """Scan, draft, and write .prodproxy/answers.yaml (or answers.draft.yaml if an answers file already exists)."""
    info = scan(project, service)
    answers, questions = draft(info)
    out = project.resolve() / ".prodproxy"
    out.mkdir(exist_ok=True)
    gi = out / ".gitignore"
    if not gi.exists():
        gi.write_text("# prodproxy's working files (stores, logs, CONTEXT.md from runs) and local secrets\nmcp/\n*.db\n*.log\n.env\n"
                      "privacy.key\npending/\nsanitized/\nreview-decision.json\n")
    target = out / ("answers.draft.yaml" if (out / "answers.yaml").exists() else "answers.yaml")
    header = ("# Drafted by prodproxy from this repository (nothing was read from the network). Every value is a guess you can edit.\n"
              "# Lines with TODO need you. Open questions:\n" + "".join(f"#  - {x}\n" for x in questions) + "\n")
    target.write_text(header + yaml.safe_dump(answers, sort_keys=False, width=140))
    return {"answers_file": str(target), "found": {k: info[k] for k in ("languages", "app_services", "observability", "service", "tracing") if k in info},
            "service_detail": info.get("service_detail"), "questions": questions,
            "prerequisites_missing": _prereqs(answers)}


def _prereqs(answers: dict) -> list[dict]:
    """Tools the drafted replica commands need that this machine lacks; the agent asks the developer to install them."""
    from .prereqs import missing
    try:
        return missing(answers.get("replica") or {})
    except Exception:
        return []
