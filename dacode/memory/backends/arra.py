"""Arra Oracle adapter — query a remote Monju instance over HTTP.

Monju is an Arra Oracle v3 server. It can mine a vault as its own ``project``
and answer ``GET /api/v1/search`` with FTS5 hits. This adapter is *opt-in*
(``DACODE_SEMANTIC_BACKEND=arra``); ``AUTO_ORDER`` stays ``("local", "hermes")``
so DaCode's own memory remains the default.

Operator-only settings — read from the process environment, never from
``<repo>/.env`` (the loader drops non-allow-listed names, and this module does
not call it):

* ``DACODE_ARRA_URL``     — base URL, e.g. ``http://127.0.0.1:47778``
                            (typically an SSH tunnel to the VPS)
* ``DACODE_ARRA_TENANT``  — the oracle ``project`` this vault was mined as
                            (e.g. ``dacode-vault``). Always sent as
                            ``project=<tenant>`` and enforced on the response:
                            a hit whose ``source_file`` is not
                            ``mine/<tenant>/…`` is discarded, so a personal
                            vault sharing the server is never mixed in.
* ``DACODE_ARRA_TOKEN``   — optional bearer token
* ``DACODE_ARRA_TIMEOUT`` — seconds (default 3)

Fail-open: a missing config, a dead tunnel, a timeout, or a malformed body all
mean "no hits" and the keyword pass continues. The query and every returned
snippet cross ``dacode.redact.redact``.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from dacode.memory.backends import SemanticHit
from dacode.redact import redact

__all__ = ["DEFAULT_TIMEOUT", "ArraOracleBackend"]

DEFAULT_TIMEOUT = 3.0
_SOURCE_ROOT = "mine"
_EXCERPT_WIDTH = 300


def _title_of(content: str, rel_path: str) -> str:
    for line in (content or "").splitlines()[:12]:
        stripped = line.strip()
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()
            if heading:
                return heading
    return Path(rel_path).stem


def _excerpt_of(content: str) -> str:
    return " ".join((content or "").split())[:_EXCERPT_WIDTH]


class ArraOracleBackend:
    """Semantic retrieval from an Arra Oracle v3 (Monju) HTTP API."""

    name = "arra"

    def __init__(
        self,
        vault: str | Path | None = None,
        *,
        url: str | None = None,
        tenant: str | None = None,
        token: str | None = None,
        timeout: float | None = None,
        opener=None,
    ) -> None:
        self.vault = Path(vault).expanduser().resolve() if vault else None
        self.url = (
            (url if url is not None else os.environ.get("DACODE_ARRA_URL", ""))
            .strip()
            .rstrip("/")
        )
        self.tenant = (
            tenant if tenant is not None else os.environ.get("DACODE_ARRA_TENANT", "")
        ).strip()
        raw_token = (
            token if token is not None else os.environ.get("DACODE_ARRA_TOKEN", "")
        )
        self._token = raw_token.strip()
        raw_timeout = (
            timeout
            if timeout is not None
            else os.environ.get("DACODE_ARRA_TIMEOUT", str(DEFAULT_TIMEOUT))
        )
        try:
            self.timeout = float(raw_timeout)
        except (TypeError, ValueError):
            self.timeout = DEFAULT_TIMEOUT
        if self.timeout <= 0:
            self.timeout = DEFAULT_TIMEOUT
        self._opener = opener or self._http_get

    @property
    def detail(self) -> str:
        if not self.url:
            return "url unset"
        if not self.tenant:
            return f"url={redact(self.url)} tenant unset"
        return f"url={redact(self.url)} project={self.tenant}"

    def available(self) -> bool:
        return bool(self.url and self.tenant)

    def _http_get(self, url: str, headers: dict[str, str], timeout: float) -> str:
        request = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", errors="replace")

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def search(self, query: str, top: int = 8) -> list[SemanticHit]:
        if not query or not query.strip() or not self.available():
            return []
        params = urllib.parse.urlencode(
            {
                "q": redact(query.strip()),
                "mode": "fts",
                "limit": max(1, int(top)),
                "project": self.tenant,
            }
        )
        url = f"{self.url}/api/v1/search?{params}"
        try:
            raw = self._opener(url, self._headers(), self.timeout)
            payload = json.loads(raw or "{}")
        except (OSError, ValueError, urllib.error.URLError) as exc:
            print(f"[arra] unavailable: {redact(str(exc))}", file=sys.stderr)
            return []
        if not isinstance(payload, dict) or not payload.get("success"):
            return []
        data = payload.get("data")
        items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return []

        prefix = f"{_SOURCE_ROOT}/{self.tenant}/"
        best: dict[str, SemanticHit] = {}
        for item in items:
            if not isinstance(item, dict) or item.get("superseded"):
                continue
            source_file = str(item.get("source_file") or "")
            if not source_file.startswith(prefix):
                continue  # another trust domain on the same server
            rel_path = source_file[len(prefix) :]
            if not rel_path or rel_path.startswith("/") or ".." in Path(rel_path).parts:
                continue
            try:
                similarity = float(item.get("score") or 0.0)
            except (TypeError, ValueError):
                continue
            content = redact(str(item.get("content") or ""))
            hit = SemanticHit(
                rel_path=rel_path,
                title=_title_of(content, rel_path),
                similarity=similarity,
                excerpt=_excerpt_of(content),
            )
            current = best.get(rel_path)
            if current is None or hit.similarity > current.similarity:
                best[rel_path] = hit
        hits = sorted(best.values(), key=lambda hit: -hit.similarity)
        return hits[: max(1, int(top))]
