"""The errors a service never sees: the Astronomy Shop's payment service, behind Envoy, with a planted per-request
memory leak and the Shop's own 140M memory limit. The container is OOM-killed and restarted; Envoy answers the requests
that arrive meanwhile. Measures what the customer saw (client), what the proxy saw (Envoy access log and stats), and
what the service itself recorded (its own spans and metrics), for two arms: the leak, and the fix (the same record,
kept in a bounded list). Writes RESULTS.md and raw files to --out.

Run through suite/research.sh as SCENARIO=prodproxy.shop_oom_503. Needs podman with a running machine and network
access for the image builds (node, distroless, envoy). Uses its own podman network; does not touch the Shop's
containers or its checkout (it builds from a git worktree of the demo's main branch)."""
import argparse
import gzip
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--arm-s", type=int, default=int(os.environ.get("OOM_ARM_S", "360")))
ap.add_argument("--rps", type=float, default=float(os.environ.get("OOM_RPS", "10")))
ap.add_argument("--record-kb", type=int, default=int(os.environ.get("OOM_RECORD_KB", "64")))
ap.add_argument("--mem", default=os.environ.get("OOM_MEM", "140m"))
a = ap.parse_args()
OUT = Path(a.out).resolve()
OUT.mkdir(parents=True, exist_ok=True)
DEMO = Path.home() / "portfolio" / "opentelemetry-demo"
NET, SVC, PROXY = "oomlab", "payment-leak", "envoy-oomlab"
IMG, ENVOY_IMG = "localhost/oomlab/payment:dev", "docker.io/envoyproxy/envoy:v1.40.2"
ENVOY_PORT, ADMIN_PORT, OTLP_PORT = 15100, 15101, 14318
LOG = open(OUT / "run.log", "a")
summary: list[str] = ["# Payment OOM behind Envoy", ""]


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    LOG.write(line + "\n")
    LOG.flush()


def sh(cmd: str, timeout: int = 900, check: bool = False) -> str:
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
    out = (r.stdout + r.stderr).strip()
    if check and r.returncode != 0:
        raise RuntimeError(f"{cmd} failed ({r.returncode}): {out[-1500:]}")
    return out


def finish(note: str = "") -> None:
    if note:
        summary.extend(["", "## Stopped early", "", note])
    (OUT / "RESULTS.md").write_text("\n".join(summary) + "\n")


def teardown() -> None:
    sh(f"podman rm -f {SVC} {PROXY}", timeout=120)
    sh(f"podman network rm -f {NET}", timeout=60)


# --- fast checks ---------------------------------------------------------------------------------------------------
if not shutil.which("podman"):
    finish("podman is not installed")
    sys.exit(0)
if not sh("podman info --format '{{.Host.MemTotal}}'", timeout=60).strip().isdigit():
    finish("podman is installed but no machine answers (podman machine start)")
    sys.exit(0)
if not (DEMO / "src" / "payment" / "charge.js").exists():
    finish(f"no demo checkout at {DEMO}")
    sys.exit(0)
log(f"podman ok; {sh('df -h $HOME | tail -1')}")

# --- build the payment service from the Shop's own Dockerfile, with the planted leak ----------------------------
wt = OUT / "shop"
sh(f"git -C {DEMO} worktree prune")
sh(f"git -C {DEMO} worktree add --detach {wt} main", check=True)
charge = wt / "src" / "payment" / "charge.js"
src = charge.read_text()
anchor = "module.exports.charge = async request => {\n"
assert anchor in src, "charge.js changed upstream: the anchor for the planted leak is gone"
leak = """const AUDIT_RECORD_KB = Number(process.env.AUDIT_RECORD_KB || 0);
const AUDIT_KEEP = Number(process.env.AUDIT_KEEP || 0);
const auditTrail = [];

function keepAuditRecord(request) {
  if (!AUDIT_RECORD_KB) return;
  const record = Buffer.alloc(AUDIT_RECORD_KB * 1024);
  record.write(JSON.stringify({ amount: request.amount, at: Date.now() }));
  auditTrail.push(record);
  if (AUDIT_KEEP > 0 && auditTrail.length > AUDIT_KEEP) auditTrail.shift();
}

"""
src = src.replace(anchor, leak + anchor + "  keepAuditRecord(request);\n", 1)
charge.write_text(src)
(OUT / "leak.diff").write_text(sh(f"git -C {wt} diff"))
log("building the payment image from src/payment/Dockerfile (planted leak applied)")
t = time.time()
try:
    sh(f"cd {wt} && podman build -q -t {IMG} -f src/payment/Dockerfile .", timeout=1800, check=True)
    sh(f"podman pull -q {ENVOY_IMG}", timeout=900, check=True)
