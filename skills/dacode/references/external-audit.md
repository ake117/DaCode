# Auditing the rig with an outside model

Use when the question is "is this thing actually safe / correct?" and the answer
should not come from the agent that wrote it. `agy` (Antigravity CLI,
`~/.local/bin/agy`) fronts several vendors, so one CLI gives a genuine second
opinion.

## Set up so the audit cannot touch anything real

```bash
agy models                      # gemini-4-carbon-*, gemini-3.8-flash-*, claude-opus-5-5-*, gpt-oss-120b
rm -rf /tmp/<name>-audit && git clone -q ~/<repo> /tmp/<name>-audit
```

Audit the clone, never the working checkout. `--dangerously-skip-permissions` is
needed for the auditor to read files and run the suite, which also means it can
write; a throwaway clone makes that harmless, and keeps a real `.env` out of the
prompt and out of any reproduction it writes.

**The clone's `.env`-lessness is a blind spot, not just a safety win.** The
auditor sees only tracked files, so claims about machine configuration — stale
default paths, platform-mismatched `.env` values, token/state file locations and
permissions, sync-drive placement of credential files — can never appear in its
report. Run a separate operator pass over the working checkout after the report
(`.env` values, config defaults, `ls -la` on credential/state files, where they
sync) and record those as operator-side findings; an audit that reports no
configuration findings has not looked at that layer.

**Always ask the user which audit model to use before running** — do not silently
hardcode one. Offer the two flagship options:
- `claude-opus-5-5-high` (Claude Opus 5.5 — strong on design logic)
- `gemini-4-carbon-high` (Gemini 4 Carbon — replacement for retired `gemini-4-argon`, strong on breadth across files and security auditing)

```bash
cd /tmp/<name>-audit && agy -p "$(cat brief.md)" --model <chosen-model> \
  --mode plan --dangerously-skip-permissions > /tmp/audit.md 2>/tmp/audit.err
```

Run it with `background=true, notify=true`: a real audit of a few thousand lines
takes 10–20 minutes and prints nothing until it is done (`wc -c` staying at a few
hundred bytes means it is still reading, not stalled).

## Private repositories: pack it, never link it

A brief that says "read `https://raw.githubusercontent.com/owner/repo/<sha>/file.py`"
works only while the repository is public. Once it is private every one of those URLs
returns 404 to the auditor, and a web model asked to review the links produces a
confident report about a codebase it could not open. Two consequences:

- **Emit a self-contained pack instead**: full contents with line numbers, the brief,
  and the task, in one file per slice (~10–15 k tokens each; one module group per
  file). `file:line` citations stay reliable at that size and the model has nothing to
  fetch.
- **Delete stale prompt files** that were built on public raw URLs when you learn the
  repository is private — a leftover brief is worse than none, because a later session
  pastes it and trusts the answer.

`agy` and the OpenRouter path are unaffected: they read a local clone, so a private
repository is still auditable that way. It is only the web-model route that needs the
pack.

## Brief: written like a review request, not an attack plan

Start from `templates/audit-brief.md` — it already has the shape below and the
wording that survives a content filter.

- Name the promise documents to read first (`README`, `AGENTS.md`, `SECURITY.md`)
  and say the job is to judge the code **against what the project claims**. Many
  repos have none of those — substitute whatever actually states promises
  (README, improvement/changelog notes, the centralized config module) and say
  so explicitly in the brief, or the auditor invents promises to grade against.
- List the areas to look at, hardest first, each with the invariant at stake.
- Demand a table: `id | severity | file:line | what breaks | condition | fix`.
- Put the out-of-scope list in writing (style, naming, type hints, new
  dependencies) or the report is 40 pages of "migrate to FastAPI".
- Ask for "what you could not verify" and a one-paragraph yes/no verdict.

Write it in defensive language — "the invariant does not hold", "condition",
"residual gap". Briefs that read like an exploit recipe get the model's answer
**blocked by its content filter mid-run** (exit 3, `blocked by content safety
filters`, retries exhausted), which looks like a quota error and is not. Ask for
descriptions, explicitly not proof-of-concept code.

## Two passes beat one long run

1. **Discovery** — ask the user to choose between the two flagship options
   (`claude-opus-5-5-high` for design logic, or `gemini-4-carbon-high` for
   breadth across files and security auditing).
2. **Verification** — a narrow brief: "here are the N fixes and what each was
   supposed to close; verdict `held` / `partial` / `still open` per fix, with the
   residual gap". A cheap model does this well and it is the pass that finds the
   half-closed fixes.

Quota is per pool: the Claude and gpt-oss models share one, the Gemini models have
another. A 429 states the reset time — when it says days rather than hours, switch
model family instead of waiting, and never loop on retries.

