<#
 SessionForge - one-click publish to GitHub.
   publish.bat                      (asks for a short message)
   publish.bat "fixed the tabs"     (no questions)
 First run: sets everything up (git, repo, remote) and uploads. Next runs: commit + push only.
 Safety: runs scripts\secret_scan.py first and STOPS if anything private would be uploaded.
#>
param(
    [Parameter(ValueFromRemainingArguments = $true)] [string[]] $MessageParts,
    [switch] $NoPause
)

$ErrorActionPreference = 'Stop'
$GitExe = 'git'
$Owner = 'merajahmad1150'
$Repo  = 'SessionForge'
$Desc  = 'Run many isolated, always-logged-in browser sessions side by side (Brave, Chrome, Firefox, Tor and more).'
$RemoteUrl = if ($env:SF_REMOTE_URL) { $env:SF_REMOTE_URL } else { "https://github.com/$Owner/$Repo.git" }
$Installer = "irm https://raw.githubusercontent.com/$Owner/$Repo/main/install.ps1 | iex"

function Stamp { (Get-Date).ToString('HH:mm:ss') }
function Info($m)  { Write-Host ("[{0}] {1}" -f (Stamp), $m) -ForegroundColor Cyan }
function Good($m)  { Write-Host ("[{0}] {1}" -f (Stamp), $m) -ForegroundColor Green }
function Warn($m)  { Write-Host ("[{0}] {1}" -f (Stamp), $m) -ForegroundColor Yellow }
function Fail($m)  { Write-Host ("[{0}] {1}" -f (Stamp), $m) -ForegroundColor Red }
function Invoke-Git { & $GitExe @args; if ($LASTEXITCODE -ne 0) { throw "git $($args -join ' ') failed (exit code $LASTEXITCODE)" } }
function Get-GitOut {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        $o = & $GitExe @args 2>$null
        if ($LASTEXITCODE -ne 0) { return '' }
        return ($o -join "`n").Trim()
    } finally { $ErrorActionPreference = $old }
}
function Test-Quiet($exe, $arguments) {
    # true if the command succeeded; its output and error text are discarded
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { & $exe @arguments *> $null; return ($LASTEXITCODE -eq 0) } catch { return $false } finally { $ErrorActionPreference = $old }
}

function Find-Python {
    foreach ($p in @('.venv\Scripts\python.exe', '.venv/bin/python')) {
        if (Test-Path -LiteralPath $p) { return @((Resolve-Path $p).Path) }
    }
    foreach ($n in @('python', 'python3')) { $c = Get-Command $n -ErrorAction SilentlyContinue; if ($c) { return @($c.Source) } }
    $c = Get-Command py -ErrorAction SilentlyContinue; if ($c) { return @($c.Source, '-3') }
    return $null
}

function Finish($code) {
    if (-not $NoPause -and -not $env:PUBLISH_NOPAUSE) { Read-Host 'Press Enter to close' | Out-Null }
    exit $code
}

