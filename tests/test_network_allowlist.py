"""Network allow-list for isolated trials (`--isolate-network=allowlist:<file>`).

Contract (README 'Status / roadmap -> Next'):
- A trial reaches a listed host (HTTP and HTTPS CONNECT).
- Any other host fails (HTTP 403 Forbidden, DNS REFUSED, and host-header smuggling blocked).
- DNS is pinned inside the sandbox (`resolv.conf` bound to `nameserver 127.0.0.1`,
  host `/run/systemd/resolve` directory not exposed).
- An unparsable policy (missing file, empty file, wildcard `*`, URL path, bad port,
  or unknown `--isolate-network` mode) refuses to start — never a silent "allow all".
"""

from __future__ import annotations

import http.server
import socket
import socketserver
import struct
import threading
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import pytest

from dacode import cli
from dacode.config import DaCodeConfig
from dacode.orchestrator import DaCodeRig
from dacode.sandbox import bwrap as bwrap_mod
from dacode.sandbox.bwrap import IsolationPolicy, describe, wrap_command
from dacode.sandbox.egress import (
    EgressProxy,
    NetworkAllowlistError,
    build_dns_query,
    parse_dns_rcode,
    parse_network_allowlist,
)


class _SilentHandler(http.server.BaseHTTPRequestHandler):
    hits: list[str]

    def do_GET(self):  # noqa: N802
        self.server.hits.append(f"{self.headers.get('Host', '')}{self.path}")
        body = b"ok-from-listed-host"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002
        return


def _start_target_server():
    class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    srv = _Server(("127.0.0.1", 0), _SilentHandler)
    srv.hits = []
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv


def test_parse_network_allowlist_accepts_hosts_subdomains_and_ports(tmp_path):
    policy_file = tmp_path / "allow.txt"
    policy_file.write_text(
        "# comment line\n"
        "\n"
        "openrouter.ai\n"
        "*.huggingface.co  # inline comment\n"
        "127.0.0.1:11434\n"
        "api.openai.com:443\n",
        encoding="utf-8",
    )
    allow = parse_network_allowlist(f"allowlist:{policy_file}")
    assert allow.allows("openrouter.ai", 443)
    assert allow.allows("OPENROUTER.AI.", 80)
    assert not allow.allows("sub.openrouter.ai", 443)

    assert allow.allows("cdn.huggingface.co", 443)
    assert allow.allows("a.b.huggingface.co", 80)
    assert not allow.allows("huggingface.co", 443)
    assert not allow.allows("evilhuggingface.co", 443)

    assert allow.allows("127.0.0.1", 11434)
    assert not allow.allows("127.0.0.1", 8080)
    assert allow.allows("api.openai.com", 443)
    assert not allow.allows("api.openai.com", 80)


@pytest.mark.parametrize(
    "bad_content",
    [
        "",
        "# only comments\n   \n",
        "*\n",
        "*.*\n",
        "0.0.0.0\n",
        "0.0.0.0/0\n",
        "::\n",
        "https://openrouter.ai/api/v1\n",
        "openrouter.ai/api\n",
        "bad host.example.com\n",
        "example.com:0\n",
        "example.com:70000\n",
        "example.com:notaport\n",
        ":443\n",
        ".example.com\n",
        "*example.com\n",
        "sub.*.example.com\n",
    ],
)
def test_unparsable_policy_file_refuses_to_start(tmp_path, bad_content):
    policy_file = tmp_path / "bad.txt"
    policy_file.write_text(bad_content, encoding="utf-8")
    with pytest.raises(NetworkAllowlistError):
        parse_network_allowlist(f"allowlist:{policy_file}")