except Exception as e:  # noqa: BLE001
    finish(f"build failed: {e}")
    sh(f"git -C {DEMO} worktree remove --force {wt}")
    sys.exit(0)
log(f"images ready in {time.time() - t:.0f} s")
sh(f"git -C {DEMO} worktree remove --force {wt}")

# --- Envoy, the proxy in front of the service --------------------------------------------------------------------
envoy_cfg = OUT / "envoy.yaml"
envoy_cfg.write_text(f"""admin:
  address: {{socket_address: {{address: 0.0.0.0, port_value: 9901}}}}
static_resources:
  listeners:
  - name: ingress
    address: {{socket_address: {{address: 0.0.0.0, port_value: 10000}}}}
    filter_chains:
    - filters:
      - name: envoy.filters.network.http_connection_manager
        typed_config:
          "@type": type.googleapis.com/envoy.extensions.filters.network.http_connection_manager.v3.HttpConnectionManager
          stat_prefix: ingress
          codec_type: AUTO
          access_log:
          - name: envoy.access_loggers.stdout
            typed_config:
              "@type": type.googleapis.com/envoy.extensions.access_loggers.stream.v3.StdoutAccessLog
              log_format:
                json_format:
                  t: "%START_TIME(%s.%3f)%"
                  code: "%RESPONSE_CODE%"
                  grpc: "%GRPC_STATUS%"
                  flags: "%RESPONSE_FLAGS%"
                  details: "%RESPONSE_CODE_DETAILS%"
                  ms: "%DURATION%"
                  up: "%UPSTREAM_HOST%"
                  up_fail: "%UPSTREAM_TRANSPORT_FAILURE_REASON%"
          route_config:
            virtual_hosts:
            - name: payment
              domains: ["*"]
              routes:
              - match: {{prefix: "/"}}
                route: {{cluster: payment, timeout: 15s}}
          http_filters:
          - name: envoy.filters.http.router
            typed_config: {{"@type": type.googleapis.com/envoy.extensions.filters.http.router.v3.Router}}
  clusters:
  - name: payment
    type: STRICT_DNS
    connect_timeout: 1s
    load_assignment:
      cluster_name: payment
      endpoints: [{{lb_endpoints: [{{endpoint: {{address: {{socket_address: {{address: {SVC}, port_value: 50051}}}}}}}}]}}]
    typed_extension_protocol_options:
      envoy.extensions.upstreams.http.v3.HttpProtocolOptions:
        "@type": type.googleapis.com/envoy.extensions.upstreams.http.v3.HttpProtocolOptions
        explicit_http_config: {{http2_protocol_options: {{}}}}
""")
v = sh(f"podman run --rm --entrypoint /usr/local/bin/envoy -v {envoy_cfg}:/etc/envoy/envoy.yaml:ro {ENVOY_IMG} --mode validate -c /etc/envoy/envoy.yaml", timeout=180)
if "OK" not in v:
    finish(f"the Envoy config did not validate: {v[-1500:]}")
    sys.exit(0)

# --- the service's own telemetry lands here (traces through prodproxy's store, metrics kept as rows) ------------
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest  # noqa: E402

from prodproxy.tracestore import create_app  # noqa: E402

ARM = {"name": "setup"}
metrics_f = open(OUT / "metrics.jsonl", "a")
root = FastAPI()


