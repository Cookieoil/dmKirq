"""Contract tests for tools/exec_bits.py.

The gate exists because `ruff`'s `EXE001` cannot see a file mode on Windows, so the local
sweep was green while CI went red on the first push. Every case below is one of the four
states a tracked file can be in - and two of them are only visible to this gate on a
Windows checkout, which is exactly why it reads the index rather than the disk.

The script is copied into a throwaway repository, because it resolves the repository from
its own location and must never be pointed at the real one.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOLS = pathlib.Path(__file__).resolve().parents[1]
GIT = shutil.which("git")
SHEBANG = "#!/usr/bin/env python3\n"
BOM = b"\xef\xbb\xbf"


class ExecBitsTest(unittest.TestCase):
    def setUp(self) -> None:
        if not GIT:
            self.skipTest("git is required to write an index")
        self._dir = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self._dir.name)
        self.tools = self.root / "tools"
        self.tools.mkdir()
        shutil.copyfile(TOOLS / "exec_bits.py", self.tools / "exec_bits.py")
        self.git("init", "--quiet")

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

    def track(self, name: str, content: bytes, *, executable: bool = False) -> None:
        (self.root / name).write_bytes(content)
        self.git("add", "--", name)
        if executable:
            # `core.filemode` is false on a Windows checkout, so the mode only exists in the
            # index - which is the reason the gate reads `git ls-files -s`.
            self.git("update-index", "--chmod=+x", name)

    def run_gate(self) -> tuple[int, str]:
        completed = subprocess.run(
            [sys.executable, str(self.tools / "exec_bits.py")],
            cwd=str(self.root),
            check=False,
            capture_output=True,
            text=True,
        )
        return completed.returncode, completed.stdout + completed.stderr

    def test_a_shebang_on_a_file_stored_as_644_is_refused(self) -> None:
        self.track("script.py", SHEBANG.encode("utf-8"))
        code, output = self.run_gate()
        self.assertEqual(code, 1, output)
        self.assertIn("stores it as 100644", output)

    def test_an_executable_file_with_no_shebang_is_refused(self) -> None:
        self.track("script.py", b"print(1)\n", executable=True)
        code, output = self.run_gate()
        self.assertEqual(code, 1, output)
        self.assertIn("carries no shebang", output)

    def test_matching_modes_pass(self) -> None:
        self.track("run.py", SHEBANG.encode("utf-8"), executable=True)
        self.track("data.txt", b"plain\n")
        code, output = self.run_gate()
        self.assertEqual(code, 0, output)
        self.assertIn("every mode matches", output)

    def test_a_utf8_bom_is_refused(self) -> None:
        # `.editorconfig` declares `charset = utf-8`; a BOM moves the shebang off offset
        # zero, and no other gate in the sweep reads the first bytes of a tracked file.
        self.track("script.py", BOM + SHEBANG.encode("utf-8"), executable=True)
        code, output = self.run_gate()
        self.assertEqual(code, 1, output)
        self.assertIn("UTF-8 BOM", output)

    def test_no_git_index_cannot_be_read(self) -> None:
        # `2`, not `0`: outside a repository the gate cannot judge, and a gate that cannot
        # judge must never look like a pass.
        lonely = tempfile.TemporaryDirectory()
        self.addCleanup(lonely.cleanup)
        tools = pathlib.Path(lonely.name) / "tools"
        tools.mkdir()
        shutil.copyfile(TOOLS / "exec_bits.py", tools / "exec_bits.py")
        completed = subprocess.run(
            [sys.executable, str(tools / "exec_bits.py")],
            cwd=lonely.name,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 2, completed.stdout + completed.stderr)


if __name__ == "__main__":
    unittest.main()