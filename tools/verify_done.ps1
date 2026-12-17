#!/usr/bin/env pwsh
# Answer one question with a deterministic verdict: is the last recorded gate sweep still
# a valid proof of the tree in front of us?
#
# Why a separate tool instead of a rule: "run the gates before you call it done" is an
# instruction the model has to *remember*, and the failure it prevents is exactly the one
# a long or compacted session cannot see - the ledger says PASS but the source changed
# afterwards, so the verdict is about a tree nobody has. This turns the instruction into
# a check any agent, hook or human can run for a boolean: the sweep must exist, it must
# have no FAIL line, and nothing it judged may have moved since it ran.
#
# It reads `reports/last_gate_summary.txt` - the tab-separated ledger `tools/preflight.ps1`
# writes - so the two tools can never disagree about what the last sweep said.
#
#   -Staged judges only the index (what a commit would contain) instead of the working
#   tree; `.githooks/pre-commit` uses it, because a scratch file left in the tree must not
#   block a commit it is not part of.
#
#   -Strict also requires a full sweep whose ledger names every load-bearing gate. A stop
#   gate that quietly accepts a subset is the same bug it exists to catch.
#
#   -Proof prints a paste-ready block for the "Proof" section of the PR template.
#
# Exit codes: 0 the sweep still proves this tree, 1 it does not, 2 it cannot tell (no
# repository, or no ledger at all - which is "unverified", never "verified").
param(
    [switch]$Staged,
    [switch]$Strict,
    [switch]$Proof
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$ledgerPath = Join-Path $repoRoot 'reports/last_gate_summary.txt'

$requiredGates = @(
    'Python lint',
    'Python tests',
    'Doc links',
    'Env safety',
    'Secret scan',
    'Web lint',
    'Workflow lint'
)

# State that lives beside the sources but is not a source change: the sweep writes
# `reports/` itself, and the rest is tool state or a local credential file. A file under
# one of these cannot invalidate a verdict it did not inform.
$ignoredPaths = @(
    '^reports/',
    '^node_modules/',
    '^dist/',
    '^\.venv/',
    '^__pycache__/',
    '^\.ruff_cache/',
    '^\.git/'
)
$ignoredNames = @('.env.local', 'HANDOFF.md', 'PLAN.md')

function Test-IgnoredPath {
    param([string]$Normalised)
    foreach ($pattern in $ignoredPaths) {
        if ($Normalised -match $pattern) { return $true }
    }
    $leaf = Split-Path -Leaf $Normalised
    foreach ($name in $ignoredNames) {
        if ($leaf -eq $name) { return $true }
    }
    return $false
}

function Invoke-Git {
    param([string[]]$Arguments)
    $lines = & git @Arguments 2>&1 | ForEach-Object { "$_" }
    return [pscustomobject]@{ Code = $LASTEXITCODE; Lines = @($lines) }
}

if (-not (Test-Path -LiteralPath $ledgerPath)) {
    Write-Output 'verify_done: no ledger. Run pwsh -File tools/preflight.ps1 first.'
    exit 2
}

$inside = Invoke-Git @('rev-parse', '--is-inside-work-tree')
if ($inside.Code -ne 0) {
    Write-Output 'verify_done: not a git repository, so nothing can be judged.'
    exit 2
}

. (Join-Path $PSScriptRoot 'gitstate.ps1')

$scope = ''
$recordedHead = ''
$recordedTree = ''
$recordedIndex = ''
$entries = @()
# Each header key is matched independently against the whole line. A `continue` after the
# first hit read a ledger whose header had collapsed onto one line - which is exactly how
# this gate once reported VERIFIED over a tree it had never compared. A reader that skips
# what it did not understand is the same defect as a gate that skips a tool it cannot find.
foreach ($line in (Get-Content -LiteralPath $ledgerPath)) {
    if ($line -match '(?:^|\s)#\s*scope:\s*(\S+)') { $scope = $Matches[1] }
    if ($line -match '(?:^|\s)#\s*head:\s*(\S+)') { $recordedHead = $Matches[1] }
    if ($line -match '(?:^|\s)#\s*tree:\s*(\S+)') { $recordedTree = $Matches[1] }
    if ($line -match '(?:^|\s)#\s*index:\s*(\S+)') { $recordedIndex = $Matches[1] }
    if ($line.StartsWith('#')) { continue }
    if (-not $line.Trim()) { continue }
    $parts = $line -split "`t"
    if ($parts.Count -lt 2) {
        Write-Output ('verify_done: malformed ledger line: ' + $line)
        exit 2
    }
    $entries += [pscustomobject]@{ Status = $parts[0].Trim(); Name = $parts[1].Trim() }
}

if ($entries.Count -eq 0) {
    Write-Output 'verify_done: the ledger records no gate at all, which is not a proof.'
    exit 2
}

$failures = @($entries | Where-Object { $_.Status -eq 'FAIL' })
if ($failures.Count -gt 0) {
    foreach ($failure in $failures) { Write-Output ('verify_done: last sweep FAILED ' + $failure.Name) }
    exit 1
}

# Fail closed on a ledger that cannot identify the tree it judged. An absent digest used
# to skip the comparison, which turned a broken ledger into a green verdict.
if (-not $recordedTree -or -not $recordedHead) {
    Write-Output 'verify_done: the ledger carries no head/tree digest, so it proves no tree. Re-run tools/preflight.ps1.'
    exit 2
}

if ($Staged) {
    if (-not $recordedIndex) {
        Write-Output 'verify_done: the ledger carries no index id. Re-run tools/preflight.ps1.'
        exit 2
    }
    $now = Get-IndexTree
    if ($recordedIndex -ne $now) {
        Write-Output ('verify_done: the index changed since the sweep (' + $recordedIndex + ' -> ' + $now + ')')
        exit 1
    }
}
else {
    $nowHead = Get-HeadSha
    if ($recordedHead -ne $nowHead) {
        Write-Output ('verify_done: HEAD moved since the sweep (' + $recordedHead + ' -> ' + $nowHead + ')')
        exit 1
    }
    $nowTree = Get-WorktreeDigest
    if ($recordedTree -ne $nowTree) {
        Write-Output 'verify_done: the working tree changed since the sweep; re-run pwsh -File tools/preflight.ps1'
        exit 1
    }
}

if ($Strict) {
    if ($scope -ne 'full') {
        Write-Output ('verify_done: -Strict needs a full sweep; the ledger says scope=' + $scope)
        exit 1
    }
    $missing = @()
    foreach ($gate in $requiredGates) {
        $entry = @($entries | Where-Object { $_.Name -eq $gate -and $_.Status -eq 'PASS' })
        if ($entry.Count -eq 0) { $missing += $gate }
    }
    if ($missing.Count -gt 0) {
        foreach ($gate in $missing) { Write-Output ('verify_done: no PASS recorded for ' + $gate) }
        exit 1
    }
}

if ($Proof) {
    Write-Output '## Proof'
    Write-Output ''
    Write-Output ('- sweep: ' + $scope + ', ' + $entries.Count + ' gate(s), no FAIL')
    Write-Output ('- head: ' + $recordedHead + ', tree: ' + $recordedTree + ', index: ' + $recordedIndex)
    foreach ($entry in $entries) { Write-Output ('  - ' + $entry.Status + ' ' + $entry.Name) }
}

Write-Output ('VERIFIED (' + $scope + ' sweep, ' + $entries.Count + ' gate(s))')
exit 0

