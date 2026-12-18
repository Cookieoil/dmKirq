# Wikidot safety runbook

The production site is the Vietnamese branch, `http://scp-vn.wikidot.com/`. It is the page
readers actually land on, and its home page is the least forgiving thing in this
repository: a wrong paste there is visible to the whole community in one page load.

## The rule, and why it is code

`tools/wikidot_guard.py` refuses a write to a production host unless the caller supplies
**both** halves of the opt-in:

```python
from wikidot_guard import Site, assert_write_allowed, load_env

env = load_env()
assert_write_allowed(Site("scp-vn.wikidot.com"), env, allow_production_write=True)
```

`allow_production_write=True` alone raises `WriteBlocked`; `WIKIDOT_PROD_WRITE=1` alone
raises too, even when the flag is passed. `WIKIDOT_PROD_WRITE=true`, `=yes` and `=01` are
all off - a typo must fail closed, and `tools/tests/test_wikidot_guard.py` asserts that.
Sandbox hosts need no opt-in, and there are two families of them: the EN
`scp-sandbox-N.wikidot.com`, and the Vietnamese draft wikis, which are not named after it -
`scpvnsandbox3.wikidot.com` (where `theme:sus` is developed), `scpvnsandbox.wikidot.com` and
`scp-vn-sandbox.wikidot.com`. The number is optional and may carry the hyphen the EN family
uses, so `scp-vn-sandbox-3.wikidot.com` is a sandbox too; a trailing word never is. Any other
host is `unknown`: reads pass, writes are refused.

That asymmetry is deliberate. A write to a *sandbox* is the point of a sandbox, so gating it
adds friction with no safety; a write to the *live branch* is the one mistake nobody can
take back, so it takes two deliberate acts.

## Sandbox first, in this order

1. Paste the change into `scp-sandbox-3.wikidot.com` with the sandbox account.
2. Look at it at the widths that matter: 320 px, 768 px, and the desktop default. Wikidot
   CSS breaks on the mobile collapse before anywhere else.
3. Diff it against the live page it will replace. The EN ecosystem's `sigma` theme is the
   reference for how a rule is expected to behave.
4. Only then the production paste, and only as its own reviewed change with the sandbox
   link in the PR.

## Rollback

Wikidot keeps page revisions, so the rollback is a revision restore, not a re-edit:

1. Open the page's history, pick the last known-good revision.
2. Restore it, then load the page and confirm the render.
3. Record the revision number in the PR, so the next person does not have to find it.

A theme is composed by `@import url(...)`, so restoring the page that owns the import is
enough; the imported file is a separate page and has its own history.

## Accounts

Two logins exist and they are not interchangeable:

- `scp-sandbox-3.wikidot.com` - the sandbox account. Used for every experiment.
- `scp-vn.wikidot.com` - the branch account. Used only for the reviewed production change.

Both live in `.env.local`, which git ignores. The `Env safety` gate fails if that stops
being true, and `.githooks/pre-commit` refuses to commit the file even under `git add -f`.
Never put a password in a doc, a workflow, a test fixture or a commit message; the secret
scan walks the whole history, where a mistake is permanent.

## What this repository does *not* automate yet

Wikidot's XML-RPC API needs a legacy API key that the site no longer issues, and its
session login is a cookie + `wikidot_token7` form flow. Nothing here drives either: the
backend ships the guard and the credential loader so that the first real automation has a
safe place to land, and a scraper is written when a concrete page actually needs one. A
half-working bot against the live branch is worse than a human with the page open.
