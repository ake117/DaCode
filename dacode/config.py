"""Configuration for a DaCode rig instance."""

from __future__ import annotations

import math
import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["DaCodeConfig"]


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return val if math.isfinite(val) and val > 0 else default


@dataclass
class DaCodeConfig:
    repo: Path
    vault: Path | None = None
    sim_path: Path | None = None
    sandbox_root: Path | None = None

    llm_kind: str = "openrouter"
    model: str = "deepseek/deepseek-v4.1-flash"
    base_url: str | None = None

    executor: str = "pi"  # "pi" | "script" | "agy"
    executor_provider: str = "openrouter"  # provider id the pi executor authenticates with
    script_command: str | None = None

    budget: int = 2
    variants_per_round: int = 2
    keep_winning_worktree: bool = False

    semantic: str = "auto"  # vault retrieval backend: "auto" | "on" | "off"
    judge: str | None = None  # None = off; "jev" = TypeSafe System One judge
    escalate_models: list[str] | None = None  # ladder for the judge's escalate_model triage

    test_command: tuple[str, ...] | None = None
    test_glob: str = "test_*.py"
    variant_timeout: float = 900.0  # seconds a single variant may spend executing
    parallel: int = 1  # variants probed at once (worktree creation stays serialised)
    baseline: tuple[int, int] | None = None  # (total, skipped) measured on the untouched repo
    fleet: list[str] = field(default_factory=list)  # models probed side by side
    isolate: str = "bwrap"  # fail closed: trials and the gate run in bubblewrap
    # opt-in: the executor sees the network only with --isolate-network /
    # DACODE_ISOLATE_NETWORK (True or "allowlist:<file>"); default net:off
    isolate_network: bool | str = False

    @classmethod
    def from_env(cls, repo: str | Path | None = None) -> "DaCodeConfig":
        vault = os.environ.get("DACODE_VAULT") or _default_vault()
        raw_sim = (os.environ.get("DACODE_SIM_PATH") or "").strip()
        sim_path = (
            Path(raw_sim).expanduser().resolve()
            if raw_sim and raw_sim.lower() != "off"
            else None
        )
        return cls(
            repo=Path(repo or os.environ.get("DACODE_REPO") or os.getcwd()).expanduser().resolve(),
            vault=Path(vault).expanduser().resolve() if vault else None,
            sim_path=sim_path,
            llm_kind=os.environ.get("DACODE_LLM", "openrouter"),
            model=os.environ.get("DACODE_MODEL", "deepseek/deepseek-v4.1-flash"),
            executor=os.environ.get("DACODE_EXECUTOR", "pi"),
            executor_provider=os.environ.get("DACODE_EXECUTOR_PROVIDER", "openrouter"),
            budget=_env_int("DACODE_BUDGET", 2),
            variants_per_round=_env_int("DACODE_VARIANTS", 2),
            semantic=os.environ.get("DACODE_SEMANTIC", "auto"),
            judge=os.environ.get("DACODE_JUDGE") or None,
            escalate_models=_env_model_ladder(),
            test_command=_env_test_command(),
            test_glob=os.environ.get("DACODE_TEST_GLOB", "test_*.py"),
            variant_timeout=_env_float("DACODE_VARIANT_TIMEOUT", 900.0),
            parallel=_env_int("DACODE_PARALLEL", 1),
            fleet=[m.strip() for m in os.environ.get("DACODE_FLEET", "").split(",") if m.strip()],
            isolate=os.environ.get("DACODE_ISOLATE", "bwrap"),
            isolate_network=_env_isolate_network(),
        )


def _env_isolate_network() -> bool | str:
    raw = (os.environ.get("DACODE_ISOLATE_NETWORK") or "").strip()
    if not raw or raw.lower() in {"0", "false", "off", "no"}:
        return False
    if raw.lower() in {"1", "true", "on", "yes"}:
        return True
    return raw


def _env_model_ladder() -> list[str] | None:
    """Read ``DACODE_ESCALATE_MODELS`` as a comma-separated model ladder."""
    raw = os.environ.get("DACODE_ESCALATE_MODELS")
    if not raw:
        return None
    models = [m.strip() for m in raw.split(",") if m.strip()]
    return models or None


def _env_test_command() -> tuple[str, ...] | None:
    """Read ``DACODE_TEST_COMMAND`` as an argv tuple (shell-quoted aware)."""
    raw = os.environ.get("DACODE_TEST_COMMAND")
    return tuple(shlex.split(raw)) if raw else None


def _default_vault() -> str | None:
    """The machine vault — never a personal one (SECURITY.md item 8).

    Vault lessons are a cross-run influence channel, so the auto-detected
    default must be the dedicated machine vault only. Personal vault paths
    are deliberately not probed: pointing the rig at a personal vault would
    let machine-written lessons land beside private notes. Operators point
    elsewhere with DACODE_VAULT (real process env) or --vault.
    """
    candidate = Path.home() / "Documents" / "dacode_vault"
    return str(candidate) if candidate.is_dir() else None

