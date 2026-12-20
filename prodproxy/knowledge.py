"""What prodproxy learns from each fix, kept on the developer's machine so the next task starts from it.

Two kinds of memory, as in experience-driven repair agents:
  fixes    one record per task: the symptom, how it was reproduced, the root cause, the fix, what didn't work and the
           before/after numbers (episodic memory).
  lessons  short, reusable statements learned from fixes ("merges start ~2 min in; replay at least 9 min to see stale
           reads") (semantic memory).
Both are linked into a graph with the files, functions, log templates and kinds of bug they involve, so an agent can walk
from a symptom to past fixes to the code they touched. Every fix and lesson remembers its files' contents when it was
recorded; when those files change later, recall marks it as possibly stale instead of presenting it as fact.

Storage is local and outside the repository: $PRODPROXY_KNOWLEDGE_DIR, or ~/.prodproxy/knowledge, one folder per project.
Nothing leaves the machine unless the developer exports it. PRODPROXY_KNOWLEDGE=off turns it off (blind experiments).
No production row values are stored: only what the agent and prodproxy already wrote down (templates, counts, numbers).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import tarfile
from datetime import datetime, timezone
from pathlib import Path

KINDS = ("input size or shape", "input-driven CPU", "timeouts and retries", "configuration and pools", "resource growth",
         "concurrency and timing", "durability and restarts", "performance", "bad data on a new code path", "logic")


def enabled() -> bool:
    return os.environ.get("PRODPROXY_KNOWLEDGE", "on").strip().lower() not in ("off", "0", "false", "no")


def home() -> Path:
    return Path(os.environ.get("PRODPROXY_KNOWLEDGE_DIR") or Path.home() / ".prodproxy" / "knowledge").expanduser()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _git(repo: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=20)
        return r.stdout.rstrip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


_SKIP = (".prodproxy/", "build/", ".gradle/", "node_modules/", "target/", "__pycache__/", ".observability/")


def code_fingerprint(repo: Path) -> str:
    """The code as it is now: HEAD plus uncommitted changes and new files. Two replays with the same fingerprint ran
    the same code; memory uses it to check that a fix was replayed after it was made."""
    repo = Path(repo)
    h = hashlib.sha1(_git(repo, "rev-parse", "HEAD").encode())
    h.update(_git(repo, "diff", "HEAD", "--", ".", *[f":(exclude){x}" for x in _SKIP]).encode())
    for line in _git(repo, "ls-files", "--others", "--exclude-standard").splitlines():
        if line.startswith(_SKIP):
            continue
        f = repo / line
        if f.is_file() and f.stat().st_size < 5_000_000:
            h.update(line.encode() + b"\0" + f.read_bytes())
    return h.hexdigest()[:12]


# What a replay must show for memory to take a run's word for it (see docs/KNOWLEDGE.md, "Only proven runs")
REPRODUCED_ERROR_RATE = 0.001  # the before replay had errors
FIXED_ERROR_SHARE = 0.5        # the after replay has at most half the before replay's error rate...
FIXED_ERROR_CEILING = 0.005    # ...and no more than production's error rate (or 0.5% when production's is unknown)
FIXED_LATENCY_SHARE = 0.7      # or, for a latency problem, p95 at most 70% of the before replay's


def proof(evidence: dict, code_now: str) -> dict:
    """Whether this session's replays prove the outcome: a before replay that shows the problem, then an after replay
    of different code that is the code as it stands now. result: "fixed", "not_fixed" (the problem is still there
    after a code change: a proven failed attempt) or None (nothing proven; the record is quarantined)."""
    runs = {k: v for k, v in (evidence or {}).items() if k != "production" and isinstance(v, dict) and v.get("requests")}
    out = {"result": None, "before": None, "after": None, "checks": []}
    if len(runs) < 2:
        out["why"] = "needs a before and an after replay in this session"
        return out
    start = lambda k: (runs[k].get("window_ns") or [0])[0]
    order = sorted(runs, key=start)
    prod = (evidence or {}).get("production") or {}
    pp = (prod.get("latency_ms") or {}).get("p95")

    def shows_problem(r):
        bp = (r.get("latency_ms") or {}).get("p95")
        return float(r.get("error_rate") or 0) >= REPRODUCED_ERROR_RATE or bool(bp and pp and bp > 1.5 * pp)

    current = [k for k in order if runs[k].get("code") == code_now]
    a = "after" if "after" in current else (current[-1] if current else
        ("after" if "after" in runs else order[-1]))
    # A before is any earlier replay of other code; the one that shows the problem most is the evidence.
    earlier = [k for k in order if k != a and start(k) <= start(a) and runs[k].get("code") != runs[a].get("code")]
    shown = [k for k in earlier if shows_problem(runs[k])]
    if shown:
        b = max(shown, key=lambda k: float(runs[k].get("error_rate") or 0))
    elif earlier:
        b = "before" if "before" in earlier else earlier[-1]
    else:
        b = "before" if "before" in runs and "before" != a else next(k for k in reversed(order) if k != a)
    B, A = runs[b], runs[a]
    out.update(before=b, after=a)
    if start(b) > start(a):
        out["why"] = f"the {a!r} replay ran before the {b!r} replay"
        return out
    if not B.get("code") or not A.get("code") or B["code"] == A["code"]:
        out["why"] = f"the {b!r} and {a!r} replays ran the same code: the replica was not rebuilt with the change"
        return out
    if A["code"] != code_now:
        out["why"] = f"the code changed after the {a!r} replay: replay it again before recording"
        return out
    be, ae = float(B.get("error_rate") or 0), float(A.get("error_rate") or 0)
    bp = (B.get("latency_ms") or {}).get("p95")
    ap = (A.get("latency_ms") or {}).get("p95")
    err_repro = be >= REPRODUCED_ERROR_RATE
    lat_repro = bool(bp and pp and bp > 1.5 * pp)
    if not (err_repro or lat_repro):
        out["why"] = f"the {b!r} replay did not show the problem (error rate {be:.2%}" + (f", p95 {bp} ms vs production's {pp} ms)" if bp and pp else ")")
        return out
    ceiling = max(FIXED_ERROR_CEILING, 1.2 * float(prod.get("error_rate") or 0))
    err_fixed = err_repro and ae <= FIXED_ERROR_SHARE * be and ae <= ceiling
    lat_fixed = lat_repro and ap is not None and ap <= FIXED_LATENCY_SHARE * bp
    out["checks"] = [f"{b}: error rate {be:.2%}" + (f", p95 {bp} ms" if bp else ""),
                     f"{a}: error rate {ae:.2%}" + (f", p95 {ap} ms" if ap is not None else "")]
    out["result"] = "fixed" if (err_fixed or lat_fixed) else "not_fixed"
    out["why"] = ("the after replay no longer shows the problem" if out["result"] == "fixed"
                  else "the problem is still there after the change")
    return out


def project_id(repo: Path) -> str:
    """Same project, same memory, wherever it is cloned on this machine: keyed by the origin URL when there is one.
    PRODPROXY_PROJECT_ID names it outright (copies with no origin, such as experiment trials)."""
    if os.environ.get("PRODPROXY_PROJECT_ID"):
        return re.sub(r"[^A-Za-z0-9_.-]+", "-", os.environ["PRODPROXY_PROJECT_ID"])
    repo = repo.resolve()
    origin = _git(repo, "remote", "get-url", "origin")
    key = re.sub(r"(\.git)?/?$", "", re.sub(r"^(https?://|git@|ssh://)", "", origin).replace(":", "/")) if origin else str(repo)
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", key.rstrip("/").split("/")[-1]) or "project"
    return f"{name}-{hashlib.sha1(key.encode()).hexdigest()[:8]}"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48] or "fix"


_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_STOP = set("the and for with that this from was were are but not you your have has had into when then than they them "
            "its can could would should after before about which while there their what some more most only also just "
            "fix fixed bug issue error errors".split())


ISSUE_MATCH = 0.4  # how alike two problems must be to share an issue key


def _symptom(rec: dict) -> set[str]:
    return set(_tokens(" ".join([rec.get("title", ""), rec.get("task", ""), rec.get("symptoms", ""),
                                 " ".join(rec.get("templates", []))])))


def _dirs(files) -> set[str]:
    return {f.rsplit("/", 1)[0] if "/" in f else "." for f in files}


def issue_similarity(rec: dict, issue: dict) -> float:
    """How likely a problem is the same issue as a known one: its composite key is where it lives (files), what kind
    of bug it is, and how it shows (symptom words and log lines), matched by degree, not exactly."""
    a, b = _symptom(rec), set(issue.get("tokens", []))
    words = len(a & b) / len(a | b) if a | b else 0.0
    files = set(rec.get("files", []))
    where = 1.0 if files & set(issue.get("files", [])) else 0.5 if _dirs(files) & _dirs(issue.get("files", [])) else 0.0
    what = 1.0 if rec.get("kind") and rec.get("kind") == issue.get("kind") else 0.0
    return round(0.5 * words + 0.3 * where + 0.2 * what, 3)


def _tokens(text: str) -> list[str]:
    out = []
    for w in _WORD.findall(text or ""):
        for part in re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])", w) + [w]:
            p = part.lower()
            if len(p) > 2 and p not in _STOP:
                out.append(p)
    return out


class Knowledge:
    def __init__(self, repo: Path, root: Path | None = None):
        self.repo = Path(repo).resolve()
        self.dir = (root or home()) / project_id(self.repo)
        (self.dir / "fixes").mkdir(parents=True, exist_ok=True)

    def fingerprint(self) -> str:
        return code_fingerprint(self.repo)

    # ---- storage ----
    def fixes(self) -> list[dict]:
        recs = [json.loads(p.read_text()) for p in (self.dir / "fixes").glob("*.json")]
        return sorted(recs, key=lambda f: (f.get("date", ""), f.get("seq", 0)))  # oldest first, in recording order

    def lessons(self) -> list[dict]:
        p = self.dir / "lessons.json"
        return json.loads(p.read_text()) if p.exists() else []

    def issues(self) -> list[dict]:
        p = self.dir / "issues.json"
        return json.loads(p.read_text()) if p.exists() else []

    def current(self, versions: list[dict]) -> dict:
        """An issue's answer is its newest version that fixed it (latest wins, as in LSM-DB); else its newest attempt."""
        fixed = [v for v in versions if v.get("outcome") == "fixed"]
        return (fixed or versions)[-1]

    def _save_lessons(self, lessons: list[dict]) -> None:
        (self.dir / "lessons.json").write_text(json.dumps(lessons, indent=1))

    def record(self, *, title: str, task: str = "", symptoms: str = "", kind: str = "", root_cause: str = "",
               fix: str = "", files: list[str] | None = None, symbols: list[str] | None = None, reproduce: str = "",
               failed_attempts: list[str] | None = None, lessons: list[str] | None = None, outcome: str = "fixed",
               evidence: dict | None = None, templates: list[str] | None = None, dependencies: list[str] | None = None,
               issue: str = "", proof: dict | None = None) -> dict:
        """Write one fix record (and its lessons) as the newest version of an issue. files default to what changed in
        the working tree. issue: an issue id to file it under, or "new"; by default the closest known issue if it is
        alike enough (ISSUE_MATCH), else a new one.

        proof: what this session's replays proved (knowledge.proof). Only a proven run changes memory: its measured
        result replaces the outcome the agent claimed. Without one, the record goes to quarantine/: kept for a person
        to read, never returned by recall, never in the graph, and its lessons are not added."""
        measured = (proof or {}).get("result")
        if not measured:
            return self._quarantine(title=title, task=task, root_cause=root_cause, fix=fix, outcome=outcome,
                                    lessons=lessons or [], failed_attempts=failed_attempts or [], evidence=evidence or {},
                                    files=files, why=(proof or {}).get("why", "no proof from a local replay"))
        claimed, outcome = outcome, measured
        commit = _git(self.repo, "rev-parse", "--short", "HEAD")
        changed = files if files is not None else self.changed_files()
        date = _now()
        fid = f"{date[:10]}-{_slug(title)}"
        n = 2
        while (self.dir / "fixes" / f"{fid}.json").exists():
            fid, n = f"{date[:10]}-{_slug(title)}-{n}", n + 1
        rec = {"id": fid, "seq": max([f.get("seq", 0) for f in self.fixes()] or [0]) + 1, "date": date, "title": title, "outcome": outcome, "task": task, "symptoms": symptoms,
               "kind": kind, "root_cause": root_cause, "fix": fix, "files": sorted(set(changed)),
               "symbols": sorted(set(symbols or [])), "reproduce": reproduce, "failed_attempts": failed_attempts or [],
               "evidence": evidence or {}, "templates": (templates or [])[:20], "dependencies": dependencies or [],
               "commit": commit, "file_hashes": self.hashes(sorted(set(changed))), "lessons": [],
               "claimed_outcome": claimed, "proof": proof}
        all_lessons = self.lessons()
        for text in lessons or []:
            lid = f"L{len(all_lessons) + 1:04d}"
            all_lessons.append({"id": lid, "text": text, "from_fix": fid, "files": rec["files"], "commit": commit,
                                "file_hashes": rec["file_hashes"], "date": date, "superseded_by": None})
            rec["lessons"].append(lid)
        rec["related"] = [f["id"] for f in self.fixes() if set(f.get("files", [])) & set(rec["files"])
                          or (kind and f.get("kind") == kind)][-10:]
        issues = self.issues()
        if issue and issue != "new":
            target = next((x for x in issues if x["id"] == issue), None)
            if target is None:
                raise KeyError(f"no issue {issue}")
            score = issue_similarity(rec, target)
        else:
            scored = sorted(((issue_similarity(rec, x), x) for x in issues), key=lambda t: -t[0])
            score, target = scored[0] if scored and issue != "new" and scored[0][0] >= ISSUE_MATCH else (0.0, None)
        if target is None:
            target = {"id": f"I{len(issues) + 1:04d}", "versions": [], "tokens": [], "files": [], "kind": ""}
            issues.append(target)
        target["versions"].append(fid)
        target.update(title=title, kind=kind or target["kind"], updated=date,
                      tokens=sorted(set(target["tokens"]) | _symptom(rec))[:300],
                      files=sorted(set(target["files"]) | set(rec["files"])))
        rec["issue"], rec["issue_match"] = target["id"], score
        (self.dir / "issues.json").write_text(json.dumps(issues, indent=1))
        (self.dir / "fixes" / f"{fid}.json").write_text(json.dumps(rec, indent=1))
        (self.dir / "fixes" / f"{fid}.md").write_text(self.render(rec, all_lessons))
        self._save_lessons(all_lessons)
        self.rebuild()
        return rec

    def _quarantine(self, *, title: str, why: str, files: list[str] | None, **rest) -> dict:
        date = _now()
        q = self.dir / "quarantine"
        q.mkdir(exist_ok=True)
        fid = f"{date[:10]}-{_slug(title)}"
        n = 2
        while (q / f"{fid}.json").exists():
            fid, n = f"{date[:10]}-{_slug(title)}-{n}", n + 1
        rec = {"id": fid, "date": date, "title": title, "quarantined": True, "why": why,
               "files": sorted(set(files if files is not None else self.changed_files())),
               "commit": _git(self.repo, "rev-parse", "--short", "HEAD"), **rest}
        (q / f"{fid}.json").write_text(json.dumps(rec, indent=1))
        return rec

    def quarantined(self) -> list[dict]:
        return sorted((json.loads(p.read_text()) for p in (self.dir / "quarantine").glob("*.json")),
                      key=lambda r: r.get("date", "")) if (self.dir / "quarantine").exists() else []

    def supersede(self, lesson_id: str, new_text: str, reason: str = "", proof: dict | None = None) -> dict:
        """A lesson turned out wrong or out of date: keep it, point it at its replacement (history stays).
        Like a fix, a replacement needs a proven run (proof with a result)."""
        if not (proof or {}).get("result"):
            raise ValueError("a lesson is replaced only on the strength of a proven local run (proof with a result)")
        lessons = self.lessons()
        old = next((x for x in lessons if x["id"] == lesson_id), None)
        if old is None:
            raise KeyError(lesson_id)
        new = {"id": f"L{len(lessons) + 1:04d}", "text": new_text, "from_fix": old["from_fix"], "files": old["files"],
               "commit": _git(self.repo, "rev-parse", "--short", "HEAD"), "file_hashes": self.hashes(old["files"]),
               "date": _now(), "superseded_by": None,
               "replaces": lesson_id, "reason": reason}
        old["superseded_by"] = new["id"]
        lessons.append(new)
        self._save_lessons(lessons)
        self.rebuild()
        return new

    def changed_files(self) -> list[str]:
        out = _git(self.repo, "status", "--porcelain")
        files = []
        for line in out.splitlines():
            path = line[3:].split(" -> ")[-1].strip().strip('"')
            if path and not path.startswith((".prodproxy/", "build/", ".gradle/", "node_modules/")):
                files.append(path)
        return files

    def hashes(self, files: list[str]) -> dict:
        out = {}
        for f in files:
            p = self.repo / f
            out[f] = hashlib.sha1(p.read_bytes()).hexdigest()[:12] if p.is_file() else None
        return out

    def stale(self, item: dict) -> int:
        """How many of the item's files differ from how they were when it was recorded (0 = still matches the code)."""
        then = item.get("file_hashes") or {}
        now = self.hashes(list(then))
        return sum(1 for f in then if now.get(f) != then[f])

    # ---- reading ----
    def recall(self, text: str = "", files: list[str] | None = None, limit: int = 5) -> list[dict]:
        """Past fixes ranked by how well they match the words of a task or symptom and the files in play."""
        fixes = self.fixes()
        if not fixes:
            return []
        docs = {f["id"]: _tokens(" ".join([f["title"], f["task"], f["symptoms"], f["kind"], f["root_cause"], f["fix"],
                                          f["reproduce"], " ".join(f["templates"]), " ".join(f["symbols"]),
                                          " ".join(f["files"]), " ".join(f["failed_attempts"])])) for f in fixes}
        n, avg = len(docs), sum(len(d) for d in docs.values()) / max(1, len(docs))
        df: dict[str, int] = {}
        for d in docs.values():
            for t in set(d):
                df[t] = df.get(t, 0) + 1
        q = set(_tokens(text))
        want = set(files or [])
        lessons = {x["id"]: x for x in self.lessons()}
        scored = []
        for f in fixes:
            d = docs[f["id"]]
            s = 0.0
            for t in q:  # BM25
                tf = d.count(t)
                if tf:
                    idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                    s += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(d) / avg))
            s += 3.0 * len(want & set(f["files"]))
            if s > 0:
                scored.append((s, f))
        by_id = {f["id"]: f for f in fixes}
        best: dict[str, float] = {}
        for s, f in scored:  # an issue matches as well as its best-matching version
            key = f.get("issue") or f["id"]
            best[key] = max(best.get(key, 0.0), s)
        versions: dict[str, list[dict]] = {}
        for f in fixes:
            versions.setdefault(f.get("issue") or f["id"], []).append(f)
        for x in self.issues():  # an issue's versions in the order they were filed
            if x["id"] in versions:
                order = {fid: i for i, fid in enumerate(x["versions"])}
                versions[x["id"]].sort(key=lambda f: order.get(f["id"], len(order)))
        out = []
        for key, s in sorted(best.items(), key=lambda x: -x[1])[:limit]:
            vs = versions[key]
            f = self.current(vs)
            newest = vs[-1]
            live = [lessons[i] for i in f["lessons"] if i in lessons and not lessons[i].get("superseded_by")]
            out.append({"issue": key if key.startswith("I") else None, "versions": len(vs),
                        "older_versions": [v["id"] for v in reversed(vs) if v["id"] != f["id"]],
                        "newer_attempt_failed": ({"id": newest["id"], "outcome": newest["outcome"], "title": newest["title"],
                                                  "failed_attempts": newest["failed_attempts"]}
                                                 if newest["id"] != f["id"] else None),
                        "id": f["id"], "score": round(s, 2), "title": f["title"], "outcome": f["outcome"],
                        "kind": f["kind"], "root_cause": f["root_cause"], "fix": f["fix"], "reproduce": f["reproduce"],
                        "failed_attempts": f["failed_attempts"], "files": f["files"],
                        "lessons": [x["text"] for x in live],
                        "changed_since": self.stale(f),
                        "note": ("some of its files changed since it was recorded; check the code before relying on it"
                                 if self.stale(f) else "")})
        return out

    def graph(self) -> dict:
        p = self.dir / "graph.json"
        return json.loads(p.read_text()) if p.exists() else self.rebuild()

    def node(self, node_id: str) -> dict:
        """One node of the graph and its neighbours, grouped by how they are linked."""
        g = self.graph()
        if node_id not in g["nodes"]:
            hits = [k for k in g["nodes"] if node_id.lower() in k.lower()][:15]
            return {"error": f"no node {node_id!r}", "did_you_mean": hits}
        out = {"node": node_id, **g["nodes"][node_id], "links": {}}
        for a, rel, b in g["edges"]:
            if a == node_id:
                out["links"].setdefault(rel, []).append(b)
            elif b == node_id:
                out["links"].setdefault(f"{rel} (from)", []).append(a)
        if node_id.startswith("fix:"):
            out["record"] = json.loads((self.dir / "fixes" / f"{node_id[4:]}.json").read_text())
        return out

    def rebuild(self) -> dict:
        fixes, lessons = self.fixes(), self.lessons()
        nodes: dict[str, dict] = {}
        edges: list[list[str]] = []

        def add(nid: str, **attrs):
            nodes.setdefault(nid, {"type": nid.split(":", 1)[0]}).update(attrs)

        for f in fixes:
            fid = f"fix:{f['id']}"
            add(fid, title=f["title"], outcome=f["outcome"], date=f["date"][:10])
            if f["kind"]:
                add(f"kind:{f['kind']}")
                edges.append([fid, "is", f"kind:{f['kind']}"])
            for p in f["files"]:
                add(f"file:{p}")
                edges.append([fid, "changed", f"file:{p}"])
            for sym in f["symbols"]:
                add(f"symbol:{sym}")
                edges.append([fid, "changed", f"symbol:{sym}"])
            for t in f["templates"]:
                tid = f"log:{hashlib.sha1(t.encode()).hexdigest()[:10]}"
                add(tid, template=t)
                edges.append([fid, "showed", tid])
            for d in f["dependencies"]:
                add(f"dependency:{d}")
                edges.append([fid, "involved", f"dependency:{d}"])
            for r in f.get("related", []):
                edges.append([fid, "related", f"fix:{r}"])
            if f.get("issue"):
                edges.append([fid, "version of", f"issue:{f['issue']}"])
        for x in self.issues():
            vs = [y for y in fixes if y.get("issue") == x["id"]]
            add(f"issue:{x['id']}", title=x["title"], kind=x["kind"], versions=len(x["versions"]),
                current=f"fix:{self.current(vs)['id']}" if vs else None)
        for x in lessons:
            lid = f"lesson:{x['id']}"
            add(lid, text=x["text"], superseded_by=x.get("superseded_by"))
            edges.append([f"fix:{x['from_fix']}", "taught", lid])
            for p in x["files"]:
                edges.append([lid, "about", f"file:{p}"])
            if x.get("replaces"):
                edges.append([lid, "replaces", f"lesson:{x['replaces']}"])
        g = {"project": self.dir.name, "updated": _now(), "nodes": nodes, "edges": edges}
        (self.dir / "graph.json").write_text(json.dumps(g, indent=1))
        (self.dir / "INDEX.md").write_text(self.index_md(fixes, lessons, nodes, edges))
        return g

    def index_md(self, fixes, lessons, nodes, edges) -> str:
        """The entry point for an agent: what is known, where it sits, and which node ids to open next."""
        touched: dict[str, int] = {}
        for a, rel, b in edges:
            if rel == "changed" and b.startswith("file:"):
                touched[b] = touched.get(b, 0) + 1
        kinds: dict[str, int] = {}
        for f in fixes:
            kinds[f["kind"] or "unclassified"] = kinds.get(f["kind"] or "unclassified", 0) + 1
        live = [x for x in lessons if not x.get("superseded_by")]
        lines = [f"# What prodproxy knows about {self.dir.name}", "",
                 f"{len(fixes)} fixes, {len(live)} current lessons ({len(lessons) - len(live)} superseded), "
                 f"{len(nodes)} nodes. Open any node with knowledge_map(node=...).", ""]
        issue_nodes = [(k, v) for k, v in nodes.items() if k.startswith("issue:")]
        if issue_nodes:
            lines += ["## Issues (newest working fix of each)", "", "| node | versions | current fix | title |", "|---|---|---|---|"]
            lines += [f"| `{k}` | {v['versions']} | `{v['current']}` | {v['title']} |"
                      for k, v in sorted(issue_nodes, key=lambda kv: kv[0], reverse=True)[:40]] + [""]
        if live:
            lines += ["## Lessons", ""] + [f"- `lesson:{x['id']}` {x['text']}" for x in live[-25:]] + [""]
        if fixes:
            lines += ["## Fixes, newest first", "", "| node | outcome | kind | title |", "|---|---|---|---|"]
            lines += [f"| `fix:{f['id']}` | {f['outcome']} | {f['kind']} | {f['title']} |" for f in reversed(fixes[-40:])] + [""]
        if touched:
            lines += ["## Files changed most often by fixes", ""]
            lines += [f"- `{k}`: {v}" for k, v in sorted(touched.items(), key=lambda x: -x[1])[:20]] + [""]
        if kinds:
            lines += ["## Kinds of bug", ""] + [f"- `kind:{k}`: {v}" for k, v in sorted(kinds.items(), key=lambda x: -x[1])] + [""]
        return "\n".join(lines)

    def render(self, rec: dict, lessons: list[dict]) -> str:
        by_id = {x["id"]: x for x in lessons}
        ev = rec.get("evidence") or {}
        out = [f"# {rec['title']}", "", f"{rec['date'][:10]} · outcome: {rec['outcome']} · kind: {rec['kind'] or 'unclassified'}"
               f" · commit {rec['commit'] or 'unknown'}", ""]
        for label, key in (("Task", "task"), ("Symptoms", "symptoms"), ("How it was reproduced", "reproduce"),
                           ("Root cause", "root_cause"), ("Fix", "fix")):
            if rec.get(key):
                out += [f"## {label}", "", rec[key], ""]
        if rec["failed_attempts"]:
            out += ["## What didn't work", ""] + [f"- {x}" for x in rec["failed_attempts"]] + [""]
        if ev:
            out += ["## Evidence", "", "```json", json.dumps(ev, indent=1)[:4000], "```", ""]
        if rec["lessons"]:
            out += ["## Lessons", ""] + [f"- {by_id[i]['text']}" for i in rec["lessons"] if i in by_id] + [""]
        if rec["files"] or rec["symbols"]:
            out += ["## Code", ""] + [f"- `{p}`" for p in rec["files"]] + [f"- `{s}`" for s in rec["symbols"]] + [""]
        return "\n".join(out)

    # ---- backup ----
    def export(self, dest: Path) -> Path:
        dest = Path(dest).expanduser()
        if dest.is_dir():
            dest = dest / f"{self.dir.name}-knowledge-{_now()[:10]}.tar.gz"
        with tarfile.open(dest, "w:gz") as t:
            t.add(self.dir, arcname=self.dir.name)
        return dest

    def import_(self, src: Path) -> int:
        """Merge an export into this project's memory; records already here are kept as they are."""
        added = 0
        with tarfile.open(Path(src).expanduser()) as t:
            members = [m for m in t.getmembers() if m.isfile() and "/fixes/" in m.name and m.name.endswith((".json", ".md"))
                       and ".." not in Path(m.name).parts]
            for m in members:
                target = self.dir / "fixes" / Path(m.name).name
                if not target.exists():
                    target.write_bytes(t.extractfile(m).read())
                    added += m.name.endswith(".json")
            les = next((m for m in t.getmembers() if m.name.endswith("/lessons.json")), None)
            if les:
                mine = {x["id"]: x for x in self.lessons()}
                theirs = json.loads(t.extractfile(les).read())
                known = {(x["from_fix"], x["text"]) for x in mine.values()}
                for x in theirs:
                    if (x["from_fix"], x["text"]) not in known:
                        x = dict(x, id=f"L{len(mine) + 1:04d}")
                        mine[x["id"]] = x
                self._save_lessons(list(mine.values()))
        self.rebuild()
        return added


def evidence_from_store(store) -> tuple[dict, list[str]]:
    """Before/after numbers from the session's replays, and production's log templates, for the fix record."""
    replays = {k.split(":", 1)[1]: v for k, v in store.latest("replica").items() if k.startswith("replay:")}
    ev = {label: {k: v.get(k) for k in ("requests", "ok", "error_rate", "latency_ms", "target_rps", "duration_s", "scale",
                                        "code", "window_ns")
                  if v.get(k) is not None} for label, v in replays.items()}
    shape = store.latest("logs").get("traffic_shape", {})
    if shape:
        ev["production"] = {k: shape.get(k) for k in ("events", "error_rate", "latency_ms", "mean_rps") if shape.get(k) is not None}
    app = store.latest("logs").get("app_logs") or {}
    cands = [t for inc in app.get("around_incidents", []) for t in inc.get("spiking_templates", [])]
    cands += (app.get("errors_and_warnings") or {}).get("templates", [])
    templates = []
    for t in cands:
        if isinstance(t, dict) and t.get("template") and t["template"] not in templates:
            templates.append(t["template"])
    return ev, templates[:12]
