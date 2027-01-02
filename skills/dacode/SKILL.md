---
name: dacode
description: "Use when running, extending, or debugging the DaCode rig (the 5-layer autonomous engineering rig) — running a task through it, adding an executor or check, or diagnosing a trial that will not pass. Covers the CLI, the layer→module map, and the rules that keep the gate honest."
author: ake117
license: MIT
metadata:
  version: 2.8.1
  hermes:
    tags: [agents, engineering, harness2, pstack, sandbox, git-worktree, cli]
    related_skills: [pstack-principles, plan, subagent-driven-development, agent-dispatch, hermes-agent, orca-remote-access]
---

# DaCode — the autonomous engineering rig

**What it is.** A 5-layer coding-agent rig built from the blueprint *Ultimate
Autonomous Engineering Rig*: Pi (executor) + Google Harness²
(Propose–Probe–Compose) + pstack (adversarial critic) + an Obsidian vault
(memory) + an isolated git-worktree sandbox, in one CLI. A run proposes several
*harness* variants, probes each in its own worktree, gates them on real tests,
and writes the winning lesson back to the vault.

**Where.** The DaCode checkout (git repo, branch `main`). Runtime needs `git`,
`pi` on PATH, and a provider key (OpenRouter, or z.ai via `GLM_API_KEY` — the
z.ai route below). `dacode` is on PATH via
`~/.local/bin/dacode`; `--repo` defaults to the current directory, so `cd` into
the target repo first. Releases: `v0.2.0` (gate integrity, ledger, parallel,
retro), `v0.3.0` (fleet diversity, MCP memory server), `v0.4.0` (bubblewrap
isolation), `v0.5.x` (audit cycle: JUnit-verified counts, commit-proof suite
hashing, masked credentials, redaction, gate-authoritative composition), `v0.6.x`
(the audit day: `dacode watch`, the z.ai provider route, two rounds of external
security audits merged with per-claim verification).

## What a trial is given (and what it is not)

Every variant is seeded with the vault lessons, the previous round's failure digest, a
**repo map** and a **contract checklist** (`harness/context.py`, wired in
`DaCodeRig.run_task`). The map names entry points, test files and the directories a change
usually lands in, bounded to 28 lines; the checklist names the tests the gate will run, per
file (Python via AST, PHP via regex), so the agent can audit itself before handing the
trial back. Both are advisory text only — the gate still owns the verdict, and a test pins
that the snippets never claim one. A map that walks with a cap on *entries kept* stops
inside the first large directory and never reaches `tests/` that sorts after it; bound the
walk by files *scanned* instead.

Deliberately **not** built, from the same wave of agent tooling: a second model ``reviewing''
the winner (it would be a verdict dressed as advice — rule 5 keeps semantics with the human),
a knowledge graph of the repo (an ordered list of 28 paths carries the useful part), and
context-pruning by compression (the digest is already bounded).

## Layer → module map