**A second model from the same vendor is not a second opinion.** Gemini via `agy`
and Gemini in a browser tab share a family's blind spots; when the goal is
independence, spend the next pass on a different vendor (DeepSeek over OpenRouter,
ChatGPT, Claude) rather than a bigger Gemini.

## Treat every finding as a claim

Reproduce before fixing, every time. A minimal reproduction (a `conftest.py` that
prints a fake summary and calls `os._exit(0)`; a workspace under `/tmp`; a
committed test edit) settles in a minute what a paragraph of prose only suggests.
The loop that works:

1. Reproduce the finding with the smallest possible case; if it does not
   reproduce, it is a question for the user, not a bug to fix.
2. Fix it with a regression test that *reproduces the original failure* — the test
   that would have caught it, not a test of the new helper.
3. Re-run the reproduction against the fixed code and quote the new output.
4. Update the guarantees table in `SECURITY.md` **and** scope the claim to what is
   actually enforced. A reviewer will read that table as documentation of fact;
   "the gate never gets the network" is false under `--isolate none`, and
   saying so is cheaper than being caught.

Keep the raw report in the vault (`Projects/<name>/Audit - … .md`) and correlate
the two auditors: a finding both report is high confidence, a finding only one
reports needs reproduction before it earns a commit.

## Audit agents file PRs: rebase before you believe the diff

An audit agent increasingly lands its findings as GitHub PRs against an older tree.
The findings may be real while the diff is already stale, so run each one through the
same loop:

1. Reproduce the claimed bug on **current main** with the smallest case (a mirror of
   the bind shape under `/tmp` for sandbox claims; a two-line unittest suite for gate
   claims). No reproduction → close with the reason, not a merge.
2. `gh pr checkout N && git rebase origin/main` **before reviewing the code**. The
   hunks were written against the tree the auditor saw: merging as-is can silently
   revert security fixes that landed since (a sandbox fix rebased without its
   `protected_paths` re-bind re-opens the binary-swap hole it closed).
3. Resolve conflicts by *combining* both intents — the PR's feature and the
   intervening fix — then re-run the full suite on the branch.
4. After merging, re-run the original reproduction **against merged main**. The
   proof lives on main, not on the branch, and the exploit must read as blocked
   there before the work is done.
5. Triage the whole open list against recently merged work first: several PRs
   usually overlap (one key-alias fix, one sandbox fix, one bundled "four bugs"
   PR that contains both). Merge the smallest verified fix first and the bundles
   shrink to what is genuinely new.

**Audit PRs come from forks — merge locally, close with credit.** The rebased
branch cannot be pushed back to a fork you do not own, and once rebased GitHub
refuses the merge because the branch now conflicts with its own history. The
working sequence: rebase onto main and fold in the intervening fixes, run the
full suite, `git merge --no-ff <branch>` into main, push main, then close the
PR with a comment that credits the finding, links the merge commit, and states
exactly what the rebase amended. Close any linked issue yourself too —
`Fixes #N` only auto-closes on a GitHub merge.

**Re-run the matrix of intervening fixes, not just the PR's tests.** Audit PRs
are written against different code generations of the same files, and a new
guard can silently disable a fix that merged in between (a counts-refusal
guard killed the unittest stderr exemption merged days earlier). The full
suite catches this — expect exactly one failing test belonging to the
intervening fix — and the resolution is to scope the new guard to its actual
target (key the refusal on where the evidence came from, not on the command's
shape), never to weaken the older fix.

**gh refuses to approve the repo's own PR.** When the same account both opened
the PR and reviews it, `gh pr review N --approve` dies with "Review Can not
approve your own pull request". The verification record still goes on the
record — post the full review (verified fixes, defects found in review, e2e
evidence) as `gh pr comment`, then merge under the protocol. The merge message
carries the proof, not the approve button.

**Run consent-gated commands in their own terminal call.** A force-push
followed by a merge in one chained command stalls on an approval prompt; the
wait times out, nothing in the chain has run, and silence is not consent.
Split the push, the merge, and the verification into separate calls and ask
again after each block.

**Judge the PR by its diff, not by the issue's quoted code.** The snippets in an
issue body were written against the tree the auditor saw and can be mis-transcribed
besides; `git diff origin/main...HEAD` after the rebase is the only ground truth of
what would change. Read every hunk before forming an opinion — a fix is sometimes
already on main under a different shape, and a quoted ordering that does not match
the file you are reading means the quote is stale, not the file.

**Bundle PRs get one proof per claim.** A single branch that fixes four issues is
four independent claims sharing a merge button. Map each issue to its hunk-group,
reproduce it on main and re-run it on the branch, and put the per-issue proof into
the merge message — a bundle merged on the strength of its own new tests has never
shown the bugs were real.

**Live-proof both directions without disturbing the checkout.** When the fix branch
is checked out and you still need the vulnerable behaviour on main for comparison,
use a throwaway worktree instead of stashing:

