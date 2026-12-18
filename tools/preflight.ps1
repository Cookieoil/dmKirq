#!/usr/bin/env pwsh
# The one-shot gate sweep. Runs the same checks the CI workflow runs, in the same order,
# and writes the result to `reports/last_gate_summary.txt` so `tools/verify_done.ps1` can
# prove a commit was judged rather than remembered.
#
# Usage:
#   pwsh -File tools/preflight.ps1              # every gate, then the ledger
#   pwsh -File tools/preflight.ps1 -Summary     # one line per gate, failing detail after
#   pwsh -File tools/preflight.ps1 -Fast        # inner loop: lint, tests, docs, env only
#   pwsh -File tools/preflight.ps1 -Fix         # apply ruff --fix and the web `fix` script first
#   pwsh -File tools/preflight.ps1 -Toolchain   # where each external tool resolves, then exit
#
# Exits 0 when every gate is green, 1 otherwise. `-Fast` deliberately leaves the secret
# scan and the web lint out of the ledger, so a subset run can never satisfy
# `tools/verify_done.ps1 -Strict`.
param(
    [switch]$Fast,
    [switch]$Summary,
    [switch]$Fix,
    [switch]$Toolchain
)

$ErrorActionPreference = 'Continue'

# The host is asked of the runtime, never of `$env:OS`. A harness (VS Code's extension
# host, a Kanban launcher) can export `OS=Linux` on a Windows machine, and every child
# that trusts it - node, python, a build helper - is then misled for the whole sweep.
$onWindows = ($PSVersionTable.PSEdition -eq 'Desktop') -or [bool]$IsWindows
if ($onWindows) { $env:OS = 'Windows_NT' }

# The persisted `PATH` a new terminal would get, appended to the inherited one. A harness
# exports a stripped `PATH` to its children, so a tool installed after that launcher
# started (node, actionlint, gitleaks) is on the machine and invisible to the gates
# below: the sweep then reports it missing on a host where it runs. Explicit entries
# stay first, because an inherited `PATH` is the caller's decision.
if ($onWindows) {
    $persisted = @()
    foreach ($scope in @('Machine', 'User')) {
        $value = [Environment]::GetEnvironmentVariable('Path', $scope)
        if ($value) { $persisted += $value.Split(';') }
    }
    $seen = @{}
    $merged = @()
    foreach ($part in @($env:PATH.Split(';')) + $persisted) {
        $entry = [Environment]::ExpandEnvironmentVariables($part).Trim()
        if (-not $entry) { continue }
        $key = $entry.ToLowerInvariant()
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = $true
        $merged += $entry
    }
    $env:PATH = $merged -join ';'
}

$repoRoot = Split-Path -Parent $PSScriptRoot
$reportsDir = Join-Path $repoRoot 'reports'
$gateDir = Join-Path $reportsDir 'gates'
$ledgerPath = Join-Path $reportsDir 'last_gate_summary.txt'
foreach ($directory in @($reportsDir, $gateDir)) {
    if (-not (Test-Path -LiteralPath $directory)) {
        New-Item -ItemType Directory -Force -Path $directory | Out-Null
    }
}

$required = @('git', 'python', 'pwsh')
$optional = @('ruff', 'gitleaks', 'actionlint', 'npm', 'node')

if ($Toolchain) {
    $missing = @()
    foreach ($tool in @($required) + @($optional)) {
        $found = Get-Command $tool -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($found) { Write-Output ($tool.PadRight(11) + $found.Source) }
        else {
            Write-Output ($tool.PadRight(11) + 'MISSING')
            if ($required -contains $tool) { $missing += $tool }
        }
    }
    if ($missing.Count -gt 0) { exit 1 }
    exit 0
}

$script:results = @()

function Invoke-Native {
    <#
        Run one external command, capture its combined output to a per-gate log, and hand
        back the exit code. A native command that writes to stderr becomes an ErrorRecord
        in a PowerShell pipeline, which `$ErrorActionPreference = 'Stop'` would turn into
        a terminating error - the gate would look crashed when it merely failed. String
        coercion keeps the evidence and the verdict separate.
    #>
    param([string]$Name, [string[]]$Command)

    $file = $Command[0]
    $arguments = @()
    if ($Command.Count -gt 1) { $arguments = $Command[1..($Command.Count - 1)] }

    $lines = & $file @arguments 2>&1 | ForEach-Object { "$_" }
    $code = $LASTEXITCODE
    if ($null -eq $code) { $code = 0 }

    $text = ($lines | Out-String).TrimEnd()
    $slug = ($Name -replace '[^A-Za-z0-9]+', '-').Trim('-').ToLowerInvariant()
    Set-Content -LiteralPath (Join-Path $gateDir ($slug + '.log')) -Value $text -Encoding utf8
    return [pscustomobject]@{ Code = $code; Output = $text }
}

