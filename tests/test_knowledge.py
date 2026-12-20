"""prodproxy's project memory: record, recall, graph, staleness, superseding, backup, and the MCP tools."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

tmp = Path(tempfile.mkdtemp())
os.environ["PRODPROXY_KNOWLEDGE_DIR"] = str(tmp / "kb")
from prodproxy import knowledge as kn  # noqa: E402

repo = tmp / "svc"
(repo / "src").mkdir(parents=True)


def git(*a):
    subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t"})


(repo / "src" / "Store.java").write_text("class Store {}\n")
(repo / "src" / "Merge.java").write_text("class Merge {}\n")
git("init", "-q")
git("remote", "add", "origin", "git@github.com:someone/svc.git")
git("add", ".")
git("commit", "-qm", "init")

# same project id for the same origin, wherever it is cloned
assert kn.project_id(repo) == kn.project_id(repo)
assert kn.project_id(repo).startswith("svc-")

k = kn.Knowledge(repo)
P = {"result": "fixed", "checks": []}  # a proven run, as proof() reports one
assert str(k.dir).startswith(str(tmp / "kb")) and not str(k.dir).startswith(str(repo))  # never inside the repository

(repo / "src" / "Merge.java").write_text("class Merge { /* fixed */ }\n")
f1 = k.record(title="Stale reads after merge", task="bidder reads an older campaign list after merges",
              kind="concurrency and timing", root_cause="merge swapped the index before the new segment was flushed",
              fix="flush the segment, then swap the index", reproduce="replay 540 s at 300 rps; merges start ~2 min in",
              failed_attempts=["a 2-minute replay showed nothing: merges had not started"],
              lessons=["Merges start about 2 minutes in; replay at least 9 minutes to see stale reads"],
              symbols=["Merge.swap"], templates=["merge done segment <id> in <n> ms"],
              evidence={"before": {"error_rate": 0.002}, "after": {"error_rate": 0.0}}, proof=P)
assert f1["files"] == ["src/Merge.java"], f1["files"]  # defaults to the working tree's changes
git("commit", "-qam", "fix merge")

f2 = k.record(title="Keys lost after restart", task="keys written before a restart are missing", kind="durability and restarts",
              root_cause="memtable not flushed on SIGTERM", fix="flush on shutdown and replay the WAL on start",
              files=["src/Store.java"], lessons=["Kill -9 and clean restarts lose different keys; test both"],
              outcome="fixed", proof=P)

# recall by symptom words and by files
r = k.recall("old values come back after merges")
assert r and r[0]["id"] == f1["id"], r
assert r[0]["lessons"] == ["Merges start about 2 minutes in; replay at least 9 minutes to see stale reads"]
assert r[0]["changed_since"] == 0
r = k.recall("", files=["src/Store.java"])
assert r and r[0]["id"] == f2["id"], r
assert k.recall("payment latency regex") == []

# graph: index, nodes, links both ways
g = k.graph()
assert f"fix:{f1['id']}" in g["nodes"] and "file:src/Merge.java" in g["nodes"] and "kind:durability and restarts" in g["nodes"]
n = k.node("file:src/Merge.java")
assert f"fix:{f1['id']}" in n["links"]["changed (from)"], n
n = k.node(f"fix:{f1['id']}")
assert n["record"]["reproduce"].startswith("replay 540 s") and n["links"]["taught"] == ["lesson:L0001"]
assert "did_you_mean" in k.node("Merge")
index = (k.dir / "INDEX.md").read_text()
assert "2 fixes, 2 current lessons" in index and "`file:src/Merge.java`: 1" in index, index

# a later commit touching the files marks the fix as possibly stale
(repo / "src" / "Merge.java").write_text("class Merge { /* rewritten */ }\n")
git("commit", "-qam", "rewrite merge")
r = k.recall("stale reads merges")
assert r[0]["changed_since"] == 1 and r[0]["note"], r

# a lesson that turned out wrong is superseded, not deleted
new = k.supersede("L0001", "Merges now start at 30 s; a 3-minute replay is enough", reason="merge schedule changed", proof=P)
lessons = {x["id"]: x for x in k.lessons()}
assert lessons["L0001"]["superseded_by"] == new["id"] and lessons[new["id"]]["replaces"] == "L0001"
assert "a 3-minute replay" not in json.dumps(k.recall("stale reads merges")[0]["lessons"])  # only the fix's own live lessons
assert "superseded" in (k.dir / "INDEX.md").read_text()

# backup: export, then import into another machine's (empty) memory
tar = k.export(tmp)
other = kn.Knowledge(repo, root=tmp / "kb2")
assert other.import_(tar) == 2 and len(other.fixes()) == 2 and len(other.lessons()) == 3
assert other.import_(tar) == 0 and len(other.lessons()) == 3  # importing twice adds nothing

# switched off for blind experiments
os.environ["PRODPROXY_KNOWLEDGE"] = "off"
assert not kn.enabled()
del os.environ["PRODPROXY_KNOWLEDGE"]

# the MCP tools: start_task returns past fixes; record_fix adds the session's replays
(repo / ".prodproxy").mkdir()
answers = repo / ".prodproxy" / "answers.yaml"
answers.write_text("service: {name: svc, repo: .}\nreplica: {cwd: ., build: 'true', port: 1}\nload: {}\n")
os.environ["PRODPROXY_PLAIN_FIRST"] = "off"
import importlib  # noqa: E402
from prodproxy import mcp_server as m  # noqa: E402
importlib.reload(m)
out = str(tmp / "mcp")


async def main():
    r = json.loads(await m.start_task("stale reads after merges again", answers_path=str(answers), out_dir=out))
    assert r["past_fixes"] and r["past_fixes"][0]["id"] == f1["id"], r["past_fixes"]
    s = m._session(str(answers), out)
    now = kn.code_fingerprint(repo)
    s.store.finding("replica", "replay:before", {"requests": 100, "ok": 90, "error_rate": 0.1, "code": "old", "window_ns": [1, 2]})
    s.store.finding("replica", "replay:after", {"requests": 100, "ok": 100, "error_rate": 0.0, "code": now, "window_ns": [3, 4]})
    r = json.loads(await m.record_fix("Stale reads again", "index swap raced the flush", "lock the swap",
                                      kind="concurrency and timing", files=["src/Merge.java"],
                                      lessons=["The swap needs the merge lock"], answers_path=str(answers), out_dir=out))
    assert r["recorded"].startswith("fix:") and f1["id"] in r["related"] and r["outcome"] == "fixed", r
    rec = m._knowledge(s).node(r["recorded"])["record"]
    assert rec["task"] == "stale reads after merges again" and rec["evidence"]["before"]["error_rate"] == 0.1, rec
    idx = await m.knowledge_map(answers_path=str(answers), out_dir=out)
    assert "3 fixes" in idx, idx
    hits = json.loads(await m.recall("swap lock", answers_path=str(answers), out_dir=out))
    assert hits[0]["title"] == "Stale reads again", hits

asyncio.run(main())

# issue keys: the same problem again joins its issue; recall returns the newest working fix (latest wins)
k3 = kn.Knowledge(repo, root=tmp / "kb3")
a = k3.record(title="Stale reads after merge", task="bidder reads an older campaign list after merges",
              kind="concurrency and timing", root_cause="index swapped before flush", fix="flush, then swap",
              files=["src/Merge.java"], proof=P)
b = k3.record(title="Keys lost after restart", task="keys written before a restart are missing",
              kind="durability and restarts", root_cause="no flush on SIGTERM", fix="flush on shutdown", files=["src/Store.java"], proof=P)
assert (a["issue"], b["issue"]) == ("I0001", "I0002"), (a["issue"], b["issue"])
c = k3.record(title="Stale reads after merge are back", task="older campaign list read again after merges",
              kind="concurrency and timing", root_cause="swap raced a second merge", fix="hold the merge lock during the swap",
              files=["src/Merge.java"], proof=P)
assert c["issue"] == "I0001" and c["issue_match"] >= kn.ISSUE_MATCH, c
d = k3.record(title="Stale reads after merge, more threads", task="stale campaign list after merges",
              kind="concurrency and timing", root_cause="thought merges were too slow", fix="more merge threads",
              files=["src/Merge.java"], outcome="not_fixed", failed_attempts=["more merge threads made stale reads more frequent"], proof={"result": "not_fixed"})
assert d["issue"] == "I0001"
r = k3.recall("old campaign list after merges")
assert r[0]["issue"] == "I0001" and r[0]["id"] == c["id"] and r[0]["versions"] == 3, r[0]
assert r[0]["older_versions"] == [d["id"], a["id"]] and r[0]["newer_attempt_failed"]["id"] == d["id"], r[0]
assert len([x for x in r if x["issue"] == "I0001"]) == 1  # one answer per issue, not one per version
e = k3.record(title="Stale reads after merge", task="stale reads after merges", kind="concurrency and timing",
              root_cause="x", fix="y", files=["src/Merge.java"], issue="new", proof=P)
assert e["issue"] == "I0003"  # the agent can say it is a different issue
n = k3.node("issue:I0001")
assert n["versions"] == 3 and n["current"] == f"fix:{c['id']}" and len(n["links"]["version of (from)"]) == 3, n
assert "## Issues (newest working fix of each)" in (k3.dir / "INDEX.md").read_text()

# only proven local runs change memory
ok = {"before": {"requests": 100, "error_rate": 0.08, "code": "a", "window_ns": [1, 2]},
      "after": {"requests": 100, "error_rate": 0.0, "code": "b", "window_ns": [3, 4]}}
assert kn.proof(ok, "b")["result"] == "fixed"
assert kn.proof(ok, "c")["result"] is None and "changed after" in kn.proof(ok, "c")["why"]  # edited since the proof
same = {**ok, "after": {**ok["after"], "code": "a"}}
assert kn.proof(same, "a")["result"] is None and "same code" in kn.proof(same, "a")["why"]  # replica not rebuilt
quiet = {**ok, "before": {**ok["before"], "error_rate": 0.0}}
assert kn.proof(quiet, "b")["result"] is None and "did not show" in kn.proof(quiet, "b")["why"]  # not reproduced
still = {**ok, "after": {**ok["after"], "error_rate": 0.07}}
assert kn.proof(still, "b")["result"] == "not_fixed"  # a proven failed attempt
assert kn.proof({"before": ok["before"]}, "a")["result"] is None
slow = {"production": {"latency_ms": {"p95": 100}}, "before": {"requests": 50, "error_rate": 0, "latency_ms": {"p95": 900}, "code": "a", "window_ns": [1, 2]},
        "after": {"requests": 50, "error_rate": 0, "latency_ms": {"p95": 120}, "code": "b", "window_ns": [3, 4]}}
assert kn.proof(slow, "b")["result"] == "fixed"
# a short "before" that missed the problem, then a longer one that showed it: the one that showed it is the evidence
longer = {"before": {"requests": 360, "error_rate": 0.0, "code": "a", "window_ns": [1, 2]},
          "before-long": {"requests": 1440, "error_rate": 0.001, "code": "a", "window_ns": [3, 4]},
          "after-long": {"requests": 1440, "error_rate": 0.0, "code": "b", "window_ns": [5, 6]}}
pr = kn.proof(longer, "b")
assert pr["result"] == "fixed" and pr["before"] == "before-long" and pr["after"] == "after-long", pr
k4 = kn.Knowledge(repo, root=tmp / "kb4")
q = k4.record(title="Guessed fix", root_cause="maybe the cache", fix="bigger cache", files=["src/Store.java"],
              lessons=["The cache is too small"], outcome="fixed", proof=kn.proof(quiet, "b"))
assert q["quarantined"] and not k4.fixes() and not k4.lessons() and k4.recall("cache too small") == [], q
assert len(k4.quarantined()) == 1
w = k4.record(title="Claimed fixed", root_cause="x", fix="y", files=["src/Store.java"], outcome="fixed", proof=kn.proof(still, "b"))
assert w["outcome"] == "not_fixed" and w["claimed_outcome"] == "fixed"  # the replays decide, not the claim
try:
    k4.supersede("L0001", "anything")
    raise AssertionError("supersede without proof")
except ValueError:
    pass
print("ALL OK (knowledge)")