def test_missing_or_unknown_network_spec_refuses_to_start(tmp_path, rig_repo):
    with pytest.raises(NetworkAllowlistError):
        parse_network_allowlist(f"allowlist:{tmp_path / 'missing.txt'}")
    with pytest.raises(NetworkAllowlistError):
        parse_network_allowlist("allowlist:")
    with pytest.raises(NetworkAllowlistError):
        parse_network_allowlist(f"allowlist:{tmp_path}")
    with pytest.raises(NetworkAllowlistError):
        parse_network_allowlist(" custom-mode ")

    cfg = DaCodeConfig(
        repo=rig_repo,
        isolate="bwrap",
        isolate_network=f"allowlist:{tmp_path / 'missing.txt'}",
    )
    with mock.patch("dacode.orchestrator.bwrap_available", return_value=True):
        with pytest.raises(NetworkAllowlistError):
            DaCodeRig(cfg)


def test_egress_proxy_allows_listed_host_and_blocks_unlisted_hosts_and_smuggling(tmp_path):
    allowed_srv = _start_target_server()
    blocked_srv = _start_target_server()
    try:
        allowed_port = allowed_srv.server_address[1]
        blocked_port = blocked_srv.server_address[1]

        policy_file = tmp_path / "allow.txt"
        policy_file.write_text(
            f"allowed.example.test:{allowed_port}\n"
            f"*.sub.example.test:{allowed_port}\n",
            encoding="utf-8",
        )
        allowlist = parse_network_allowlist(f"allowlist:{policy_file}")

        host_map = {
            "allowed.example.test": "127.0.0.1",
            "api.sub.example.test": "127.0.0.1",
            "blocked.example.test": "127.0.0.1",
        }
        with EgressProxy(allowlist, resolver=lambda h: host_map.get(h, "127.0.0.1")) as proxy:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy.url, "https": proxy.url})
            )

            # 1. Listed host succeeds over HTTP
            with opener.open(
                f"http://allowed.example.test:{allowed_port}/hello", timeout=5
            ) as resp:
                assert resp.status == 200
                assert resp.read() == b"ok-from-listed-host"

            # 2. Listed wildcard subdomain succeeds via HTTP CONNECT tunnel
            with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as sock:
                sock.sendall(
                    f"CONNECT api.sub.example.test:{allowed_port} HTTP/1.1\r\n"
                    f"Host: api.sub.example.test:{allowed_port}\r\n\r\n".encode("ascii")
                )
                header_buf = b""
                while b"\r\n\r\n" not in header_buf:
                    header_buf += sock.recv(1024)
                assert b"200" in header_buf.splitlines()[0]
                sock.sendall(
                    b"GET /tunneled HTTP/1.1\r\nHost: api.sub.example.test\r\n"
                    b"Connection: close\r\n\r\n"
                )
                chunks: list[bytes] = []
                while chunk := sock.recv(4096):
                    chunks.append(chunk)
                assert b"ok-from-listed-host" in b"".join(chunks)

            # 3. Unlisted host fails over HTTP (403) and never touches blocked_srv
            with pytest.raises(urllib.error.HTTPError) as exc_info:
                opener.open(f"http://blocked.example.test:{blocked_port}/secret", timeout=5)
            assert exc_info.value.code == 403
            assert blocked_srv.hits == []

            # 4. Listed host on wrong port fails (403)
            with pytest.raises(urllib.error.HTTPError) as exc_info:
                opener.open(f"http://allowed.example.test:{blocked_port}/secret", timeout=5)
            assert exc_info.value.code == 403
            assert blocked_srv.hits == []

            # 5. Unlisted host fails over HTTPS CONNECT (403)
            with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as sock:
                sock.sendall(
                    f"CONNECT blocked.example.test:{blocked_port} HTTP/1.1\r\n"
                    f"Host: blocked.example.test:{blocked_port}\r\n\r\n".encode("ascii")
                )
                status_line = sock.makefile("rb").readline()
                assert b"403" in status_line
            assert blocked_srv.hits == []

            # 6. Host-header smuggling (CONNECT allowed, Host: blocked) is rejected
            with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as sock:
                sock.sendall(
                    f"CONNECT allowed.example.test:{allowed_port} HTTP/1.1\r\n"
                    f"Host: blocked.example.test:{blocked_port}\r\n\r\n".encode("ascii")
                )
                status_line = sock.makefile("rb").readline()
                assert b"403" in status_line

            assert any("blocked.example.test" in b for b in proxy.blocked_attempts)
    finally:
        allowed_srv.shutdown()
        blocked_srv.shutdown()