function Add-Result {
    param([string]$Name, [string]$Status, [string]$Detail)

    $script:results += [pscustomobject]@{
        Name   = $Name
        Status = $Status
        Detail = $Detail
    }
    if (-not $Summary) {
        $colour = switch ($Status) {
            'PASS' { 'Green' }
            'SKIP' { 'DarkGray' }
            default { 'Red' }
        }
        Write-Host (('{0,-8} {1}' -f $Status, $Name)) -ForegroundColor $colour
    }
}

function Test-WebSources {
    <#
        A gate that always reports PASS on a repository with no CSS yet is the honest
        outcome only because the message says so: an empty verdict must never look like a
        stylelint pass over a theme nobody linted.

        The roots match what `package.json` globs. Scanning a second root (`themes/`) made
        the gate fire on files no lint target covered, and stylelint then died on
        `NoFilesFoundError` - a red gate caused by a mismatch in the gate itself.
    #>
    $root = Join-Path $repoRoot 'src'
    $extensions = @('.css', '.js', '.mjs', '.html')
    if (-not (Test-Path -LiteralPath $root)) { return @() }
    return @(Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $extensions -contains $_.Extension.ToLowerInvariant() })
}


# --- Gate 1: Python lint -------------------------------------------------------------
function Test-Tool {
    param([string]$Name)
    return [bool](Get-Command $Name -ErrorAction SilentlyContinue)
}

if (-not (Test-Tool 'python')) {
    Add-Result 'Python lint' 'FAIL' 'python is not on PATH; every Python gate below is unjudged'
    $script:results[-1].Detail | Write-Host
    exit 1
}

# Two sub-checks, one gate. `ruff` covers the defect rules in tools/ruff.toml; `exec_bits`
# covers the one of those rules a Windows checkout cannot see at all (a file mode), so the
# local sweep is not blind to the failure that turns CI red.
$lintProblems = @()

if (Test-Tool 'ruff') {
    $ruffArgs = @('check', 'tools/')
    if (Test-Path -LiteralPath (Join-Path $repoRoot 'tools/ruff.toml')) {
        $ruffArgs += @('--config', 'tools/ruff.toml')
    }
    if ($Fix) { $ruffArgs += '--fix' }
    $ruff = Invoke-Native -Name 'Python lint' -Command (@('ruff') + $ruffArgs)
    if ($ruff.Code -ne 0) { $lintProblems += $ruff.Output }
}
else {
    $lintProblems += 'ruff is not installed (pip install ruff); the gate refuses to skip quietly'
}

$bits = Invoke-Native -Name 'Exec bits' -Command @('python', 'tools/exec_bits.py')
if ($bits.Code -ne 0) { $lintProblems += $bits.Output }

if ($lintProblems.Count -eq 0) { Add-Result 'Python lint' 'PASS' '' }
else { Add-Result 'Python lint' 'FAIL' ($lintProblems -join "`n") }

# --- Gate 2: Python tests -------------------------------------------------------------
$tests = Invoke-Native -Name 'Python tests' -Command @('python', '-m', 'unittest', 'discover', '-s', 'tools/tests')
if ($tests.Code -eq 0) { Add-Result 'Python tests' 'PASS' '' }
else { Add-Result 'Python tests' 'FAIL' $tests.Output }

# --- Gate 3: Steering docs resolve ----------------------------------------------------
$docs = Invoke-Native -Name 'Doc links' -Command @('python', 'tools/doc_links.py')
if ($docs.Code -eq 0) { Add-Result 'Doc links' 'PASS' '' }
else { Add-Result 'Doc links' 'FAIL' $docs.Output }

# --- Gate 4: Credential hygiene -------------------------------------------------------
$envSafety = Invoke-Native -Name 'Env safety' -Command @('python', 'tools/wikidot_guard.py', '--verify-ignored')
if ($envSafety.Code -eq 0) { Add-Result 'Env safety' 'PASS' '' }
else { Add-Result 'Env safety' 'FAIL' $envSafety.Output }

# --- Gate 5: Secret scan --------------------------------------------------------------
if (-not $Fast) {
    if (-not (Test-Tool 'gitleaks')) {
        Add-Result 'Secret scan' 'FAIL' 'gitleaks is not installed; a committed credential is permanent, so this gate does not skip'
    }
    else {
        # Never `gitleaks dir`. Directory mode does not honour .gitignore, so it reports
        # the developer's own `.env.local` and every stale `__pycache__/*.pyc` copy of a
        # fixture - a gate that fails on every machine and therefore gets ignored. `git`
        # mode scans what could actually be published; on a repository with no commit yet,
        # `--staged` scans the index, which is what a first commit would carry.
        $commit = Invoke-Native -Name 'Secret scan probe' -Command @('git', 'rev-parse', '--verify', '--quiet', 'HEAD')
        $scope = @('git')
        if ($commit.Code -ne 0) { $scope = @('git', '--staged') }
        $scan = Invoke-Native -Name 'Secret scan' -Command (@('gitleaks') + $scope + @('--no-banner', '--redact'))
        if ($scan.Code -eq 0) { Add-Result 'Secret scan' 'PASS' '' }
        else { Add-Result 'Secret scan' 'FAIL' $scan.Output }
    }
}
else { Add-Result 'Secret scan' 'SKIP' '-Fast' }

