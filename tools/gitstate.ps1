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

function Get-WorktreeDigest {
    # The full `git status` listing, hashed. Ignored paths (reports/, node_modules/) never
    # appear, so a sweep's own output cannot invalidate the verdict it just produced.
    $status = & git status --porcelain=v1 --untracked-files=normal 2>$null
    $text = (@($status) | ForEach-Object { "$_" }) -join "`n"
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
