"""Contract tests for tools/verify_done.ps1 - the stop gate.

This gate is the only thing standing between "the sweep was green" and "the sweep was
green over the bytes in this commit", and it has already failed open once: a ledger whose
header collapsed onto a single line was parsed as if it carried no digest, and the
freshness comparison was skipped rather than refused. These tests exist so that failure
cannot come back silently - every case below asserts a *refusal*, except the one that
asserts a clean tree is accepted.

The scripts are copied into a throwaway repository, because `verify_done.ps1` resolves the
repository from its own location and must never be pointed at the real one.
"""

from __future__ import annotations

import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

TOOLS = pathlib.Path(__file__).resolve().parents[1]
PWSH = shutil.which("pwsh")
GIT = shutil.which("git")

DIGEST_SCRIPT = (
    '. "$PSScriptRoot/gitstate.ps1"\n'
    '"head=$(Get-HeadSha)"\n'
    '"tree=$(Get-WorktreeDigest)"\n'
    '"index=$(Get-IndexTree)"\n'
)

GATES = (
    "Python lint",
    "Python tests",
    "Doc links",
    "Env safety",
    "Secret scan",
    "Web lint",
    "Workflow lint",
)


class StopGateTest(unittest.TestCase):
    def setUp(self) -> None:
        if not PWSH or not GIT:
            self.skipTest("pwsh and git are both required")
        self._dir = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._dir.name)
        self.tools = self.root / "tools"
        self.tools.mkdir()
        for name in ("verify_done.ps1", "gitstate.ps1"):
            shutil.copyfile(TOOLS / name, self.tools / name)
        (self.tools / "digest.ps1").write_text(DIGEST_SCRIPT, encoding="utf-8")
        (self.root / "reports").mkdir()
        (self.root / ".gitignore").write_text("reports/\n", encoding="utf-8")
        (self.root / "README.md").write_text("hello\n", encoding="utf-8")
        self.git("init", "--quiet")
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", "seed")

    def tearDown(self) -> None:
        self._dir.cleanup()

    def git(self, *arguments: str) -> str:
        completed = subprocess.run(
            [GIT, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *arguments],
            cwd=str(self.root),
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout

    def digests(self) -> dict[str, str]:
        completed = subprocess.run(
            [PWSH, "-NoProfile", "-File", str(self.tools / "digest.ps1")],
            cwd=str(self.root),
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        found = {}
        for line in completed.stdout.splitlines():
            match = re.match(r"^(head|tree|index)=(.*)$", line.strip())
            if match:
                found[match.group(1)] = match.group(2)
        self.assertEqual(set(found), {"head", "tree", "index"}, completed.stdout)
        return found

    def write_ledger(self, *, tree: str | None = None, failing: str | None = None) -> None:
        values = self.digests()
        lines = [
            "# scope: full",
            "# head:  " + values["head"],
            "# tree:  " + (tree if tree is not None else values["tree"]),
            "# index: " + values["index"],
            "# when:  2026-01-01T00:00:00Z",
        ]
        for gate in GATES:
            lines.append(("FAIL" if gate == failing else "PASS") + "\t" + gate)
        ledger = self.root / "reports" / "last_gate_summary.txt"
        ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def run_gate(self, *arguments: str) -> tuple[int, str]:
        completed = subprocess.run(
            [PWSH, "-NoProfile", "-File", str(self.tools / "verify_done.ps1"), *arguments],
            cwd=str(self.root),
            check=False,
            capture_output=True,
            text=True,
        )
        return completed.returncode, completed.stdout + completed.stderr

    def test_no_ledger_cannot_be_read_as_verified(self) -> None:
        code, output = self.run_gate()
        self.assertEqual(code, 2, output)
        self.assertNotIn("VERIFIED", output)

    def test_a_clean_tree_is_verified(self) -> None:
        self.write_ledger()
        code, output = self.run_gate("-Strict")
        self.assertEqual(code, 0, output)
        self.assertIn("VERIFIED", output)

    def test_a_changed_tree_is_refused(self) -> None:
        self.write_ledger()
        (self.root / "README.md").write_text("edited\n", encoding="utf-8")
        code, output = self.run_gate("-Strict")
        self.assertEqual(code, 1, output)
        self.assertNotIn("VERIFIED", output)

    def test_a_second_edit_to_an_already_dirty_file_is_refused(self) -> None:
        # The shape that failed open, and the ordinary developer loop: the file is already
        # dirty when the sweep runs, so a digest built from `git status` sees `M README.md`
        # before and after and cannot tell that the bytes changed a second time.
        (self.root / "README.md").write_text("edited before the sweep\n", encoding="utf-8")
        self.write_ledger()
        (self.root / "README.md").write_text("broken after the sweep\n", encoding="utf-8")
        code, output = self.run_gate("-Strict")
        self.assertEqual(code, 1, output)
        self.assertNotIn("VERIFIED", output)

    def test_an_untracked_file_whose_content_changes_is_refused(self) -> None:
        # An untracked path is `?? notes.md` whatever it contains, so a path-shaped digest
        # was blind to content inside it as well.
        (self.root / "notes.md").write_text("first\n", encoding="utf-8")
        self.write_ledger()
        (self.root / "notes.md").write_text("second\n", encoding="utf-8")
        code, output = self.run_gate("-Strict")
        self.assertEqual(code, 1, output)
        self.assertNotIn("VERIFIED", output)

    def test_a_vietnamese_untracked_file_whose_content_changes_is_refused(self) -> None:
        # This is a Vietnamese wiki, and `git ls-files` C-quotes a non-ASCII path as
        # `"b\303\240i.md"` under the default `core.quotePath=true`. That quoted string is not
        # a path anything can open, the per-file `git hash-object` failed, and the digest
        # recorded the constant `unreadable` - so a draft named in Vietnamese was invisible to
        # this gate for its whole life. Every other fixture here is ASCII, which is exactly how
        # that survived a review that had already found one fail-open in the same function.
        for relative in ("bài-nháp.md", "thư mục/bài.css"):
            with self.subTest(path=relative):
                draft = self.root / relative
                draft.parent.mkdir(parents=True, exist_ok=True)
                draft.write_text("first\n", encoding="utf-8")
                self.write_ledger()
                draft.write_text("second\n", encoding="utf-8")
                code, output = self.run_gate("-Strict")
                self.assertEqual(code, 1, output)
                self.assertNotIn("VERIFIED", output)
                draft.unlink()

    def test_a_new_untracked_file_is_refused(self) -> None:
        self.write_ledger()
        (self.root / "notes.md").write_text("new\n", encoding="utf-8")
        code, output = self.run_gate("-Strict")
        self.assertEqual(code, 1, output)

    def test_a_ledger_without_a_tree_digest_is_refused(self) -> None:
        self.write_ledger(tree="")
        code, output = self.run_gate("-Strict")
        self.assertEqual(code, 2, output)
        self.assertNotIn("VERIFIED", output)

    def test_a_wrong_tree_digest_is_refused(self) -> None:
        self.write_ledger(tree="0" * 64)
        code, output = self.run_gate("-Strict")
        self.assertEqual(code, 1, output)

    def test_a_failing_gate_is_refused(self) -> None:
        self.write_ledger(failing="Secret scan")
        code, output = self.run_gate()
        self.assertEqual(code, 1, output)
        self.assertIn("Secret scan", output)

    def test_strict_refuses_a_fast_scope_ledger(self) -> None:
        self.write_ledger()
        ledger = self.root / "reports" / "last_gate_summary.txt"
        ledger.write_text(
            ledger.read_text(encoding="utf-8").replace("# scope: full", "# scope: fast"),
            encoding="utf-8",
        )
        code, output = self.run_gate("-Strict")
        self.assertEqual(code, 1, output)
        self.assertIn("full sweep", output)

    def test_staged_judges_the_index(self) -> None:
        self.write_ledger()
        self.git("add", "-A")
        code, output = self.run_gate("-Staged")
        self.assertEqual(code, 0, output)
        (self.root / "extra.md").write_text("staged later\n", encoding="utf-8")
        self.git("add", "-A")
        code, output = self.run_gate("-Staged")
        self.assertEqual(code, 1, output)

    def test_a_single_line_header_is_still_read(self) -> None:
        # The exact shape that made this gate report VERIFIED over an unjudged tree: all
        # four header keys on one line, because PowerShell's `,` binds tighter than `+`.
        values = self.digests()
        header = (
            "# scope: full # head: %s # tree: %s # index: %s # when: 2026-01-01T00:00:00Z"
            % (values["head"], "0" * 64, values["index"])
        )
        lines = [header] + ["PASS\t" + gate for gate in GATES]
        ledger = self.root / "reports" / "last_gate_summary.txt"
        ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")
        code, output = self.run_gate("-Strict")
        self.assertEqual(code, 1, output)
        self.assertNotIn("VERIFIED", output)


if __name__ == "__main__":
    unittest.main()