def test_egress_dns_responder_resolves_listed_host_and_refuses_unlisted(tmp_path):
    policy_file = tmp_path / "allow.txt"
    policy_file.write_text("allowed.example.test\n", encoding="utf-8")
    allowlist = parse_network_allowlist(f"allowlist:{policy_file}")

    with EgressProxy(
        allowlist, resolver=lambda h: "127.0.0.1" if h == "allowed.example.test" else "10.0.0.1"
    ) as proxy:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.settimeout(5)
            udp.sendto(build_dns_query("allowed.example.test"), ("127.0.0.1", proxy.dns_port))
            resp_ok, _ = udp.recvfrom(512)
            assert parse_dns_rcode(resp_ok) == 0  # NOERROR

            udp.sendto(build_dns_query("blocked.example.test"), ("127.0.0.1", proxy.dns_port))
            resp_denied, _ = udp.recvfrom(512)
            assert parse_dns_rcode(resp_denied) == 5  # REFUSED


def test_bwrap_and_cli_wire_allowlist_proxy_and_pin_resolv_conf(tmp_path, rig_repo, monkeypatch):
    policy_file = tmp_path / "allow.txt"
    policy_file.write_text("openrouter.ai\napi.openai.com:443\n", encoding="utf-8")

    # CLI supports both `--isolate-network` (bool True) and `--isolate-network=allowlist:<file>`
    args_bool = cli.build_parser().parse_args(["run", "task", "--isolate-network"])
    assert args_bool.isolate_network is True

    args_allow = cli.build_parser().parse_args(
        ["run", "task", f"--isolate-network=allowlist:{policy_file}"]
    )
    assert args_allow.isolate_network == f"allowlist:{policy_file}"

    monkeypatch.delenv("DACODE_ISOLATE", raising=False)
    monkeypatch.setenv("DACODE_ISOLATE_NETWORK", f"allowlist:{policy_file}")
    cfg = DaCodeConfig.from_env(repo=rig_repo)
    assert cfg.isolate_network == f"allowlist:{policy_file}"

    with mock.patch("dacode.orchestrator.bwrap_available", return_value=True), mock.patch.object(
        bwrap_mod, "available", return_value=True
    ):
        rig = DaCodeRig(cfg)
        try:
            assert rig.isolation is not None
            assert rig.isolation.network is True
            assert rig.isolation.network_allowlist == ("openrouter.ai", "api.openai.com:443")
            assert rig.isolation.proxy_url and rig.isolation.proxy_url.startswith("http://127.0.0.1:")
            assert rig.isolation.resolv_conf is not None and rig.isolation.resolv_conf.is_file()
            assert "nameserver 127.0.0.1" in rig.isolation.resolv_conf.read_text(encoding="utf-8")
            assert "net:allowlist(2)" in describe(rig.isolation)

            argv = wrap_command(["bash", "-c", "true"], workspace=rig_repo, policy=rig.isolation)
            # Proxy env vars are injected into the sandbox
            assert "--setenv" in argv
            env_pairs = {
                argv[i + 1]: argv[i + 2]
                for i in range(len(argv) - 2)
                if argv[i] == "--setenv"
            }
            assert env_pairs.get("HTTP_PROXY") == rig.isolation.proxy_url
            assert env_pairs.get("HTTPS_PROXY") == rig.isolation.proxy_url
            assert env_pairs.get("ALL_PROXY") == rig.isolation.proxy_url
            assert env_pairs.get("NO_PROXY") == ""

            # Pinned resolv.conf is bound read-only, and host /run/systemd/resolve dir is NOT bound
            ro_binds = [
                (argv[i + 1], argv[i + 2])
                for i in range(len(argv) - 2)
                if argv[i] == "--ro-bind"
            ]
            assert any(src == str(rig.isolation.resolv_conf) for src, _dst in ro_binds)
            assert not any(
                src == "/run/systemd/resolve" or dst == "/run/systemd/resolve"
                for src, dst in ro_binds
            )
        finally:
            rig.close()