@root.post("/v1/metrics")
async def metrics_in(request: Request):
    body = await request.body()
    if request.headers.get("content-encoding", "") == "gzip":
        body = gzip.decompress(body)
    req = ExportMetricsServiceRequest()
    req.ParseFromString(body)
    now = time.time()
    for rm in req.resource_metrics:
        for sm in rm.scope_metrics:
            for m in sm.metrics:
                kind = m.WhichOneof("data")
                for dp in getattr(m, kind).data_points if kind in ("sum", "gauge") else []:
                    val = dp.as_double if dp.WhichOneof("value") == "as_double" else dp.as_int
                    attrs = {kv.key: kv.value.string_value or kv.value.int_value for kv in dp.attributes}
                    metrics_f.write(json.dumps({"arm": ARM["name"], "recv": round(now, 3), "name": m.name, "v": val,
                                                "t": dp.time_unix_nano / 1e9, "start": dp.start_time_unix_nano / 1e9,
                                                "attrs": attrs}) + "\n")
    metrics_f.flush()
    return {}


root.mount("/", create_app(OUT / "traces.db"))
server = uvicorn.Server(uvicorn.Config(root, host="0.0.0.0", port=OTLP_PORT, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
time.sleep(2)

# --- the client: Charge requests through Envoy, one JSON line per request ----------------------------------------
load_py = OUT / "load.py"
load_py.write_text(r'''import json, os, random, sys, tempfile, threading, time, importlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import grpc
from grpc_tools import protoc
proto = Path(os.environ["PROTO"]).resolve()
out = tempfile.mkdtemp()
assert protoc.main(["protoc", f"-I{proto.parent}", f"--python_out={out}", f"--grpc_python_out={out}", str(proto)]) == 0
sys.path.insert(0, out)
pb, rpc = importlib.import_module("demo_pb2"), importlib.import_module("demo_pb2_grpc")
people = [p for p in json.load(open(os.environ["PEOPLE"])) if p["creditCard"]["creditCardNumber"][0] in "45"]
stub = rpc.PaymentServiceStub(grpc.insecure_channel(os.environ["TARGET"]))
rps, dur = float(os.environ["RPS"]), float(os.environ["DURATION_S"])
log, lock, t0 = open(os.environ["LOG"], "a"), threading.Lock(), time.time()
def one():
    c = random.choice(people)["creditCard"]
    req = pb.ChargeRequest(amount=pb.Money(currency_code="USD", units=random.randint(5, 400), nanos=0),
        credit_card=pb.CreditCardInfo(credit_card_number=c["creditCardNumber"], credit_card_cvv=int(c["creditCardCvv"]),
            credit_card_expiration_year=2030, credit_card_expiration_month=int(c["creditCardExpirationMonth"])))
    t = time.time()
    try:
        stub.Charge(req, timeout=10)
        code, det = "OK", ""
    except grpc.RpcError as e:
        code, det = e.code().name, (e.details() or "")[:200]
    with lock:
        log.write(json.dumps({"t": round(t, 3), "ms": round((time.time() - t) * 1000, 1), "code": code, "details": det}) + "\n")
        log.flush()
with ThreadPoolExecutor(max_workers=32) as pool:
    n = int(rps * dur)
    for i in range(n):
        pool.submit(one)
        time.sleep(max(0, t0 + (i + 1) / rps - time.time()))
''')


def sampler(stop: threading.Event, f) -> None:
    """Every ~2 s: container state, restart count, OOM flag and memory. Restarts it if podman's policy didn't."""
    while not stop.is_set():
        st = sh(f"podman inspect {SVC} --format '{{{{.State.Status}}}} {{{{.RestartCount}}}} {{{{.State.OOMKilled}}}} {{{{.State.ExitCode}}}}'", timeout=30)
        mem = sh(f"podman stats --no-stream --format '{{{{.MemUsage}}}}' {SVC}", timeout=30)
        f.write(json.dumps({"t": round(time.time(), 2), "state": st, "mem": mem}) + "\n")
        f.flush()
        if st.startswith("exited"):
            time.sleep(3)
            if sh(f"podman inspect {SVC} --format '{{{{.State.Status}}}}'", timeout=30).startswith("exited"):
                sh(f"podman start {SVC}", timeout=60)
                f.write(json.dumps({"t": round(time.time(), 2), "supervisor_restart": True}) + "\n")
        stop.wait(1.0)


def run_arm(name: str, keep: int) -> dict:
    ARM["name"] = name
    d = OUT / name
    d.mkdir(exist_ok=True)
    teardown()
    sh(f"podman network create {NET}", check=True)
    env = (f"-e PAYMENT_PORT=50051 -e FLAGD_HOST=flagd -e FLAGD_PORT=8013 -e FLAGD_PROTOCOL=grpc "
           f"-e OTEL_SERVICE_NAME=payment -e OTEL_EXPORTER_OTLP_ENDPOINT=http://host.containers.internal:{OTLP_PORT} "
           f"-e OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf -e OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=cumulative "
           f"-e OTEL_RESOURCE_ATTRIBUTES=service.namespace=oomlab,demo.arm={name} "
           f"-e AUDIT_RECORD_KB={a.record_kb} -e AUDIT_KEEP={keep}")
    sh(f"podman run -d --name {SVC} --network {NET} --memory {a.mem} --memory-swap {a.mem} --restart=always {env} {IMG}", check=True)
    sh(f"podman run -d --name {PROXY} --network {NET} -p {ENVOY_PORT}:10000 -p {ADMIN_PORT}:9901 "
       f"--entrypoint /usr/local/bin/envoy -v {envoy_cfg}:/etc/envoy/envoy.yaml:ro {ENVOY_IMG} -c /etc/envoy/envoy.yaml", check=True)
    ok = False
    for _ in range(60):
        if '"state":"LIVE"' in sh(f"curl -s localhost:{ADMIN_PORT}/server_info").replace(" ", "") and \
                "payment::" in sh(f"curl -s localhost:{ADMIN_PORT}/clusters | grep -m1 cx_active"):
            ok = True
            break
        time.sleep(2)
    log(f"{name}: envoy {'up' if ok else 'not ready after 120 s'}; payment {sh(f'podman inspect {SVC} --format {{{{.State.Status}}}}')}")
    time.sleep(8)
    events = subprocess.Popen(f"podman events --filter container={SVC} --format json", shell=True,
                              stdout=open(d / "events.jsonl", "w"), stderr=subprocess.DEVNULL)
    stop = threading.Event()
    th = threading.Thread(target=sampler, args=(stop, open(d / "container.jsonl", "w")), daemon=True)
    th.start()
    t_start = time.time()
    lenv = dict(os.environ, PROTO=str(DEMO / "pb" / "demo.proto"), PEOPLE=str(DEMO / "src" / "load-generator" / "people.json"),
                TARGET=f"localhost:{ENVOY_PORT}", RPS=str(a.rps), DURATION_S=str(a.arm_s), LOG=str(d / "client.jsonl"))
    r = subprocess.run(f"uv run -q --with grpcio --with grpcio-tools python {load_py}", shell=True, env=lenv,
                       capture_output=True, text=True, timeout=a.arm_s + 600)
    if r.returncode:
        log(f"{name}: load exited {r.returncode}: {(r.stdout + r.stderr)[-800:]}")
    time.sleep(70)  # one default metric export interval (60 s), so the service's last export of this arm arrives
    stop.set()
    th.join(timeout=60)
    events.terminate()
    (d / "envoy_stats.txt").write_text(sh(f"curl -s 'localhost:{ADMIN_PORT}/stats?filter=cluster.payment|http.ingress'"))
    (d / "envoy_access.jsonl").write_text("\n".join(l for l in sh(f"podman logs {PROXY}", timeout=120).splitlines() if l.startswith("{")))
    (d / "payment.log").write_text(sh(f"podman logs {SVC}", timeout=120)[-400000:])
    final = sh(f"podman inspect {SVC} --format '{{{{.RestartCount}}}} {{{{.State.OOMKilled}}}}'")
    teardown()
    return {"t_start": t_start, "t_end": time.time(), "final_state": final}


arms = {}
try:
    arms["leak"] = run_arm("leak", 0)
    arms["fixed"] = run_arm("fixed", 200)
except Exception as e:  # noqa: BLE001
    log(f"stopped: {e}")
    teardown()
    finish(f"an arm failed: {e}")
    sys.exit(0)
server.should_exit = True
time.sleep(2)
sh("podman image prune -f", timeout=300)


# --- summaries -----------------------------------------------------------------------------------------------------
def pct(xs, q):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))]) if xs else None


