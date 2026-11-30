# Design docs — where the idea came from and how it evolved

Historical copies of the two Thai notes this repository grew out of (18 Oct
2026 — one day before `v0.1.0`), with personal names, machine names and
vault-only wikilinks anonymised out, alongside the 2026-11-01 Goldfish design
audit and links to the current living architecture documents.

## Living architecture docs (current implementation)

| Document | What it covers |
|---|---|
| [`ARCHITECTURE.md`](../../ARCHITECTURE.md) | The current blueprint-to-code map across all 5 layers: `VaultMemory` (`Projects/<repo>/Lessons` + `shared/Lessons`), `SIMStore` (`sim.json`, arXiv:2611.18856), `HarnessOptimizer`, `PiExecutor` / `AgyExecutor` / `ScriptExecutor`, `PstackCritic`, `GitSandbox`, `bwrap` isolation, and `EgressProxy` (`--isolate-network=allowlist:<file>`). |
| [`docs/shared-lessons.md`](../shared-lessons.md) | How DaCode's two-tier memory works: Policy Memory (`VaultMemory`) vs. Optimizer Memory (`SIMStore`), project-scoped lessons vs. `shared/Lessons/`, the security boundary on automated writes, and how to promote and index rig-wide lessons. |
| [`SECURITY.md`](../../SECURITY.md) | Threat model, enforced guarantees table (`bwrap`, `EgressProxy`, JUnit `<testcase>` verification, SHA-256 test contract, secret redaction), and open residual items. |
| [`docs/cross-agent-dispatch.md`](../cross-agent-dispatch.md) | Dispatching DaCode from other AI agents (SSH, Hermes Kanban, MCP `dacode-memory`, Orca, or cloud queues). |

## Historical origin notes & design reviews

The origin notes below are preserved as historical artifacts (`status: historical`
/ `status: reference`). Where the shipped implementation deliberately diverged:

- **ChromaDB → stdlib SQLite vector store (`embeddings.db`) + FTS5 state store (`memory.db`)**: zero external database daemon or third-party Python dependencies.
- **Unscoped vault → per-project scoped `Projects/<repo>/Lessons/` + curated `shared/Lessons/`**: prevents cross-project prompt contamination while allowing rig-wide lesson promotion.
- **Policy-only lessons → Two-tier Memory (`VaultMemory` + `SIMStore`, arXiv:2611.18856)**: failed and passing harness edits are recorded with `root_cause`, `rationale`, `predicted_outcome`, and `observed_outcome` in `sim.json` for the proposer/selector without polluting executor prompts.
- **LLM critic subagent → deterministic `PstackCritic` gate**: AST static checks + a sandboxed test run verified via host-parsed JUnit XML `<testcase>` counts and pre-trial SHA-256 contract snapshots.
- **Worktree-only sandbox → Worktree + Bubblewrap (`--isolate bwrap`) + Egress Proxy (`--isolate-network=allowlist:<file>`)**: read-only host, empty `$HOME` tmpfs, read-only `<workspace>/.git`, masked credentials, networkless test gate, and optional per-run host allow-list proxy with pinned DNS.

| File | What it is |
|---|---|
| [blueprint-ultimate-autonomous-engineering-rig.md](blueprint-ultimate-autonomous-engineering-rig.md) | The origin idea (18 Oct 2026): the 5-layer stack — semantic vault memory, Harness² optimizer, an executor, a critic test gate, and a git sandbox — that DaCode grew from. |
| [google-harness2-recursive-agent-harnessing.md](google-harness2-recursive-agent-harnessing.md) | Research digest behind layer 2: Google Research's Harness² (arXiv:2610.14224) and its Propose–Probe–Compose recursion (later extended in DaCode `v0.9.0` with SIM & CRSI from arXiv:2611.18856). |
| [reviews/2026-11-01/0-synthesis.md](reviews/2026-11-01/0-synthesis.md) | Goldfish-style fresh-context reviews (2026-11-01, EGM ritual): zoom-out, comprehension, critic, implementation-readiness, and digest role-check, with synthesis and triage (all 5 code gaps resolved). |
