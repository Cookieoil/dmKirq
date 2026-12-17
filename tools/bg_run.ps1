#!/usr/bin/env pwsh
# Detached job runner for commands that outlive a coding agent's per-command budget.
#
# The Cline CLI and the Kanban board hard-code a 30-second timeout on every shell call
# (`bashTimeoutMs ?? 30000` in @cline/core and in kanban/dist/cli.js), and no setting
# exposes it. A gate sweep, an `npm install` or a full-history secret scan therefore
# cannot be awaited in one call: it dies at 30 s and the agent pays for it by polling
# `Start-Sleep` by hand. This launches the command in its own process (returning in under
# a second with a job id), streams stdout/stderr into `reports/bg/`, and lets a later
# call read a bounded verdict instead of the whole log.
#
#   pwsh -File tools/bg_run.ps1 -Run tools/preflight.ps1 -ScriptArgs '-Summary'
#   pwsh -File tools/bg_run.ps1 -Command 'npm install'
#   pwsh -File tools/bg_run.ps1 -Wait 20 -Poll
#   pwsh -File tools/bg_run.ps1 -Job <id> -Wait 20 -Poll -PollSeq 2
#   pwsh -File tools/bg_run.ps1 -Status [-Job <id>]
#   pwsh -File tools/bg_run.ps1 -Tail 25 [-Job <id>]
#   pwsh -File tools/bg_run.ps1 -List
#   pwsh -File tools/bg_run.ps1 -Cleanup -OlderThanHours 24
#
# Exit codes: 0 every selected job exited 0, 1 a job did not (the runner reports the
# binary verdict a gate needs, not the exact code), 2 invalid arguments (`-Wait` beside
# `-Run` is one), 3 a selected job is still running. `-Poll` answers that same RUNNING
# state with 0: a harness reads any non-zero code as a failed tool call, and a poll that
# read a live job is a read that succeeded - so 277 s of sweep polled without it is a
# string of "failed" calls that stops the turn.
#
# Every poll line carries `-PollSeq <n>`, the number of the poll after the one that
# printed it, because a harness stops a turn on the same call five times in a row.
param(
    [string]$Command = '',
    [string]$Run = '',
    [string[]]$ScriptArgs = @(),
    [switch]$Status,
    [string]$Job = '',
    [switch]$List,
    [switch]$Cleanup,
    [switch]$Poll,
    [int]$PollSeq = 0,
    [int]$Wait = 0,
    [int]$Tail = 0,
    [int]$OlderThanHours = 24,
    [string]$Root = ''
)

$ErrorActionPreference = 'Stop'

# The host is asked of the runtime, never of `$env:OS`: a harness that exported
# `OS=Linux` on a Windows machine sent this launcher down the Unix branch, where
# `-RedirectStandard*` forces `UseShellExecute = $false` and the child inherits the
# caller's stdout pipe - a 5 s job held the sweep for 6.2 s instead of handing back a
# job id in 0.4 s.
function Test-WindowsHost {
    if ($PSVersionTable.PSEdition -eq 'Desktop') { return $true }
    return [bool]$IsWindows
}

$onWindows = Test-WindowsHost

$repoRoot = if ($Root) {
    if (-not (Test-Path -LiteralPath $Root)) {
        Write-Output ('bg_run: -Root ' + $Root + ' does not exist.')
        exit 2
    }
    (Resolve-Path -LiteralPath $Root).Path
}
else { Split-Path -Parent $PSScriptRoot }

$jobDir = Join-Path $repoRoot 'reports/bg'
if (-not (Test-Path -LiteralPath $jobDir)) {
    New-Item -ItemType Directory -Force -Path $jobDir | Out-Null
}

function ConvertTo-SingleQuoted {
    param([string]$Text)
    return "'" + $Text.Replace("'", "''") + "'"
}

function Get-Jobs {
    $jobs = @()
    foreach ($meta in Get-ChildItem -LiteralPath $jobDir -Filter '*.json' -File -ErrorAction SilentlyContinue) {
        try {
            $data = Get-Content -LiteralPath $meta.FullName -Raw | ConvertFrom-Json
        }
        catch {
            continue
        }
        $data | Add-Member -NotePropertyName MetaPath -NotePropertyValue $meta.FullName -Force
        $jobs += $data
    }
    return @($jobs | Sort-Object -Property Started -Descending)
}

