#!/usr/bin/env python3
"""Production write interlock for the SCP-VN Wikidot work.

Why this exists as code rather than a sentence in `AGENTS.md`: an instruction "do not
touch the main wiki" is a rule an agent has to *remember*, and the failure it prevents is
exactly the one nobody replays by hand - one script run against the wrong host, once.
This module turns the rule into a boolean any script, hook, test or human can ask:

  * `scp-vn.wikidot.com` (the live Vietnamese branch) refuses every write unless the
    caller passes `allow_production_write=True` **and** `WIKIDOT_PROD_WRITE=1` is set in
    the environment for that one deliberate run.
  * `scp-sandbox-N.wikidot.com` (the SCP sandbox wikis) accept writes; that is what a
    sandbox is for.
  * Any other host is `unknown`: reads are allowed, writes are refused.

A password never reaches a log line, an exception message or a `repr()`.

Usage:
    python tools/wikidot_guard.py --verify-ignored   # gate: .env.local is gitignored
    python tools/wikidot_guard.py --site sandbox     # print the resolved target
    python tools/wikidot_guard.py --site production --simulate-write

Exit codes: 0 the question was answered and the answer is safe, 1 it is not,
2 the request could not be answered (missing argument, unknown site).
"""

from __future__ import annotations

import argparse
import os
import pathlib
import re
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ENV_FILE_NAME = ".env.local"
EXAMPLE_FILE_NAME = ".env.example"

# The sandbox families this repository writes to. Verified live rather than assumed: the
# Vietnamese branch keeps its drafts on wikis that are *not* named after the EN sandbox -
# `theme:sus` on the live site includes `:scpvnsandbox3:theme:sus`, and
# `scpvnsandbox.wikidot.com` ("Trang Chủ - Trang Nháp SCP-VN") and
# `scp-vn-sandbox.wikidot.com` both resolve as SCP-VN draft wikis. Classifying those as
# `unknown` refused the write to the exact place the sandbox-first rule sends the work.
SANDBOX_PATTERNS = (
    re.compile(r"^scp-sandbox-\d+\.wikidot\.com$"),
    # The number is optional and may carry the same hyphen the EN family uses, because
    # `scp-vn-sandbox-3` is the spelling a contributor reaches for after writing
    # `scp-sandbox-3`. A trailing word (`scpvnsandboxevil`) is still not a sandbox.
    re.compile(r"^scp-?vn-?sandbox(?:-?\d+)?\.wikidot\.com$"),
)
PRODUCTION_HOSTS = frozenset({"scp-vn.wikidot.com", "scp-wiki-vn.wikidot.com"})

SANDBOX = "sandbox"
PRODUCTION = "production"
UNKNOWN = "unknown"

# The only variables a credential file may define. Anything else is a typo the guard
# would otherwise read as "unset", which is the same bug class as a feature flag whose
# misspelled key silently disables it.
KNOWN_KEYS = frozenset(
    {
        "WIKIDOT_SANDBOX_SITE",
        "WIKIDOT_SANDBOX_USER",
        "WIKIDOT_SANDBOX_PASS",
        "WIKIDOT_PROD_SITE",
        "WIKIDOT_PROD_USER",
        "WIKIDOT_PROD_PASS",
        "WIKIDOT_PROD_WRITE",
    }
)

ENV_LINE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")


class WriteBlocked(PermissionError):
    """Raised when a write targets a site the guard refuses to modify."""


class CredentialError(ValueError):
    """Raised when a credential file cannot be read as the shape this tool expects."""


def parse_env_text(text: str) -> dict[str, str]:
    """Parse a dotenv-shaped file: `KEY=VALUE`, optional `export`, optional quotes.

    Deliberately does no interpolation, no `${VAR}` expansion and no `source`: a
    credential file is data, and a parser that executes it turns a typo into a shell
    command. A line that is neither blank, a comment, nor `KEY=VALUE` is an error, not
    something to skip - silently dropping a malformed credential line is how a run ends
    up authenticating as nobody.
    """
    values: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = ENV_LINE.match(line)
        if not match:
            raise CredentialError(f"line {number}: expected KEY=VALUE, got {raw!r}")
        key, value = match.group(1), match.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def load_env(
    *,
    env_path: pathlib.Path | None = None,
    environ: dict[str, str] | None = None,
) -> dict[str, str]:
    """Merge the local credential file under the process environment.

    The process environment wins, so a file left with `WIKIDOT_PROD_WRITE=1` cannot
    silently outvote a shell that did not ask for it. A missing file is not an error:
    reading the wiki needs no credential, and CI has no file at all.
    """
    path = env_path if env_path is not None else REPO_ROOT / ENV_FILE_NAME
    values: dict[str, str] = {}
    if path.is_file():
        values.update(parse_env_text(path.read_text(encoding="utf-8")))
    source = os.environ if environ is None else environ
    for key in KNOWN_KEYS:
        if source.get(key):
            values[key] = source[key]
    return values


def classify_host(host: str) -> str:
    """Name what a host is, so the write rule has one place to consult."""
    name = (host or "").strip().lower()
    if not name:
        return UNKNOWN
    if any(pattern.match(name) for pattern in SANDBOX_PATTERNS):
        return SANDBOX
    if name in PRODUCTION_HOSTS:
        return PRODUCTION
    return UNKNOWN


