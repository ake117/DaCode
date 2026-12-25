# Goldfish review — fresh-context doc audit (EGM ritual, via agy)

Review design docs the way google/elephant-goldfish-model does: every stage is
a **separate agent process with zero shared context** — it sees only its rubric
and the files. This is the review that found DaCode's five live code gaps while
the design looked settled.

## Procedure

1. **Stages, in this order.** Each is one `agy` invocation writing its own
   report file:
   1. *Zoom-Out* — YAGNI/reuse: what to cut, what reinvents existing tools.
   2. *Comprehension* — naive cold read: undefined terms, unstated background,
      contradictions, "could an engineer implement from this alone?".
   3. *Design Critic* — architecture weaknesses, scale breaks, unhandled
      failure modes, trust boundaries.
   4. *Implementation Readiness* — verify EVERY checkable claim against the
      real repo (VERIFIED / WRONG / STALE / UNVERIFIABLE). Run this stage
      **last and read-only**: it audits drift and is the one that finds bugs.
   5. Role check for peripheral docs (digests, folder indexes): accuracy,
      correct inventory, claims a reader could mistake for shipped features.

   Stage 5 of the EGM canon (re-run Zoom-Out after stages 2–3) only matters
   when earlier stages edit the doc; a read-only pass can skip it.

2. **Invoke each stage** (substitute the stage rubric; keep the framing):

   ```bash
   cd <repo>
   timeout 570 agy -p "You are a FRESH-CONTEXT reviewer with NO prior \
   conversation about this project. Execute directly and silently: never ask \
   questions, never request confirmation, never present a plan — just do the \
   review and write the file. Read <doc> fully. STAGE: <rubric>. ... Write to \
   <report path> — numbered findings (claim + evidence + severity \
   high/med/low), end with a verdict paragraph. Do NOT modify any other file." \
   --model <model> --dangerously-skip-permissions
   ```

   Batch stages 2–5 as one `terminal` background job (`notify=true`), each
   under its own `timeout 570`; the readiness stage is the slow one.

3. **Synthesize**: one synthesis file cross-cutting all reports — what is
   historical-by-design vs wrong, code gaps (owner decision), doc drift (safe
   fix), and a triage table. Fix safe factual drift in the same commit (retire
   stale `status: active` frontmatter, correct folder indexes), and commit the
   reports; the code gaps go to the owner as a numbered list.

4. **Verify** the push by refs (`git rev-parse` local vs origin) and CI, as
   with any push.

## Pitfalls

- **Never run a reviewer that must WRITE files under `--mode plan`.** Plan mode
  stops at an approval gate before touching the workspace — structural, so
  "do not ask, write directly" inside the prompt does not override it. Omit
  `--mode plan` (keep `--dangerously-skip-permissions`) and front-load the
  prompt with "Execute directly and silently: never present a plan".
- **Check the report file exists after every stage** — `agy` exits 0 even when
  it stopped at a gate and wrote nothing; `ls` the reports dir in the same
  command that runs the stage.
- **Plans are recoverable**: an interrupted plan-mode run leaves its full
  analysis in `~/.gemini/antigravity-cli/brain/<uuid>/implementation_plan.md` —
  usable to salvage findings, but it is an outline, not a finished report.
- **One process = one goldfish.** Never merge stages into one prompt; the
  zero-context property IS the method (later stages must not inherit earlier
  reviewers' conclusions).
- **A reviewer's security attacks describe requirements, not holes** — before
  treating a critic finding as a bug, check the gate/code already enforces it.
  In DaCode's run every named attack was already closed; the real finds came
  from the readiness stage cross-checking claims against `HEAD`.
- **The readiness prompt must say "read-only audit"** and name the verdict
  vocabulary, or the reviewer starts 'fixing' the drift it finds.
- **A repo-verification stage can blow a shared timeout** — it reads far more
  than the prose stages. If a stage dies with exit 124, re-run that stage alone
  with a larger budget rather than re-running the whole batch.

## Report conventions (this repo)

Reports: `docs/design/reviews/<date>/<n>-<stage>.md` plus a `0-synthesis.md`;
add the folder to `docs/design/README.md`. Findings are numbered claim +
evidence + severity; every report ends with a verdict paragraph. Regression
pin: any contradiction a fix resolves (e.g. a prompt inviting edits the gate
fails) gets a test that asserts the prohibition, so it cannot return silently.