function Get-JobState {
    param([object]$Entry)

    $logPath = $Entry.Log
    $exitPath = $Entry.ExitFile
    if (Test-Path -LiteralPath $exitPath) {
        $raw = (Get-Content -LiteralPath $exitPath -Raw -ErrorAction SilentlyContinue).Trim()
        $code = 0
        if (-not [int]::TryParse($raw, [ref]$code)) { $code = 1 }
        return [pscustomobject]@{ State = 'DONE'; Code = $code }
    }

    $alive = $false
    if ($Entry.Pid) {
        $alive = [bool](Get-Process -Id $Entry.Pid -ErrorAction SilentlyContinue)
    }
    if (-not $alive) {
        return [pscustomobject]@{ State = 'DONE'; Code = 1 }
    }

    $stallSeconds = 120
    if ($env:BG_RUN_STALL_SECS -and $env:BG_RUN_STALL_SECS -match '^\d+$') {
        $stallSeconds = [int]$env:BG_RUN_STALL_SECS
    }
    if ((Test-Path -LiteralPath $logPath) -and $stallSeconds -gt 0) {
        $age = ((Get-Date) - (Get-Item -LiteralPath $logPath).LastWriteTime).TotalSeconds
        if ($age -gt $stallSeconds) {
            return [pscustomobject]@{ State = 'STALLED'; Code = 3 }
        }
    }
    return [pscustomobject]@{ State = 'RUNNING'; Code = 3 }
}

function Select-Job {
    param([string]$Id)
    $jobs = Get-Jobs
    if ($Id) {
        $match = @($jobs | Where-Object { $_.Id -eq $Id })
        if ($match.Count -eq 0) { return $null }
        return $match[0]
    }
    $running = @($jobs | Where-Object { (Get-JobState -Entry $_).State -ne 'DONE' })
    if ($running.Count -gt 0) { return $running[0] }
    if ($jobs.Count -gt 0) { return $jobs[0] }
    return $null
}

function Start-DetachedJob {
    param([string]$Id, [string]$Body)

    $log = Join-Path $jobDir ($Id + '.log')
    $exitFile = Join-Path $jobDir ($Id + '.exit')
    $wrapper = Join-Path $jobDir ($Id + '.wrapper.ps1')

    # The command is written into the wrapper as *script text* rather than re-quoted onto
    # a child command line. A PowerShell `-Command 'python -c "print(1)"'` loses its inner
    # quotes on the way through `Start-Process`, and the job then runs a different command
    # than the one that was asked for - silently, with exit code 0.
    $wrapperText = @"
`$ErrorActionPreference = 'Continue'
`$code = 0
try {
    & {
$Body
    } *> '$( $log.Replace("'", "''") )'
    if (`$null -ne `$LASTEXITCODE) { `$code = `$LASTEXITCODE }
    elseif (-not `$?) { `$code = 1 }
}
catch {
    `$_ | Out-String | Add-Content -LiteralPath '$( $log.Replace("'", "''") )'
    `$code = 1
}
Set-Content -LiteralPath '$( $exitFile.Replace("'", "''") )' -Value `$code
"@
    Set-Content -LiteralPath $wrapper -Value $wrapperText -Encoding utf8

    $pwshExe = (Get-Command pwsh -ErrorAction SilentlyContinue).Source
    if (-not $pwshExe) { $pwshExe = 'pwsh' }

    $process = Start-Process -FilePath $pwshExe `
        -ArgumentList @('-NoProfile', '-File', $wrapper) `
        -PassThru -WindowStyle Hidden

    $meta = [pscustomobject]@{
        Id       = $Id
        Command  = ($Body.Trim() -split "`n")[0].Trim()
        Pid      = $process.Id
        Started  = (Get-Date).ToString('o')
        Log      = $log
        ExitFile = $exitFile
    }
    $meta | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $jobDir ($Id + '.json')) -Encoding utf8
    return $meta
}


if ($List) {
    $jobs = Get-Jobs
    if (-not $jobs) { Write-Output 'bg_run: no jobs recorded'; exit 0 }
    foreach ($entry in $jobs) {
        $state = Get-JobState -Entry $entry
        $label = 'RUNNING'
        if ($state.State -eq 'DONE') { $label = 'EXIT=' + $state.Code }
        elseif ($state.State -eq 'STALLED') { $label = 'STALLED' }
        Write-Output (($entry.Id).PadRight(24) + $label.PadRight(10) + $entry.Command)
    }
    exit 0
}