| Layer | Module | Responsibility |
|---|---|---|
| 1 Vault memory | `dacode/memory/{__init__,semantic}.py` | `VaultMemory.retrieve()` / `.ingest()`; keyword TF + optional semantic blend |
| 2 Harness² optimizer | `dacode/harness/optimizer.py` | `propose/probe/probe_round/compose/run`, fleet assignment, triage loop |
| 3 Executor | `dacode/executor/{pi,agy,script,base}.py` | `PiExecutor`, `AgyExecutor`, `ScriptExecutor`; `run(variant, workspace) -> ExecResult` |
| 4 pstack critic | `dacode/discipline/{critic,checks}.py` | AST scan of tests + real `pytest` gate + baseline/integrity guards |
| 5 Git sandbox | `dacode/sandbox/{__init__,bwrap}.py` | `GitSandbox.create/checkpoint/rollback/remove/list`; `bwrap.py` = isolation policy (`wrap_command`, `allowed_env`, `interpreter_binds`) |
| — Wiring | `dacode/orchestrator.py` | `DaCodeRig` (lifecycle, baseline measurement, lesson ingest) |
| — CLI | `dacode/cli.py` | `run`, `watch` (live read-only monitor), `memory`, `sandbox`, `judge-eval`, `retro`, `state`, `mcp`, `layers` |
| — Run log / eval | `dacode/runlog.py`, `dacode/jeval.py` | JSONL recorder; `judge-eval` scores judge agreement |
| — Trial context | `dacode/harness/context.py` | `repo_map()` + `contract_checklist()` → advisory snippets on every variant |
| — State store | `dacode/state.py` | runlog → SQLite `memory.db` (FTS5 trigram); `state stats/search/failures/rebuild` |
| — Retro | `dacode/retro.py` | runlog → pass rate, rounds, per-model results, concrete advice |
| — MCP | `dacode/mcp/server.py` | 5 tools over stdio JSON-RPC (memory, history, failures, stats, retro) |
| — Judge (optional) | `dacode/judgment.py` | Jev bounded pick for `compose`/triage — `--judge jev` |
| — dotenv | `dacode/env.py` | `.env` loader (stdlib only) |

## Prerequisites: Pi is a separate install

`pip install -e` installs DaCode only. The `pi` executor is a Node program
(`@earendil-works/pi-coding-agent`, bin `pi`, Node >= 22.19) and the rig shells out to
it — no `pi` on `PATH` gives exit 127 with no explanation.

```bash
curl -fsSL https://pi.dev/install.sh | sh    # or npm i -g --ignore-scripts @earendil-works/pi-coding-agent
pi --version && pi auth check --provider openrouter
pi --print --mode text -- "Reply with exactly: PI_OK"
```

