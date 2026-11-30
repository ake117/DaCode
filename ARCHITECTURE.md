# DaCode Architecture

This document maps the blueprint *Ultimate Autonomous Engineering Rig* and its
subsequent research additions (**Google Harness²**, arXiv:2610.14224, and
**Self-Improvement Memory / CRSI**, arXiv:2611.18856) onto the shipped code in
this repository.

## Blueprint → code map

| Layer / Component | Code | Role |
|---|---|---|
| **1a. Policy Vault Memory** | `dacode/memory/__init__.py` — `VaultMemory`, `MemoryHit`, `Lesson`; `dacode/memory/vectors.py` — `VectorStore`; `dacode/memory/embedder.py` — `Embedder` | Per-project (`Projects/<repo>/Lessons`) + rig-wide (`shared/Lessons`) lesson retrieval (60/40 semantic + keyword TF) and post-run lesson ingestion |
| **1b. Optimizer Memory (SIM & CRSI)** | `dacode/memory/sim.py` — `SIMStore`, `SIMEdit` | Structured pass **and** fail harness-edit history (`root_cause`, `rationale`, `predicted_outcome`, `observed_outcome`, `provenance`) for `propose()` and `compose()` |
| **2. Google Harness² Optimizer** | `dacode/harness/optimizer.py` — `HarnessOptimizer`; `dacode/harness/models.py` — `HarnessVariant`, `ProbeResult`, `HarnessResult` | Propose → Probe → Compose recursion with failure-digest feedback, fleet rotation, model escalation, and SIM integration |
| **3. Executor** | `dacode/executor/pi.py` — `PiExecutor`; `dacode/executor/agy.py` — `AgyExecutor`; `dacode/executor/script.py` — `ScriptExecutor`; `dacode/executor/base.py` | Applies a variant inside its trial worktree (`pi`, `agy`, or a script/test double) |
| **4. pstack Discipline & Critic Gate** | `dacode/discipline/critic.py` — `PstackCritic`, `CritiqueReport`; `dacode/discipline/checks.py` — `Finding`, `check_python_test` | Pre-trial SHA-256 contract & `.git` digest, AST test-quality scan, real test execution, JUnit `<testcase>` cross-check, and `broad_diff` soft gate |
| **5a. Git Worktree Sandbox** | `dacode/sandbox/__init__.py` — `GitSandbox`, `SandboxError` | Isolated `git worktree` per trial (`<task>-<nonce>-rN-idx-vM`), pointer verification, checkpoint, rollback, and loser cleanup |
| **5b. Process & Network Isolation** | `dacode/sandbox/bwrap.py` — `IsolationPolicy`, `wrap_command`, `allowed_env`, `interpreter_binds`; `dacode/sandbox/egress.py` — `EgressProxy`, `parse_network_allowlist` | Bubblewrap namespace sandbox (read-only host, empty `$HOME` tmpfs, read-only `<workspace>/.git`, masked secrets, networkless gate) + optional host-side HTTP/CONNECT & DNS allow-list egress proxy (`--isolate-network=allowlist:<file>`) |
| **+ Optional Jev Judge** | `dacode/judgment.py` — `JevJudge`; `dacode/jeval.py` | TypeSafe System One decision model (`--judge jev`) for selecting among gate-passing variants and triaging failed rounds |
| **Orchestrator & Ledger** | `dacode/orchestrator.py` — `DaCodeRig`; `dacode/runlog.py`; `dacode/state.py`; `dacode/retro.py`; `dacode/watch.py` | Lifecycle wiring, redacted JSONL runlog, SQLite + FTS5 trigram mirror (`memory.db`), retrospective analysis, and live TUI dashboard |
| **External Interfaces** | `dacode/cli.py`; `dacode/mcp/server.py` — `MemoryServer`; `dacode/kanban.py` — `HermesKanban` | CLI entry point, stdio JSON-RPC MCP memory server (`dacode mcp`, 5 tools), and Hermes Kanban card worker (`dacode kanban work`) |

---

## Workflow lifecycle

### 1. Initialization & Context — Layer 1

1. **Policy Memory (`VaultMemory`):** `DaCodeRig.run_task` calls
   `VaultMemory.retrieve(task, limit=5)`, reading `Projects/<repo>/Lessons/`
   plus `shared/Lessons/` (see [docs/shared-lessons.md](docs/shared-lessons.md)).
   Each redacted hit contributes `"<title>: <snippet>"` to
   `HarnessVariant.memory_snippets` on the seeded base variant.
2. **Optimizer Memory (`SIMStore`):** `DaCodeRig` loads
   `<vault>/Projects/<repo>/sim.json` (or `--sim <path>`) and passes it to
   `HarnessOptimizer`. Unlike `memory_snippets`, SIM is never shown to the
   executor; it is rendered as a bounded block (`SIMStore.render(max_chars=4000)`)
   for the proposer and selector.
3. **Baseline Measurement:** `PstackCritic.measure_baseline(repo)` runs the suite
   against a read-only sandbox of the untouched repository to establish
   `(tests_total, tests_skipped)` before any trial runs.

### 2. Experimentation Loop — Layers 2, 3 & 5

`HarnessOptimizer.run` iterates up to `budget` rounds. Each round:

* **Propose (`propose`):** Asks the LLM for `n` genuinely different harness
  variants as JSON, conditioning on `SIMStore.render()` and, on round 2+, the
  redacted `_failure_digest()` from the previous round. Each variant records its
  pre-probe `root_cause`, `rationale`, and `predicted_outcome`. If `--fleet` is
  set, variants rotate across distinct model families.