if ($Cleanup) {
    $cutoff = (Get-Date).AddHours(-1 * $OlderThanHours)
    $removed = 0
    foreach ($entry in (Get-Jobs)) {
        $started = [datetime]::MinValue
        [void][datetime]::TryParse($entry.Started, [ref]$started)
        if ($started -gt $cutoff) { continue }
        $state = Get-JobState -Entry $entry
        if ($state.State -ne 'DONE') { continue }
        foreach ($path in @($entry.Log, $entry.ExitFile, $entry.MetaPath)) {
            if ($path -and (Test-Path -LiteralPath $path)) { Remove-Item -LiteralPath $path -Force }
        }
        $wrapper = [System.IO.Path]::ChangeExtension($entry.MetaPath, '.wrapper.ps1')
        if (Test-Path -LiteralPath $wrapper) { Remove-Item -LiteralPath $wrapper -Force }
        $removed++
    }
    Write-Output ('bg_run: cleaned ' + $removed + ' finished job(s) older than ' + $OlderThanHours + 'h')
    exit 0
}

if ($Status) {
    $entry = Select-Job -Id $Job
    if (-not $entry) { Write-Output 'bg_run: no jobs recorded'; exit 0 }
    $state = Get-JobState -Entry $entry
    Write-Output ('bg_run: ' + $entry.Id + ' ' + $state.State + ' (exit ' + $state.Code + ')')
    if ($state.State -eq 'RUNNING') { exit 3 }
    if ($state.Code -ne 0) { exit 1 }
    exit 0
}

if ($Tail -gt 0) {
    $entry = Select-Job -Id $Job
    if (-not $entry) { Write-Output 'bg_run: no jobs recorded'; exit 2 }
    if (-not (Test-Path -LiteralPath $entry.Log)) { Write-Output 'bg_run: that job has no log yet'; exit 3 }
    Get-Content -LiteralPath $entry.Log -Tail $Tail
    exit 0
}

if ($Wait -gt 0) {
    if ($Run -or $Command) {
        Write-Output 'bg_run: -Wait cannot be combined with -Run/-Command; start the job first, then poll it.'
        exit 2
    }
    $entry = Select-Job -Id $Job
    if (-not $entry) { Write-Output 'bg_run: no jobs recorded'; exit 2 }

    $deadline = (Get-Date).AddSeconds($Wait)
    $state = Get-JobState -Entry $entry
    while ($state.State -eq 'RUNNING' -and (Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 500
        $state = Get-JobState -Entry $entry
    }

    $next = $PollSeq + 1
    Write-Output ('bg_run: ' + $entry.Id + ' ' + $state.State + ' (exit ' + $state.Code + ')')

    if ($state.State -eq 'RUNNING') {
        Write-Output ('next: pwsh -File tools/bg_run.ps1 -Job ' + $entry.Id + ' -Wait ' + $Wait + ' -Poll -PollSeq ' + $next)
        if ($Poll) { exit 0 }
        exit 3
    }
    if ($state.State -eq 'STALLED') {
        Write-Output ('bg_run: the log has not moved in ' + $env:BG_RUN_STALL_SECS + 's; tail it before assuming it is alive')
        exit 3
    }
    if ($state.Code -ne 0) {
        Get-Content -LiteralPath $entry.Log -Tail 20 -ErrorAction SilentlyContinue
        exit 1
    }
    exit 0
}

if ($Run -or $Command) {
    $id = (Get-Date).ToString('yyyyMMdd-HHmmss') + '-' + ([guid]::NewGuid().ToString('N').Substring(0, 6))

    if ($Command) {
        $body = $Command
    }
    else {
        $scriptPath = $Run
        if (-not (Test-Path -LiteralPath $scriptPath)) {
            $scriptPath = Join-Path $repoRoot $Run
        }
        if (-not (Test-Path -LiteralPath $scriptPath)) {
            Write-Output ('bg_run: script not found: ' + $Run)
            exit 2
        }
        $body = '& ' + (ConvertTo-SingleQuoted -Text (Resolve-Path -LiteralPath $scriptPath).Path)
        if ($ScriptArgs.Count -gt 0) {
            $body += ' ' + (($ScriptArgs | ForEach-Object { ConvertTo-SingleQuoted -Text $_ }) -join ' ')
        }
    }

    $meta = Start-DetachedJob -Id $id -Body $body
    Write-Output ('bg_run: started ' + $meta.Id)
    Write-Output ('next: pwsh -File tools/bg_run.ps1 -Job ' + $meta.Id + ' -Wait 45 -Poll -PollSeq 1')
    exit 0
}

Write-Output 'bg_run: nothing to do; pass -Run/-Command, -Wait, -Status, -Tail, -List or -Cleanup'
exit 2

