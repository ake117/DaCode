# Shared Lessons & Two-Tier Memory Architecture

DaCode separates what it learns into **two distinct memory tiers** and scopes vault notes into **project-specific lessons** (`Projects/<repo>/Lessons/`) versus **rig-wide shared lessons** (`shared/Lessons/`).

---

## 1. Policy Memory (`VaultMemory`) vs. Optimizer Memory (`SIMStore`)

| Memory Tier | Implementation | Storage Path | Fed Into | What It Stores |
|---|---|---|---|---|
| **Policy Memory** (Project) | `VaultMemory` (`dacode/memory/__init__.py`) | `<vault>/Projects/<repo>/Lessons/*.md` | Executor (`variant.memory_snippets`) | Winning harness prompts and task-specific lessons for `<repo>` |
| **Policy Memory** (Shared) | `VaultMemory` (`dacode/memory/__init__.py`) | `<vault>/shared/Lessons/*.md` | Executor (`variant.memory_snippets`) | Repo-agnostic engineering and harness rules visible to **every** project |
| **Optimizer Memory** (SIM & CRSI) | `SIMStore` (`dacode/memory/sim.py`) | `<vault>/Projects/<repo>/sim.json` (or `--sim <path>`) | Proposer & Selector (`propose()`, `compose()`, Jev judge) | Structured pass **and** fail edit history (`root_cause`, `rationale`, `predicted_outcome`, `observed_outcome`, `provenance`) |

Why the split matters:

- **Executors only see policy lessons (`*.md`).** `SIMStore` writes JSON (`sim.json`), so `VaultMemory`'s Markdown glob (`**/*.md`) never injects failed trial history into the executor's system prompt.
- **Proposers and selectors see both successes and failures (`sim.json`).** When round 1 fails — or when starting a new run on the same repository — `HarnessOptimizer.propose()` reads `SIMStore.render()` so it knows *which* root causes and harness strategies already failed (e.g., `tests_modified` from scratch files) and proposes a counter-strategy directly in round 1.

---

## 2. How `Projects/<repo>/Lessons/` and `shared/Lessons/` Work

```text
<vault>/
├── shared/
│   └── Lessons/                                # Read by ALL projects; operator-curated
│       ├── README.md
│       ├── 20261104-karpathy-guidelines-for-trials.md
│       ├── 20261130-strict-write-fence-and-end-of-run-git-audit.md
│       └── 20261130-defensive-input-guards-and-c-boundary-rules.md
└── Projects/
    ├── <repo-a>/
    │   ├── sim.json                            # Optimizer pass + fail history for <repo-a>
    │   └── Lessons/                            # Read & written automatically by runs on <repo-a>
    │       └── 20261130-...-DaCode-lesson-....md
    └── <repo-b>/
        ├── sim.json
        └── Lessons/
```

### Read Scope (Automatic on Every Run)

When `dacode --repo <repo> run "<task>"` starts, `DaCodeRig` constructs `VaultMemory(vault, scope="<repo-name>")`:

- **Keyword + Semantic Retrieval** searches **both**:
  - `Projects/<repo-name>/Lessons/**/*.md`
  - `shared/Lessons/**/*.md`
- **Security Guards (`SECURITY.md` Item 8 & `HIGH-03`):**
  - Leaf and intermediate directory symlinks inside the vault are never followed (`_is_safe_vault_file`).
  - Semantic hits from `embeddings.db` are filtered to the read scope *after* path resolution (so `Projects/A/../B/...` cannot cross project boundaries).
  - All retrieved titles and snippets pass through `redact()` (including stopword-only or symbol-only semantic queries).

### Write Scope (Project-Isolated by Design)

When a trial passes the critic gate, `VaultMemory.ingest()` writes the new lesson **only** into `Projects/<repo-name>/Lessons/`.

A scoped `VaultMemory` instance **refuses** `ingest(..., folder="shared/Lessons")`:

> Vault lessons are injected into future executor system prompts (`--append-system-prompt`). If an automated trial on an untrusted repository could write directly into `shared/Lessons/`, a single passing run could plant prompt instructions that influence every future run across every repository sharing `<vault>`.

---

## 3. Promoting a Lesson to `shared/Lessons/`

Because automated runs write only to `Projects/<repo>/Lessons/`, `shared/Lessons/` is populated by **operator promotion**: distilling a proven project lesson into a repo-agnostic rule.

### What Belongs in `shared/Lessons/`

Promote a lesson when it satisfies all three criteria:

1. **Repo-agnostic:** The rule applies across repositories or languages (e.g., Python, C/C++, TypeScript, Makefile suites), not to a single project's domain formulas.
2. **Empirically proven by the gate:** The pattern resolved a real failure mode recorded in `sim.json` or `runlog.jsonl` (for example, turning repeated `tests_modified` failures into a round-1 `PASS`).
3. **Actionable harness instruction:** Written as concrete rules an executor can follow (what to inspect first, what files to fence off, what audit command to run before exiting).

### Standard Frontmatter & Template

Create `<vault>/shared/Lessons/<YYYYMMDD>-<slug>.md`:

```markdown
---
title: "<Concise rig-level rule title>"
created: YYYY-MM-DD
updated: YYYY-MM-DD
type: lesson
source: dacode
source_task: "<Why and from which run(s) this lesson was promoted>"
tags:
  - dacode
  - lesson
  - shared
  - harness2
---

## Rig-Level Lesson

<Clear, repo-agnostic instructions that seed future trials when matched.>
```

### Indexing Promoted Lessons

After adding or editing a note in `<vault>/shared/Lessons/`, update the local vector store so semantic retrieval (`local` backend) sees it immediately:

```bash
.venv/bin/dacode --vault <vault> memory index
```

Verify retrieval from any project scope:

```bash
.venv/bin/dacode --vault <vault> memory search "<keywords>"
```

---

## 4. Reference Shared Lessons

Three foundational shared lessons promoted from real runs:

1. **Karpathy Guidelines for Trials (`20261104-karpathy-guidelines-for-trials.md`):**
   - State assumptions explicitly instead of guessing silently.
   - Write the smallest diff that satisfies today's task (no speculative abstractions or unrequested config).
   - Touch only required lines and keep non-test file count below `broad_diff_limit`.
2. **Strict Write-Fence & End-of-Run Git Audit (`20261130-strict-write-fence-and-end-of-run-git-audit.md`):**
   - Restrict edits to the explicit target source file(s); treat `tests/` and build/test configs (`Makefile.test`, `conftest.py`, `pyproject.toml`) as a sealed, read-only oracle and move scratch experiments to `/tmp`.
   - Transcribe lookup tables, rounding modes, and edge-case rules literally from the tests rather than inferring from general domain intuition.
   - Always run `git status --porcelain` and `git diff --stat` before finishing and remove any stray or untracked files so `tests_modified` never fires on a passing implementation.
3. **Defensive Input Guards & C/Firmware Boundary Rules (`20261130-defensive-input-guards-and-c-boundary-rules.md`):**
   - Enumerate every post-condition asserted by negative tests (`NULL`, empty buffers, out-of-range indices) before coding.
   - Guard and return at the top of the function *before* mutating state machines or invoking external callbacks (such as BLE GATT APIs), explicitly zeroing required buffers/structs on reset.
   - Use unsigned modular subtraction (`(uint32_t)(now_ms - start_ms)`) for debounce/timer wraparound and cast `char` to `(unsigned char)` for `<ctype.h>` calls.
