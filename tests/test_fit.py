"""prodproxy's fit check: production-shaped bugs pass, ordinary code bugs are pointed elsewhere."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prodproxy import fit  # noqa: E402

service = {"replica": {"start": "java -jar app.jar", "port": 8080}}
library = {"replica": {"kind": "none"}}

r = fit.assess("Checkout p99 latency spikes to 8s under peak traffic since the deploy; the payment pool looks exhausted",
               service, local_mode=False)
assert r["verdict"] == "good", r
# without production or staging signals, the default is to skip, whatever the words say
r = fit.assess("After a Redis failover, clients keep writing to the old primary for minutes", service, local_mode=True)
assert r["verdict"] == "poor", r
import os
os.environ["PRODPROXY_SKIP_ADVICE"] = "off"
assert fit.assess("anything", service, local_mode=True)["verdict"] == "unclear"
del os.environ["PRODPROXY_SKIP_ADVICE"]
# with signals, prodproxy is used even for a bug that reads like a code bug
assert fit.assess("parse_date returns the wrong value", service, local_mode=False)["verdict"] == "good"
r = fit.assess("`ruff check` raises a false positive for rule E501 when a line contains a URL; expected no error",
               library, local_mode=True)
assert r["verdict"] == "poor", r
r = fit.assess("parse_date returns the wrong value for leap years: expected 29 Feb but got 1 Mar", library, local_mode=True)
assert r["verdict"] == "poor", r
r = fit.assess("The settings page shows the wrong currency symbol", service, local_mode=True)
assert r["verdict"] == "poor", r
assert all(k in r for k in ("verdict", "reasons", "advice")), r
print("ALL OK (fit)")
