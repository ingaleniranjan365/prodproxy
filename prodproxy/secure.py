"""`prodproxy secure`: Claude Code settings that keep the agent away from raw production data, with the internet left open.

prodproxy's MCP server runs outside Claude Code's sandbox, with the developer's own access: it reads production's raw
signals and hands the agent only what passed the privacy layer (and the developer's review). These settings stop the
agent going around it:

- Read and Edit deny rules for every raw production file the answers file names, the privacy key (which makes
  stand-ins irreversible and signs review decisions), the pending collection waiting for review, and the decision file;
- Bash sandboxing on, with no unsandboxed retries and no silent fallback when the sandbox can't start;
- the same files, and the environment variables that hold production credentials (token_env, password_env, dsn_env...),
  hidden from sandboxed commands;
- network left to Claude Code's usual rules: the agent can still reach the internet.

Claude Code's Bash sandbox is not a security boundary on its own (its documentation says so): for an untrusted repository
or a hostile prompt, run Claude Code itself in a container or VM as well. See docs/SECURITY.md.
"""
from __future__ import annotations

import json
from pathlib import Path

from .privacy import production_files


def _cred_envs(answers: dict) -> list[str]:
    out = set()

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k.endswith("_env") and isinstance(v, str):
                    out.add(v)
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(answers)
    return sorted(out)


def rules(answers: dict, project: Path, prodproxy_dir: Path) -> dict:
    project, pp = project.resolve(), prodproxy_dir.resolve()
    raw = [str(Path(p).resolve()) for p in production_files(answers)]
    protected = raw + [str(pp / "privacy.key"), str(pp / "mcp" / "pending"), str(pp / "pending")]
    decision = [str(pp / "mcp" / "review-decision.json"), str(pp / "review-decision.json")]
    deny = []
    for p in protected:
        glob = p + "/**" if not Path(p).suffix and not Path(p).is_file() else p
        deny += [f"Read(/{glob})", f"Edit(/{glob})"]
    for p in decision:
        deny += [f"Edit(/{p})", f"Write(/{p})"]
    return {"permissions": {"deny": deny},
            "sandbox": {"enabled": True, "allowUnsandboxedCommands": False, "failIfUnavailable": True,
                        "credentials": {"files": [{"path": p, "mode": "deny"} for p in protected],
                                        "envVars": [{"name": e, "mode": "deny"} for e in _cred_envs(answers)]}}}


def merge(existing: dict, add: dict) -> dict:
    out = json.loads(json.dumps(existing))
    perm = out.setdefault("permissions", {})
    perm["deny"] = sorted(set(perm.get("deny", [])) | set(add["permissions"]["deny"]))
    sb = out.setdefault("sandbox", {})
    for k in ("enabled", "allowUnsandboxedCommands", "failIfUnavailable"):
        sb[k] = add["sandbox"][k]
    cr = sb.setdefault("credentials", {})
    for key, ident in (("files", "path"), ("envVars", "name")):
        have = {x[ident]: x for x in cr.get(key, [])}
        for x in add["sandbox"]["credentials"][key]:
            have[x[ident]] = x
        cr[key] = list(have.values())
    return out


def write(answers: dict, project: Path, prodproxy_dir: Path) -> tuple[Path, dict]:
    path = project / ".claude" / "settings.json"
    existing = json.loads(path.read_text()) if path.exists() else {}
    merged = merge(existing, rules(answers, project, prodproxy_dir))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(merged, indent=2) + "\n")
    return path, merged
