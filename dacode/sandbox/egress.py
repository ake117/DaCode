"""Host-side egress proxy and DNS allow-list responder for isolated trials.

``--isolate bwrap`` is otherwise all-or-nothing on the network: an agent needs
sockets to talk to its model provider (or a task needs one package registry),
and once ``--unshare-net`` is dropped, trial code can reach any host on the
internet or LAN.

With ``--isolate-network=allowlist:<file>``, DaCode:

1. Parses and validates the host allow-list before the run starts — a missing,
   empty, wildcard-all (``*``), or malformed policy raises
   :class:`NetworkAllowlistError` immediately (fail closed, never a silent
   "allow all").
2. Starts a loopback HTTP + HTTPS ``CONNECT`` egress proxy and a UDP DNS
   allow-list responder on ``127.0.0.1``.
3. Pins ``/etc/resolv.conf`` inside the sandbox to ``nameserver 127.0.0.1``
   (without mounting the host's ``/run/systemd/resolve`` directory) and exports
   ``HTTP_PROXY`` / ``HTTPS_PROXY`` / ``ALL_PROXY`` pointing at the proxy.
"""

from __future__ import annotations

import atexit
import os
import re
import select
import socket
import socketserver
import struct
import tempfile
import threading
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Self

__all__ = [
    "EgressProxy",
    "HostRule",
    "NetworkAllowlist",
    "NetworkAllowlistError",
    "build_dns_query",
    "parse_dns_rcode",
    "parse_network_allowlist",
]

_FORBIDDEN_WILDCARDS = {"*", "*.*", "0.0.0.0", "0.0.0.0/0", "::", "::/0", "[::]"}
_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?$")


class NetworkAllowlistError(RuntimeError):
    """Raised when a network allow-list policy cannot be parsed or is unsafe."""


@dataclass(frozen=True)
class HostRule:
    raw: str
    host: str
    port: int | None = None
    wildcard: bool = False

    def matches(self, host: str, port: int | None = None) -> bool:
        norm = _normalize_host(host)
        if not norm:
            return False
        if self.port is not None and port is not None and port != self.port:
            return False
        if self.wildcard:
            return norm.endswith("." + self.host)
        return norm == self.host

    def matches_hostname(self, host: str) -> bool:
        norm = _normalize_host(host)
        if not norm:
            return False
        if self.wildcard:
            return norm.endswith("." + self.host)
        return norm == self.host


@dataclass(frozen=True)
class NetworkAllowlist:
    rules: tuple[HostRule, ...]
    source: Path | None = None

    @property
    def entries(self) -> tuple[str, ...]:
        return tuple(r.raw for r in self.rules)

    def allows(self, host: str, port: int | None = None) -> bool:
        return any(rule.matches(host, port) for rule in self.rules)

    def allows_hostname(self, host: str) -> bool:
        return any(rule.matches_hostname(host) for rule in self.rules)


def _normalize_host(host: str) -> str:
    text = (host or "").strip().lower()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    return text.rstrip(".")


