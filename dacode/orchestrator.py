"""The DaCode rig — wires the five layers into the blueprint's lifecycle.

Lifecycle (from the blueprint):

1. **Initialization & Context** — retrieve prior lessons from the vault.
2. **Experimentation Loop**   — Harness² proposes, sandbox isolates, executor runs.
3. **Discipline & Critique**  — pstack critic gates each trial.
4. **Memory Ingestion**       — the winning lesson is written back to the vault.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dacode.config import DaCodeConfig
from dacode.discipline.critic import PstackCritic
from dacode.executor.agy import AgyExecutor
from dacode.executor.pi import PiExecutor
from dacode.executor.script import ScriptExecutor
from dacode.harness.context import context_snippets as build_context_snippets
from dacode.harness.models import HarnessResult, HarnessVariant
from dacode.harness.optimizer import DEFAULT_SYSTEM_PROMPT, HarnessOptimizer
from dacode.judgment import build_judge
from dacode.llm import build_llm
from dacode.memory import Lesson, SIMStore, VaultMemory
from dacode.redact import redact
from dacode.sandbox import GitSandbox
from dacode.sandbox.bwrap import IsolationPolicy
from dacode.sandbox.bwrap import available as bwrap_available
from dacode.sandbox.bwrap import describe as describe_isolation
from dacode.sandbox.egress import EgressProxy, parse_network_allowlist

__all__ = ["DaCodeRig"]


@dataclass
class LayerStatus:
    name: str
    detail: str
    ready: bool


class DaCodeRig:
    def __init__(
        self,
        config: DaCodeConfig,
        *,
        llm=None,
        sandbox: GitSandbox | None = None,
        executor=None,
        critic: PstackCritic | None = None,
        memory: VaultMemory | None = None,
        sim: SIMStore | None = None,
    ) -> None:
        self.config = config
        self.llm = llm or build_llm(config.llm_kind, model=config.model, base_url=config.base_url)
        self.sandbox = sandbox or GitSandbox(config.repo, config.sandbox_root)
        self._egress_proxy: EgressProxy | None = None
        self.isolation = self._isolation_policy()
        # The gate gets its own policy: an agent needs the network to reach a model,
        # a test suite never does. Sharing one object gave the gate sockets (and the
        # provider keys that come with them) whenever --isolate-network was on.
        self.gate_isolation = self._gate_isolation()
        self.executor = executor or self._build_executor()
        self.judge = build_judge(config.judge)
        self.critic = critic or PstackCritic(
            test_command=config.test_command,
            test_glob=config.test_glob,
            timeout=config.variant_timeout,
            isolation=self.gate_isolation,
        )
        self.memory = memory
        if self.memory is None and config.vault is not None and Path(config.vault).is_dir():
            # Scope retrieval and ingestion to this repository's own lessons
            # plus the vault-wide shared folder (SECURITY.md item 8: one vault
            # per trust domain — the project line is derived from the repo
            # name, so a run cannot read or write another project's lessons).
            self.memory = VaultMemory(
                config.vault, scope=config.repo.name, semantic=config.semantic
            )
        self.sim = sim
        if self.sim is None:
            if config.sim_path is not None:
                self.sim = SIMStore(config.sim_path)
            elif self.memory is not None and config.vault is not None:
                self.sim = SIMStore(
                    Path(config.vault) / "Projects" / config.repo.name / "sim.json"
                )
        self.optimizer = HarnessOptimizer(
            llm=self.llm,
            sandbox=self.sandbox,
            executor=self.executor,
            critic=self.critic,
            memory=self.memory,
            judge=self.judge,
            sim=self.sim,
            escalation_models=config.escalate_models,
            baseline=config.baseline,
            parallel=config.parallel,
            fleet=config.fleet,
            budget=config.budget,
            variants_per_round=config.variants_per_round,
            keep_winning_worktree=config.keep_winning_worktree,
            repo_name=config.repo.name,
            default_model=config.model,
        )

    def _build_executor(self):
        if self.config.executor == "script":
            return ScriptExecutor(
                default_command=self.config.script_command,
                timeout=self.config.variant_timeout,
                isolation=self.isolation,
            )
        if self.config.executor == "agy":
            return AgyExecutor(
                model=self.config.model,
                timeout=self.config.variant_timeout,
                isolation=self.isolation,
            )
        return PiExecutor(
            provider=self.config.executor_provider,
            model=self.config.model,
            timeout=self.config.variant_timeout,
            isolation=self.isolation,
        )

    def _gate_isolation(self) -> IsolationPolicy | None:
        """Isolation for the test gate: always offline, always key-free.

        The gate runs the tested code's own tests, so the repository's `.env` must be
        invisible to it exactly as it is to the executor: a hostile test could print
        a provider key into the log the gate reads back. The executor's policy hid
        this file; the gate's did not (Gemini 4 Argon audit, Oct 2026).
        """
        if self.isolation is None:
            return None
        repo = Path(self.config.repo).resolve()
        home = Path.home()
        hidden = [
            repo / ".env",
            home / ".pi" / "agent" / "auth.json",
            home / ".gemini" / "antigravity" / "mcp_config.json",
            home / ".gemini" / "oauth_creds.json",
            home / ".gemini" / "google_accounts.json",
        ]
        protected = [repo / ".git"] if (repo / ".git").exists() else []
        return IsolationPolicy(
            enabled=True,
            network=False,
            read_only_paths=(),
            env_allow=(),
            hidden_files=tuple(path for path in hidden if path.exists()),
            protected_paths=tuple(protected),
        )

    def _isolation_policy(self) -> IsolationPolicy | None:
        """Turn `--isolate` into a policy, refusing to pretend when bwrap is missing.

        The executor sees the network only when --isolate-network (or
        DACODE_ISOLATE_NETWORK) opts in — the default is net:off, which also
        strips the provider keys. The gate never sees the network either way.
        """
        setting = (self.config.isolate or "none").strip().lower()
        if setting in {"none", "off", "false", "0", "no", ""}:
            return None
        if setting != "bwrap":
            raise RuntimeError(
                f"unknown --isolate value {self.config.isolate!r} — use 'bwrap' or 'none'"
            )
        if not bwrap_available():
            raise RuntimeError(
                "--isolate bwrap requested but bubblewrap is not installed "
                "(install bubblewrap, or run with --isolate none)"
            )
        # A ro-bind of / makes the repository's own .env readable inside the
        # sandbox, and the Pi executor binds ~/.pi so the agent can authenticate.
        # Hide both: the provider key arrives through --setenv instead.
        hidden: list[Path] = [Path(self.config.repo).resolve() / ".env"]
        if (os.environ.get("DACODE_PI_AUTH") or "mask").lower() != "bind":
            hidden.append(Path.home() / ".pi" / "agent" / "auth.json")
        if (os.environ.get("DACODE_AGY_AUTH") or "mask").lower() != "bind":
            hidden.extend((
                Path.home() / ".gemini" / "antigravity" / "mcp_config.json",
                Path.home() / ".gemini" / "oauth_creds.json",
                Path.home() / ".gemini" / "google_accounts.json",
            ))
        net_cfg = self.config.isolate_network
        network_on = False
        allowlist_entries: tuple[str, ...] = ()
        proxy_url: str | None = None
        resolv_conf: Path | None = None
        if isinstance(net_cfg, bool):
            network_on = net_cfg
        elif isinstance(net_cfg, (str, Path)):
            raw_net = str(net_cfg).strip()
            if not raw_net or raw_net.lower() in {"0", "false", "off", "no"}:
                network_on = False
            elif raw_net.lower() in {"1", "true", "on", "yes"}:
                network_on = True
            else:
                allowlist = parse_network_allowlist(raw_net)
                proxy = EgressProxy(allowlist).start()
                self._egress_proxy = proxy
                network_on = True
                allowlist_entries = allowlist.entries
                proxy_url = proxy.url
                resolv_conf = proxy.resolv_conf
        return IsolationPolicy(
            enabled=True,
            network=network_on,
            env_allow=(),
            hidden_files=tuple(path for path in hidden if path.exists()),
            network_allowlist=allowlist_entries,
            proxy_url=proxy_url,
            resolv_conf=resolv_conf,
        )

    def close(self) -> None:
        if self._egress_proxy is not None:
            self._egress_proxy.close()
            self._egress_proxy = None

    # -- layer introspection ----------------------------------------------

    def layers(self) -> list[LayerStatus]:
        report = [
            LayerStatus(
                "5b. Isolation",
                (describe_isolation(self.isolation) if self.isolation else "off")
                + ("" if self.isolation is None else " · gate: net:off"),
                self.isolation is None or bwrap_available(),
            ),
        ]
        return [
            LayerStatus(
                "1. Vault Memory",
                str(self.config.vault) if self.memory else "disabled (no vault)",
                self.memory is not None,
            ),
            LayerStatus("2. Harness² Optimizer", f"budget={self.config.budget}, n={self.config.variants_per_round}", True),
            LayerStatus("3. Executor", self.config.executor, True),
            LayerStatus("4. pstack Critic", "static checks + real test run", True),
            LayerStatus("5. Git Sandbox", str(self.sandbox.sandbox_root), self.config.repo.is_dir()),
        ] + report

    # -- the run -----------------------------------------------------------

    def run_task(self, task: str, *, base_prompt: str = DEFAULT_SYSTEM_PROMPT) -> HarnessResult:
        # 1. Initialization & Context
        snippets: list[str] = []
        if self.memory is not None:
            hits = self.memory.retrieve(task, limit=5)
            for hit in hits:
                snippets.append(f"{hit.title}: {hit.snippet}".strip())
        # Where the code lives and what the gate will run — the agent spends its budget on
        # the change instead of exploring, and can audit itself against the contract before
        # handing the trial back. Advisory only: the gate still decides.
        snippets.extend(build_context_snippets(task, self.config.repo))
        base = HarnessVariant(
            system_prompt=base_prompt,
            memory_snippets=snippets,
            label="seeded-base",
            payload={"task": task},
        )

        # 2 & 3. Experimentation + Discipline (inside optimizer.probe)
        # The gate needs to know how many tests the untouched repo has, so a
        # trial cannot "fix" a red suite by deleting or skipping tests.
        baseline = None
        try:
            baseline = self.critic.measure_baseline(self.config.repo)
        except Exception:  # noqa: BLE001 - a missing baseline must not block the run
            baseline = None
        self.optimizer.baseline = baseline
        result = self.optimizer.run(task, base)

        # 4. Memory Ingestion
        if result.passed and self.memory is not None:
            lesson = self._build_lesson(result)
            path = self.memory.ingest(lesson)
            result.lesson_path = str(path)
        return result

    @staticmethod
    def _build_lesson(result: HarnessResult) -> Lesson:
        best = result.best
        # Everything below is persisted in the shared vault: redact credentials a
        # task or a model may have echoed (audit H5).
        lines = [
            f"## Task\n\n{redact(result.task)}\n",
            "## Winning harness",
            f"\n- variant: `{best.id}` ({best.label})",
            f"- rounds: {result.rounds}",
            f"- score: {best.score}",
        ]
        if best.probe:
            lines += [
                f"- tests: {best.probe.tests_passed}/{best.probe.tests_total} pass",
                f"- critique passed: {best.probe.critique_passed}",
                # worktree name only — absolute scratch paths are machine-specific and ephemeral
                f"- trial worktree: `{Path(best.probe.workspace).name}`",
            ]
        lines += [
            "\n## System prompt that won\n",
            "```",
            redact(best.system_prompt.strip()),
            "```",
        ]
        return Lesson(
            title=redact(f"DaCode lesson: {result.task[:60]}"),
            body="\n".join(lines),
            tags=["dacode", "lesson", "harness2"],
            source_task=redact(result.task[:120]),
        )