class Site:
    """One Wikidot target. The password is excluded from every repr and str."""

    def __init__(self, host: str, user: str = "", password: str = "") -> None:
        self.host = host.strip().lower()
        self.kind = classify_host(self.host)
        self.user = user
        self._password = password

    @property
    def has_credentials(self) -> bool:
        return bool(self.user) and bool(self._password)

    def __repr__(self) -> str:
        return (
            f"Site(host={self.host!r}, kind={self.kind!r}, "
            f"user={self.user!r}, password=<redacted>)"
        )

    __str__ = __repr__

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Site):
            return NotImplemented
        return (self.host, self.kind, self.user) == (other.host, other.kind, other.user)

    def __hash__(self) -> int:
        return hash((self.host, self.kind, self.user))


def resolve_site(which: str, env: dict[str, str]) -> Site:
    """Build the target for `sandbox` or `production` from loaded values."""
    key = (which or "").strip().lower()
    if key.startswith("sandbox"):
        return Site(
            env.get("WIKIDOT_SANDBOX_SITE", "scp-sandbox-3.wikidot.com"),
            env.get("WIKIDOT_SANDBOX_USER", ""),
            env.get("WIKIDOT_SANDBOX_PASS", ""),
        )
    if key in ("prod", "production"):
        return Site(
            env.get("WIKIDOT_PROD_SITE", "scp-vn.wikidot.com"),
            env.get("WIKIDOT_PROD_USER", ""),
            env.get("WIKIDOT_PROD_PASS", ""),
        )
    raise CredentialError(f"unknown site {which!r}: expected 'sandbox' or 'production'")


def production_write_enabled(env: dict[str, str]) -> bool:
    """The opt-in is exactly the string `1`; a typo is off, never \"probably on\"."""
    return env.get("WIKIDOT_PROD_WRITE", "").strip() == "1"


def assert_write_allowed(
    site: Site,
    env: dict[str, str],
    *,
    allow_production_write: bool = False,
) -> None:
    """The interlock. Raises `WriteBlocked`; returns `None` when the write may proceed."""
    if site.kind == SANDBOX:
        return
    if site.kind == PRODUCTION:
        if allow_production_write and production_write_enabled(env):
            return
        raise WriteBlocked(
            f"refusing a write to the production wiki {site.host!r}. Writes there need both "
            "allow_production_write=True in the call and WIKIDOT_PROD_WRITE=1 in the shell for "
            "one deliberate run. Test on the sandbox first."
        )
    raise WriteBlocked(
        f"refusing a write to unclassified host {site.host!r}: no site in this repo owns it."
    )



def git_ignored(path: pathlib.Path) -> bool:
    """Ask git, not a pattern list, whether the credential file would be committed."""
    completed = subprocess.run(
        ["git", "check-ignore", "--quiet", str(path)],
        cwd=str(REPO_ROOT),
        check=False,
        capture_output=True,
    )
    return completed.returncode == 0


def verify_env_safety() -> list[str]:
    """Gate: the local credential file is ignored, and the committed example is empty.

    A `.env.local` that git does not ignore is a password one `git add .` away from a
    public repository. The example file is checked the other way round: a real value
    pasted into a template that *is* committed is the same leak with a friendlier name.
    """
    problems: list[str] = []
    local = REPO_ROOT / ENV_FILE_NAME
    example = REPO_ROOT / EXAMPLE_FILE_NAME

    if local.exists():
        if not git_ignored(local):
            problems.append(f"{ENV_FILE_NAME} exists but git does not ignore it")
        try:
            values = parse_env_text(local.read_text(encoding="utf-8"))
        except (CredentialError, UnicodeDecodeError) as error:
            problems.append(f"{ENV_FILE_NAME} does not parse: {error}")
        else:
            unknown = sorted(set(values) - KNOWN_KEYS)
            if unknown:
                problems.append(f"{ENV_FILE_NAME} defines unknown keys: {', '.join(unknown)}")

    if not example.is_file():
        problems.append(f"{EXAMPLE_FILE_NAME} is missing; a new clone cannot learn the names")
    else:
        for key, value in parse_env_text(example.read_text(encoding="utf-8")).items():
            if key.endswith(("_PASS", "_PASSWORD")) and value:
                problems.append(f"{EXAMPLE_FILE_NAME} carries a value for {key}")
            if key == "WIKIDOT_PROD_WRITE" and value.strip() == "1":
                problems.append(f"{EXAMPLE_FILE_NAME} ships WIKIDOT_PROD_WRITE=1")

    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SCP-VN Wikidot production write interlock.")
    parser.add_argument("--site", choices=("sandbox", "production"), help="resolve one target")
    parser.add_argument("--verify-ignored", action="store_true", help="gate: credential file is safe")
    parser.add_argument(
        "--simulate-write",
        action="store_true",
        help="ask whether a write to --site would be allowed, without touching the network",
    )
    parser.add_argument(
        "--allow-production-write",
        action="store_true",
        help="the in-call half of the production opt-in; still needs WIKIDOT_PROD_WRITE=1",
    )
    args = parser.parse_args(argv)

    if args.verify_ignored:
        problems = verify_env_safety()
        for problem in problems:
            print(f"wikidot_guard: {problem}")
        if problems:
            return 1
        print(f"wikidot_guard: {ENV_FILE_NAME} ignored, {EXAMPLE_FILE_NAME} carries no secret")
        return 0

    if not args.site:
        parser.print_usage(sys.stderr)
        return 2

    env = load_env()
    site = resolve_site(args.site, env)
    print(f"wikidot_guard: {site}")

    if args.simulate_write:
        try:
            assert_write_allowed(site, env, allow_production_write=args.allow_production_write)
        except WriteBlocked as blocked:
            print(f"wikidot_guard: BLOCKED {blocked}")
            return 1
        print("wikidot_guard: write allowed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

