"""The free context a trial gets: a repo map and the contract checklist."""

from __future__ import annotations

from pathlib import Path

from dacode.harness.context import (
    context_snippets,
    contract_checklist,
    repo_map,
    test_names as read_test_names,
)


def _tree(root: Path) -> Path:
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / ".venv" / "lib").mkdir(parents=True)
    (root / "node_modules" / "pkg").mkdir(parents=True)

    (root / "src" / "app.py").write_text("def main():\n    return 1\n", encoding="utf-8")
    (root / "src" / "utils.py").write_text("X = 1\n", encoding="utf-8")
    (root / "main.py").write_text("from src.app import main\n", encoding="utf-8")
    (root / "tests" / "test_gate.py").write_text(
        "def test_first():\n    assert True\n\n\ndef test_second():\n    assert True\n",
        encoding="utf-8",
    )
    (root / ".venv" / "lib" / "site.py").write_text("NO = 1\n", encoding="utf-8")
    (root / "node_modules" / "pkg" / "index.js").write_text("var x = 1;\n", encoding="utf-8")
    return root


def test_the_map_names_the_files_that_matter_and_skips_the_noise(tmp_path: Path):
    root = _tree(tmp_path)

    text = repo_map(root)

    assert "main.py" in text
    assert "tests/test_gate.py" in text
    assert "src/app.py" in text
    # The environment and the dependency tree are never worth the context.
    assert ".venv" not in text
    assert "node_modules" not in text


def test_the_map_is_empty_for_an_empty_repo(tmp_path: Path):
    assert repo_map(tmp_path) == ""


def test_test_names_reads_python_and_php(tmp_path: Path):
    py = tmp_path / "test_x.py"
    py.write_text(
        "import unittest\n\nclass T(unittest.TestCase):\n    def test_method(self):\n        pass\n",
        encoding="utf-8",
    )
    assert "test_method" in read_test_names(py)

    php = tmp_path / "QuotationTest.php"
    php.write_text(
        "<?php\nfinal class QuotationTest extends TestCase {\n"
        "    public function test_the_total_closes(): void {}\n"
        "    public function helper(): void {}\n}\n",
        encoding="utf-8",
    )
    assert read_test_names(php) == ["test_the_total_closes"]


def test_the_checklist_names_the_contract_the_task_points_at(tmp_path: Path):
    root = _tree(tmp_path)

    text = contract_checklist("make tests/test_gate.py pass", root)

    assert "test_first" in text
    assert "test_second" in text
    assert "tests/test_gate.py" in text
    assert "none may be edited" in text


def test_the_checklist_is_empty_when_there_is_no_test_file(tmp_path: Path):
    (tmp_path / "module.py").write_text("X = 1\n", encoding="utf-8")

    assert contract_checklist("change the module", tmp_path) == ""


def test_both_snippets_are_offered_and_the_gate_is_untouched(tmp_path: Path):
    root = _tree(tmp_path)

    snippets = context_snippets("make tests/test_gate.py pass", root)

    assert len(snippets) == 2
    assert snippets[0].startswith("repo map")
    assert snippets[1].startswith("contract checklist")
    # Nothing here may claim a verdict: the gate owns pass/fail.
    joined = "\n".join(snippets).lower()
    assert "pass/fail" not in joined
    assert "the gate runs these" in joined
