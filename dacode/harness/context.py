"""Context the executor gets for free: where things are, and what it must satisfy.

Two of the ideas worth stealing from the agent-tooling wave, reduced to what a
gate-driven rig can actually use:

* a **repo map** — a bounded list of the files that matter, so the agent spends its
  budget on the change instead of exploring (``graphify``'s idea, minus the graph);
* a **contract checklist** — the tests the gate will run, listed by name, so the
  agent can audit itself before it hands the trial back (``autoresearch``'s fixed
  checklist, and Addy Osmani's "question your own work", minus the extra model).

Both are advisory text appended to the variant's memory snippets.  They never
influence the verdict: the gate still owns pass/fail.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

# Directories that are never worth spending context on.
_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".tox",
    "vendor",
    ".dacode",
    "target",
    ".idea",
    "backups",
    "uploads",
    "assets",
    "images",
    "img",
    "storage",
    "logs",
    "cache",
    "templates_c",
    ".phpunit.cache",
    "system",
}

# Extensions that are data, not code: naming them spends context and says nothing.
_HEAVY_SUFFIXES = (
    ".sql",
    ".gz",
    ".zip",
    ".tar",
    ".7z",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".pdf",
    ".xlsx",
    ".xls",
    ".docx",
    ".mp4",
    ".lock",
)

# A file whose name matches one of these is worth naming even when the map is full.
_ENTRY_POINTS = (
    "main.py",
    "app.py",
    "cli.py",
    "server.py",
    "manage.py",
    "wsgi.py",
    "asgi.py",
    "index.php",
    "index.php5",
    "composer.json",
    "pyproject.toml",
    "package.json",
    "setup.py",
    "Makefile",
    "run",
)

_TEST_HINTS = ("test_", "_test.", "Test.php", ".test.", ".spec.")

# Where a change usually lands. A framework's config folder is noise next to these.
_WORK_DIRS = ("tests", "test", "src", "lib", "app", "libraries", "models", "controllers",
              "services", "handlers", "domain", "core", "api")

# The code a task is likely to touch, ahead of the plumbing around it.
_CORE_DIRS = ("src", "lib", "libraries", "services", "domain", "core", "handlers")

_MAX_MAP_FILES = 40
_MAX_MAP_LINES = 28
_MAX_CHECKLIST = 30


def _is_test_file(name: str) -> bool:
    return any(hint in name for hint in _TEST_HINTS)


def repo_map(root: str | Path, max_files: int = _MAX_MAP_FILES) -> str:
    """A bounded map of the repository: entry points, source files, test files.

    Returns an empty string when the tree says nothing useful (empty repo), so the
    caller can skip the snippet rather than send a header with nothing under it.
    """
    root = Path(root)
    if not root.is_dir():
        return ""

    entries: list[tuple[int, str]] = []  # (priority, relative path) — lower sorts first
    scanned = 0

    for path in sorted(root.rglob("*"), key=lambda p: str(p)):
        # Count what we looked at, not what we kept: a cap on kept entries would stop the
        # walk inside the first big directory and never reach tests/ that sorts after it.
        scanned += 1
        if scanned > 20000:
            break
        relative = path.relative_to(root)
        if any(part in _SKIP_DIRS for part in relative.parts):
            continue
        if not path.is_file():
            continue

        depth = len(relative.parts)
        if depth > 4:
            continue

        name = path.name
        if name.startswith("."):
            continue
        if name.lower().endswith(_HEAVY_SUFFIXES):
            continue
        parents = {part.lower() for part in relative.parts[:-1]}
        if "config" in parents and "tests" not in parents:
            continue  # framework configuration: readable, but never where a task lands
        if name in _ENTRY_POINTS:
            priority = 0
        elif _is_test_file(name):
            priority = 1
        elif parents & set(_CORE_DIRS):
            priority = 2
        elif parents & set(_WORK_DIRS):
            priority = 3
        elif depth == 1:
            priority = 4
        else:
            priority = 5
        entries.append((priority, str(relative)))

    if not entries:
        return ""

    entries.sort()
    lines = [f"repo map ({len(entries)} files, showing the ones that matter):"]
    for _, relative in entries[:_MAX_MAP_LINES]:
        lines.append(f"- {relative}")

    return "\n".join(lines)


def test_names(path: str | Path) -> list[str]:
    """Test function names a runner will execute, for Python and PHP files.

    Anything unreadable or unrecognised returns an empty list — the checklist is a
    hint, never a source of truth.
    """
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    if path.suffix == ".php":
        return re.findall(r"function\s+(test\w+)\s*\(", text)

    if path.suffix != ".py":
        return []

    try:
        tree = ast.parse(text)
    except SyntaxError:
        return re.findall(r"^\s*def\s+(test\w+)\s*\(", text, flags=re.MULTILINE)

    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            names.append(node.name)
    return names


def _contract_files(task: str, root: Path) -> list[Path]:
    """Test files the task names, else the repo's test files (bounded)."""
    named = re.findall(r"[\w./-]*tests?/[\w./-]+\.(?:py|php)|[\w./-]*Test\.php", task)
    found: list[Path] = []
    for candidate in named:
        path = (root / candidate).resolve()
        if path.is_file():
            found.append(path)
    if found:
        return found[:3]

    if not root.is_dir():
        return []

    discovered = [
        path
        for path in sorted(root.rglob("*"))
        if path.is_file()
        and _is_test_file(path.name)
        and not any(part in _SKIP_DIRS for part in path.relative_to(root).parts)
    ]
    return discovered[:3]


def contract_checklist(task: str, root: str | Path, max_items: int = _MAX_CHECKLIST) -> str:
    """The tests the gate will run, one per line, so the agent can self-audit.

    Empty when no test file can be found — an empty checklist is better than a
    header claiming a contract that does not exist.
    """
    root = Path(root)
    items: list[str] = []

    for path in _contract_files(task, root):
        try:
            relative = path.relative_to(root)
        except ValueError:
            relative = path
        for name in test_names(path):
            items.append(f"- [ ] {name}  ({relative})")
            if len(items) >= max_items:
                break
        if len(items) >= max_items:
            break

    if not items:
        return ""

    return (
        "contract checklist — the gate runs these; each must pass and none may be edited:\n"
        + "\n".join(items)
    )


def context_snippets(task: str, root: str | Path) -> list[str]:
    """The snippets to attach to a variant. Empty list when there is nothing to say."""
    snippets: list[str] = []
    for builder in (repo_map, contract_checklist):
        text = builder(task, root) if builder is contract_checklist else builder(root)
        if text:
            snippets.append(text)
    return snippets