# --- Gate 6: Web sources --------------------------------------------------------------
if (-not $Fast) {
    $webFiles = Test-WebSources
    if ($webFiles.Count -eq 0) {
        Add-Result 'Web lint' 'PASS' 'no web sources yet'
    }
    elseif (-not (Test-Path -LiteralPath (Join-Path $repoRoot 'node_modules'))) {
        Add-Result 'Web lint' 'FAIL' 'web sources exist but node_modules does not; run npm ci'
    }
    elseif (-not (Test-Tool 'npm')) {
        Add-Result 'Web lint' 'FAIL' 'npm is not on PATH; the CSS/JS gate cannot judge'
    }
    else {
        # `-Fix` means here what it means for ruff: apply the deterministic fixes, then
        # judge. The verdict is still the lint's, and a failed fix script leaves its log in
        # reports/gates/ rather than being read as a pass.
        if ($Fix) {
            Invoke-Native -Name 'Web fix' -Command @('npm', 'run', '--silent', 'fix') | Out-Null
        }
        $web = Invoke-Native -Name 'Web lint' -Command @('npm', 'run', '--silent', 'lint')
        if ($web.Code -eq 0) { Add-Result 'Web lint' 'PASS' '' }
        else { Add-Result 'Web lint' 'FAIL' $web.Output }
    }
}
else { Add-Result 'Web lint' 'SKIP' '-Fast' }

# --- Gate 7: Workflow lint ------------------------------------------------------------
if (-not $Fast) {
    if (-not (Test-Tool 'actionlint')) {
        Add-Result 'Workflow lint' 'FAIL' 'actionlint is not installed; a broken workflow fails only after the push'
    }
    else {
        $workflows = Invoke-Native -Name 'Workflow lint' -Command @('actionlint')
        if ($workflows.Code -eq 0) { Add-Result 'Workflow lint' 'PASS' '' }
        else { Add-Result 'Workflow lint' 'FAIL' $workflows.Output }
    }
}
else { Add-Result 'Workflow lint' 'SKIP' '-Fast' }


$scopeLabel = if ($Fast) { 'fast' } else { 'full' }

. (Join-Path $PSScriptRoot 'gitstate.ps1')

# The verdict has to be about *this* tree, so the ledger records what the sweep actually
# judged - the HEAD sha, a digest of `git status`, and the index tree id - and
# tools/verify_done.ps1 recomputes the same three from the shared helpers in
# tools/gitstate.ps1 and compares strings. See that file for why not a timestamp.
# PowerShell binds `,` tighter than `+`, so `@('a' + 1, 'b' + 2)` is ONE string
# ("a1 b2"), not a two-element array - the precedence trap that silently wrote this
# ledger as a single line and made the stop gate skip its own freshness check. Every
# element is parenthesised, and the write joins explicitly, so the shape is not left to
# operator precedence.
$ledger = @(
    ('# scope: ' + $scopeLabel),
    ('# head:  ' + (Get-HeadSha)),
    ('# tree:  ' + (Get-WorktreeDigest)),
    ('# index: ' + (Get-IndexTree)),
    ('# when:  ' + (Get-Date).ToString('o'))
)
foreach ($result in $script:results) {
    $ledger += ($result.Status + "`t" + $result.Name)
}
$failed = @($script:results | Where-Object { $_.Status -eq 'FAIL' })
if ($failed.Count -gt 0) {
    $ledger += ('# first failure: ' + $failed[0].Name)
}
Set-Content -LiteralPath $ledgerPath -Value ($ledger -join "`n") -Encoding utf8

if ($Summary) {
    foreach ($result in $script:results) {
        Write-Output (($result.Status.PadRight(8)) + $result.Name)
    }
    foreach ($failure in $failed) {
        Write-Output ('--- ' + $failure.Name + ' ---')
        if ($failure.Detail) {
            $head = @($failure.Detail -split "`n" | Select-Object -First 15)
            foreach ($line in $head) { Write-Output $line }
        }
    }
}

if ($failed.Count -gt 0) {
    if (-not $Summary) {
        Write-Host ''
        Write-Host ('preflight: ' + $failed.Count + ' gate(s) FAILED, first is ' + $failed[0].Name) -ForegroundColor Red
        Write-Host ('preflight: per-gate logs are in ' + $gateDir) -ForegroundColor DarkGray
    }
    exit 1
}

if (-not $Summary) {
    Write-Host ''
    Write-Host ('preflight: every gate green (' + $scopeLabel + ' sweep)') -ForegroundColor Green
}
exit 0

