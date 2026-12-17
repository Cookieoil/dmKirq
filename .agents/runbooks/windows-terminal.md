# Windows terminal runbook

The harness runs on Windows, PowerShell 7, from an agent shell that is not a normal
terminal. Three symptoms account for nearly every confusing failure.

## A tool "is missing" but works in a new terminal

A harness (VS Code's extension host, the Kanban launcher, an MCP server) exports a stripped
`PATH` to its children, so anything installed after that process started is on the machine
and invisible here. `tools/preflight.ps1` appends the persisted `Machine` and `User` `PATH`
to the inherited one before anything runs, which is why the sweep finds a tool the shell
did not. If you are outside the sweep, `pwsh -File tools/preflight.ps1 -Toolchain` prints
where each tool resolves and which one a gate would run.

## `OS=Linux` on a Windows machine

An extension host can export `OS=Linux`. Node, Deno and a build helper all read it, and a
script that branches on `$env:OS` takes the Unix path on Windows. Every script here asks the
runtime (`$IsWindows`, or `PSEdition -eq 'Desktop'`) and writes `OS=Windows_NT` back before
spawning a child. Do not reintroduce an `$env:OS` branch to "simplify" it.

## A command that just hangs, or exits with no code

A GUI-subsystem binary (Steam's `godot.exe` was the original offender) never makes
PowerShell wait and leaves `$LASTEXITCODE` empty. For an ordinary CLI the usual cause is a
pager: `git log` waiting on input in a pipe looks exactly like a hang. Use
`git --no-pager ...`, or a flag that avoids the pager entirely.

## Anything longer than 30 s

The shell budget is 30 s and no setting exposes it. Detach instead:

```powershell
pwsh -File tools/bg_run.ps1 -Run tools/preflight.ps1 -ScriptArgs '-Summary'
# then follow the printed line, which carries a fresh -PollSeq each time:
pwsh -File tools/bg_run.ps1 -Job <id> -Wait 45 -Poll -PollSeq 1
```

The launcher returns in under a second with a job id, streams to `reports/bg/<id>.log`, and
reports `RUNNING`, `DONE (exit n)` or `STALLED`. `-Poll` exits 0 on `RUNNING` on purpose: a
harness reads a non-zero exit as a failed tool call, and a poll that read a live job is a
read that succeeded.

## Line endings

`.gitattributes` forces LF for everything except `.ps1`, `.bat` and `.cmd`. A hook checked
out as CRLF fails with `#!/bin/sh\r: not found`, which reads like a missing interpreter
rather than a line-ending problem. `git config core.autocrlf false` is the safe setting on
this repository.
