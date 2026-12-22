"""Replica processes: an env value naming the port follows a moved port, and stop() leaves nothing running."""
import socket
import sys
from pathlib import Path

from prodproxy.replica import Replica
from prodproxy.store import Store


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_env_follows_a_moved_port(tmp_path: Path):
    port = free_port()
    blocker = socket.socket()
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    blocker.bind(("0.0.0.0", port))
    blocker.listen()
    server = tmp_path / "serve.py"
    server.write_text(
        "import os, http.server\n"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        self.send_response(200); self.end_headers(); self.wfile.write(b'ok')\n"
        "http.server.HTTPServer(('0.0.0.0', int(os.environ['PORT'])), H).serve_forever()\n")
    spec = {"cwd": str(tmp_path), "start": f"{sys.executable} serve.py", "port": port, "health": "/",
            "health_timeout_s": 10, "env": {"PORT": str(port)}}
    rep = Replica(spec, Store(tmp_path / "s.db"), tmp_path)
    try:
        assert rep.up()
        assert rep.port != port
    finally:
        rep.stop()
        blocker.close()


def test_stop_kills_a_service_that_ignores_sigterm(tmp_path: Path):
    server = tmp_path / "stubborn.py"
    server.write_text(
        "import os, signal, http.server\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        self.send_response(200); self.end_headers(); self.wfile.write(b'ok')\n"
        "http.server.HTTPServer(('127.0.0.1', int(os.environ['PORT'])), H).serve_forever()\n")
    port = free_port()
    spec = {"cwd": str(tmp_path), "start": f"{sys.executable} stubborn.py; true", "port": port, "health": "/",
            "health_timeout_s": 10, "env": {"PORT": str(port)}}
    rep = Replica(spec, Store(tmp_path / "s.db"), tmp_path)
    assert rep.up()
    pgid = rep.procs[0].pid
    rep.stop()
    import subprocess
    ps = subprocess.run(["ps", "-eo", "pgid=,stat="], capture_output=True, text=True).stdout.split("\n")
    live = [l for l in ps if l.split() and l.split()[0] == str(pgid) and not l.split()[1].startswith("Z")]
    assert not live, live


if __name__ == "__main__":
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        test_env_follows_a_moved_port(Path(d) / "a") if (Path(d) / "a").mkdir() is None else None
        test_stop_kills_a_service_that_ignores_sigterm(Path(d) / "b") if (Path(d) / "b").mkdir() is None else None
    print("ALL OK (replica port)")
