"""The Sensei server must listen on this machine only unless explicitly opened."""

import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _host(env):
    import stt_server

    return stt_server._bind_host(env)


def test_default_is_loopback_only():
    assert _host({}) == "127.0.0.1"
    assert _host({"MASTER_AI_BIND": "  "}) == "127.0.0.1"


def test_explicit_override_is_honoured():
    assert _host({"MASTER_AI_BIND": "0.0.0.0"}) == "0.0.0.0"


def test_default_host_is_not_reachable_from_the_machines_other_address():
    other = socket.gethostbyname(socket.gethostname())
    if other.startswith("127."):
        return  # machine has no non-loopback address to probe
    srv = socket.socket()
    srv.bind((_host({}), 0))
    srv.listen(1)
    probe = socket.socket()
    probe.settimeout(1)
    try:
        assert probe.connect_ex((other, srv.getsockname()[1])) != 0
    finally:
        probe.close()
        srv.close()