def _parse_rule_line(line: str, *, source: str, lineno: int) -> HostRule:
    if any(ch in line for ch in (" ", "\t", "/", "?", "@", "\\")) or "://" in line:
        raise NetworkAllowlistError(
            f"invalid network allowlist entry at {source}:{lineno}: {line!r}"
        )
    if line.lower() in _FORBIDDEN_WILDCARDS:
        raise NetworkAllowlistError(
            f"wildcard-all entry {line!r} at {source}:{lineno} is forbidden"
        )

    host_part = line
    port: int | None = None
    if line.startswith("["):
        end = line.find("]")
        if end == -1:
            raise NetworkAllowlistError(
                f"unclosed IPv6 literal at {source}:{lineno}: {line!r}"
            )
        host_part = line[1:end]
        rest = line[end + 1 :]
        if rest:
            if not rest.startswith(":"):
                raise NetworkAllowlistError(
                    f"invalid IPv6 port suffix at {source}:{lineno}: {line!r}"
                )
            port = _parse_port(rest[1:], source=source, lineno=lineno, raw=line)
    elif ":" in line:
        host_part, _, port_str = line.rpartition(":")
        if not host_part or ":" in host_part:
            raise NetworkAllowlistError(
                f"invalid host:port entry at {source}:{lineno}: {line!r}"
            )
        port = _parse_port(port_str, source=source, lineno=lineno, raw=line)

    host_norm = host_part.strip().lower()
    if not host_norm or host_norm.startswith(".") or host_norm.endswith(".") or ".." in host_norm:
        raise NetworkAllowlistError(
            f"invalid hostname at {source}:{lineno}: {line!r}"
        )
    if host_norm in _FORBIDDEN_WILDCARDS:
        raise NetworkAllowlistError(
            f"wildcard-all entry {line!r} at {source}:{lineno} is forbidden"
        )

    wildcard = False
    if host_norm.startswith("*."):
        wildcard = True
        host_norm = host_norm[2:]
        if not host_norm or "." not in host_norm:
            raise NetworkAllowlistError(
                f"wildcard rule must specify a domain at {source}:{lineno}: {line!r}"
            )
    if "*" in host_norm:
        raise NetworkAllowlistError(
            f"invalid wildcard placement at {source}:{lineno}: {line!r}"
        )

    if not _is_valid_host(host_norm):
        raise NetworkAllowlistError(
            f"invalid hostname or IP at {source}:{lineno}: {line!r}"
        )

    canonical = f"{'*.' if wildcard else ''}{host_norm}" + (f":{port}" if port is not None else "")
    return HostRule(raw=canonical, host=host_norm, port=port, wildcard=wildcard)


def _parse_port(port_str: str, *, source: str, lineno: int, raw: str) -> int:
    try:
        port = int(port_str)
    except ValueError as exc:
        raise NetworkAllowlistError(
            f"non-numeric port at {source}:{lineno}: {raw!r}"
        ) from exc
    if not (1 <= port <= 65535):
        raise NetworkAllowlistError(
            f"port out of range (1..65535) at {source}:{lineno}: {raw!r}"
        )
    return port


def _is_valid_host(host: str) -> bool:
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            socket.inet_pton(family, host)
            return True
        except OSError:
            pass
    labels = host.split(".")
    return all(bool(_LABEL_RE.match(label)) for label in labels)


def parse_network_allowlist(spec: str | Path) -> NetworkAllowlist:
    """Parse ``allowlist:<file>`` (or a direct :class:`Path`) into a validated allow-list."""
    if isinstance(spec, Path):
        path = spec.expanduser()
    else:
        text = (spec or "").strip()
        if not text.lower().startswith("allowlist:"):
            raise NetworkAllowlistError(
                f"invalid --isolate-network value {spec!r} — expected 'allowlist:<file>'"
            )
        raw_path = text.partition(":")[2].strip()
        if not raw_path:
            raise NetworkAllowlistError(
                "missing file path in '--isolate-network=allowlist:<file>'"
            )
        path = Path(raw_path).expanduser()

    if not path.exists() or not path.is_file():
        raise NetworkAllowlistError(
            f"network allowlist file does not exist or is not a regular file: {path}"
        )
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise NetworkAllowlistError(f"cannot read network allowlist {path}: {exc}") from exc

    rules: list[HostRule] = []
    for lineno, raw_line in enumerate(content.splitlines(), start=1):
        cleaned = raw_line.split("#", 1)[0].strip()
        if not cleaned:
            continue
        rules.append(_parse_rule_line(cleaned, source=str(path), lineno=lineno))

    if not rules:
        raise NetworkAllowlistError(
            f"network allowlist {path} contains no host rules — refusing to start"
        )
    return NetworkAllowlist(rules=tuple(rules), source=path.resolve())