**z.ai GLM route (verified e2e):** `--llm zai --executor-provider zai --model
glm-5.3-flash` — the `zai` LLM preset defaults to z.ai's standard pay-per-token
API and takes `GLM_API_KEY` from the *target repository's* `.env` (the CLI loads
that, not DaCode's own). **A provider endpoint licensed to specific packages or
subscription plans never ships as a committed default** — it invites use outside
the licence's terms in a public repo. The GLM Coding-Plan endpoint
(`/api/coding/paas/v4`) therefore rides an env override only (`ZAI_BASE_URL` in
the target repo's `.env`), the default is pinned by a regression test, and after
cutting the URL from the code, verify the public tree with a raw-URL fetch (200
without the endpoint) — the local file passing CI proves nothing about what
GitHub serves. This applies to every plan- or region-licensed base URL, not just
z.ai. Five breaks the first real run exposed: symlinked launcher under the home
tmpfs (resolve the binary), pi 1.4 rejecting `--opt=value` prompts (space form plus
a leading newline for dash-leading prompts), pi 1.4 lock files on a read-only
`~/.pi` (mount it writable; auth.json stays masked via an empty-file bind — a
/dev/null bind denies reads outright), `/etc/resolv.conf` symlink into the /run
tmpfs killing DNS (bind the real resolve dir when network is on), and `--junitxml`
appended after `bash -c` never reaching pytest (put it inside the script).
Bytecode caches (`__pycache__`, `.pytest_cache`) are carved out of contract and
fallback integrity checks — they appear the moment any pytest runs.

Live monitoring: `dacode watch` — a read-only tail of the runlog (in-progress run,
probes, findings, pass history). `q` quits, `--once` renders a single frame. It never
writes anything and never judges — the gate owns verdicts, the watch is a window.

**agy — Antigravity CLI executor (`--executor agy`, verified shape in
tests/test_agy_executor.py).** agy has no `--system-prompt` flag: the variant's
system prompt rides at the top of the `-p` prompt body, then an explicit
"never present a plan for approval" guard, then the task text. Three agy
behaviours wreck a trial unless pinned: `--mode plan` stops at an approval
gate and writes nothing (trials run with `--dangerously-skip-permissions`
and the default mode); in print mode a prompt shaped like a slash command is
expanded as one (`--disable-slash-commands`); a prompt starting with `-` can
be read as a flag (same leading-newline guard as Pi). Sandbox policy mirrors Pi's shape — binary + Node runtime read-only, the
agent's state dir mounted writable for the trial, binary/node directories
re-bound read-only after the writable home mount — but agy's policy adds four
things Pi does not need, each proven by an e2e trial, not unit tests:
`HOME` and `XDG_RUNTIME_DIR` must ride `env_allow` (bwrap `--clearenv` plus
`BASE_ENV` drops both; agy is a Go binary that refuses to start without the
first and finds its D-Bus bus with the second); the D-Bus session bus socket
(`/run/user/$UID/bus`) is bound via `protected_paths` because agy's token lives
in the user keyring and the tmpfs `/run` hides the socket (gate: the writable
bind loop only takes directories and silently skips files — sockets go through
`protected_paths`, whose bind accepts any existing target); the real login
state is `~/.config/antigravity/credential-user-scope` (+ `plugin-secrets.json`),
**not** `~/.gemini` — bound read-only after the writable mount; and
`DACODE_AGY_AUTH` defaults to **bind** because agy has no env-key path (Pi's
mask-and-env-key trick kills every agy trial). `DACODE_AGY_DBUS=off` refuses
the bus at the cost of agy never authenticating. `variant.model` passthrough
makes `--fleet` work across agy models (`agy models` lists the ids; the error
that names the catalogue means the auth fixed itself and the model id is
wrong). agy still needs `--isolate-network` to reach its model, same as Pi.
**An isolation change to an executor is proven by one real e2e trial inside
the sandbox before merge** — CI and the unit suite both passed the policy that
failed auth before the code ran; the defects surfaced only in a real run
(see `references/isolation.md`, "Debugging an executor sandbox").

Triage: `127` = Pi not on PATH; `ready` from auth check but `402` on `--print` =
provider credit exhausted — the catalog gives deepseek-v4.1-flash `maxTokens: 943718`,
so cap it in `~/.pi/agent/models.json` under `providers.openrouter.modelOverrides`
(`{"deepseek/deepseek-v4.1-flash": {"maxTokens": 8192}}` — must sit under the provider
key; a top-level `modelOverrides` is silently ignored); `401` = bad key; `429 code 1310 "Weekly/Monthly Limit Exhausted"` = the plan is spent until its reset date — smoke through another provider instead of debugging the adapter. **Before recommending a Pi update, read the release Breaking Changes for the range and verify afterwards** — the npm package is `@earendil-works/pi-coding-agent` (plain `pi` is an unrelated package) and the managed install keeps the truth in `~/.pi/agent/install/current-version`; the full ladder is in `references/harness-notes.md`, "Upgrading Pi". `No module named X` from a sandboxed suite where X is a pip
`--user` package = the home is hidden by design; the gate emits
`hidden_home_packages` naming the cause — point `--test-command` at a
workspace-local venv or a system-installed runner, the home never opens.
`PI_OK` yet
the run fails = the gate, not Pi. `--executor script` runs the
whole gate with no Pi at all. Under bwrap the auth file is masked, so the provider key
must arrive through the environment, together with `--isolate-network`.

## Run a task

```bash
cd <repo you want to change>
dacode layers                        # health of all five layers

# full rig — Pi executor, DeepSeek v4.1 Flash, 2 variants in 1 round
dacode run "<task>" --llm openrouter --model deepseek/deepseek-v4.1-flash \
  --executor pi --budget 1 --variants 2

# deterministic (no LLM/Pi) — demos and CI
dacode run "<task>" --llm stub --executor script --script-command '<cmd that fixes the repo>'
```

Canonical gate for this repo (each application repo carries its own
`.dacode.md` with the same shape):

```bash
dacode run "<task>" \
  --test-command "$HOME/<repo>/.venv/bin/python -m pytest -q" \
  --test-glob "test_*.py" \
  --llm openrouter --model deepseek/deepseek-v4.1-flash \
  --executor pi --budget 2 --variants 2
```

Exit code 0 when the winning variant passed, 1 otherwise. Trial worktrees live
in `<repo>/../.dacode/worktrees/<task-slug>-<nonce>-rN-vM` — the per-run nonce is
what stops a second run of the same task from colliding with the winner the first
run kept. Losers are removed, the winner is kept so you can read the diff.
`--parallel 2` overlaps executors (worktree creation stays serialised);
`--variant-timeout` bounds one variant.

## The rules that keep the gate honest

1. **The gate owns pass/fail.** `exit_code == 0`, `failed == 0` and a non-zero
   count — and for a pytest command the count comes from the JUnit report the
   critic writes outside the workspace, not from stdout. Jev and triage pick
   *what to try next*; they never overrule the gate, and composition ranks only
   variants that passed it. That includes *resolving the chooser's answer*: when a
   judge or the compose LLM names a variant id, look it up in the gate-passing
   pool, never in the full `variants` list — a judge that names a failing id
   otherwise hands the run to the variant whose gate just failed.
2. **Write the contract as tests yourself, then hand the rig "make
   tests/<file>.py pass".** Prose specs dense with symbols get mangled by
   flash-tier models; against a committed test file the same task passes on the
   first round.   Say "do NOT modify the test file" — and the default executor prompt already
   states that prohibition (a prompt that invited test edits while the gate
   fails them is a guaranteed-fail loop; a test pins the prohibition, so a
   prompt change that reintroduces it fails CI). On a repo with no suite at all,
   build the harness and the first golden test by hand — the rig is not a
   scaffolder, and with no gate there is nothing for it to judge (see
   `references/project-playbook.md`, "Adopting the rig on an existing project").
   **Commit the contract BEFORE `dacode run`** — trial worktrees are git
   checkouts, so a just-written but uncommitted test file does not exist in the
   worktree and the gate reports `0/0` (a refusal, not a real failure). For a
   docs-only repo the gate still works: hand-write content-integrity golden
   tests, then verify the gate alone with
   `--llm stub --executor script --script-command true` (no LLM, no executor
   edits — the gate itself is the deliverable); pin that command in the repo's
   `.dacode.md`.
   The gate is a command, not a language: `--test-command "php tools/phpunit.phar
   -c phpunit.xml" --test-glob "*Test.php"` gates a PHP repo the way pytest gates
   Python, and `--test-glob` has to match the runner's naming or the static count
   A **unittest** suite counts too: the critic parses unittest's
   two-line stderr summary (`Ran N tests` + `OK`/`FAILED`) and the static baseline
   recognises `TestCase` methods — unittest has no JUnit output, so this is the one
   runner whose green verdict rests on its own printed summary. The exemption is
   **strict**: only a summary matching unittest's exact shape earns the
   `unittest_summary` provenance; any other stderr-printed count stays `stdout` and
   is refused like any self-graded run.
3. **A trial may not edit, delete, or skip tests — and the contract is wider
   than `test_*.py`.** `tests_modified`, `tests_infra_modified` (conftest,
   `pytest.ini`/`.pytest.ini`, `setup.cfg`/`setup.py`, `pyproject.toml`, packaging
   metadata, runner-shadowing packages), `tests_lost`, `tests_skipped`,
   `counts_disagree`, `counts_unavailable`. The suite is hashed before the executor
   runs, so a trial that commits its edit is caught too. A green gate on edited
   tests is a false PASS — it has happened (`approx(100.0)` → `approx(105.0)`,
   reported 107/107).
   Karpathy's surgical-change rule also rides as a **soft gate**: a trial
   changing more than `broad_diff_limit` (default 10) non-test, non-infra
   files earns a `broad_diff` *warning* — 0.05 off the variant's score, visible
   in every report and in compose ranking, but it can never fail a passing run
   on its own (the gate cannot read intent; some tasks legitimately span
   files). The same principles (state assumptions, no speculative abstraction,
   touch only what the task requires) are embedded in `DEFAULT_SYSTEM_PROMPT`,
   and a test pins each one — a prompt edit that drops a principle fails CI.
4. **Use an absolute interpreter path when the venv is gitignored.** Trial
   worktrees are checkouts: a relative `.venv/bin/python` runs 0 tests and every
   variant fails for a reason that has nothing to do with the code.
5. **Land the winner yourself.** The rig never applies the diff. Copy changed
   files out of the printed workspace, run the suite in the repo, commit, merge.
   Read the diff: a PASS proves only what the assertions check, not units or
   semantics.
6. **Run long tasks in the background** (`background=true, notify=true`). A
   foreground timeout kills the run mid-flight and leaves orphan trials;
   `dacode sandbox clean` before retrying.
7. **One failed round is not a verdict — and a uniform score across every variant is a
   spec defect, not a weak model.** Round N+1's proposal already carries a bounded
   failure digest (test counts, error findings, a gate-output tail) from the rejected
   round — trust it, and extend the digest rather than re-running blind. When every
   variant (and every model you swap
   in) lands on the same "N of M pass", stop re-running and diagnose: run the suite
   yourself in a scratch worktree, read the failing assertions, and write the reference
   implementation by hand. If the hand-written version reaches M of M, the spec was
   satisfiable and the task text was missing a rule — put that rule in the task, not
   more rounds. If it does not, the spec contradicts the codebase and the test is what
   needs fixing. A trial that reports no edits at all is an executor-auth problem, not a
   task problem; see `references/gate-integrity.md`.
8. **Read `dacode retro --days N` before a new batch**, and `dacode state
   failures --task <slug>` before retrying — the rig already recorded which
   approaches lost the gate.
9. **Give the rig a fleet when one model keeps losing** (`--fleet a,b`), and
   `--parallel 2` when variants are slow. Verify OpenRouter model IDs against the
   API instead of guessing a version suffix.
10. **DaCode stays domain-agnostic.** Applications (etf9, dashboards, scrapers)
    are separate repos that carry their own `.dacode.md`; no domain content,
    fixtures, or published numbers belong in this repo.
11. **DaCode owns its memory.** `local` (OpenAI-compatible embeddings + SQLite
    cosine) is the default; `hermes` is one adapter and `module:factory` lets
    anyone plug their own. Never make the rig depend on another agent.
12. **Verify a push by refs, not exit status** — `git push origin main` reports
    success *without pushing* when HEAD sits on another branch. Never commit
    behind a piped `pytest … | tail` either: the pipeline hides the exit code.
13. **Write docs with portable paths** (`<repo>`, `<vault>`, "the DaCode
    checkout"). Concrete machine paths go stale on the next host. The README
    carries a **"What DaCode is for (and what to expect)"** section: four use
    cases (test-covered feature work, fleets on a hard task, accumulating repo
    know-how, agent comparison) and four non-promises (not a security scanner,
    cannot read intent, the suite is ground truth, cost scales with rounds).
    Keep it true when the executor set or a limit changes — the honest limits
    are a feature, not marketing copy to trim.
14. **A public repo gets `AGENTS.md` and `.dacode.md`, never this skill's
    `.dacode.md` only with the user's explicit approval.** This file is bound to one machine and one agent's
    vocabulary. The repo carries a **snapshot** at `skills/dacode/` — edits flow
    from the skills repo into it, never the reverse; a drifted snapshot is a
    bug, not a fork. When copying vault notes into the repo (`docs/design/`,
    lessons), scrub personal names, machine names, absolute paths and
    vault-only wikilinks first, and attribute as `ake117` without nicknames —
    the user audits for personal/local info after every doc push.
    `AGENTS.md` carries
    the tool-agnostic half — gate ownership, contract-first tests, one module per
    run, conventions — and `.dacode.md` pins the gate command for that repo, but
    stays LOCAL (gitignored) whenever that command carries machine-specific paths
    (absolute interpreter, `$HOME/<repo>`): the user deletes it from public pushes,
    so never re-commit it silently.
    Editing `AGENTS.md` (any agent-instruction file) needs the user's explicit
    consent first: the write guard prompts and times out without a reply, and
    silence is not consent — ask, then wait; never route the edit through a
    shell heredoc instead.
15. **Sandbox trials when the code is untrusted** (`--isolate bwrap`): read-only
    host, empty home, private `/proc`, `/dev`, `/tmp`, `/run`, `/var/tmp`,
    workspace-only writes, network off unless the executor needs it, environment
    rebuilt from an allow-list. Credentials are masked with an **empty regular
    file**, never a `/dev/null` bind: a bind of the character device denies
    reads outright, which pi 1.4 treats as fatal instead of "no credential" —
    `<repo>/.env` and `~/.pi/agent/auth.json` read as empty inside the sandbox,
    so the agent authenticates from the environment (verify with a real run). The gate is sandboxed on its own
    network-free policy and fails closed (exit 125/126); `available()` probes
    namespaces because bwrap on `PATH` is not proof they work.
16. **Treat an audit finding as a claim until it reproduces.** Reproduce with the
    smallest case, fix it with a test that reproduces *the original failure*, then
    re-run the reproduction and quote the new output. Verify the regression test
    by stashing the fix: if it still passes without the fix, it never tested the
    bug. A finding that a file is "missing from the provided source" is usually
    the auditor failing to read its own context — check the file exists in the
    pack before acting on it. When a fix contradicts an
    existing test, decide whether the test encoded the bug (one asserted a judge
    may pick a gate-failing variant) — correct it deliberately, never to make the
    new code go green. Finally, scope the claim in `SECURITY.md` to what is
    actually enforced; a reviewer reads that table as fact. When the CLI fails
    but the pieces work, reproduce **in-process** (`DaCodeRig` with the real LLM
    and executor, `load_env` on the target repo's `.env`, monkeypatched mkdtemp
    and rmtree as spies) before reading code — the CLI wraps `--test-command`
    in `bash -c`, and flags appended to that argv land on bash, not the test
    runner; half the "the gate is broken" mysteries are path-of-arguments bugs
    that only the in-process/CLI split exposes. The same loop governs audit PRs: rebase
onto main before judging the diff (the hunks predate the fixes that landed since and
can silently revert them), and re-run the original reproduction against merged main
— see `references/external-audit.md`, "Audit agents file PRs". Audit PRs come
from forks: merge locally (`--no-ff`) and close with credit; a branch pushed
to the origin repo (not a fork) merges normally
(`gh pr merge --squash --delete-branch`). Either way re-run the
full suite to catch a new guard that silently reverts an intervening fix.

## Tests

```bash
cd <DaCode> && .venv/bin/python -m pytest -q -o addopts=
```

If the venv has lost its packages (`No module named pytest`), run the system pytest with the
repo on the path — `PYTHONPATH=. pytest -q -o addopts=` — rather than debugging the venv
first; the suite is 457 tests and must be green before a push.

`-o addopts=` is required (`pyproject.toml` sets `addopts = "-q"`; a second `-q`
suppresses the summary). When CI is green but the same commit fails locally,
suspect environment divergence before bugs: reproduce one failure and read what
path it tripped on. The recurring cause on this host is pytest's `tmp_path`
root — Hermes points `TMPDIR` at `~/.hermes/cache/scratch`, and `~/.hermes` is a
credential zone, so the HIGH-01 guard correctly refuses to bind fixture paths
that resolve into it. The fix is `pytest_configure` pinning `config.option.basetemp`
to `/tmp/...` directly — **never via `tempfile.gettempdir()`, which honours
`TMPDIR` and so cannot escape the very variable that causes the divergence.**
Tests that exercise the sandbox must be **hermetic
against the host interpreter** — and hermetic against the author's host values:
derive every host-specific path in a test from the environment (`Path("/run/user")
/ str(os.getuid()) / "bus"`, not `/run/user/1000/…`) — the author's uid is not the
CI runner's. **Run the full local suite before every push**, not just the file you
touched: a new test can carry a scoping/import bug that only fails in whole-suite
order, and two pushes have shipped a red commit that a single-file run had already
warned about. Config dicts built at **import time** (`PROVIDERS`, provider tables)
cache the environment at first import — an env-override test must `importlib.reload`
the module, and reload it a second time after `monkeypatch.delenv`, or the override
leaks into every test that imports the module later. Create test files with a
Python script, never a chained `cat >> a << EOF || cat >> b << EOF` — the second
heredoc binds to the first and the content lands in the wrong file. When such a
script inserts an import, place it **after** any `from __future__` line:
inserting above it raises `SyntaxError: from __future__ imports must occur at the
beginning of the file`, which the lint step will not catch. When CI is
green but the same commit fails locally,
suspect environment divergence before bugs: reproduce one failure and read what
path it tripped on. **Never invoke a system interpreter
(`/usr/bin/python3 -m pytest`) and assume it has the tool under test — such a
test passes on the author's host by package accident and fails on CI runners.
To test a missing-module path (diagnostics, sandbox hiding), run a plain
`bash -c "python3 -c \"import fakepkg\""` — the path needs a failing import,
not pytest. When a CI run fails but `gh run view --log` returns nothing, fetch
the failed job's log directly:
`gh api repos/OWNER/REPO/actions/jobs/$JOB/logs` (job id from
`gh run view RUN --json jobs`). Deleting failed runs is cosmetic — it never
touches code, tags, or releases. Harness/orchestrator tests use a deterministic
`FakeExecutor` + `StubLLM` but exercise real git worktrees and real pytest runs
inside the critic; `conftest.py` sets `DACODE_RUNLOG=off` and a temp
`DACODE_MEMORY_DB` so the suite stays hermetic and never reaches an embedder.

## Extending

- **New executor:** implement `run(variant, workspace) -> ExecResult`, wire it in
  `DaCodeRig._build_executor`. Honour `variant.model` if you call a model.
- **New check:** return a `Finding` from `dacode/discipline/checks.py`; the
  critic runs every test file through the AST visitor.
- **New memory backend:** module under `dacode/memory/backends/` with
  `available()` + `search(query, top=8)`; register in `backends/__init__.py`.
- **New MCP tool:** add a definition to `TOOLS` and a handler in
  `dacode/mcp/server.py`; handlers receive and return plain dicts.
- **Harder isolation:** wrap `executor.run` in bwrap/docker — the optimizer does
  not care.

## References

| File | Read it when |
|---|---|
| `references/gate-integrity.md` | a gate passes but you do not believe it; 0 tests; unit or semantic doubts |
| `references/project-playbook.md` | building a new project with the rig, sizing tasks, calibration, landing winners |
| `references/memory-and-embeddings.md` | memory backends, embedder config, indexing, lesson-note format, FTS search |
| `references/embedding-providers.md` | provider-specific embedder details (Gemini compat endpoint, dimensions) |
| `references/observability-and-fleet.md` | runlog/state/ledger, `retro`, parallel, timeout, fleet, escalation |
| `references/judgment.md` | `--judge jev`, triage actions, `judge-eval` |
| `references/mcp-server.md` | exposing the memory to Hermes/Pi/editors over MCP |
| `references/external-audit.md` | running an outside model via `agy` (ask user to choose `claude-opus-5-5-high` or `gemini-4-carbon-high` first); quota behaviour; how to brief it |
| `references/goldfish-review.md` | fresh-context design-doc audit (EGM ritual): 5 stages via agy, report layout, synthesizer triage |
| `templates/audit-brief.md` | copy-and-fill prompt for an outside review: section structure, severities, and the defensive wording that survives a content filter |
| `references/security-boundaries.md` | state permissions, redaction at output boundaries, integrity fallbacks, escape hatches, how to brief an outside auditor |
| `references/isolation.md` | sandboxing trials and the gate with bubblewrap; venv symlink trap; fail-closed behaviour |
| `references/harness-notes.md` | Pi headless check, variant-id counter, stub LLM kwargs, release tags |
| `references/orca-integration.md` | running DaCode under Orca ADE, worktree ownership, web pairing |

The design doc lives in the vault at
`Resources/AI Agents/Blueprint - Ultimate Autonomous Engineering Rig.md`, and
`ARCHITECTURE.md` in the repo maps blueprint elements → code.

## Lesson vault (one machine vault, per-project scoping)

The lesson vault is **separate from any personal Obsidian vault** (a vault
lesson is a cross-run influence channel: the winning system prompt is written
into the lesson, retrieved next run, and appended to the executor's prompt).
One dedicated machine vault. Auto-detection finds only the machine vault
(`~/Documents/dacode_vault`) — personal vault paths are deliberately never
probed, because an on-disk coincidence must not point the rig at private
notes. Otherwise pass it explicitly — `--vault` is a global
flag, before the subcommand:

    --vault ~/Documents/dacode_vault

Retrieval and ingestion are **scoped to the repository automatically** (scope
= the repo's name): a run reads `Projects/<repo>/Lessons` plus the vault-wide
`shared/Lessons` (rig-level lessons that apply everywhere), never another
project's line. Three guards, proven by simulation before implementation:
symlinks inside a scope's folder are never followed (`is_file()` would import
another project's lessons), semantic hits are filtered to the scope *after*
path resolution (`Projects/A/../B/...` cannot cross by normalising), and a
scoped ingest refuses folders outside its own project.

`DACODE_VAULT` is deliberately **not** allow-listable through a repository's
`.env` (a repo that could redirect the vault could plant its own lessons) —
the pointer stays with the operator, and a test pins that invariant. The same
gate covers every `DACODE_*` knob: embed settings in `.env` are **ignored**
(`memory backends` reports the embedder `off`), so `memory index` needs them
exported in the real shell — see `references/memory-and-embeddings.md`.
Syncing the machine vault is not a plain `git add -A`: deletions of lesson
notes are usually moves (a plugin-hosted `dacode mcp` server scopes ingest to
its own cwd; promotion moves a note to `shared/Lessons/`), so locate the new
path, commit the move as a move, then re-index to prune stale vectors. When a
new target repo's stack differs materially from an existing vault's, create a
new vault instead of reusing one; retrieval searches the whole vault, so a
folder boundary is not an isolation boundary. (Superseded Nov 2026: physical
one-vault-per-project was tried first and consolidated — folder scoping with
the guards above beats repo sprawl once lessons accrue.)

## EGM (google/elephant-goldfish-model) — studied Nov 2026, complements DaCode

EGM = upstream spec-driven design (the Elephant drafts with full context;
zero-context Goldfish reviewers grade against rubrics); DaCode = downstream
execution with a deterministic gate. The 5-stage fresh-context review is
**implemented and proven** — run it with `references/goldfish-review.md`
(reports land in `docs/design/reviews/<date>/`; the readiness stage is the
highest-yield one). Still borrowable:

- review-loop convergence rule: stop on 2 clean rounds, not zero findings;
  only contest or accepted-risk settles a finding (fits the external-audit
  PR protocol);
- weekly drift ritual: compare docs/design/ against the code (DaCode once
  shipped a release while pyproject still said 0.5.0 — drift already happened).

Hermes support is in EGM's *design* stage (`.hermes/plugin.yaml` is not on
main yet — check the repo before assuming installability).