con = sqlite3.connect(OUT / "traces.db")
summary += [f"Payment service built from the Shop's src/payment/Dockerfile (main), memory limit {a.mem} (the Shop's own), "
            f"restart=always, behind Envoy {ENVOY_IMG.split(':')[-1]}. Load {a.rps} Charge/s for {a.arm_s} s per arm. "
            f"Planted leak: a {a.record_kb} KB audit record per charge kept in an in-process list; the fixed arm keeps the "
            "last 200 only. Times are seconds from the arm's start.", ""]
for name, info in arms.items():
    d = OUT / name
    cl = [json.loads(l) for l in open(d / "client.jsonl")]
    codes: dict = {}
    for c in cl:
        codes[c["code"]] = codes.get(c["code"], 0) + 1
    fails = [c for c in cl if c["code"] != "OK"]
    det: dict = {}
    for c in fails:
        k = re.sub(r"\d+\.\d+\.\d+\.\d+:\d+", "<ip>", c["details"])[:110]
        det[k] = det.get(k, 0) + 1
    acc = [json.loads(l) for l in open(d / "envoy_access.jsonl") if l.strip()]
    flags: dict = {}
    for e in acc:
        k = f"{e.get('code')} {e.get('grpc')} {e.get('flags')} {e.get('details')}"
        flags[k] = flags.get(k, 0) + 1
    t0, t1 = info["t_start"], info["t_end"]
    ns0, ns1 = int(t0 * 1e9), int(t1 * 1e9)
    server_spans = con.execute("select count(*), sum(status=2) from spans where kind=2 and name like '%Charge' and start_ns between ? and ?", (ns0, ns1)).fetchone()
    charge_spans = con.execute("select count(*), sum(status=2) from spans where name='charge' and start_ns between ? and ?", (ns0, ns1)).fetchone()
    restarts = [json.loads(l) for l in open(d / "events.jsonl") if l.strip()]
    died = [e for e in restarts if (e.get("Status") or e.get("status")) in ("died",)]
    starts = [e for e in restarts if (e.get("Status") or e.get("status")) in ("start", "restart")]
    tx = [json.loads(l) for l in open(OUT / "metrics.jsonl") if f'"arm": "{name}"' in l and "demo.payment.transactions" in l]
    tx_by_start: dict = {}
    for m in tx:
        tx_by_start[m["start"]] = max(tx_by_start.get(m["start"], 0), m["v"])
    summary += [f"## {name}", "",
                f"- client (what customers saw): {len(cl)} requests; " + ", ".join(f"{k} {v}" for k, v in sorted(codes.items())) +
                f"; failure share {len(fails) / max(1, len(cl)):.3f}; OK p50 {pct([c['ms'] for c in cl if c['code'] == 'OK'], .5)} ms, "
                f"p95 {pct([c['ms'] for c in cl if c['code'] == 'OK'], .95)} ms",
                "- client failure details: " + "; ".join(f"{v}× {k}" for k, v in sorted(det.items(), key=lambda x: -x[1])[:6]),
                f"- envoy access log: {len(acc)} lines; by code/grpc/flags/details: " + "; ".join(f"{v}× {k}" for k, v in sorted(flags.items(), key=lambda x: -x[1])[:8]),
                f"- service's own server spans (Charge, kind server): {server_spans[0]} (errored {server_spans[1] or 0}); its 'charge' spans: {charge_spans[0]}",
                f"- service's own counter demo.payment.transactions, last value per process start: {sorted(tx_by_start.values())} (sum {sum(tx_by_start.values())})",
                f"- container: podman events died {len(died)}, start/restart {len(starts)}; final RestartCount/OOMKilled: {info['final_state']}",
                ""]
summary += ["Raw files per arm: client.jsonl, envoy_access.jsonl, envoy_stats.txt, container.jsonl (memory, state every ~2 s), "
            "events.jsonl, payment.log; shared: traces.db (the service's own spans), metrics.jsonl (its own metrics), envoy.yaml, leak.diff."]
finish()
log("done")