* **Probe (`probe_round` / `probe`):** Worktree creation is serialised under
  `_sandbox_lock`, while executor trials run in parallel up to `--parallel N`:
  * `GitSandbox.create(trial_id)` creates a fresh `git worktree` on branch
    `dacode/trial/<slug>-<nonce>-rN-idx-vM`.
  * `PstackCritic.snapshot_contract(workspace)` hashes every test file,
    fixture/helper under dedicated test directories, gate infrastructure file
    (`conftest.py`, `pyproject.toml`, `.gitattributes`, shadowing modules, …),
    and `.git` pointer/config state (`_git_contract_digest`).
  * `executor.run(variant, workspace)` runs inside `bwrap` (with `<workspace>/.git`
    mounted read-only, `$HOME` hidden by tmpfs, secrets masked, and egress
    either off, open, or routed through `EgressProxy` when
    `--isolate-network=allowlist:<file>` is set).
  * `critic.review_workspace(workspace, baseline=..., contract=...)` gates the
    result inside a separate networkless `bwrap` sandbox (`gate_isolation`).
  * On a green verdict, `GitSandbox.checkpoint(trial_id, msg)` verifies the
    worktree `.git` pointer and commits inside the trial worktree.
* **SIM Recording:** After each round, *every* probed variant (passing and
  failing) is recorded into `SIMStore` with its `observed_outcome`, gate errors,
  and provenance (`repo`, `model`, `round`, `task`).

### 3. Discipline & Critique — Layer 4

`PstackCritic.review_workspace` enforces five independent checks:

1. **Pre-trial contract & git integrity (`_check_contract` / `_unsafe_git_workspace`):**
   Any modified, deleted, renamed, or newly added test file (`test_*.py`,
   `*_test.py`, or any file under dedicated test directories) raises
   `tests_modified`. Touching gate infrastructure (`conftest*.py`,
   `pyproject.toml`, `.gitattributes`, `.pth`, compiled `.so`/`.pyd` shadows of
   `pytest`/`pluggy`/`iniconfig`/`packaging`/`tomllib`/`unittest`, or
   `*.dist-info/entry_points.txt`) or tampering with `<workspace>/.git` raises
   `tests_infra_modified`.
2. **Static AST scan (`_scan_tests`):** Walks `test_*.py` and `*_test.py` files
   to flag assertion-free tests, tautologies, weak truthiness (`assert x`),
   constant assertions (`assert True`), and weak unittest assertions.
3. **Hermetic test execution (`_run_tests` / `_run_once`):** Runs the suite
   under `gate_isolation` (`net:off`, scrubbed `_gate_env()`,
   `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`). For pytest suites, attaches `--junitxml`
   outside the workspace (directly or via `PYTEST_ADDOPTS` for `bash -c`
   commands) and parses the report on the host with `O_NOFOLLOW` + `stat.S_ISREG`,
   reconciling `<testcase>` elements against declared attributes and stdout
   (`counts_disagree`, `counts_unavailable`, `counts_from_stdout`).
4. **Baseline guards:** Fails with `tests_lost` if total tests drop below
   baseline, or `tests_skipped` if skipped tests rise above baseline.
5. **Diff breadth soft gate (`_check_broad_diff`):** Emits a `broad_diff`
   *warning* (never an error) if more than `broad_diff_limit` (default 10)
   non-test files changed, nudging `compose()` toward surgical diffs.

### 4. Compose, Triage & Memory Ingestion — Layers 1 & 2

* **Compose (`compose`):** Ranks variants by `_variant_score(result)`. Only
  gate-passing variants may win (`not critique_passed` caps score at `0.999`).
  When multiple variants pass, `JevJudge` (`--judge jev`) or the LLM selector
  picks the cleanest winner with `SIMStore` context; deterministic score order
  is the fallback.
* **Triage (`_triage_failed_round`):** When a round fails and budget remains,
  the judge can retry, propose fresh variants, escalate up `--escalate-models`
  (or an untried `--fleet` family), or halt with `needs_human_review`.
* **Policy Lesson Ingestion:** When the run passes, `DaCodeRig._build_lesson`
  writes a redacted `type: lesson` note to `<vault>/Projects/<repo>/Lessons/`
  and auto-indexes it into `VectorStore` (`embeddings.db`). Generalizable
  lessons can then be promoted to `<vault>/shared/Lessons/` (see
  [docs/shared-lessons.md](docs/shared-lessons.md)).

---

## Two-level recursion + SIM

1. **Task-level recursion (`HarnessOptimizer.run`):** Propose → Probe → Compose
   across rounds within `budget`, guided by `_failure_digest()` and `SIMStore`.
2. **Harnessing-level recursion (`VaultMemory` + `SIMStore`):**
   - `SIMStore` persists structured optimizer edit outcomes (`sim.json`,
     pass + fail) for future `propose()` and `compose()` calls across runs,
     models, and repositories (`--sim`).
   - `VaultMemory` persists winning policy lessons (`Projects/<repo>/Lessons/*.md`
     and `shared/Lessons/*.md`) to seed future executor prompts.

---

## Module dependency graph

```text
cli ──► orchestrator ──► memory ──► {vectors, embedder, sim, backends/{local, hermes}}
  │          │
  │          ├──► harness ──► {sandbox/{GitSandbox, bwrap, egress}, executor/{pi, agy, script}, discipline/{critic, checks}, judgment, llm}
  │          └──► redact, runlog ──► state (SQLite + FTS5)
  ├──► mcp/server ──► {memory, state, retro}
  ├──► kanban ──► orchestrator
  └──► watch, retro, jeval
```

No third-party runtime dependencies — everything is Python stdlib + subprocesses (`git`, `bwrap`, `pi` / `agy`, `pytest`).
