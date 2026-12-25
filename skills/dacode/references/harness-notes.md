# Harness notes — executor, variants, releases

Small facts that cost a debugging session each time they are forgotten.

## Pi must run non-interactively

`PiExecutor` builds
`pi --print --mode text --provider <p> --model <id> --system-prompt … -- <task>`.
Verify the binary works headless before blaming the rig:

```bash
pi --print --mode text -- "Reply with exactly: PI_OK"
```

`--model` accepts `provider/id` patterns, so the fleet entries are OpenRouter IDs
when `--provider openrouter` is set.

## Upgrading Pi (an executor dependency, not a detail)

Pi is installed by its own installer as a **managed install**, not by pip or a
global npm install: `~/.pi/agent/bin/pi` is a launcher shell script that reads
`~/.pi/agent/install/current-version` and execs
`~/.pi/agent/install/releases/<version>/node_modules/.bin/pi`. Check what is
really running from those two paths, never from a `pi --version` alone (a stale
launcher symlink and a stale release dir disagree).

**The npm package is not named `pi`.** `npm view pi` resolves to an unrelated
package (a number-generator toy), so its version says nothing about the coding
agent. The real one is `@earendil-works/pi-coding-agent`:

```bash
npm view @earendil-works/pi-coding-agent version        # latest
npm view @earendil-works/pi-coding-agent time --json    # per-version dates
```

Before recommending an update, read the **Breaking Changes / Changed** sections
of every release between installed and latest — the GitHub releases API is
enough (`/repos/earendil-works/pi/releases`), there is no CHANGELOG file in the
tree. Then map them against the exact flags DaCode passes: `--print`,
`--mode text`, `--provider`, `--model`, `--system-prompt`,
`--append-system-prompt`, `--no-session`, `--tools`. Breaking changes that live
in the extension API, tool-schema validation, or provider proxy compliance do
not reach a headless `--print` trial; a renamed CLI flag does, and that is what
the list is for. Report the assessment before touching anything — the user
decides whether to upgrade.

Verification ladder after the upgrade (all four, in order):

1. version: `cat ~/.pi/agent/install/current-version` and `pi --version` agree.
2. argument parsing: one real headless call. **A provider response of any kind
   proves the flags parsed** — a quota `429`, an auth `401`, or `PI_OK`. Only
   `unknown option` / `Unknown provider` means the CLI changed under us.
3. one **sandboxed** e2e trial through the gate (`PiExecutor` +
   `IsolationPolicy(enabled=True, network=True)` on a scratch repo), because
   the sandbox policy is exactly what a version bump can invalidate.
4. the full DaCode suite.

The sandboxed e2e needs the provider key **in the process environment**
(`export OPENROUTER_API_KEY=…` from the target repo's `.env` before importing
the executor): `auth.json` is masked by design, so a bare script that does not
load `.env` dies with `No API key found for <provider>`. That message is the
test harness, not the upgrade.

Quota is not a regression: a z.ai `429 code 1310 "Weekly/Monthly Limit
Exhausted"` means the plan is spent until its reset date. Smoke through another
provider that has credit (OpenRouter) and say so, instead of debugging the
adapter.

## Variant ids are a module-global counter

The base variant consumes `v1`, so proposals in a run start at `v2`. Do not
assume `v1` is a proposal when reading a runlog or a summary.

## `build_llm("stub")` must drop extra kwargs

The orchestrator calls `build_llm(kind, model=..., base_url=...)`; the stub branch
filters to `responses/default/fail_on` or it raises `TypeError`. A CLI end-to-end
test guards this — keep it.

## `GitSandbox.create()` needs at least one commit

A repo with no commits raises `SandboxError`. Commit the scaffold before the
first run.

## `project.license` is an SPDX string, not a table

Modern setuptools (≥77, PEP 639) rejects the `{ text = "MIT" }` table form at
`pip install -e .` — `project.license must be string` before any test runs.
Use `license = "MIT"`; the plain string is accepted by old setuptools too, so
one form covers every environment. Verify a packaging change locally with
`pip install -e . --no-deps` and check the built metadata
(`License-Expression`) before pushing — CI dies in the install step (≈15s)
when pyproject is invalid, which looks like a flaky run rather than a build
error.

## Releases: annotated tag + GitHub Release

version is its own finding), cut the annotated tag, and publish the release page.
A release is three writes, not one: bump `version` in `pyproject.toml` (a drifted
`__version__` in `dacode/__init__.py` (two separate strings that drift
independently — assert both agree, and check `python -c "import dacode;
print(dacode.__version__)"` after the edit), cut the annotated tag, and publish
the release page. Tag message and release notes are written in English, matching
the repo's docs;
name the release after its character (`v0.6.0 — the audit day`, `v0.6.1 —
security-only`).

```bash
git tag -a v0.6.0 -m "<summary of everything since the last tag>"
git push origin main && git push origin v0.6.0    # tags are not pushed by a plain push
gh release create v0.6.0 --title "v0.6.0 — <character>" --notes "<markdown>"
gh release view v0.6.0 --json url                 # verify the publish landed
```

Enumerate the range first (`git log v0.5.2..HEAD --oneline`) and let the notes
follow it — a security-only patch release says so in the title, with one bullet
per fix and the issues it closes. Semver tags (`v0.2.0`, `v0.3.0`) mark milestones
that bundle several features; both styles coexist in the repo.

Backfilling a tag onto an older commit is fine when the feature landed earlier.

## Background runs, not timeouts

Long `dacode run` calls belong in a background job with a completion
notification. A foreground call killed by the tool timeout leaves the run without
a verdict and leaves trial worktrees behind.
