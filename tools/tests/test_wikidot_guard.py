"""Contract tests for tools/wikidot_guard.py.

The guard is the one piece of this repository that can stop a run from editing the live
SCP-VN wiki, so its refusals are asserted, not assumed: every test below names a way the
interlock could be talked out of blocking and proves it does not happen (a hostname that
merely *contains* the production domain, a half-supplied opt-in, a password reaching a
log line).
"""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import wikidot_guard as guard  # noqa: E402


class HostClassificationTest(unittest.TestCase):
    def test_sandbox_hosts_are_sandboxes(self) -> None:
        for host in (
            "scp-sandbox-3.wikidot.com",
            "scp-sandbox-12.wikidot.com",
            "SCP-SANDBOX-3.WIKIDOT.COM",
        ):
            with self.subTest(host=host):
                self.assertEqual(guard.classify_host(host), guard.SANDBOX)

    def test_the_vietnamese_draft_wikis_are_sandboxes(self) -> None:
        # Checked against the live sites: `theme:sus` includes `:scpvnsandbox3:theme:sus`,
        # and both of the others serve a SCP-VN draft home page. They are not named after
        # the EN sandbox, and calling them `unknown` blocked the sandbox-first workflow.
        for host in (
            "scpvnsandbox3.wikidot.com",
            "scpvnsandbox.wikidot.com",
            "scp-vn-sandbox.wikidot.com",
            "scp-vn-sandbox3.wikidot.com",
            # The hyphen before the number that the EN family trained everyone to expect.
            "scp-vn-sandbox-3.wikidot.com",
            "scpvnsandbox-3.wikidot.com",
        ):
            with self.subTest(host=host):
                self.assertEqual(guard.classify_host(host), guard.SANDBOX)

    def test_production_hosts_are_production(self) -> None:
        for host in ("scp-vn.wikidot.com", "scp-wiki-vn.wikidot.com", " scp-vn.wikidot.com "):
            with self.subTest(host=host):
                self.assertEqual(guard.classify_host(host), guard.PRODUCTION)

    def test_a_host_that_only_contains_the_domain_is_not_production(self) -> None:
        for host in (
            "scp-vn.wikidot.com.evil.example",
            "evilscp-vn.wikidot.com",
            "notscp-vn.wikidot.com",
            "scp-vn.wikidot.co",
            "",
            "   ",
        ):
            with self.subTest(host=host):
                self.assertEqual(guard.classify_host(host), guard.UNKNOWN)

    def test_a_sandbox_that_only_looks_like_one_is_unknown(self) -> None:
        for host in (
            "scp-sandbox-x.wikidot.com",
            "scp-sandbox-.wikidot.com",
            "scp-sandbox-3.wikidot.com.evil.example",
            "scpvnsandbox3.wikidot.com.evil.example",
            "scpvnsandboxevil.wikidot.com",
            # A hyphen does not license a word: `sandboxx` and `sandboxes` are not sandboxes.
            "scp-vn-sandboxx.wikidot.com",
            "scpvnsandboxes.wikidot.com",
            "scp-vn-sandbox-.wikidot.com",
        ):
            with self.subTest(host=host):
                self.assertEqual(guard.classify_host(host), guard.UNKNOWN)


class WriteInterlockTest(unittest.TestCase):
    def site(self, host: str) -> "guard.Site":
        return guard.Site(host)

    def test_sandbox_write_is_allowed(self) -> None:
        guard.assert_write_allowed(self.site("scp-sandbox-3.wikidot.com"), {})

    def test_production_write_is_blocked_with_no_opt_in(self) -> None:
        with self.assertRaises(guard.WriteBlocked):
            guard.assert_write_allowed(self.site("scp-vn.wikidot.com"), {})

    def test_in_call_flag_alone_is_not_enough(self) -> None:
        with self.assertRaises(guard.WriteBlocked):
            guard.assert_write_allowed(
                self.site("scp-vn.wikidot.com"), {}, allow_production_write=True
            )

    def test_environment_flag_alone_is_not_enough(self) -> None:
        with self.assertRaises(guard.WriteBlocked):
            guard.assert_write_allowed(
                self.site("scp-vn.wikidot.com"), {"WIKIDOT_PROD_WRITE": "1"}
            )

    def test_both_halves_together_are_enough(self) -> None:
        guard.assert_write_allowed(
            self.site("scp-vn.wikidot.com"),
            {"WIKIDOT_PROD_WRITE": "1"},
            allow_production_write=True,
        )

    def test_an_almost_right_opt_in_stays_off(self) -> None:
        for value in ("true", "yes", "01", "on", "True", "", "  "):
            with self.subTest(value=value):
                self.assertFalse(guard.production_write_enabled({"WIKIDOT_PROD_WRITE": value}))

    def test_unknown_host_write_is_blocked_even_with_the_opt_in(self) -> None:
        with self.assertRaises(guard.WriteBlocked):
            guard.assert_write_allowed(
                self.site("someone-elses-sandbox.wikidot.com"),
                {"WIKIDOT_PROD_WRITE": "1"},
                allow_production_write=True,
            )


