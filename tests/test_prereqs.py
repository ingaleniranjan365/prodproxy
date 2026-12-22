"""prereqs: names the tools a replica's commands need that aren't installed."""
import shutil
from prodproxy import prereqs

assert prereqs._programs("cd x && npm ci --silent; FOO=1 node server.js | tee log") == ["npm", "node", "tee"], prereqs._programs("cd x && npm ci; FOO=1 node s.js | tee log")
assert prereqs._programs("./gradlew build") == []
spec = {"build": "definitely-not-a-tool-xyz build", "start": "python3 -m http.server", "sidecars": [{"start": "docker run x"}]}
gaps = {g["tool"]: g["install"] for g in prereqs.missing(spec)}
assert "definitely-not-a-tool-xyz" in gaps and "python3" not in gaps
if not (shutil.which("docker") or shutil.which("podman")):
    assert "docker" in gaps and "podman.io" in gaps["docker"]
assert prereqs.report({"build": "", "start": "python3 -V"}) is None
assert "start_replica again" in prereqs.report(spec)
print("test_prereqs: ok")
