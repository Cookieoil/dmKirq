"""Contract tests for the secret-scan rules in `.gitleaks.toml`.

The rule this file guards was written, committed and green for two runs while matching
nothing at all: `\\bwikidot[_\\- ]?pass\\b` cannot match `WIKIDOT_PROD_PASS`, the exact name
`.env.example` documents, so a planted credential passed the scan. A secret rule that never
fires is worse than no rule, because it reports a clean tree with authority.

So the rule is exercised the way a real leak arrives - a credential written as `NAME=value`
- and the fixture values it must tolerate are asserted too, so widening the pattern cannot
start reporting this repository's own tests.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import unittest

TOOLS = pathlib.Path(__file__).resolve().parents[1]
ROOT = TOOLS.parent
CONFIG = ROOT / ".gitleaks.toml"
GITLEAKS = shutil.which("gitleaks")


class SecretRuleTest(unittest.TestCase):
    def setUp(self) -> None:
        if not GITLEAKS:
            self.skipTest("gitleaks is not on PATH")
        if not CONFIG.is_file():
            self.skipTest("no .gitleaks.toml")

    def scan(self, text: str) -> tuple[int, str]:
        completed = subprocess.run(
            [GITLEAKS, "stdin", "--no-banner", "--config", str(CONFIG), "--redact"],
            cwd=str(ROOT),
            input=text,
            check=False,
            capture_output=True,
            text=True,
        )
        return completed.returncode, completed.stdout + completed.stderr

    def test_the_names_the_tooling_reads_are_detected(self) -> None:
        for name in (
            "WIKIDOT_SANDBOX_PASS",
            "WIKIDOT_PROD_PASS",
            "WIKIDOT_PASS",
            "WIKIDOT_SANDBOX_PASSWORD",
            "SCPFVN_PASS",
            "wikidot_prod_pass",
        ):
            with self.subTest(name=name):
                code, output = self.scan(name + "=RealLookingValue2024\n")
                self.assertEqual(code, 1, output)

    def test_a_blank_value_is_not_a_finding(self) -> None:
        # `.env.example` ships every value empty; a rule that flags it makes the gate fail
        # on a clean clone, and a gate that fails on a clean clone is one people skip.
        code, output = self.scan("WIKIDOT_PROD_WRITE=0\nWIKIDOT_SANDBOX_PASS=\n")
        self.assertEqual(code, 0, output)

    def test_a_short_value_is_not_a_finding(self) -> None:
        code, output = self.scan("WIKIDOT_SANDBOX_PASS=x\n")
        self.assertEqual(code, 0, output)

    def test_the_committed_test_fixtures_are_tolerated(self) -> None:
        code, output = self.scan("WIKIDOT_SANDBOX_PASS=hunter2\\n")
        self.assertEqual(code, 0, output)

    def test_a_quoted_value_with_spaces_is_detected(self) -> None:
        # `tools/wikidot_guard.py` accepts a quoted password with spaces - `parse_env_text`
        # strips the quotes and keeps the spaces - so the scan has to see one. The earlier
        # pattern forbade whitespace inside the value and reported a clean tree over it.
        #
        # The sample is assembled around the separator so the fixture never sits in the tree
        # as `KEY=value`: a detection fixture written whole has to be allowlisted, and an
        # allowlist entry for the very value a test relies on is how these tests once went
        # green while proving nothing.
        code, output = self.scan("WIKIDOT_PROD_PASS" + '="a quoted value with spaces"\n')
        self.assertEqual(code, 1, output)

    def test_a_quoted_key_is_detected(self) -> None:
        # A value pasted into JSON or a Python dict keeps its quotes on the key, which the
        # earlier pattern could not match at all. Assembled for the reason above.
        code, output = self.scan('"WIKIDOT_PROD_PASS"' + ': "RealLookingValue2024"\n')
        self.assertEqual(code, 1, output)


    def test_a_password_may_carry_the_other_quote(self) -> None:
        # A single capture class that forbade both quote characters reported
        # `PASS="don't-tell-anyone"` clean - the most ordinary password shape there is - and
        # cut `PASS='say "hello"'` short at the inner double quote. One rule per quote style.
        for sample in (
            "WIKIDOT_PROD_PASS" + "=\"don't-tell-anyone\"\n",
            "WIKIDOT_PROD_PASS" + "='say \"hello\"'\n",
        ):
            with self.subTest(sample=sample):
                code, output = self.scan(sample)
                self.assertEqual(code, 1, output)

    def test_a_hash_inside_the_value_is_not_a_comment(self) -> None:
        # `#` opens a comment only at the *start* of a value; banning it everywhere reported
        # `PASS=ab#123456` clean.
        code, output = self.scan("WIKIDOT_PROD_PASS" + "=ab#123456\n")
        self.assertEqual(code, 1, output)

    def test_the_qualifier_may_carry_a_digit_or_a_second_segment(self) -> None:
        # The guard writes to `scpvnsandbox3`, so `SANDBOX3` and `VN_SANDBOX` are the names
        # the next contributor reaches for - and neither matched a qualifier of `[a-z]{2,10}`
        # applied at most once.
        for name in ("WIKIDOT_SANDBOX3_PASS", "WIKIDOT_VN_SANDBOX_PASS"):
            with self.subTest(name=name):
                code, output = self.scan(name + "=RealLookingValue2024\n")
                self.assertEqual(code, 1, output)

    def test_a_widened_rule_does_not_fire_on_the_repository_own_code(self) -> None:
        # Widening a rule is how a scan earns a reputation for noise, and a gate people do not
        # trust is skipped. These are the shapes `tools/wikidot_guard.py` actually contains:
        # a name in a frozenset, an env lookup, a placeholder, and an empty quoted value.
        for sample in (
            "KNOWN = {'WIKIDOT_SANDBOX_PASS', 'WIKIDOT_PROD_PASS'}\n",
            'site = env.get("WIKIDOT_SANDBOX_PASS", "")\n',
            "WIKIDOT_PROD_PASS" + "=<your-password>\n",
            "WIKIDOT_PROD_PASS" + "=\"\"\n",
        ):
            with self.subTest(sample=sample):
                code, output = self.scan(sample)
                self.assertEqual(code, 0, output)


if __name__ == "__main__":
    unittest.main()
