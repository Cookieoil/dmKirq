# AGENTS.md

Canonical repository doc. `.clinerules` (loaded every turn) is the operational core - how
to finish a task, the gate list, the shell rules. This file holds the architecture and the
conventions, and points into `.agents/` for the detail that is only read when its branch
fires. Every line here is paid for on every AI turn, so a rule states itself in one line
and pushes its reasoning into `.agents/`.

## What this repository is

Wiki code for the SCP Foundation Vietnamese branch (`scp-vn.wikidot.com`), published from
`github.com/Cookieoil/dmKirq`: themes, page components, and userscripts. The sibling
organizations are the reference points - `SCP-VN-Tech` for userscripts and site assets,
`scpwiki` for the Sigma theme and the EN tooling - so a convention that both use is the
default here.

## The hard rule: production is read-only

- Every automated write goes to `scp-sandbox-3.wikidot.com` first.
- `scp-vn.wikidot.com` refuses writes unless the caller passes `allow_production_write=True`
  **and** `WIKIDOT_PROD_WRITE=1` is set for that one run. This lives in
  `tools/wikidot_guard.py` with tests in `tools/tests/test_wikidot_guard.py`; never widen it
  to make a script "simpler".
- Reading the production wiki needs no credential. If a task only needs to look, it needs
  no login at all.
- The workflow and the rollback are in `.agents/runbooks/wikidot-safety.md`.

## Layout

- `src/themes/` - theme CSS. One file per theme, `stylelint`-clean, `@import url(...)` for
  composition because that is the only form the Wikidot engine resolves.
- `src/components/` - page components and FTML snippets. A component carries the
  `[[include]]` parameters it accepts at the top of its own file.
- `src/userscripts/` - Tampermonkey/Greasemonkey scripts. Match `SCP-VN-Tech`'s pattern: a
  `@match` list scoped to the site, no jQuery dependency, no credential handling.
- `tools/` - the harness. `preflight.ps1` is the sweep, `verify_done.ps1` the stop gate,
  `bg_run.ps1` the detached runner, `doc_links.py` and `wikidot_guard.py` are the two gates
  with real logic. See `.agents/README.md` for which file to read when.
- `reports/` - gate evidence, regenerated on every run, never committed.

## Wikidot conventions

- Wikidot pages are UTF-8 with LF. A CRLF file renders a stray character at every line
  break; `.gitattributes` enforces LF for that reason.
- Wikidot CSS ships as one page's content, not as a stylesheet with imports resolved by a
  build tool. `@import url(...)` is the composition primitive, and the URL must resolve on
  the live site before it is pasted there.
- `[[module CSS]]` and `[[module ListPages]]` output cannot be linted locally. Anything
  depending on them is verified on the sandbox, not argued about in review.
- Feature names, tags and page slugs are Vietnamese-facing. Keep the English slug for a
  tool and the Vietnamese title for the reader, exactly as the live site does.

## Conventions

- 100 column prose, 2-space indent for CSS/JS/YAML, 4 for Python and PowerShell.
- Python is standard library only, Python 3.9 compatible, and every tool runs on Windows
  PowerShell 7 and Ubuntu the same way.
- PowerShell never trusts `$env:OS`; it asks `$IsWindows`. Harnesses export the wrong one.
- A comment earns its place by stating a non-obvious *why*. A comment that restates the
  line under it is deleted, not reworded.
- New gates, MCP wrappers or steering paragraphs are frozen unless a failure has actually
  happened twice. `python -m unittest discover -s tools/tests` and the gate list are the
  budget.

## Review posture

Depth follows blast radius. A theme CSS file a reader sees on every page is read line by
line; a userscript that only adds a button gets a skim once the gates are green. Anything
that touches the production wiki - a page move, a theme paste, a tag change - is a
production change and carries the sandbox proof and the rollback in its PR.

## Verification

`pwsh -File tools/preflight.ps1 -Summary` names every gate on one line; a red gate is
fixed at the root cause and never weakened. `pwsh -File tools/verify_done.ps1 -Strict`
proves the recorded sweep still describes the tree in front of you, and that is the only
thing that may be reported as done.
