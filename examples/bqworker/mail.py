#!/usr/bin/env python3
"""A stand-in for the mail provider's HTTP API. POST /send {"to", "template", "ref"} answers {"id": ...} after a short
delay, like a real provider, and records every message it accepted as a JSON line in --log (the provider's delivery
log, as its dashboard would export it).

  mail.py --port PORT --log FILE [--delay-ms 200]
"""
import argparse
import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def stamp(t: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t % 1 * 1000):03d}Z"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--delay-ms", type=float, default=200)
    a = ap.parse_args()
    out, lock, n = open(a.log, "a", buffering=1), threading.Lock(), [0]

    class H(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if self.path != "/send":
                self.send_response(404)
                self.end_headers()
                return
            try:
                msg = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
            except ValueError:
                msg = {}
            if not msg.get("to"):
                self.send_response(422)
                self.end_headers()
                return
            time.sleep(max(0.0, random.gauss(a.delay_ms, a.delay_ms / 5)) / 1000)
            with lock:
                n[0] += 1
                mid = f"msg-{int(time.time())}-{n[0]}"
                out.write(json.dumps({"ts": stamp(time.time()), "event": "delivered", "id": mid, "to": msg["to"],
                                      "template": msg.get("template"), "ref": msg.get("ref"),
                                      "idempotency_key": self.headers.get("idempotency-key")}) + "\n")
            body = json.dumps({"id": mid}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
