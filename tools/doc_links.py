#!/usr/bin/env python3
"""Doc-rot gate: a repository path a steering document names must still exist.

`AGENTS.md`, `.clinerules` and everything under `.agents/` are the instructions an agent
acts on, and a path written there is a promise: if `tools/preflight.ps1` is gone, the
sentence that sends a reader to it is wrong. Nothing else in the repository ever reads
those files, so a rename or a delete leaves the steering text pointing at nothing, and
the cost lands on the next session as a reference it has to resolve by hand before it can
trust any of the surrounding prose.

What counts as a promise:
  * a markdown link target, `[text](path)`, with any `#anchor` dropped
  * a backticked token shaped like a repository path, i.e. it contains a `/` and ends
    with a known source/config extension

What is deliberately ignored: a directory (`tools/`), a glob or template
(`tools/<module>_test.py`), and a token carrying arguments
(``python tools/doc_links.py --root .``) - none of those names one file.

Spelling is checked segment by segment too, because this gate has to answer for a
case-sensitive Linux runner as well as a Windows checkout that would resolve either
spelling happily (`docs/readme.md` for `Docs/README.md` reads as a pass here and as a 404
there). A path git ignores is not judged: no clone carries it, so naming it promises
nothing.

Usage:
    python tools/doc_links.py            # repo root inferred from this file
    python tools/doc_links.py --root .   # explicit root

Exit codes: 0 every named path resolves, 1 at least one does not.
"""

from __future__ import annotations

import argparse
import pathlib
import posixpath
import re
import subprocess
import sys

DOC_FILES = ("AGENTS.md", ".clinerules")
DOC_DIRS = (".agents",)

# An extension is what tells a path apart from a sentence: without one, `tools/` and
# `see the runbooks folder` would be indistinguishable.
PATH_EXTENSIONS = (
    ".md",
    ".py",
    ".ps1",
    ".sh",
    ".yml",
    ".yaml",
    ".toml",
    ".json",
    ".cfg",
    ".css",
    ".js",
    ".mjs",
    ".html",
    ".txt",
    ".example",
)

# A repository path: at least one `/`, and no space, glob, brace or angle bracket -
# each of those marks a shape or a command rather than one file.
PATH_SHAPE = re.compile(r"^\.{0,2}/?[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+$")
MARKDOWN_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
BACKTICK = re.compile(r"`([^`\n]+)`")
EXTERNAL_PREFIXES = ("http://", "https://", "mailto:", "#")


def _documents(root: pathlib.Path) -> list[pathlib.Path]:
    """Every steering document, in a stable order so two runs agree."""
    found: list[pathlib.Path] = []
    for name in DOC_FILES:
        candidate = root / name
        if candidate.is_file():
            found.append(candidate)
    for directory in DOC_DIRS:
        base = root / directory
        if base.is_dir():
            found.extend(sorted(p for p in base.rglob("*") if p.is_file()))
    return found


def _git_ignored(root: pathlib.Path, relative: str) -> bool:
    """True when no clone would carry this path, so naming it promises nothing.

    A checkout with no git (or no git on PATH) answers `False`: the fallback is to judge
    the path, which is the noisy direction rather than the silent one.
    """
    completed = subprocess.run(
        ["git", "check-ignore", "--quiet", "--", relative],
        cwd=str(root),
        check=False,
        capture_output=True,
    )
    return completed.returncode == 0


def _resolves(root: pathlib.Path, relative: str) -> bool:
    """Exact-case resolution, so a Windows checkout cannot pass a Linux 404."""
    current = root
    for part in relative.split("/"):
        if not part:
            continue
        try:
            entry = next((child for child in current.iterdir() if child.name == part), None)
        except OSError:
            return False
        if entry is None:
            return False
        current = entry
    return True


def _candidate_paths(document_relative: str, promise: str) -> list[str]:
    """Where a promise may legitimately point, as repo-relative posix paths.

    Both shapes are real prose. A markdown link is written relative to the document that
    carries it (`.agents/README.md` -> `runbooks/wikidot-safety.md`), while a backticked
    command names a path from the repository root (`tools/preflight.ps1`) wherever it
    appears. Judging only the root form reported four broken promises in a tree where
    every file existed - the first thing this gate did on real content. The document
    directory is tried first because that is the stricter reading, then the root.
    """
    directory = posixpath.dirname(document_relative)
    candidates: list[str] = []
    for base in (directory, "."):
        joined = posixpath.normpath(posixpath.join(base, promise))
        if joined.startswith(".."):
            continue
        if joined not in candidates:
            candidates.append(joined)
    return candidates


def _candidates(text: str) -> list[str]:
    """Every promised path in one document, in the order the reader meets it."""
    promises: list[str] = []

    for target in MARKDOWN_LINK.findall(text):
        promises.append(target.split("#", 1)[0])

    for token in BACKTICK.findall(text):
        stripped = token.strip()
        if " " in stripped:
            continue
        if any(stripped.startswith(prefix) for prefix in EXTERNAL_PREFIXES):
            continue
        if not stripped.endswith(PATH_EXTENSIONS):
            continue
        if not PATH_SHAPE.match(stripped):
            continue
        promises.append(stripped)

    return promises


def check(root: pathlib.Path) -> list[tuple[str, str, str]]:
    """Return `(document, promise, reason)` for every broken promise."""
    broken: list[tuple[str, str, str]] = []
    for document in _documents(root):
        name = document.relative_to(root).as_posix()
        try:
            text = document.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            broken.append((name, "<unreadable>", str(error)))
            continue
        for promise in _candidates(text):
            if not promise:
                continue
            candidates = _candidate_paths(name, promise)
            if not candidates:
                broken.append((name, promise, "points outside the repository"))
                continue
            resolved = False
            for candidate in candidates:
                if _git_ignored(root, candidate) or _resolves(root, candidate):
                    resolved = True
                    break
            if not resolved:
                broken.append((name, promise, "does not resolve"))
    return broken


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Every path a steering document names must exist.")
    parser.add_argument("--root", default=str(pathlib.Path(__file__).resolve().parents[1]))
    args = parser.parse_args(argv)

    root = pathlib.Path(args.root).resolve()
    if not root.is_dir():
        print(f"doc_links: root does not exist: {root}", file=sys.stderr)
        return 1

    broken = check(root)
    for document, promise, reason in broken:
        print(f"doc_links: {document} names {promise!r}, which {reason}")
    if broken:
        print(f"doc_links: {len(broken)} broken promise(s)")
        return 1
    print(f"doc_links: {len(_documents(root))} steering document(s), every named path resolves")
    return 0


if __name__ == "__main__":
    sys.exit(main())

