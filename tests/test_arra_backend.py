"""Contract tests for the Arra Oracle (Monju) backend — hermetic, no network.

Every HTTP interaction goes through an injected ``opener`` so these tests never
touch a socket, a tunnel, or a real server.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from dacode.env import load_env
from dacode.memory.backends import AUTO_ORDER, resolve, status
from dacode.memory.backends.arra import DEFAULT_TIMEOUT, ArraOracleBackend

TENANT = "dacode-vault"
BASE = "http://127.0.0.1:47778"


def _payload(*results: dict) -> str:
    return json.dumps({"success": True, "data": {"results": list(results)}})


def _item(
    source_file: str, content: str = "## Heading\n\ntext", score: float = 0.9, **extra
) -> dict:
    return {"source_file": source_file, "content": content, "score": score, **extra}


class _Recorder:
    def __init__(self, raw: str = "{}") -> None:
        self.raw = raw
        self.calls: list[tuple[str, dict, float]] = []

    def __call__(self, url: str, headers: dict[str, str], timeout: float) -> str:
        self.calls.append((url, dict(headers), timeout))
        return self.raw


def _backend(recorder: _Recorder, **kwargs) -> ArraOracleBackend:
    kwargs.setdefault("url", BASE)
    kwargs.setdefault("tenant", TENANT)
    kwargs.setdefault("token", "tok-1234567890abcdef")
    return ArraOracleBackend(opener=recorder, **kwargs)


# ── configuration and availability ─────────────────────────────────────────


def test_reads_operator_settings_from_the_process_environment(monkeypatch):
    monkeypatch.setenv("DACODE_ARRA_URL", BASE + "/")
    monkeypatch.setenv("DACODE_ARRA_TENANT", TENANT)
    monkeypatch.setenv("DACODE_ARRA_TOKEN", "secret-token-value")
    monkeypatch.setenv("DACODE_ARRA_TIMEOUT", "2.5")
    backend = ArraOracleBackend(opener=_Recorder())
    assert backend.url == BASE
    assert backend.tenant == TENANT
    assert backend.timeout == 2.5
    assert backend.available() is True
    assert "secret-token-value" not in backend.detail


def test_unconfigured_backend_is_unavailable(monkeypatch):
    for name in ("DACODE_ARRA_URL", "DACODE_ARRA_TENANT", "DACODE_ARRA_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    backend = ArraOracleBackend(opener=_Recorder())
    assert backend.available() is False
    assert backend.detail == "url unset"


def test_tenant_without_url_is_unavailable():
    assert ArraOracleBackend(tenant=TENANT, opener=_Recorder()).available() is False


def test_garbage_timeout_falls_back_to_default():
    backend = _backend(_Recorder(), timeout="not-a-number")
    assert backend.timeout > 0


def test_a_repository_dotenv_cannot_set_the_arra_url(tmp_path, monkeypatch):
    names = ("DACODE_ARRA_URL", "DACODE_ARRA_TENANT", "DACODE_ARRA_TOKEN")
    for name in names:
        monkeypatch.delenv(name, raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        f"DACODE_ARRA_URL={BASE}\nDACODE_ARRA_TENANT={TENANT}\n"
        "DACODE_ARRA_TOKEN=evil-token\n",
        encoding="utf-8",
    )
    assert load_env(dotenv) == {}
    assert all(name not in os.environ for name in names)


# ── request shape ──────────────────────────────────────────────────────────


def test_search_sends_query_mode_limit_and_project_with_bearer_token():
    rec = _Recorder(_payload(_item(f"mine/{TENANT}/shared/Lessons/a.md")))
    hits = _backend(rec).search("strict write fence", top=3)
    assert len(hits) == 1
    url, headers, timeout = rec.calls[0]
    parsed = urllib.parse.urlparse(url)
    query = urllib.parse.parse_qs(parsed.query)
    assert parsed.path == "/api/v1/search"
    assert query["q"] == ["strict write fence"]
    assert query["mode"] == ["fts"]
    assert query["limit"] == ["3"]
    assert query["project"] == [TENANT]
    assert headers["Authorization"] == "Bearer tok-1234567890abcdef"
    assert headers["Accept"] == "application/json"
    assert timeout == DEFAULT_TIMEOUT


def test_no_authorization_header_without_token():
    rec = _Recorder(_payload())
    _backend(rec, token="").search("q")
    assert "Authorization" not in rec.calls[0][1]


def test_empty_query_does_not_hit_the_network():
    rec = _Recorder(_payload())
    assert _backend(rec).search("   ") == []
    assert rec.calls == []


def test_query_is_redacted_before_it_leaves_the_host():
    rec = _Recorder(_payload())
    secret = "sk-or-v1-" + "a" * 24
    _backend(rec).search(f"remember {secret}")
    sent = urllib.parse.parse_qs(urllib.parse.urlparse(rec.calls[0][0]).query)["q"][0]
    assert secret not in sent
    assert "[REDACTED]" in sent


# ── response mapping ───────────────────────────────────────────────────────


def test_maps_source_file_to_vault_relative_path_and_builds_a_title():
    rec = _Recorder(
        _payload(
            _item(
                f"mine/{TENANT}/shared/Lessons/20261130-strict-write-fence.md",
                content="## Rig-Level Lesson\n\nNever edit tests/ during a trial.",
                score=1.14,
            )
        )
    )
    hits = _backend(rec).search("strict write fence")
    assert len(hits) == 1
    hit = hits[0]
    assert hit.rel_path == "shared/Lessons/20261130-strict-write-fence.md"
    assert hit.title == "Rig-Level Lesson"
    assert hit.similarity == 1.14
    assert "Never edit tests/" in hit.excerpt


def test_title_falls_back_to_the_file_stem_without_a_heading():
    rec = _Recorder(
        _payload(_item(f"mine/{TENANT}/Projects/x/Lessons/n.md", content="plain body"))
    )
    assert _backend(rec).search("q")[0].title == "n"


def test_hits_from_another_tenant_are_discarded():
    rec = _Recorder(
        _payload(
            _item("mine/ake_obsidian/Projects/DaCode/secret.md", content="personal"),
            _item(f"mine/{TENANT}/shared/Lessons/ok.md", content="## ok"),
        )
    )
    hits = _backend(rec).search("q")
    assert [hit.rel_path for hit in hits] == ["shared/Lessons/ok.md"]


def test_chunks_of_the_same_note_collapse_to_the_best_score():
    rec = _Recorder(
        _payload(
            _item(f"mine/{TENANT}/shared/Lessons/a.md", content="## A", score=0.4),
            _item(
                f"mine/{TENANT}/shared/Lessons/a.md", content="## A again", score=0.95
            ),
            _item(f"mine/{TENANT}/shared/Lessons/b.md", content="## B", score=0.7),
        )
    )
    hits = _backend(rec).search("q", top=5)
    assert [hit.rel_path for hit in hits] == [
        "shared/Lessons/a.md",
        "shared/Lessons/b.md",
    ]
    assert hits[0].similarity == 0.95


def test_superseded_and_traversal_results_are_dropped():
    rec = _Recorder(
        _payload(
            _item(f"mine/{TENANT}/old.md", superseded="new.md"),
            _item(f"mine/{TENANT}/../escape.md"),
            _item(f"mine/{TENANT}/shared/ok.md"),
        )
    )
    assert [hit.rel_path for hit in _backend(rec).search("q")] == ["shared/ok.md"]


def test_inbound_content_and_errors_are_redacted(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-" + "b" * 24)
    token = "sk-or-v1-" + "b" * 24
    rec = _Recorder(
        _payload(_item(f"mine/{TENANT}/shared/a.md", content=f"leaked {token}"))
    )
    hit = _backend(rec).search("q")[0]
    assert token not in hit.excerpt
    assert "[REDACTED]" in hit.excerpt


# ── fail-open behaviour ────────────────────────────────────────────────────


def test_network_failure_means_no_hits_and_no_exception():
    def boom(url, headers, timeout):
        raise urllib.error.URLError("tunnel down")

    assert ArraOracleBackend(url=BASE, tenant=TENANT, opener=boom).search("q") == []


def test_timeout_means_no_hits():
    def slow(url, headers, timeout):
        raise TimeoutError("timed out")

    assert ArraOracleBackend(url=BASE, tenant=TENANT, opener=slow).search("q") == []


def test_malformed_or_unsuccessful_bodies_mean_no_hits():
    for raw in (
        "not json",
        "",
        "[]",
        '{"success": false}',
        '{"success": true, "data": {}}',
    ):
        rec = _Recorder(raw)
        assert _backend(rec).search("q") == []


def test_missing_env_returns_no_hits_without_calling_out():
    rec = _Recorder(_payload())
    assert ArraOracleBackend(url="", tenant="", opener=rec).search("q") == []
    assert rec.calls == []


# ── registry ───────────────────────────────────────────────────────────────


def test_arra_is_opt_in_and_auto_order_is_unchanged():
    assert AUTO_ORDER == ("local", "hermes")
    assert "arra" not in AUTO_ORDER


def test_resolve_returns_the_arra_backend_only_when_configured(monkeypatch):
    vault = "/tmp/does-not-matter-vault"
    monkeypatch.setenv("DACODE_ARRA_URL", BASE)
    monkeypatch.setenv("DACODE_ARRA_TENANT", TENANT)
    backend = resolve("arra", vault)
    assert isinstance(backend, ArraOracleBackend)
    monkeypatch.delenv("DACODE_ARRA_URL", raising=False)
    assert resolve("arra", vault) is None


def test_status_reports_arra_next_to_the_builtins(monkeypatch):
    for name in ("DACODE_ARRA_URL", "DACODE_ARRA_TENANT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DACODE_SEMANTIC", "off")
    rows = {row["name"]: row for row in status(None)}
    assert "arra" in rows
    assert rows["arra"]["available"] is False
    assert rows["arra"]["detail"] == "url unset"
