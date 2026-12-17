#!/usr/bin/env python3
"""Executable-bit gate: a shebang is a promise the index has to keep.

`ruff`'s `EXE001` says the same thing, and it is the rule that caught four test modules
committed with `#!/usr/bin/env python3` on files git stores as `100644`. But `EXE001` is a
Unix-only check: a Windows checkout cannot see a file mode, so the local sweep was green
while CI went red on the first push. This reads the mode out of the git index instead, so
the mistake dies on the turn it is made rather than after it is published.

Both directions matter. A shebang on a file nobody can execute is a comment pretending to
be a contract; an executable file with no shebang fails the moment it is run directly.

Usage:
    python tools/exec_bits.py

Exit codes: 0 every mode matches its first line, 1 at least one does not,
2 there is no git index to read.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
EXECUTABLE = "100755"
SHEBANG = b"#!"


def tracked_modes() -> list[tuple[str, str]]:
    """`(mode, path)` for every file in the index, so a staged rename is judged too."""
    completed = subprocess.run(
        ["git", "ls-files", "-s", "-z"],
        cwd=str(REPO_ROOT),
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0:
        return []
    entries: list[tuple[str, str]] = []
    for record in completed.stdout.split(b"\0"):
        if not record or b"\t" not in record:
            continue
        meta, raw_path = record.split(b"\t", 1)
        fields = meta.split()
        if len(fields) < 3:
            continue
        entries.append((fields[0].decode("ascii"), raw_path.decode("utf-8", "replace")))
    return entries


def main() -> int:
    entries = tracked_modes()
    if not entries:
        print("exec_bits: no git index to read")
        return 2

    problems: list[str] = []
    for mode, relative in entries:
        shebang = False
        try:
            with (REPO_ROOT / relative).open("rb") as handle:
                shebang = handle.readline().startswith(SHEBANG)
        except OSError:
            # A path the index names but this checkout does not hold (a sparse checkout,
            # a submodule pointer) is not a failure: it cannot be judged, and pretending
            # it passed would be the same silent skip this gate exists to prevent.
            problems.append(f"{relative}: in the index but missing from this checkout")
            continue
        if shebang and mode != EXECUTABLE:
            problems.append(f"{relative}: carries a shebang but git stores it as {mode}")
        elif mode == EXECUTABLE and not shebang:
            problems.append(f"{relative}: stored executable but carries no shebang")

    for problem in problems:
        print(f"exec_bits: {problem}")
    if problems:
        print(
            "exec_bits: fix with `git update-index --chmod=+x <path>`, or delete the shebang "
            "from a file that is imported rather than run."
        )
        return 1
    print(f"exec_bits: {len(entries)} tracked file(s), every mode matches its first line")
    return 0


if __name__ == "__main__":
    sys.exit(main())
