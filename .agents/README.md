# `.agents/` - read on demand

`AGENTS.md` and `.clinerules` are loaded every turn and stay short on purpose. Everything
below is read only when its branch fires, so the per-turn cost of a runbook is zero until
somebody needs it.

| Branch that fires | Read |
| --- | --- |
| A change will be pasted into a wiki page | `runbooks/wikidot-safety.md` |
| A shell call hangs, a tool "is missing" but works in a new terminal, or a job outlives 30 s | `runbooks/windows-terminal.md` |
| Opening a pull request | `../.github/PULL_REQUEST_TEMPLATE.md` |
| Deciding what `src/` should contain | `../src/README.md` |

## Adding to this directory

A runbook is written when a failure has actually happened, not when it might. It states the
symptom, the cause, and the one command that fixes it - in that order, because the reader
arrives holding a symptom. Anything that fits in `.clinerules` belongs there instead; a file
here is justified only by being too long or too rarely needed to pay per-turn rent.
