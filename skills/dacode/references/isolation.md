# Isolation — bubblewrap for trials and the gate

A worktree separates branches, not processes. Without isolation a trial (model
written code) can read `~/.ssh`, read the vault, write outside the checkout and
open sockets.

```bash
dacode run "<task>" --executor pi --isolate bwrap --isolate-network \
  --test-command "${VIRTUAL_ENV}/bin/python -m pytest -q -o addopts="
```

## What the policy does

| Aspect | Behaviour |
|---|---|
| Host filesystem | mounted read-only (`--ro-bind / /`) |
| Home | replaced by an empty tmpfs, then re-bound per path |
| Workspace | the only read-write bind |
| Network | `--unshare-net` by default |
| Environment | `--clearenv`, rebuilt from `BASE_ENV` + allow-list |
| Process | `--unshare-pid --unshare-ipc --unshare-uts --unshare-cgroup-try --die-with-parent --new-session` |

`allowed_env()` adds provider keys **only** when `network=True`, so an unrelated
`AWS_SECRET_ACCESS_KEY` in the shell can never reach a trial.

## Executor vs gate

- **Executor (Pi)** needs the network and its own binary/config: `PiExecutor._sandbox_policy`
  mounts `~/.pi` **writable** (pi 1.4 takes a lock file next to everything it reads;
  a read-only mount breaks even reads), re-binds the resolved `pi` directory **and
  the resolved `node` runtime** read-only on top of it via `protected_paths`, masks
  `auth.json` with an empty file, and the caller passes `--isolate-network`.
- **Gate (critic)** never gets the network: a test suite has no business opening
  sockets. It wraps the test command *and* the `-o addopts=` retry.

## Mount order matters

`--proc /proc --dev /dev --tmpfs /tmp` must come **before** the workspace bind:
with a repository under `/tmp` (a scratch clone, `tmp_path` in tests) the tmpfs
otherwise mounts over the workspace and bwrap dies with
`Can't chdir to /tmp/…: No such file or directory`. `TMPDIR` is pinned to `/tmp`
inside the sandbox because the host value may point into the home tmpfs.

`$HOME` and any ancestor of it are refused as read-only binds — binding one would
re-mount the entire home back over the tmpfs that hides `~/.ssh`.

## Later mounts shadow earlier ones

bwrap processes binds in argv order and a later mount replaces an earlier one at the
same or an ancestor path. So a read-only child bound *before* a writable parent is
simply writable: the executor's `~/.pi` writable mount silently un-did the read-only
bind of `~/.pi/agent/bin`, and a trial could replace the pi binary the host itself
executes next run (a persistence channel — `~/.pi` lives on the host, worktrees do
not). `IsolationPolicy.protected_paths` exists for this: entries are re-bound
read-only **after** the writable binds so they win. Rule for any new writable mount:
list every read-only child it contains and make it protected. When you must prove or
disprove a shadowing claim, build a mirror of the directory shape under `/tmp` and
run the real bwrap argv against that — never write into the real `~/.pi`.

The **workspace bind itself** is a writable mount and obeys the same rule: emit it
*before* `protected_paths` and the hidden-file masks. The gate's baseline pass runs
with `workspace = repo`, so a workspace bind emitted after the empty-file mask mounts
the real repository straight over `<repo>/.env` — the secret reads back in full
inside a sandbox that reports it hidden. Check the argv order, not the policy
fields: the bug is where the bind lands in the command, not in any configuration.

## The gate gets its own policy

The executor needs the network and its provider key; the gate needs neither. They
are separate `IsolationPolicy` objects (`rig.isolation` vs `rig.gate_isolation`);
sharing one gave the test gate sockets whenever `--isolate-network` was on.

## The venv trap

A trial's venv usually lives under `$HOME`, which is now an empty tmpfs, and
`.venv/bin/python` is a symlink into a base install that may also live under
`$HOME`. Binding only the symlink leaves a dangling target:
`bwrap: execvp …: No such file or directory` and the gate reads 0 tests.

`interpreter_binds(command)` binds the interpreter, its venv root (found via
`pyvenv.cfg`), the `home =` base prefix from that file, and the resolved target.
`_bind_candidates()` resolves symlinks for any configured read-only path.

## pip --user packages are invisible by design

A package installed under the home (`pip install --user`,
`~/.local/lib/python*/site-packages`) is hidden by the home tmpfs like
everything else under it, so a healthy suite dies with `No module named X`
and no hint that the sandbox, not the suite, is the cause. On a sandboxed
failed run the critic checks the host for the module under the user-site
layouts and emits a `hidden_home_packages` finding naming the cause and the
two clean ways out: a workspace-local venv (the workspace is bound) or a
system-installed runner. The home stays closed — there is no flag that binds
user-site packages in. When locating the package on the host, keep the search
bounded to the known site-packages layouts; a whole-home scan is slow and
reads everything.

Pitfall while building such a diagnostic: **pytest reports collection-time
import errors on stdout, not stderr** — a gate diagnostic that greps only
stderr sees silence and never fires. Scan both streams.

## Fail closed

- bwrap missing + `--isolate bwrap` → `RuntimeError` at rig construction with an
  actionable message (`--isolate none` is the explicit opt-out).
- An executor that cannot be sandboxed returns **exit 126**; the critic returns
  **exit 125** with "isolation unavailable" and the gate fails.