class SecretHygieneTest(unittest.TestCase):
    def test_password_is_never_rendered(self) -> None:
        site = guard.Site("scp-sandbox-3.wikidot.com", "jellyfish", "correct-horse-battery")
        for rendered in (repr(site), str(site), f"{site}"):
            with self.subTest(rendered=rendered):
                self.assertNotIn("correct-horse-battery", rendered)
                self.assertIn("<redacted>", rendered)

    def test_the_interlock_message_names_the_host_not_the_login(self) -> None:
        site = guard.Site("scp-vn.wikidot.com", "example-prod-user", "hunter2")
        with self.assertRaises(guard.WriteBlocked) as raised:
            guard.assert_write_allowed(site, {})
        message = str(raised.exception)
        self.assertNotIn("hunter2", message)
        self.assertNotIn("example-prod-user", message)
        self.assertIn("scp-vn.wikidot.com", message)



class EnvParsingTest(unittest.TestCase):
    def test_real_shapes_parse(self) -> None:
        text = (
            "# a comment\n"
            "\n"
            "WIKIDOT_SANDBOX_SITE=scp-sandbox-3.wikidot.com\n"
            "export WIKIDOT_SANDBOX_USER=example-sandbox-user\n"
            'WIKIDOT_SANDBOX_PASS="a password with spaces"\n'
            "WIKIDOT_PROD_WRITE=0\n"
        )
        values = guard.parse_env_text(text)
        self.assertEqual(values["WIKIDOT_SANDBOX_SITE"], "scp-sandbox-3.wikidot.com")
        self.assertEqual(values["WIKIDOT_SANDBOX_USER"], "example-sandbox-user")
        self.assertEqual(values["WIKIDOT_SANDBOX_PASS"], "a password with spaces")
        self.assertEqual(values["WIKIDOT_PROD_WRITE"], "0")

    def test_a_malformed_line_is_an_error_not_a_skip(self) -> None:
        with self.assertRaises(guard.CredentialError):
            guard.parse_env_text("this line is not an assignment\n")

    def test_the_environment_overrides_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env_file = pathlib.Path(directory) / ".env.local"
            env_file.write_text(
                "WIKIDOT_PROD_WRITE=1\nWIKIDOT_PROD_USER=file-user\n", encoding="utf-8"
            )
            values = guard.load_env(env_path=env_file, environ={"WIKIDOT_PROD_WRITE": "0"})
        self.assertEqual(values["WIKIDOT_PROD_WRITE"], "0")
        self.assertEqual(values["WIKIDOT_PROD_USER"], "file-user")

    def test_a_missing_file_is_not_an_error(self) -> None:
        missing = pathlib.Path(tempfile.gettempdir()) / "kirq-nonexistent.env.local"
        self.assertEqual(guard.load_env(env_path=missing, environ={}), {})

    def test_resolve_site_refuses_an_unknown_name(self) -> None:
        with self.assertRaises(guard.CredentialError):
            guard.resolve_site("staging", {})


class EnvSafetyGateTest(unittest.TestCase):
    def setUp(self) -> None:
        self._root = guard.REPO_ROOT
        self._dir = tempfile.TemporaryDirectory()
        guard.REPO_ROOT = pathlib.Path(self._dir.name)

    def tearDown(self) -> None:
        guard.REPO_ROOT = self._root
        self._dir.cleanup()

    def example(self, text: str) -> None:
        (guard.REPO_ROOT / ".env.example").write_text(text, encoding="utf-8")

    def test_a_template_with_a_password_value_is_reported(self) -> None:
        self.example("WIKIDOT_SANDBOX_PASS=hunter2\n")
        problems = guard.verify_env_safety()
        self.assertTrue(any("WIKIDOT_SANDBOX_PASS" in p for p in problems), problems)

    def test_a_template_that_ships_the_production_opt_in_is_reported(self) -> None:
        self.example("WIKIDOT_PROD_WRITE=1\n")
        problems = guard.verify_env_safety()
        self.assertTrue(any("WIKIDOT_PROD_WRITE=1" in p for p in problems), problems)

    def test_a_clean_template_outside_a_repository_passes(self) -> None:
        # The blank password line is last on purpose: a fixture that reads
        # `WIKIDOT_SANDBOX_PASS=` followed by another key looks, to a secret scanner, like a
        # password whose value is the next line - and the gate would report this repository's
        # own test as a leak. The fixture still proves the same thing.
        self.example("WIKIDOT_PROD_WRITE=0\nWIKIDOT_SANDBOX_PASS=\n")
        self.assertEqual(guard.verify_env_safety(), [])

    def test_a_local_file_git_does_not_ignore_is_reported(self) -> None:
        self.example("WIKIDOT_PROD_WRITE=0\n")
        (guard.REPO_ROOT / ".env.local").write_text("WIKIDOT_SANDBOX_PASS=x\n", encoding="utf-8")
        problems = guard.verify_env_safety()
        self.assertTrue(any(".env.local" in p for p in problems), problems)

    def test_an_unknown_key_is_reported(self) -> None:
        self.example("WIKIDOT_PROD_WRITE=0\n")
        (guard.REPO_ROOT / ".env.local").write_text("WIKIDOT_SANDBOX_PASSWORD=x\n", encoding="utf-8")
        problems = guard.verify_env_safety()
        self.assertTrue(any("unknown keys" in p for p in problems), problems)


if __name__ == "__main__":
    unittest.main()

