"""The fault proxy's idle timeout: a connection idle longer than idle_timeout_s gets a reset on its next packet."""
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from prodproxy.faultproxy import FaultProxy  # noqa: E402

srv = socket.socket()
srv.bind(("127.0.0.1", 0))
srv.listen()
up = srv.getsockname()[1]


def echo():
    while True:
        c, _ = srv.accept()
        threading.Thread(target=lambda c=c: [c.sendall(d) for d in iter(lambda: c.recv(1024), b"")], daemon=True).start()


threading.Thread(target=echo, daemon=True).start()
fp = FaultProxy("db", "127.0.0.1", 0, f"127.0.0.1:{up}", idle_timeout_s=1)
port = fp._server.sockets[0].getsockname()[1]
c = socket.create_connection(("127.0.0.1", port))
c.sendall(b"ping")
assert c.recv(10) == b"ping"
time.sleep(0.5)
c.sendall(b"busy")  # active connections are left alone
assert c.recv(10) == b"busy"
time.sleep(1.5)
c.sendall(b"late")  # idle for 1.5 s: reset
try:
    got = c.recv(10)
    assert got == b"", got
except ConnectionResetError:
    pass
assert fp.idle_resets == 1 and "idle timeout 1s" in fp.events[-1], fp.events
fp.stop()
print("ALL OK (idle timeout)")
