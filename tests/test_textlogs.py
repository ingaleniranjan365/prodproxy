"""Application logs from a stamped text file, with process restarts from an events file as incidents."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prodproxy.sources import textlogs  # noqa: E402


def main() -> None:
    d = Path(tempfile.mkdtemp())
    log, ev = d / "server.log", d / "events.jsonl"
    lines = [f"2026-12-19T09:00:{s:02d}.000Z 09:00:{s:02d}.000 [main] INFO com.vertx.MainVerticle - serving" for s in range(0, 30)]
    lines += ["2026-12-19T09:00:31.000Z java.io.EOFException",
              "2026-12-19T09:00:31.001Z \tat com.lsmdb.StateLoader.getMemTableFromWAL(StateLoader.java:81)"]
    lines += [f"2026-12-19T09:00:{s:02d}.500Z 09:00:{s:02d}.500 [vert.x-eventloop-thread-1] ERROR com.vertx.http.HttpHandler - "
              f"com.lsmdb.exception.ElementNotFoundException: id - frame{s:06d} not found!" for s in range(32, 50)]
    log.write_text("\n".join(lines) + "\n")
    ev.write_text("\n".join(json.dumps(e) for e in [
        {"ts": "2026-12-19T08:59:59.000Z", "event": "start", "pid": 1},
        {"ts": "2026-12-19T09:00:30.000Z", "event": "exit", "pid": 1, "how": "exit code 143 (SIGTERM)"},
        {"ts": "2026-12-19T09:00:31.000Z", "event": "start", "pid": 2}]) + "\n")
    recs = textlogs.read(log)
    assert len(recs) == 30 + 1 + 18, len(recs)  # the stack frame is dropped
    assert recs[30]["level"] == "ERROR" and recs[30]["body"] == "java.io.EOFException"
    assert recs[0]["body"].startswith("[main] INFO"), recs[0]  # the logger's own clock is stripped
    incs = textlogs.restarts(ev)
    assert incs == [{"dependency": "process", "mode": "down", "start": "2026-12-19T09:00:30.000Z",
                     "end": "2026-12-19T09:00:31.000Z", "how": "exit code 143 (SIGTERM)"}], incs
    s = textlogs.summary({"path": str(log), "service": "lsmdb"}, incs)
    ew = s["errors_and_warnings"]["templates"]
    assert ew[0]["template"].endswith("ElementNotFoundException: id - <id> not found!") and ew[0]["count"] == 18, ew[0]
    spike = s["around_incidents"][0]["spiking_templates"]
    assert any(t["template"].endswith("not found!") and t["still_elevated_after"] for t in spike), spike
    hits = textlogs.search({"path": str(log)}, text="not found", level="ERROR")
    assert hits["matches"] == 18 and len(hits["templates"]) == 1, hits
    print("ALL OK (text logs)")


if __name__ == "__main__":
    main()
