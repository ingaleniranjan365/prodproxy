"""Production-shaped charges against a payment replica (OpenTelemetry demo), over gRPC.

Each charge is what checkout sends for an order: an amount in the shopper's currency and the card of a real person from
the demo's people.json, picked at random like the load generator does. prodproxy runs it with REPLICA_ADDR, RPS,
DURATION_S and CONCURRENCY set; PROTO and PEOPLE come from the answers file. Prints one JSON summary line last.
With ORDERS_LOG set (the experiment grader sets it), also writes one JSON line per charge: start time, latency, outcome.

Stubs are generated from the demo's own demo.proto at start-up, so nothing is vendored here."""
from __future__ import annotations

import importlib
import json
import os
import random
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import grpc
from grpc_tools import protoc


def stubs(proto: str):
    out = tempfile.mkdtemp(prefix="pp-proto-")
    p = Path(proto).resolve()
    if protoc.main(["protoc", f"-I{p.parent}", f"--python_out={out}", f"--grpc_python_out={out}", str(p)]) != 0:
        sys.exit(f"protoc failed for {proto}")
    sys.path.insert(0, out)
    return importlib.import_module(f"{p.stem}_pb2"), importlib.import_module(f"{p.stem}_pb2_grpc")


def main() -> None:
    pb, rpc = stubs(os.environ["PROTO"])
    replica, rps = os.environ["REPLICA_ADDR"], float(os.environ.get("RPS", "0.5"))
    duration, conc = float(os.environ.get("DURATION_S", "60")), int(os.environ.get("CONCURRENCY", "4"))
    people = json.loads(Path(os.environ["PEOPLE"]).read_text())
    payment = rpc.PaymentServiceStub(grpc.insecure_channel(replica))
    lat, errors, lock = [], {}, threading.Lock()
    t_start, log = time.time(), open(os.environ["ORDERS_LOG"], "a") if os.environ.get("ORDERS_LOG") else None

    def record(t: float, ms: float, status: str, who: str) -> None:
        if log:
            log.write(json.dumps({"t_s": round(t - t_start, 3), "ms": round(ms), "status": status, "email": who}) + "\n")
            log.flush()

    def charge() -> None:
        person = random.choice(people)
        c = person["creditCard"]
        req = pb.ChargeRequest(
            amount=pb.Money(currency_code=person.get("userCurrency", "USD"), units=random.randint(10, 900), nanos=0),
            credit_card=pb.CreditCardInfo(credit_card_number=c["creditCardNumber"], credit_card_cvv=int(c["creditCardCvv"]),
                                          credit_card_expiration_year=int(c["creditCardExpirationYear"]),
                                          credit_card_expiration_month=int(c["creditCardExpirationMonth"])))
        t, t_wall = time.perf_counter(), time.time()
        try:
            payment.Charge(req, timeout=60)
            status = "ok"
        except grpc.RpcError as e:
            status = "declined" if e.code() == grpc.StatusCode.UNKNOWN or e.code() == grpc.StatusCode.INVALID_ARGUMENT else "error"
            with lock:
                key = f"{e.code().name}: {(e.details() or '')[:120]}"
                errors[key] = errors.get(key, 0) + 1
        ms = (time.perf_counter() - t) * 1000
        with lock:
            lat.append(ms)
            record(t_wall, ms, status, person["email"])

    with ThreadPoolExecutor(max_workers=conc) as pool:
        end = time.time() + duration
        while time.time() < end:
            pool.submit(charge)
            time.sleep(random.expovariate(rps) if rps > 0 else 1)
    lat.sort()
    pick = lambda p: round(lat[min(len(lat) - 1, int(p * (len(lat) - 1)))]) if lat else None
    print(json.dumps({"requests": len(lat), "ok": len(lat) - sum(errors.values()), "errors": errors,
                      "latency_ms": {"p50": pick(.5), "p95": pick(.95), "p99": pick(.99), "max": pick(1.0)}}))


if __name__ == "__main__":
    main()