def _split_host_port(authority: str, default_port: int) -> tuple[str, int] | None:
    text = (authority or "").strip()
    if not text:
        return None
    if text.startswith("["):
        end = text.find("]")
        if end == -1:
            return None
        host = text[1:end]
        rest = text[end + 1 :]
        if not rest:
            return _normalize_host(host), default_port
        if not rest.startswith(":"):
            return None
        try:
            port = int(rest[1:])
        except ValueError:
            return None
        return (_normalize_host(host), port) if 1 <= port <= 65535 else None
    if ":" in text:
        host, _, port_str = text.rpartition(":")
        if not host or ":" in host:
            return None
        try:
            port = int(port_str)
        except ValueError:
            return None
        return (_normalize_host(host), port) if 1 <= port <= 65535 else None
    return _normalize_host(text), default_port


def build_dns_query(qname: str, qtype: int = 1, txid: int = 0x1234) -> bytes:
    """Build a minimal RFC 1035 DNS query packet for testing and local probing."""
    header = struct.pack("!HHHHHH", txid, 0x0100, 1, 0, 0, 0)
    labels = b"".join(
        bytes([len(part)]) + part.encode("ascii")
        for part in qname.strip(".").split(".")
        if part
    ) + b"\x00"
    return header + labels + struct.pack("!HH", qtype, 1)


def parse_dns_rcode(packet: bytes) -> int:
    """Return the 4-bit RCODE from a DNS response packet."""
    if len(packet) < 12:
        raise ValueError("DNS packet too short")
    flags = struct.unpack("!H", packet[2:4])[0]
    return flags & 0x000F


def _parse_dns_question(packet: bytes) -> tuple[str, int, int, int] | None:
    if len(packet) < 12:
        return None
    qdcount = struct.unpack("!H", packet[4:6])[0]
    if qdcount < 1:
        return None
    idx = 12
    labels: list[str] = []
    while idx < len(packet):
        length = packet[idx]
        idx += 1
        if length == 0:
            break
        if length >= 64 or idx + length > len(packet):
            return None
        labels.append(packet[idx : idx + length].decode("ascii", errors="replace"))
        idx += length
    else:
        return None
    if idx + 4 > len(packet):
        return None
    qtype, qclass = struct.unpack("!HH", packet[idx : idx + 4])
    return ".".join(labels), qtype, qclass, idx + 4


class _ThreadingTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class _ThreadingUDPServer(socketserver.ThreadingMixIn, socketserver.UDPServer):
    allow_reuse_address = True
    daemon_threads = True


