"""What a replica needs on this machine, checked before it is built, so a missing tool is named up front with how to
install it, not found later in a build log."""
import re
import shutil

HINTS = {
    "container": "Docker or Podman: https://docs.docker.com/get-started/get-docker/ or https://podman.io/docs/installation "
                 "(on a Mac, start Docker Desktop or run `podman machine init && podman machine start`)",
    "docker": "Docker: https://docs.docker.com/get-started/get-docker/ (or Podman, with `alias docker=podman`)",
    "podman": "Podman: https://podman.io/docs/installation",
    "uv": "uv: https://docs.astral.sh/uv/getting-started/installation/",
    "node": "Node.js: https://nodejs.org/en/download",
    "npm": "Node.js (includes npm): https://nodejs.org/en/download",
    "npx": "Node.js (includes npx): https://nodejs.org/en/download",
    "go": "Go: https://go.dev/doc/install",
    "java": "a JDK, for example https://adoptium.net",
    "mvn": "Maven: https://maven.apache.org/install.html",
    "gradle": "Gradle: https://gradle.org/install/ (or use the project's ./gradlew)",
    "python3": "Python 3: https://www.python.org/downloads/",
    "python": "Python 3: https://www.python.org/downloads/",
    "cargo": "Rust: https://rustup.rs",
    "dotnet": "the .NET SDK: https://dotnet.microsoft.com/download",
    "git": "git: https://git-scm.com/downloads",
}
SHELL_WORDS = {"cd", "export", "env", "exec", "sh", "bash", "set", "true", "echo", "test", "[", "sleep", "if", "then",
               "fi", "for", "do", "done", "mkdir", "cp", "mv", "rm", "cat", "sudo", "nohup", "time"}


def _programs(cmd: str) -> list[str]:
    """The program each part of a shell command line starts: `cd x && npm ci` -> ['npm']."""
    out = []
    # splits on &&, ||, ; and | (the separators between commands in one shell line)
    for part in re.split(r"&&|\|\||;|\|", cmd or ""):
        words = [w for w in part.strip().split() if "=" not in w.split("/")[0] or w.startswith("./")]
        if not words:
            continue
        w = words[0]
        if w in SHELL_WORDS or w.startswith(("./", "/", "$", "~", "__")):
            continue
        out.append(w)
    return out


def missing(spec: dict) -> list[dict]:
    """Tools the replica's build, start and sidecar commands need that aren't on PATH, each with how to install it."""
    cmds = [spec.get("build", ""), spec.get("start", ""), *[s.get("start", "") for s in spec.get("sidecars") or []]]
    needed: list[str] = []
    for c in cmds:
        for p in _programs(str(c)):
            if p not in needed:
                needed.append(p)
    gaps = []
    for p in needed:
        if p in ("docker", "podman", "docker-compose") and (shutil.which("docker") or shutil.which("podman")):
            continue
        if shutil.which(p) is None:
            key = "container" if p in ("docker", "podman", "docker-compose") else p
            gaps.append({"tool": p, "install": HINTS.get(key, f"{p}: install it, or change the replica's commands")})
    return gaps


def report(spec: dict) -> str | None:
    """A message for the agent to pass on, or None when nothing is missing."""
    gaps = missing(spec)
    if not gaps:
        return None
    lines = [f"- {g['tool']}: {g['install']}" for g in gaps]
    return ("This machine is missing what the replica needs, so it wasn't built:\n" + "\n".join(lines) +
            "\nAsk the developer to install it, then call start_replica again. Don't install it yourself.")