```bash
git worktree add -q /tmp/main-check origin/main
PYTHONPATH=/tmp/main-check <venv>/bin/python <repro script>
git worktree remove /tmp/main-check --force
```

One run shows main grading a fake runner PASS, the next shows the branch refusing
it — that pair, quoted in the merge message, is the strongest evidence a reviewer
can get without re-reading the diff.

**Answer the auditor's design questions with a decision, in the thread.** When
an issue lays out options ("owner's call — I didn't want to presume"), reply
with which option shipped, which was declined and why (a declined escape
hatch stays declined on the record), then close the issue. An open design
question left unanswered breeds a second PR nobody asked for.

## An outside agent may work in the shared checkout — move the ground, not the agent

A GUI agent (Antigravity hub, `agy --hub`) can hold the target repo as its
workspace and go from *auditing* to *editing the checkout directly* — check
`git status` before assuming a tree is clean, and watch
`~/.gemini/antigravity/brain/<uuid>/` for its artifacts (`*.md` reports) and
`.system_generated/steps/<n>/output.txt` for what it is doing right now.

- **There is no channel into a running hub session.** The `agy` CLI has no
  send/steer subcommand and the hub port serves an undocumented web UI —
  probing it risks corrupting the session. Redirect the work through git
  instead.
- **`git switch -c <branch>` at the current HEAD relocates the work
  content-neutrally.** The working tree is untouched, the agent's uncommitted
  edits are carried over, and from then on every commit (and push) it makes
  lands on the branch while main stays at its last green SHA. This enforces
  the PR flow without the agent ever being told.
- **Steer via git shape, and paste a sentence in the GUI only to be polite**
  (e.g. "commit to the current branch, never main") — the branch you created
  already binds the direction.
- **A protected main prints "Bypassed rule violations … required status
  checks" on a direct admin push.** It is a bypass notice, not a failure —
  but take it as the signal that direct pushes are the wrong shape and route
  the next change through a branch + PR so the required checks gate it.

## DeepSeek over OpenRouter

DeepSeek is a strong second opinion for structural/architectural findings, but
not a trustworthy final judge.

- **Reasoning models return `content: null` when `max_tokens` is too low.** The
  token budget is consumed by internal reasoning first. Set `max_tokens` to
  ~12000 and fall back to `message.reasoning` when `message.content` is null;
  also inspect `finish_reason` — a `length` finish with 4000 tokens looks like a
  silent empty answer.
- **It can hallucinate "files not in the provided source".** In one run it
  claimed seven modules were absent when all 58 files were packed (338 KB). Any
  `not verifiable` verdict built on that claim is void — check the file exists in
  the pack first. Size is the trigger: at ~25 k tokens (one module plus its
  contract) the same model cited `file:line` correctly on every question; the
  whole-repo pack (~120 k) is where the false "absent" claims appeared. Send one
  module per request when you want citations you can act on.
- **Its real strength is configuration ordering.** It found that a repo's `.env`
  is loaded into `os.environ` *before* config is built (`cli.py:235`), so the
  tested repo could in principle choose its own sandbox mode. Use it for this
  class of finding; verify every claim against the code.

## agy model / effort matrix

`agy` rejects contradictory model+effort pairs with a hard error:

| model | valid effort | notes |
|---|---|---|
| `gemini-4-carbon-high` | — | the tier is in the name; adding `--effort high` conflicts (replaces retired `gemini-4-argon-high`) |
| `gemini-4-carbon` | low, medium, high | **no** `xhigh` or `max`; `high` is the ceiling |
| `claude-opus-5-5-high` | — | tier in name |
| `claude-opus-5-5` | low, medium, high | no `xhigh`/`max` |
| `gemini-3.8-flash-high` | — | tier in name |

Use `claude-opus-5-5-high` or `gemini-4-carbon-high` (per user choice) for a full
audit, and Flash for a quick re-verdict. Picking the tier suffix twice is the
most common error — read `agy models` first.

## Three traps

- **The report describes an older HEAD.** Record the SHA the auditor checked
  (`git log --oneline -1` inside its clone). By the time you read the report you may
  have already fixed some of it, and "critical" items that are already closed waste
  a batch. Re-check each finding against the current tree before touching code.
- **A test can encode the bug.** When a fix contradicts a green test, read what the
  test asserts: one here asserted that a judge may pick a gate-failing variant,
  which is exactly the invariant being fixed. Correct the test deliberately and say
  so in the commit — never relax it to make new code pass.
- **The suggested fix is a suggestion.** Reviewers over-correct: one wanted every
  embedding knob removed from the env allow-list, when only the two that redirect
  traffic (`*_BASE_URL`, vault path) were dangerous. Keep the smallest change that
  closes the stated condition, and write down why the rest was not taken.
