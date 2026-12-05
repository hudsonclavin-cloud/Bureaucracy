"""The project has to work from a Windows checkout as well as a Linux one.

It did not: Git's CRLF conversion broke every evidence digest, derive scripts
wrote backslash paths into committed evidence, and text read or written with
the platform's default code page failed on the first character outside it.
Development mostly happens on Linux, where none of that shows, so each rule is
pinned here.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CODE = sorted(list((PROJECT_ROOT / "data_pipeline").rglob("*.py")) + list((PROJECT_ROOT / "scripts").glob("*.py")))
TESTS = sorted((PROJECT_ROOT / "tests").glob("*.py"))
# A repository path written with Windows separators, as it appears inside JSON.
BACKSLASH_PATH = re.compile(r"\b(?:tests|data|output|scripts|docs)\\\\[A-Za-z0-9_.-]+")


def _keyword(call: ast.Call, name: str):
    return next((k.value for k in call.keywords if k.arg == name), None)


def _text_mode(call: ast.Call) -> str | None:
    """The mode string of an open()-like call that opens a text file, else None."""
    func = call.func
    if isinstance(func, ast.Name) and func.id in ("open", "NamedTemporaryFile"):
        position = 1 if func.id == "open" else 0
        default = "r" if func.id == "open" else "w+b"
    elif isinstance(func, ast.Attribute) and func.attr == "open" and isinstance(func.value, (ast.Name, ast.Attribute)):
        # Path.open(mode, ...). Modules with their own open() take other first
        # arguments, so only a literal mode string counts below.
        position, default = 0, None
    else:
        return None
    node = call.args[position] if len(call.args) > position else _keyword(call, "mode")
    mode = node.value if isinstance(node, ast.Constant) else (default if node is None else None)
    if not isinstance(mode, str) or "b" in mode or not mode or set(mode) - set("rwaxt+"):
        return None
    return mode


def _calls(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call):
            yield node


class WritersWriteLineFeeds(unittest.TestCase):
    def test_no_writer_leaves_the_line_ending_to_the_platform(self) -> None:
        offenders = []
        for path in CODE:
            for call in _calls(path):
                name = f"{path.relative_to(PROJECT_ROOT).as_posix()}:{call.lineno}"
                if isinstance(call.func, ast.Attribute) and call.func.attr == "write_text":
                    offenders.append(f"{name} write_text (use write_bytes(text.encode('utf-8')))")
                    continue
                mode = _text_mode(call)
                if mode and set(mode) & set("wax") and _keyword(call, "newline") is None:
                    offenders.append(f"{name} opens for writing without newline=")
        self.assertEqual(offenders, [])


class TextIsReadAndWrittenAsUtf8(unittest.TestCase):
    def test_every_text_open_names_its_encoding(self) -> None:
        offenders = []
        for path in CODE + TESTS:
            for call in _calls(path):
                name = f"{path.relative_to(PROJECT_ROOT).as_posix()}:{call.lineno}"
                if isinstance(call.func, ast.Attribute) and call.func.attr == "read_text":
                    if not call.args and _keyword(call, "encoding") is None:
                        offenders.append(f"{name} read_text() without encoding=")
                    continue
                if _text_mode(call) and _keyword(call, "encoding") is None:
                    offenders.append(f"{name} opens text without encoding=")
        self.assertEqual(offenders, [])


class CommittedDataUsesForwardSlashes(unittest.TestCase):
    def test_no_module_spells_a_relative_path_with_the_platforms_separator(self) -> None:
        offenders = []
        for path in CODE:
            for call in _calls(path):
                if (isinstance(call.func, ast.Name) and call.func.id == "str" and call.args
                        and isinstance(call.args[0], ast.Call) and getattr(call.args[0].func, "attr", None) == "relative_to"):
                    offenders.append(f"{path.relative_to(PROJECT_ROOT).as_posix()}:{call.lineno} (use .as_posix())")
        self.assertEqual(offenders, [])

    def test_no_evidence_or_published_file_names_a_path_with_backslashes(self) -> None:
        offenders = []
        files = sorted((PROJECT_ROOT / "data" / "verification").glob("*.json")) + sorted((PROJECT_ROOT / "output").glob("*.json"))
        for path in files:
            found = BACKSLASH_PATH.search(path.read_text(encoding="utf-8"))
            if found:
                offenders.append(f"{path.relative_to(PROJECT_ROOT).as_posix()}: {found.group(0)}")
        self.assertEqual(offenders, [])


class PipedOutputSurvivesAWindowsCodePage(unittest.TestCase):
    """Redirected on Windows, stdout is cp1252: these two quote documents that
    use characters it lacks, and died after deciding everything."""

    def test_the_derive_steps_that_quote_such_documents_finish(self) -> None:
        env = {**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"}
        for script in ("derive_tier_reference_pay_evidence.py", "derive_military_pay_evidence.py"):
            proc = subprocess.run([sys.executable, str(PROJECT_ROOT / "scripts" / script), "--dry-run"],
                                  cwd=str(PROJECT_ROOT), env=env, capture_output=True, timeout=600)
            self.assertEqual(proc.returncode, 0, proc.stderr[-600:])


class WhatTheCyclePipesIsUtf8(unittest.TestCase):
    """The update cycle reads its steps' output through a pipe, and the change
    history reads the committed graph out of git: neither may depend on the
    platform's code page."""

    def test_a_step_may_print_characters_the_code_page_lacks(self) -> None:
        from scripts.update_cycle import run

        said = chr(0x2212) + chr(0x2060)
        step = run([sys.executable, "-c", "import sys; print(sys.flags.utf8_mode, chr(0x2212) + chr(0x2060))"])
        self.assertEqual(step["exit"], 0, step["tail"])
        self.assertIn("1 " + said, step["tail"])

    def test_a_step_that_fails_keeps_its_own_exit_code_and_output(self) -> None:
        from scripts.update_cycle import run

        step = run([sys.executable, "-c", "import sys; print(chr(0x2212)); sys.exit(3)"])
        self.assertEqual(step["exit"], 3)
        self.assertIn(chr(0x2212), step["tail"])

    @unittest.skipUnless(shutil.which("git") and (PROJECT_ROOT / ".git").exists(), "needs a git checkout")
    def test_the_committed_graph_can_be_read_back_out_of_git(self) -> None:
        from scripts.build_change_history import committed_graph

        self.assertEqual((committed_graph() or {}).get("id"), "the-constitution-of-the-united-states")
        self.assertIsNone(committed_graph("no-such-ref"))


@unittest.skipUnless(shutil.which("git") and (PROJECT_ROOT / ".git").exists(), "needs a git checkout")
class LineEndingsAreFixedByAttributes(unittest.TestCase):
    def _attribute(self, name: str, path: str) -> str:
        out = subprocess.run(["git", "-C", str(PROJECT_ROOT), "check-attr", name, "--", path],
                             check=True, capture_output=True, text=True, encoding="utf-8").stdout
        return out.rsplit(":", 1)[1].strip()

    def test_fetched_evidence_is_never_converted(self) -> None:
        self.assertEqual(self._attribute("text", "tests/fixtures/uscode/senate_pay_order_2_usc_4571_govinfo2024.html"), "unset")

    def test_everything_else_checks_out_with_line_feeds(self) -> None:
        for path in ("README.md", "output/graph.json", "data/verification/evidence.json", "scripts/update_cycle.py"):
            self.assertEqual(self._attribute("eol", path), "lf", path)


if __name__ == "__main__":
    unittest.main()