class EgressProxy:
    """Loopback HTTP/HTTPS ``CONNECT`` proxy and DNS responder enforcing a :class:`NetworkAllowlist`."""

    def __init__(
        self,
        allowlist: NetworkAllowlist,
        *,
        resolver: Callable[[str], str] | None = None,
    ) -> None:
        self.allowlist = allowlist
        self._resolver = resolver
        self.blocked_attempts: list[str] = []
        self._lock = threading.Lock()
        self._tcp_server: _ThreadingTCPServer | None = None
        self._udp_server: _ThreadingUDPServer | None = None
        self._resolv_path: Path | None = None
        self.port: int = 0
        self.dns_port: int = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def resolv_conf(self) -> Path:
        if self._resolv_path is None:
            raise RuntimeError("EgressProxy has not been started")
        return self._resolv_path

    def _record_block(self, target: str) -> None:
        with self._lock:
            self.blocked_attempts.append(target)

    def _resolve_host(self, host: str) -> str:
        norm = _normalize_host(host)
        if self._resolver is not None:
            return self._resolver(norm)
        info = socket.getaddrinfo(norm, None, socket.AF_INET, socket.SOCK_STREAM)
        return str(info[0][4][0])

    def start(self) -> EgressProxy:
        if self._tcp_server is not None:
            return self
        proxy = self

        class _ProxyHandler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                proxy._handle_http_client(self.request)

        class _DNSHandler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                data, sock = self.request
                reply = proxy._handle_dns_packet(data)
                if reply:
                    sock.sendto(reply, self.client_address)

        self._tcp_server = _ThreadingTCPServer(("127.0.0.1", 0), _ProxyHandler)
        self.port = int(self._tcp_server.server_address[1])
        threading.Thread(target=self._tcp_server.serve_forever, daemon=True).start()

        self._udp_server = _ThreadingUDPServer(("127.0.0.1", 0), _DNSHandler)
        self.dns_port = int(self._udp_server.server_address[1])
        threading.Thread(target=self._udp_server.serve_forever, daemon=True).start()

        fd, raw_path = tempfile.mkstemp(prefix="dacode-resolv-", suffix=".conf")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(
                "# Generated by DaCode EgressProxy — DNS pinned to host allowlist\n"
                "nameserver 127.0.0.1\n"
                "options timeout:1 attempts:1\n"
            )
        try:
            os.chmod(raw_path, 0o644)
        except OSError:
            pass
        self._resolv_path = Path(raw_path)
        atexit.register(self.close)
        return self

    def close(self) -> None:
        if self._tcp_server is not None:
            try:
                self._tcp_server.shutdown()
                self._tcp_server.server_close()
            except OSError:
                pass
            self._tcp_server = None
        if self._udp_server is not None:
            try:
                self._udp_server.shutdown()
                self._udp_server.server_close()
            except OSError:
                pass
            self._udp_server = None
        if self._resolv_path is not None:
            try:
                self._resolv_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._resolv_path = None

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _handle_dns_packet(self, packet: bytes) -> bytes | None:
        parsed = _parse_dns_question(packet)
        if parsed is None:
            return None
        qname, qtype, qclass, q_end = parsed
        txid = packet[:2]
        question = packet[12:q_end]
        if not self.allowlist.allows_hostname(qname):
            self._record_block(f"dns:{qname}")
            # QR=1, Opcode=0, RD=1, RA=1, RCODE=5 (REFUSED) -> 0x8185
            return txid + struct.pack("!HHHHH", 0x8185, 1, 0, 0, 0) + question
        try:
            ip = self._resolve_host(qname)
            rdata = socket.inet_aton(ip)
        except OSError:
            # RCODE=2 (SERVFAIL)
            return txid + struct.pack("!HHHHH", 0x8182, 1, 0, 0, 0) + question
        if qtype not in (1, 255) or qclass != 1:
            return txid + struct.pack("!HHHHH", 0x8180, 1, 0, 0, 0) + question
        answer = struct.pack("!HHHLH", 0xC00C, 1, 1, 60, 4) + rdata
        return txid + struct.pack("!HHHHH", 0x8180, 1, 1, 0, 0) + question + answer

    def _handle_http_client(self, client: socket.socket) -> None:
        client.settimeout(15)
        try:
            head, leftover = _read_http_head(client)
            if not head:
                return
            lines = head.decode("iso-8859-1", errors="replace").split("\r\n")
            req_parts = lines[0].split(" ")
            if len(req_parts) != 3:
                _send_http_error(client, 400, "Bad Request")
                return
            method, target, version = req_parts
            headers: list[tuple[str, str]] = []
            host_header: str | None = None
            content_length = 0
            for raw_hdr in lines[1:]:
                if not raw_hdr:
                    continue
                k, sep, v = raw_hdr.partition(":")
                if not sep:
                    continue
                k_clean = k.strip()
                v_clean = v.strip()
                headers.append((k_clean, v_clean))
                if k_clean.lower() == "host":
                    if host_header is not None:
                        _send_http_error(client, 400, "Duplicate Host header")
                        return
                    host_header = v_clean
                elif k_clean.lower() == "content-length":
                    try:
                        content_length = max(0, int(v_clean))
                    except ValueError:
                        _send_http_error(client, 400, "Invalid Content-Length")
                        return

            if method.upper() == "CONNECT":
                parsed_target = _split_host_port(target, 443)
                if parsed_target is None:
                    _send_http_error(client, 400, "Invalid CONNECT target")
                    return
                host, port = parsed_target
                if host_header:
                    parsed_hdr = _split_host_port(host_header, port)
                    if parsed_hdr is None or parsed_hdr != (host, port):
                        self._record_block(f"{host_header} (smuggled via {host}:{port})")
                        _send_http_error(client, 403, "Forbidden: Host header mismatch")
                        return
                if not self.allowlist.allows(host, port):
                    self._record_block(f"{host}:{port}")
                    _send_http_error(
                        client, 403, f"Forbidden by DaCode network allowlist: {host}:{port}"
                    )
                    return
                try:
                    dest_ip = self._resolve_host(host)
                    upstream = socket.create_connection((dest_ip, port), timeout=15)
                except OSError as exc:
                    _send_http_error(client, 502, f"Bad Gateway: {exc}")
                    return
                with upstream:
                    client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    if leftover:
                        upstream.sendall(leftover)
                    _relay_bidirectional(client, upstream)
                return

            split = urllib.parse.urlsplit(target)
            default_port = 443 if split.scheme.lower() == "https" else 80
            url_authority = split.netloc
            parsed_url = _split_host_port(url_authority, default_port) if url_authority else None
            parsed_hdr = _split_host_port(host_header, default_port) if host_header else None
            if parsed_url and parsed_hdr and parsed_url != parsed_hdr:
                self._record_block(f"{host_header} (mismatch {url_authority})")
                _send_http_error(client, 403, "Forbidden: Host header mismatch")
                return
            resolved_target = parsed_url or parsed_hdr
            if resolved_target is None:
                _send_http_error(client, 400, "Missing target host")
                return
            host, port = resolved_target
            if not self.allowlist.allows(host, port):
                self._record_block(f"{host}:{port}")
                _send_http_error(
                    client, 403, f"Forbidden by DaCode network allowlist: {host}:{port}"
                )
                return

            path = split.path or "/"
            if split.query:
                path = f"{path}?{split.query}"
            out_lines = [f"{method} {path} {version}"]
            saw_host = False
            for k, v in headers:
                kl = k.lower()
                if kl in {"proxy-connection", "proxy-authorization", "connection"}:
                    continue
                if kl == "host":
                    saw_host = True
                out_lines.append(f"{k}: {v}")
            if not saw_host:
                out_lines.append(f"Host: {host}:{port}")
            out_lines.append("Connection: close")
            out_head = ("\r\n".join(out_lines) + "\r\n\r\n").encode("iso-8859-1")

            body = leftover
            while len(body) < content_length:
                chunk = client.recv(min(65536, content_length - len(body)))
                if not chunk:
                    break
                body += chunk

            try:
                dest_ip = self._resolve_host(host)
                upstream = socket.create_connection((dest_ip, port), timeout=15)
            except OSError as exc:
                _send_http_error(client, 502, f"Bad Gateway: {exc}")
                return
            with upstream:
                upstream.sendall(out_head + body)
                while True:
                    chunk = upstream.recv(65536)
                    if not chunk:
                        break
                    client.sendall(chunk)
        except OSError:
            return


def _read_http_head(sock: socket.socket, max_bytes: int = 65536) -> tuple[bytes, bytes]:
    buf = b""
    while b"\r\n\r\n" not in buf:
        if len(buf) >= max_bytes:
            return b"", b""
        chunk = sock.recv(4096)
        if not chunk:
            return b"", b""
        buf += chunk
    head, _, leftover = buf.partition(b"\r\n\r\n")
    return head, leftover


def _send_http_error(sock: socket.socket, code: int, message: str) -> None:
    body = (message + "\n").encode("utf-8", errors="replace")
    resp = (
        f"HTTP/1.1 {code} {message}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("iso-8859-1", errors="replace") + body
    try:
        sock.sendall(resp)
    except OSError:
        pass


def _relay_bidirectional(a: socket.socket, b: socket.socket) -> None:
    sockets = [a, b]
    while True:
        readable, _, exceptional = select.select(sockets, [], sockets, 15.0)
        if exceptional or not readable:
            break
        for src in readable:
            dst = b if src is a else a
            try:
                data = src.recv(65536)
            except OSError:
                return
            if not data:
                return
            try:
                dst.sendall(data)
            except OSError:
                return