- Never "fall back to unsandboxed" silently: a green run that quietly had host
  access is worse than a failed gate.

## Verification recipe

```bash
dacode run "smoke" --llm stub --executor script --isolate bwrap \
  --script-command '{ echo "ssh=$(cat ~/.ssh/id_rsa >/dev/null 2>&1 && echo LEAK || echo BLOCKED)";
                      echo "env=$(cat ~/.hermes/.env >/dev/null 2>&1 && echo LEAK || echo BLOCKED)";
                      echo "net=$(curl -s --max-time 3 -o /dev/null -w %{http_code} https://example.com || echo BLOCKED)"; } > probe.log; echo ok > inside.txt' \
  --test-command "${VIRTUAL_ENV}/bin/python -m pytest -q -o addopts="
```

Expected: `ssh=BLOCKED env=BLOCKED net=BLOCKED`, `inside.txt` present (workspace
writable), and the suite still runs to completion inside the sandbox.
`dacode layers` reports the policy on a `5b. Isolation` row.

## Masking beats denying

`IsolationPolicy.hidden_files` binds an **empty regular file** over the target: the
parent stays readable and the file reads back as empty. A bind of `/dev/null` denies
reads outright (EACCES), which pi 1.4 treats as fatal instead of "no credential". The orchestrator hides `<repo>/.env` (a `ro-bind /`
otherwise exposes it) and `~/.pi/agent/auth.json` — the provider key arrives through
`--setenv`, and a real Pi run still passes with the auth file masked
(`DACODE_PI_AUTH=bind` restores the old behaviour). `/run` and `/var/tmp` are empty
tmpfs, which removes `/run/user/$UID` sockets (D-Bus, ssh-agent, docker.sock).

`available()` runs a real namespace probe once: bwrap on `PATH` is not proof that
user namespaces work (Ubuntu 24.04 AppArmor, containers), and without the probe
every run failed with bwrap's exit 1 instead of failing closed.

## Agent auth without an env-key path (agy)

Pi masks its auth file and takes the provider key from the environment. agy
cannot work that way: its login is OAuth state in the user **keyring**, reached
over the D-Bus session bus, plus credential files under
`~/.config/antigravity` (not `~/.gemini` — the first remediation bound the
wrong tree). AgyExecutor's policy therefore:

- puts `HOME` and `XDG_RUNTIME_DIR` on `env_allow` — `--clearenv` + `BASE_ENV`
  drop both, and agy (a Go binary) refuses to start without `HOME` and locates
  the bus with the second;
- binds the bus **socket** `/run/user/$UID/bus` via `protected_paths` — the
  writable bind loop only accepts directories and silently skips files/sockets
  (`if target.is_dir()`), and `XDG_RUNTIME_DIR` points clients at the same
  path;
- binds `~/.config/antigravity` writable with `credential-user-scope` and
  `plugin-secrets.json` re-bound read-only on top, and defaults
  `DACODE_AGY_AUTH=bind` (masking them kills every trial — there is no env-key
  fallback); `DACODE_AGY_DBUS=off` is the explicit no-bus opt-out that leaves
  agy unable to authenticate.

Trust note: this is the *executor* policy only — it already carries the network
and the agent's own credentials; the gate never runs under it, so the tested
code never sees the bus or the tokens.

## Debugging an executor sandbox

Unit tests and CI cannot prove an executor policy: they never launch the real
agent against a real endpoint. **One real e2e trial inside the sandbox is the
verification** — the CRIT-02 remediation passed the whole suite while every
real trial died at login. When that e2e fails:

1. Read the agent's own log first (agy: `~/.gemini/antigravity-cli/cli.log` —
   it names the failing mechanism, e.g. `dial unix /run/user/1000/bus: no such
   file`).
2. **strace inside the sandbox, with the trace file written into the
   workspace** — the sandbox `/tmp` is a tmpfs that vanishes with the mount, so
   a trace written to a host-`/tmp` path is unreadable afterwards. Wrap the
   command as `bash -c 'strace -f -e trace=openat,connect -o <workspace>/trace
   agy -p …'` and diff the openat/connect sets against the same run on the
   host: the missing bind or dropped env var shows up as the first ENOENT
   against an antigravity/gemini/credential path.
3. `--clearenv` means *every* env var the agent needs must be re-set explicitly
   — path names (`HOME`, `XDG_RUNTIME_DIR`) are not secrets; the directory
   contents stay governed by the binds.
4. Prove the network layer separately (`curl -sI` inside the sandbox) before
   blaming auth — DNS-over-IPv6 failing with ENETUNREACH appears on the host
   too and is a red herring.

## Isolation is the default

`DaCodeConfig.isolate` and `DACODE_ISOLATE` default to `bwrap`; `--isolate none` is
the explicit opt-out. A host without bubblewrap fails closed (126 executor, 125 gate)
instead of quietly running model-written code on the bare machine. Tests that mean
"run on the host" pass `isolate="none"` in the config they build — never inherit it.

Both policies must hide the same files. The executor's policy masked `<repo>/.env`
and the gate's did not, which left the repository's provider keys readable by the
tests that decide the verdict. When you add a hidden file, add it to
`_isolation_policy()` **and** `_gate_isolation()`.
