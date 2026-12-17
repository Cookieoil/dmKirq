# dmKirQ

Wiki code for the **SCP Foundation Vietnamese branch** (`http://scp-vn.wikidot.com/`) -
themes, reusable components and userscripts - together with the tooling that keeps a
change from reaching the live wiki before it has been proven on a sandbox.

Maintained by [@Cookieoil](https://github.com/Cookieoil). Licensed CC-BY-SA-3.0, the same
licence the SCP Wiki and `scpwiki/sigma` use.

## The one rule that matters

**The production wiki is read-only by default.** Every automated write goes to
`scp-sandbox-3.wikidot.com` first, and `tools/wikidot_guard.py` refuses a write to
`scp-vn.wikidot.com` unless a caller supplies *both* an in-call flag and
`WIKIDOT_PROD_WRITE=1` in the shell for one deliberate run. That is not a policy
paragraph: it is a function with tests, and the tests assert the refusals.

## Layout

| Path | What lives there |
| --- | --- |
| `src/themes/` | Wikidot theme CSS, linted with `stylelint` |
| `src/components/` | Reusable page components and FTML snippets |
| `src/userscripts/` | Tampermonkey/Greasemonkey scripts, as `SCP-VN-Tech` publishes them |
| `tools/` | The harness: gate sweep, stop gate, doc gate, credential guard |
| `.agents/` | The runbooks and standards an agent reads on demand |

## Setup (Windows, PowerShell 7)

```powershell
git config core.hooksPath .githooks      # once per clone
python -m pip install ruff               # the Python lint gate
npm ci                                   # stylelint + prettier, only needed once src/ has CSS
Copy-Item .env.example .env.local        # then fill in the sandbox login
```

`.env.local` is gitignored and must stay that way; the `Env safety` gate fails if git
stops ignoring it.

## The loop

```powershell
pwsh -File tools/preflight.ps1 -Summary   # every gate, one line each
pwsh -File tools/preflight.ps1 -Fast      # inner loop: lint, tests, docs, credentials
pwsh -File tools/verify_done.ps1 -Strict  # does the last sweep still prove this tree?
```

`preflight.ps1` writes `reports/last_gate_summary.txt`; `verify_done.ps1` recomputes the
tree digest and refuses to print `VERIFIED` if anything moved since. The pre-commit hook
runs the cheap subset plus that stop gate, and CI runs the identical sweep on Ubuntu.

Anything that outlives the shell's 30 s budget (`npm install`, a full-history secret scan)
goes through `tools/bg_run.ps1`, which detaches the job and hands back a poll line.

## Before touching the production wiki

Read `.agents/runbooks/wikidot-safety.md`. It states the sandbox-first workflow, what
counts as a deliberate production change, and the rollback.
