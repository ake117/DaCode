# Where DaCode Gets Its Coding & Security Knowledge

DaCode does **not** ship a built-in coding knowledge base, vulnerability database (such as OWASP or CVE feeds), or static application security testing (SAST) scanner. By design, the rig stays **domain-agnostic** so it can drive any repository and language.

Instead, all coding, security, and cybersecurity capabilities come from **four distinct sources**, plus clear extension points when a project needs stronger security guarantees.

---

## 1. Pluggable LLMs and Coding Executors (Primary Knowledge Source)

Domain knowledge — programming languages, architecture, secure coding practices, and vulnerability patterns (e.g., injection, authentication flaws, input validation, memory safety) — comes from the external models and agents configured for the run:

| Role | Code | Responsibility |
|---|---|---|
| **Optimizer / Judge LLM** | `dacode/llm/providers.py` | Proposes harness variants, triages failed rounds, and selects among gate-passing candidates via configured OpenAI-compatible providers (`openrouter`, `anthropic`, `openai`, `gemini`, `deepseek`, `groq`, `mistral`, `xai`, `zai`, or `local`). |
| **Executor Agent** | `dacode/executor/pi.py`, `dacode/executor/agy.py`, `dacode/executor/script.py` | Inspects the repository and writes/edits code inside an isolated trial worktree. |

External security audits of DaCode itself (documented in [SECURITY.md](../SECURITY.md)) follow the same pattern: running an external model/agent audit and locking the findings into regression tests and guardrails.

---

## 2. Accumulated Memory & Lessons (`<vault>`)

Across runs, DaCode accumulates empirically verified engineering and security-review patterns in two separated memory stores (see [shared-lessons.md](shared-lessons.md) and [ARCHITECTURE.md](../ARCHITECTURE.md)):

* **Policy Memory (`VaultMemory`, `dacode/memory/__init__.py`):**
  * Automatically ingests **passing** lessons into `<vault>/Projects/<repo>/Lessons/*.md`.
  * Retrieves both project-scoped lessons and operator-curated rig-wide lessons from `<vault>/shared/Lessons/*.md` (using hybrid semantic + keyword search) and injects them into the executor's prompt (`variant.memory_snippets`).
  * Examples include defensive input-validation guards, boundary checks, and write-fence rules promoted from past runs.
* **Optimizer Memory (`SIMStore`, `dacode/memory/sim.py`):**
  * Records structured **pass and fail** trial history (`root_cause`, `rationale`, `predicted_outcome`, `observed_outcome`) in `<vault>/Projects/<repo>/sim.json`.
  * Consumed only by the Harness² proposer and selector (never injected into the executor prompt) so future rounds avoid failed strategies — for example, switching from a generic coding persona to an explicit security-auditor checklist when auditing code.

---

## 3. Target Repository Contracts & Test Gates

DaCode follows one core rule: **the gate decides, nothing else does.** Project-specific coding standards and security requirements are enforced through the repository itself:

* **Test Suite & Gate Command (`.dacode.md` or `--test-command`):** Any security regression test, linter, or vulnerability scanner included in the gate command becomes a hard requirement for a trial to pass.
* **Repository Instructions (`AGENTS.md`, `.dacode.md`):** Project-level conventions, threat assumptions, and boundaries are read by the executor as repository context.

---

## 4. Built-in Rig Discipline & Security Guardrails

What *is* hardcoded inside DaCode is not general cybersecurity knowledge, but **coding discipline** and **rig self-defense** (treating every model-written trial and untrusted repository as potentially hostile):

### Coding & Test Discipline
* **Minimal-diff engineering prompt:** `DEFAULT_SYSTEM_PROMPT` (`dacode/harness/optimizer.py`) enforces minimal, scoped changes, explicit assumptions, and strict non-modification of tests.
* **Static test-quality AST checks:** `dacode/discipline/checks.py` flags assertion-free tests, tautologies, and weak assertions in Python test suites.
* **Diff-breadth soft gate:** `PstackCritic` warns (`broad_diff`) when a trial modifies more non-test files than `broad_diff_limit`, nudging selection toward surgical changes.

### Rig Security & Isolation ([SECURITY.md](../SECURITY.md))
* **Process & Filesystem Sandbox (`dacode/sandbox/bwrap.py`):** Bubblewrap isolation (`--isolate bwrap`) with a read-only host filesystem, empty `$HOME` tmpfs, read-only `<workspace>/.git`, and masked host credentials (`~/.ssh`, `~/.pi/agent/auth.json`, `~/.gemini` auth/MCP configs, personal vaults).
* **Network Egress Control (`dacode/sandbox/egress.py`):** The test gate runs with networking disabled (`net:off`), and trials requiring network access can be restricted to explicit domains via `--isolate-network=allowlist:<file>` (host-side HTTP/CONNECT proxy + DNS allowlist).
* **Secret Redaction (`dacode/redact.py`):** Strips API keys, tokens, PEM keys, JWTs, and sensitive environment values before writing runlogs, SQLite state, vault lessons, or failure digests.
* **Anti-Tampering Gate (`dacode/discipline/critic.py`):** Pre-trial SHA-256 contract hashing of test files, gate infrastructure (`conftest.py`, `pyproject.toml`, etc.), and `.git` pointer/config state; external `--junitxml` report verification; and baseline test-count/skip guards.
* **Cross-Repo Prompt-Injection Boundary (`dacode/memory/__init__.py`):** Automated runs can only write lessons to `<vault>/Projects/<repo>/Lessons/` and are blocked from writing to `<vault>/shared/Lessons/`, preventing an untrusted repo from poisoning prompts for other projects.

---

## Strengthening Security & Cybersecurity Coverage

Because DaCode delegates domain checks to the gate and domain knowledge to the model and vault, you can harden security coverage in three complementary ways:

1. **Add security checks to the project's test gate:** Include security regression tests or automated tools (e.g., `bandit`, `semgrep`, `ruff`, `pip-audit`, or language-specific SAST/dependency checks) in `<repo>/.dacode.md` or `--test-command`.
2. **Curate reusable security lessons in `<vault>/shared/Lessons/`:** Distill recurring secure-coding checklists (e.g., input validation, path traversal, shell-quoting, auth boundary rules) into shared lessons and run `dacode --vault <vault> memory index`.
3. **Use stronger models or multi-model fleets:** Run security-sensitive tasks with `--model` or `--fleet` across distinct model families so a single model's blind spots do not go unchecked.
