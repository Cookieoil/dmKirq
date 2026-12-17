#!/usr/bin/env python3
"""Contract tests for tools/doc_links.py.

The gate only earns its keep if it fails on the shapes that actually rot and stays quiet
on the shapes that only look like paths. Each case below is one of those shapes, taken
from the prose this repository really writes (`reports/last_gate_summary.txt`,
`python tools/preflight.ps1 -Summary`, `tools/`).
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import doc_links  # noqa: E402


class DocLinksTest(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._dir.name)
        (self.root / "tools").mkdir()
        (self.root / "tools" / "preflight.ps1").write_text("", encoding="utf-8")
        (self.root / "AGENTS.md").write_text("", encoding="utf-8")
        self.git = shutil.which("git")

    def tearDown(self) -> None:
        self._dir.cleanup()

    def steering(self, text: str) -> list[tuple[str, str, str]]:
        (self.root / "AGENTS.md").write_text(text, encoding="utf-8")
        return doc_links.check(self.root)

    def git_repository(self, ignore: str = "") -> None:
        if not self.git:
            self.skipTest("git not on PATH")
        completed = subprocess.run(
            [self.git, "init", "--quiet", str(self.root)], check=False, capture_output=True
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        if ignore:
            (self.root / ".gitignore").write_text(ignore, encoding="utf-8")

    def test_a_named_path_that_exists_resolves(self) -> None:
        self.assertEqual(self.steering("See `tools/preflight.ps1` first.\n"), [])

    def test_a_named_path_that_is_gone_is_reported(self) -> None:
        broken = self.steering("See `tools/deleted.ps1` first.\n")
        self.assertEqual(len(broken), 1)
        self.assertIn("tools/deleted.ps1", broken[0][1])

    def test_a_markdown_link_resolves_and_keeps_no_anchor(self) -> None:
        self.assertEqual(self.steering("Read [the gate](tools/preflight.ps1#usage).\n"), [])
        broken = self.steering("Read [the gate](tools/missing.ps1#usage).\n")
        self.assertEqual(len(broken), 1)
        self.assertEqual(broken[0][1], "tools/missing.ps1")

    def test_case_must_match_for_the_linux_runner(self) -> None:
        self.assertEqual(len(self.steering("See `tools/PREFLIGHT.ps1`.\n")), 1)

    def test_a_directory_is_not_a_promise(self) -> None:
        self.assertEqual(self.steering("Everything lives in `tools/` for now.\n"), [])

    def test_a_command_with_arguments_is_not_a_promise(self) -> None:
        self.assertEqual(self.steering("Run `python tools/preflight.ps1 -Summary`.\n"), [])

    def test_a_glob_or_template_is_not_a_promise(self) -> None:
        self.assertEqual(self.steering("Each `tools/<name>_test.py` mirrors one gate.\n"), [])

    def test_a_url_is_not_a_promise(self) -> None:
        self.assertEqual(
            self.steering("Official org: https://github.com/SCP-VN-Tech and `https://scp-vn.wikidot.com/`.\n"),
            [],
        )

    def test_a_gitignored_path_is_not_judged(self) -> None:
        self.git_repository("reports/\n")
        (self.root / "reports").mkdir()
        self.assertEqual(self.steering("The ledger is `reports/last_gate_summary.txt`.\n"), [])

    def test_a_tracked_path_inside_a_git_repository_is_still_judged(self) -> None:
        self.git_repository("reports/\n")
        broken = self.steering("See `tools/missing.ps1`.\n")
        self.assertEqual(len(broken), 1)

    def test_a_link_is_resolved_relative_to_its_own_document(self) -> None:
        (self.root / ".agents" / "runbooks").mkdir(parents=True)
        (self.root / ".agents" / "runbooks" / "safety.md").write_text("", encoding="utf-8")
        (self.root / ".agents" / "README.md").write_text(
            "Read [safety](runbooks/safety.md) first.\n", encoding="utf-8"
        )
        self.assertEqual(self.steering(""), [])

    def test_a_link_may_step_up_out_of_its_own_directory(self) -> None:
        (self.root / ".agents").mkdir()
        (self.root / ".agents" / "README.md").write_text(
            "See [the template](../.github/PULL_REQUEST_TEMPLATE.md).\n", encoding="utf-8"
        )
        (self.root / ".github").mkdir()
        (self.root / ".github" / "PULL_REQUEST_TEMPLATE.md").write_text("", encoding="utf-8")
        self.assertEqual(self.steering(""), [])

    def test_a_root_shaped_path_inside_a_nested_document_still_resolves(self) -> None:
        (self.root / ".agents").mkdir()
        (self.root / ".agents" / "README.md").write_text(
            "Run `tools/preflight.ps1`.\n", encoding="utf-8"
        )
        self.assertEqual(self.steering(""), [])

    def test_a_link_that_steps_outside_the_repository_is_reported(self) -> None:
        (self.root / ".agents").mkdir()
        (self.root / ".agents" / "README.md").write_text(
            "See [outside](../../etc/passwd.md).\n", encoding="utf-8"
        )
        broken = self.steering("")
        self.assertEqual(len(broken), 1)
        self.assertIn("outside the repository", broken[0][2])

    def test_every_steering_document_is_scanned(self) -> None:
        (self.root / ".clinerules").write_text("See `tools/gone.ps1`.\n", encoding="utf-8")
        (self.root / ".agents").mkdir()
        (self.root / ".agents" / "README.md").write_text("See `tools/also-gone.ps1`.\n", encoding="utf-8")
        broken = self.steering("")
        self.assertEqual({document for document, _, _ in broken}, {".clinerules", ".agents/README.md"})


if __name__ == "__main__":
    unittest.main()