try {
    Set-Location (Split-Path $PSScriptRoot -Parent)
    Info "Publishing SessionForge from $(Get-Location)"

    $gitCmd = Get-Command git -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $gitCmd) {
        Fail 'Git is not installed. Install Git for Windows from https://git-scm.com/download/win and run this again.'
        Finish 1
    }

    $script:GitExe = $gitCmd.Source
    $GitExe = $gitCmd.Source

    # 1. remove files that older versions had (they were moved or merged)
    foreach ($old in @('app/core/logger_setup.py', 'app/core/winutil.py', 'SETUP_GUIDE.md')) {
        if (Test-Path -LiteralPath $old) { Remove-Item -LiteralPath $old -Force; Info "Removed obsolete file $old" }
    }

    # 2. repository + identity
    if (-not (Test-Path -LiteralPath '.git')) {
        Info 'Creating the local git repository (first run)...'
        Invoke-Git init
        Invoke-Git symbolic-ref HEAD refs/heads/main
    }
    $firstRun = -not (Test-Quiet $GitExe @('rev-parse', '--verify', '--quiet', 'HEAD'))
    $name = Get-GitOut config user.name; $email = Get-GitOut config user.email
    if (-not $name -or -not $email) {
        Warn 'Git does not know who you are yet.'
        if (-not $name)  { $name  = Read-Host 'Your name for commits'; Invoke-Git config user.name $name }
        if (-not $email) { $email = Read-Host 'Your e-mail for commits (a GitHub no-reply address keeps your real one private)'; Invoke-Git config user.email $email }
    }
    Info "Commits will be signed as: $name <$email>"
    if ($firstRun -and $email -notmatch 'noreply') {
        Warn 'That e-mail becomes PUBLIC in the commit history. To hide it use your GitHub no-reply address'
        Warn '(GitHub > Settings > Emails > "Keep my email addresses private") and run:  git config user.email "<id>+merajahmad1150@users.noreply.github.com"'
        if (-not $env:SF_YES) {
            $a = Read-Host 'Continue with this e-mail? [Y/n]'
            if ($a -match '^(n|no)$') { Fail 'Stopped. Change the e-mail, then run publish.bat again.'; Finish 1 }
        }
    }

    # 3. remote
    $remotes = (Get-GitOut remote) -split "`n"
    if ($remotes -notcontains 'origin') {
        Info "No GitHub remote yet. Target: $RemoteUrl"
        $created = $false
        if (-not $env:SF_REMOTE_URL) {
            $gh = Get-Command gh -ErrorAction SilentlyContinue
            if ($gh) {
                if (Test-Quiet $gh.Source @('auth', 'status')) {
                    Info 'GitHub CLI found and signed in - creating the repository for you...'
                    & gh repo create "$Owner/$Repo" --public --description $Desc --source . --remote origin
                    if ($LASTEXITCODE -eq 0) { $created = $true; Good 'Repository created on GitHub.' }
                }
            }
            if (-not $created) {
                $url = "https://github.com/new?name=$Repo&description=" + [uri]::EscapeDataString($Desc)
                Warn 'One manual step (30 seconds): create the EMPTY repository on GitHub.'
                Write-Host "  1. A browser page opens: $url" -ForegroundColor White
                Write-Host "  2. Keep it EMPTY: do NOT tick 'Add a README', '.gitignore' or 'license'." -ForegroundColor White
                Write-Host "  3. Click 'Create repository', then come back here and press Enter." -ForegroundColor White
                try { Start-Process $url } catch { Warn "Open this link yourself: $url" }
                Read-Host 'Press Enter after the repository exists' | Out-Null
            }
        }
        if (-not $created) { Invoke-Git remote add origin $RemoteUrl }
    }

    # 4. safety scan (stops everything if something private would be uploaded)
    $py = @(Find-Python)
    if (-not $py -or -not $py[0]) { Fail 'Python was not found, so the safety scan cannot run. Run setup.bat first.'; Finish 1 }
    Info 'Running the secret / personal-data scan...'
    & $py[0] @($py[1..($py.Count)] | Where-Object { $_ }) 'scripts/secret_scan.py'
    if ($LASTEXITCODE -ne 0) { Fail 'PUBLISH STOPPED by the safety scan (details above). Nothing was uploaded.'; Finish 1 }

    # 5. commit
    $msg = ($MessageParts -join ' ').Trim()
    if (-not $msg) {
        if ($env:SF_YES) { $msg = '' } else { $msg = (Read-Host 'Short description of this change (Enter = automatic)').Trim() }
    }
    if (-not $msg) { $msg = 'Update ' + (Get-Date).ToString('yyyy-MM-dd HH:mm') }
    Invoke-Git add -A
    & $py[0] @($py[1..($py.Count)] | Where-Object { $_ }) 'scripts/secret_scan.py' '--staged'
    if ($LASTEXITCODE -ne 0) { Fail 'PUBLISH STOPPED: the staged files failed the scan.'; Invoke-Git reset -q; Finish 1 }
    & $GitExe diff --cached --quiet
    if ($LASTEXITCODE -eq 0) {
        Info 'No file changes since the last publish.'
    } else {
        Info "Committing: $msg"
        Invoke-Git commit -q -m $msg
        Good 'Changes committed.'
    }

    # 6. push
    Info 'Uploading to GitHub (a sign-in window may appear the first time)...'
    & $GitExe push -u origin main
    if ($LASTEXITCODE -ne 0) {
        Warn 'Push was refused (the GitHub repository probably already has other commits). Trying to merge them first...'
        & $GitExe pull --rebase origin main --allow-unrelated-histories
        if ($LASTEXITCODE -ne 0) { throw 'Could not merge with the existing GitHub content. Create a fresh EMPTY repository, or ask for help.' }
        Invoke-Git push -u origin main
    }
    Good 'PUBLISHED.'
    Write-Host ''
    Write-Host "  Repository : https://github.com/$Owner/$Repo" -ForegroundColor Green
    Write-Host "  Install it anywhere with this one line in PowerShell:" -ForegroundColor Green
    Write-Host "      $Installer" -ForegroundColor White
    Write-Host '  Next time, publish changes with:  publish.bat "what you changed"' -ForegroundColor Green
    Finish 0
}
catch {
    Fail ("ERROR: " + $_.Exception.Message)
    Fail 'Nothing was lost. Fix the problem above and run publish.bat again.'
    Finish 1
}
