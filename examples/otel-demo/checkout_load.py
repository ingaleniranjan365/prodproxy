"""Production-shaped orders against a checkout replica (OpenTelemetry demo), over gRPC.

Each order does what a real shopper does: add 1-3 products to a fresh cart (the live cart service), then
PlaceOrder on the replica with a real person from the demo's people.json (address, currency, card).
prodproxy runs it with REPLICA_ADDR, RPS, DURATION_S and CONCURRENCY set; CART_ADDR, CATALOG_ADDR, PROTO and PEOPLE
come from the answers file. Prints one JSON summary line last.
With ORDERS_LOG set (the experiment grader sets it), also writes one JSON line per order: start time, latency, payment status.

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
import uuid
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
    name = p.stem
    return importlib.import_module(f"{name}_pb2"), importlib.import_module(f"{name}_pb2_grpc")


def main() -> None:
    pb, rpc = stubs(os.environ["PROTO"])
    replica, rps = os.environ["REPLICA_ADDR"], float(os.environ.get("RPS", "0.5"))
    duration, conc = int(os.environ.get("DURATION_S", "40")), int(os.environ.get("CONCURRENCY", "2"))
    people = json.load(open(os.environ["PEOPLE"]))
    cart = rpc.CartServiceStub(grpc.insecure_channel(os.environ["CART_ADDR"]))
    catalog = rpc.ProductCatalogServiceStub(grpc.insecure_channel(os.environ["CATALOG_ADDR"]))
    checkout = rpc.CheckoutServiceStub(grpc.insecure_channel(replica))
    products = [p.id for p in catalog.ListProducts(pb.Empty(), timeout=30).products]
    if not products:
        sys.exit("the live product catalog returned no products")

    lat, errors, lock = [], {}, threading.Lock()
    t_start, log = time.time(), open(os.environ["ORDERS_LOG"], "a") if os.environ.get("ORDERS_LOG") else None

    def record(t: float, ms: float | None, status: str) -> None:
        if log:
            log.write(json.dumps({"t_s": round(t - t_start, 3), "ms": ms and round(ms), "status": status}) + "\n")
            log.flush()

    def order() -> None:
        user, who = str(uuid.uuid4()), random.choice(people)
        try:
            for pid in random.sample(products, random.randint(1, 3)):
                cart.AddItem(pb.AddItemRequest(user_id=user, item=pb.CartItem(product_id=pid, quantity=random.choice([1, 2, 3, 4, 5, 10]))), timeout=30)
            a, c = who["address"], who["creditCard"]
            req = pb.PlaceOrderRequest(
                user_id=user, user_currency=who.get("userCurrency", "USD"), email=who["email"],
                address=pb.Address(street_address=a["streetAddress"], city=a["city"], state=a["state"], country=a["country"], zip_code=a["zipCode"]),
                credit_card=pb.CreditCardInfo(credit_card_number=c["creditCardNumber"], credit_card_cvv=int(c["creditCardCvv"]),
                                              credit_card_expiration_year=int(c["creditCardExpirationYear"]),
                                              credit_card_expiration_month=int(c["creditCardExpirationMonth"])))
            t, t_wall = time.perf_counter(), time.time()
            res = checkout.PlaceOrder(req, timeout=60)
            with lock:
                lat.append((time.perf_counter() - t) * 1000)
                record(t_wall, lat[-1], getattr(res.order, "payment_status", "") or "paid")
        except grpc.RpcError as e:
            with lock:
                key = f"{e.code().name}: {(e.details() or '')[:120]}"
                errors[key] = errors.get(key, 0) + 1
                record(time.time(), None, "error")

    n = max(1, int(rps * duration))
    with ThreadPoolExecutor(max_workers=conc) as pool:
        for _ in range(n):
            pool.submit(order)
            time.sleep(1 / rps)
    print(json.dumps({"requests": n, "ok": len(lat), "latencies_ms": lat, "errors": errors}))


if __name__ == "__main__":
    main()
