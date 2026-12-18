# The three values that say *which* tree a gate sweep judged.
#
# Both `tools/preflight.ps1` (which records them in the ledger) and
# `tools/verify_done.ps1` (which recomputes and compares them) dot-source this file. Two
# copies of the same digest would eventually disagree, and a stop gate that disagrees
# with the sweep it is checking is worse than no stop gate at all.
#
# A timestamp was the obvious first idea and it is wrong: a file restored from a backup
# keeps its old mtime, a fresh checkout rewrites every mtime at once, and many copies set
# `LastWriteTime` to "now" while extracting. Content digests answer the question that was
# actually asked - "are these the same bytes?" - without depending on a clock.

function Get-RepoRoot {
    # `git status`, `git diff` and `hash-object` all report paths, and those paths are only
    # the same string when every call runs from the repository root - not from whatever
    # directory the caller happened to be in.
    $top = & git rev-parse --show-toplevel 2>$null
    if ($LASTEXITCODE -eq 0 -and $top) { return (("$top").Trim()) }
    return $null
}

function Get-WorktreeDigest {
    # The *content* of the working tree, not the list of paths git calls dirty.
    #
    # Hashing `git status --porcelain` answers "which files differ", so a file that is
    # already modified when the sweep runs digests identically after a second edit: `M
    # file` before, `M file` after. `verify_done.ps1 -Strict` then printed VERIFIED over
    # bytes no sweep had judged - the exact failure this gate exists to prevent. Reproduced
    # against a scratch repository; pinned by
    # tools/tests/test_stop_gate.py::StopGateTest::test_a_second_edit_to_an_already_dirty_file_is_refused.
    #
    # So the digest is built from bytes: the two patch streams carry every changed byte of
    # every tracked file (staged and unstaged, with or without a commit yet), and an
    # untracked file contributes its blob id. Ignored paths appear in neither, so the
    # sweep's own output cannot invalidate the verdict it just produced.
    $root = Get-RepoRoot
    $at = @()
    if ($root) { $at = @('-C', $root) }

    $chunks = @(
        (@(& git --no-pager @at diff --no-color --no-ext-diff --binary 2>$null) -join "`n"),
        (@(& git --no-pager @at diff --cached --no-color --no-ext-diff --binary 2>$null) -join "`n")
    )

    # `git ls-files` prints a non-ASCII path as a C-quoted escape - `"b\303\240i.md"` - under
    # the default `core.quotePath=true`, and a quoted string is not a path anything can open,
    # so every Vietnamese filename digested as the same constant and an edit inside one was
    # invisible. Two separate switches have to be flipped: the quoting, and the encoding a
    # native command's stdout is decoded with (the OEM code page on Windows, where `bài.md`
    # arrives as `bÃ i.md`).
    $restore = $null
    if ($IsWindows -or $null -eq $IsWindows) {
        # Undefined in Windows PowerShell 5.1, which only runs on Windows, so a null means
        # Windows too - the rule in AGENTS.md (ask `$IsWindows`, never `$env:OS`) still decides.
        try {
            $restore = [Console]::OutputEncoding
            [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
        } catch {
            # A host that refuses the encoding change is not a failed sweep; the loop below
            # throws on a path it cannot read instead of pretending it read it.
            $restore = $null
        }
    }
    try {
        $others = @(& git @at -c core.quotePath=false ls-files --others --exclude-standard 2>$null |
            Where-Object { "$_".Trim() } | Sort-Object)
    } finally {
        if ($null -ne $restore) { [Console]::OutputEncoding = $restore }
    }

    foreach ($relative in $others) {
        $full = if ($root) { Join-Path $root $relative } else { $relative }
        # `Get-FileHash` reads the bytes on disk, so no round trip through a subprocess's argv
        # can lose the file. A file it cannot read throws: an `unreadable` placeholder digests
        # the same before and after an edit, which is the fail-open this function exists to
        # remove. `-ErrorAction Stop` is what makes that true - the cmdlet's own failure is
        # non-terminating, so without it the property read fails on a null and the message
        # names the null rather than the file.
        try {
            $file = Get-FileHash -LiteralPath $full -Algorithm SHA256 -ErrorAction Stop
            $hash = $file.Hash.ToLowerInvariant()
        } catch {
            throw (
                'Get-WorktreeDigest: cannot hash untracked file "' +
                $relative + '": ' + $_.Exception.Message
            )
        }
        $chunks += ($relative + ' ' + $hash)
    }

    $text = ($chunks -join "`n")
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($text)
    $hash = [System.Security.Cryptography.SHA256]::Create().ComputeHash($bytes)
    return (($hash | ForEach-Object { $_.ToString('x2') }) -join '')
}

function Get-HeadSha {
    # `unborn` on a repository with no commit yet - a real state for this repo before its
    # first push, and one that must not read as "some sha".
    $probe = & git rev-parse --verify --quiet HEAD 2>$null
    if ($LASTEXITCODE -eq 0 -and $probe) { return ("$probe").Trim() }
    return 'unborn'
}

function Get-IndexTree {
    # `git write-tree` is the deterministic id of what a commit would contain, which is the
    # correct comparison for a pre-commit hook (it judges the staged bytes, not the tree).
    $probe = & git write-tree 2>$null
    if ($LASTEXITCODE -eq 0 -and $probe) { return ("$probe").Trim() }
    return 'none'
}
