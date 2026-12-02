# ============================================================================
#  SessionForge - one-line installer
#
#     irm https://raw.githubusercontent.com/merajahmad1150/SessionForge/main/install.ps1 | iex
#
#  What it does (in this order):
#    1. asks WHERE to install (everything stays in that folder)
#    2. scans what is present / missing and shows it clearly
#    3. downloads SessionForge (git if you have it, otherwise a plain ZIP - no Git needed)
#    4. installs uv + Python + packages INSIDE the folder (nothing is added to PATH)
#    5. optionally creates a desktop shortcut and starts the program
#  Re-running it on an existing folder UPDATES the program and keeps your sessions, logs and settings.
#  You can read this file first: it is plain text. It needs no administrator rights.
#
#  Optional settings (set before running, e.g.  $env:SF_DIR='D:\Tools\SessionForge'):
#    SF_DIR  SF_YES=1 (accept all defaults)  SF_BRANCH  SF_NO_SHORTCUT=1  SF_NO_LAUNCH=1
#    SF_SOURCE=<local folder>  (install from a local copy instead of GitHub)   SF_SKIP_SETUP=1
# ============================================================================

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch { }

$script:Owner  = 'merajahmad1150'
$script:Repo   = 'SessionForge'
$script:Branch = if ($env:SF_BRANCH) { $env:SF_BRANCH } else { 'main' }
$script:IsWin  = ($env:OS -eq 'Windows_NT')
$script:Auto   = [bool]$env:SF_YES
$script:LogFile = $null
$script:LogBuffer = New-Object System.Collections.Generic.List[string]
$script:KeepDirs  = @('data', 'profiles', 'logs', '.venv', '.uv_cache', '.tools', '.git', '.tmp_install')
$script:KeepFiles = @('.env', '.personal-terms.txt')

# ---------------------------------------------------------------- output helpers (timestamped)
function Write-Log($level, $msg, $color) {
    Write-Host ("[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $msg) -ForegroundColor $color
    $line = "{0} {1,-5} {2}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $level, $msg
    if ($script:LogFile) { Add-Content -LiteralPath $script:LogFile -Value $line -Encoding UTF8 } else { $script:LogBuffer.Add($line) }
}
function Write-LogOnly($text) {
    $line = "{0} {1,-5} {2}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), 'SCAN', $text
    if ($script:LogFile) { Add-Content -LiteralPath $script:LogFile -Value $line -Encoding UTF8 } else { $script:LogBuffer.Add($line) }
}
function Info($m) { Write-Log 'INFO'  $m 'Cyan' }
function Ok($m)   { Write-Log 'OK'    $m 'Green' }
function Warn($m) { Write-Log 'WARN'  $m 'Yellow' }
function Bad($m)  { Write-Log 'ERROR' $m 'Red' }

function Ask($prompt, $default) {
    if ($script:Auto) { return $default }
    $a = Read-Host ("{0} [{1}]" -f $prompt, $default)
    if ([string]::IsNullOrWhiteSpace($a)) { return $default }
    return $a.Trim().Trim('"')
}
function AskYes($prompt, $defaultYes) {
    if ($script:Auto) { return $defaultYes }
    $hint = if ($defaultYes) { 'Y/n' } else { 'y/N' }
    $a = Read-Host ("{0} [{1}]" -f $prompt, $hint)
    if ([string]::IsNullOrWhiteSpace($a)) { return $defaultYes }
    return ($a.Trim() -match '^(y|yes)$')
}
function Invoke-Native($exe, $arguments) {
    # run a program, show its output, return the exit code (stderr text must not abort the script)
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { & $exe @arguments | Out-Host; return $LASTEXITCODE } finally { $ErrorActionPreference = $old }
}

function Show-Banner {
    Write-Host ''
    Write-Host '  +----------------------------------------------------------+' -ForegroundColor Cyan
    Write-Host '  |   SessionForge  -  isolated logins, one click each       |' -ForegroundColor Cyan
    Write-Host '  |   Installer for Windows 10 / 11                          |' -ForegroundColor Cyan
    Write-Host '  +----------------------------------------------------------+' -ForegroundColor Cyan
    Write-Host '  Nothing is installed outside the folder you choose, except an optional' -ForegroundColor Gray
    Write-Host '  desktop shortcut. No administrator rights needed. Read-only scan first.' -ForegroundColor Gray
    Write-Host ''
}

# ---------------------------------------------------------------- location
function Resolve-InstallPath($p) {
    $p = $p.Trim().Trim('"')
    if ($p.StartsWith('~')) { $p = $HOME + $p.Substring(1) }
    if (-not [IO.Path]::IsPathRooted($p)) { throw "Please type a full path such as D:\Tools\SessionForge (you typed: $p)" }
    return [IO.Path]::GetFullPath($p)
}

function Get-FreeMB($path) {
    if (-not $script:IsWin) { return $null }
    try {
        $drive = [IO.Path]::GetPathRoot($path).TrimEnd('\').TrimEnd(':')
        return [int]((Get-PSDrive -Name $drive -ErrorAction Stop).Free / 1MB)
    } catch { return $null }
}

function Choose-InstallDir {
    $default = if ($env:SF_DIR) { $env:SF_DIR }
               elseif ($script:IsWin -and (Test-Path 'D:\')) { 'D:\Tools\SessionForge' }
               elseif ($script:IsWin) { Join-Path $env:USERPROFILE 'Tools\SessionForge' }
               else { Join-Path $HOME 'Tools/SessionForge' }
    Write-Host '  Where should SessionForge be installed?' -ForegroundColor White
    Write-Host '  (everything - program, Python, packages, sessions, logs - stays inside this folder)' -ForegroundColor Gray
    while ($true) {
        try {
            $full = Resolve-InstallPath (Ask '  Install location' $default)
            $root = [IO.Path]::GetPathRoot($full)
            if ($script:IsWin -and -not (Test-Path -LiteralPath $root)) { throw "The drive $root does not exist." }
            if (Test-Path -LiteralPath $full -PathType Leaf) { throw "$full is a file, not a folder." }
            if ((Test-Path -LiteralPath $full) -and (Get-ChildItem -LiteralPath $full -Force | Select-Object -First 1) `
                -and -not (Test-Path -LiteralPath (Join-Path $full 'app\main.py'))) {
                Warn "The folder $full already has other files in it."
                if (AskYes "  Install into a new sub-folder '$full\SessionForge' instead?" $true) { $full = Join-Path $full 'SessionForge' }
                else { throw 'Please choose an empty folder.' }
            }
            New-Item -ItemType Directory -Force -Path $full | Out-Null
            $probe = Join-Path $full '.write_test'
            Set-Content -LiteralPath $probe -Value 'ok'; Remove-Item -LiteralPath $probe -Force
            return $full
        } catch {
            Bad $_.Exception.Message
            if ($script:Auto) { throw }
            $default = $default
        }
    }
}

# ---------------------------------------------------------------- requirement scan
function Find-Browsers($installDir) {
    $found = New-Object System.Collections.Generic.List[string]
    $pf86 = [Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
    $known = @{
        'Brave'          = @('BraveSoftware\Brave-Browser\Application\brave.exe')
        'Google Chrome'  = @('Google\Chrome\Application\chrome.exe')
        'Microsoft Edge' = @('Microsoft\Edge\Application\msedge.exe')
        'Firefox'        = @('Mozilla Firefox\firefox.exe')
        'Vivaldi'        = @('Vivaldi\Application\vivaldi.exe')
        'Opera'          = @('Opera\opera.exe', 'Programs\Opera\opera.exe')
    }
    $bases = @($env:ProgramFiles, $pf86, $env:LOCALAPPDATA) | Where-Object { $_ }
    foreach ($name in $known.Keys) {
        foreach ($rel in $known[$name]) {
            foreach ($b in $bases) {
                $p = Join-Path $b $rel
                if (Test-Path -LiteralPath $p) { $found.Add("$name ($p)"); break }
            }
        }
    }
    # portable browsers in Apps/Tools folders on the install drive
    try {
        $drive = [IO.Path]::GetPathRoot($installDir)
        foreach ($folder in @('Apps', 'Tools', 'Portable')) {
            $dir = Join-Path $drive $folder
            if (-not (Test-Path -LiteralPath $dir)) { continue }
            Get-ChildItem -Path $dir -Recurse -Depth 4 -File -Include 'brave.exe', 'chrome.exe', 'firefox.exe', 'vivaldi.exe', 'librewolf.exe' `
                -ErrorAction SilentlyContinue | Where-Object { $_.FullName -notmatch '\\(profiles|User Data)\\' } |
                Select-Object -First 6 | ForEach-Object { $found.Add("$($_.Directory.Parent.Name)\$($_.Directory.Name)\$($_.Name) ($($_.FullName))") }
        }
    } catch { }
    return $found
}

function Show-Requirements($dir) {
    $rows = New-Object System.Collections.Generic.List[object]
    function Add-Row($item, $status, $detail) { $rows.Add([pscustomobject]@{ Item = $item; Status = $status; Detail = $detail }) }

    $os = [Environment]::OSVersion
    if ($script:IsWin) { Add-Row 'Windows 10 / 11' 'OK' ("version " + $os.Version) }
    else { Add-Row 'Windows 10 / 11' 'WARN' 'not Windows - the installer works, but launching Windows browsers needs Windows' }
    Add-Row 'PowerShell 5.1 or newer' 'OK' ("found " + $PSVersionTable.PSVersion)

    if ($env:SF_SOURCE) { Add-Row 'Internet / GitHub' 'SKIP' 'installing from a local folder (SF_SOURCE)' }
    else {
        try { Invoke-WebRequest -Uri 'https://github.com' -UseBasicParsing -Method Head -TimeoutSec 12 | Out-Null; Add-Row 'Internet / GitHub' 'OK' 'github.com reachable' }
        catch { Add-Row 'Internet / GitHub' 'MISSING' 'cannot reach github.com - check the connection or proxy' }
    }
    $free = Get-FreeMB $dir
    if ($null -ne $free) { Add-Row 'Free disk space (about 500 MB)' $(if ($free -ge 500) { 'OK' } else { 'MISSING' }) ("$free MB free on " + [IO.Path]::GetPathRoot($dir)) }

    $git = Get-Command git -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($git) { Add-Row 'Git' 'OK' 'found - future updates use git pull' }
    else { Add-Row 'Git' 'OPTIONAL' 'not found - not needed, a ZIP download is used (re-run this installer to update)' }

    $uvLocal = Join-Path $dir '.tools\uv\uv.exe'
    $uv = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (Test-Path -LiteralPath $uvLocal) { Add-Row 'uv (package manager)' 'OK' "found in $uvLocal" }
    elseif ($uv) { Add-Row 'uv (package manager)' 'OK' ("found at " + $uv.Source) }
    else { Add-Row 'uv (package manager)' 'WILL INSTALL' "into $dir\.tools\uv (no PATH change, about 20 MB)" }

    Add-Row 'Python 3.10+ with tkinter' 'AUTO' "uv reuses an installed Python 3.10+ or downloads 3.12 into $dir\.tools\python (about 30 MB)"
    Add-Row 'Python packages' 'WILL INSTALL' "customtkinter, psutil, colorama into $dir\.venv (about 60 MB)"
    Add-Row 'AI models / weights' 'NONE' 'SessionForge uses no AI models, so nothing to download'

    $browsers = Find-Browsers $dir
    if ($browsers.Count -gt 0) { Add-Row 'A supported browser' 'OK' ($browsers[0]) ; $browsers | Select-Object -Skip 1 | ForEach-Object { Add-Row '' 'OK' $_ } }
    else { Add-Row 'A supported browser' 'MISSING' 'none found - install Brave, Chrome, Edge, Firefox (portable is fine); needed to open sessions' }
    $tor = $browsers | Where-Object { $_ -match 'Tor Browser' }
    Add-Row 'Tor Browser (only for Tor sessions)' $(if ($tor) { 'OK' } else { 'OPTIONAL' }) $(if ($tor) { 'found' } else { 'not found - only needed if you want Tor sessions' })

    Write-Host ''
    Write-Host ('  {0,-38} {1,-13} {2}' -f 'REQUIREMENT', 'STATUS', 'DETAIL') -ForegroundColor White
    Write-Host ('  ' + ('-' * 100)) -ForegroundColor DarkGray
    foreach ($r in $rows) {
        $color = switch ($r.Status) { 'OK' { 'Green' } 'MISSING' { 'Red' } 'WARN' { 'Yellow' } 'WILL INSTALL' { 'Cyan' } 'AUTO' { 'Cyan' } default { 'Gray' } }
        Write-Host ('  {0,-38} [{1,-11}] {2}' -f $r.Item, $r.Status, $r.Detail) -ForegroundColor $color
        Write-LogOnly ("{0} | {1} | {2}" -f $r.Item, $r.Status, $r.Detail)
    }
    Write-Host ''
    return @($rows | Where-Object { $_.Status -eq 'MISSING' -and $_.Item -notmatch 'browser' })
}

# ---------------------------------------------------------------- source download / update
function Copy-Source($src, $dst) {
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
    foreach ($item in Get-ChildItem -LiteralPath $src -Force) {
        if ($item.PSIsContainer) {
            if ($script:KeepDirs -contains $item.Name) { continue }
            Copy-Item -LiteralPath $item.FullName -Destination $dst -Recurse -Force
        } else {
            if ($script:KeepFiles -contains $item.Name) { continue }
            Copy-Item -LiteralPath $item.FullName -Destination $dst -Force
        }
    }
    foreach ($d in 'data', 'profiles', 'logs') { New-Item -ItemType Directory -Force -Path (Join-Path $dst $d) | Out-Null }
}

function Get-Source($dir) {
    $isUpdate = Test-Path -LiteralPath (Join-Path $dir 'app\main.py')
    $git = Get-Command git -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $url = "https://github.com/$($script:Owner)/$($script:Repo).git"

    if ($env:SF_SOURCE) {
        Info "Copying SessionForge from the local folder $($env:SF_SOURCE) ..."
        Copy-Source $env:SF_SOURCE $dir
        return
    }
    if ($git -and (Test-Path -LiteralPath (Join-Path $dir '.git'))) {
        Info 'Existing git copy found - updating with git pull ...'
        $rc = Invoke-Native $git.Source @('-C', $dir, 'pull', '--ff-only')
        if ($rc -ne 0) { throw 'git pull failed. If you changed files in this folder, commit or discard them and run the installer again.' }
        return
    }
    if ($git -and -not $isUpdate) {
        Info "Downloading with git: $url ..."
        $rc = Invoke-Native $git.Source @('clone', '--depth', '1', '--branch', $script:Branch, $url, $dir)
        if ($rc -eq 0) { return }
        Warn 'git clone failed - falling back to the ZIP download.'
    }
    $tmp = Join-Path $dir '.tmp_install'
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    $zip = Join-Path $tmp 'src.zip'
    $zipUrl = "https://github.com/$($script:Owner)/$($script:Repo)/archive/refs/heads/$($script:Branch).zip"
    Info "Downloading ZIP: $zipUrl ..."
    Invoke-WebRequest -Uri $zipUrl -OutFile $zip -UseBasicParsing
    Info 'Unpacking ...'
    Expand-Archive -LiteralPath $zip -DestinationPath (Join-Path $tmp 'x') -Force
    $inner = Get-ChildItem -LiteralPath (Join-Path $tmp 'x') -Directory | Select-Object -First 1
    if (-not $inner) { throw 'The downloaded ZIP was empty.' }
    Copy-Source $inner.FullName $dir
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}

# ---------------------------------------------------------------- uv + setup
function Ensure-Uv($dir) {
    $local = Join-Path $dir '.tools\uv\uv.exe'
    if (Test-Path -LiteralPath $local) { return $local }
    $uv = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($uv) { return $uv.Source }
    $target = Join-Path $dir '.tools\uv'
    Info "Installing uv into $target (official installer, no PATH change) ..."
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    $env:UV_UNMANAGED_INSTALL = $target
    $env:INSTALLER_NO_MODIFY_PATH = '1'
    try { Invoke-Expression (Invoke-RestMethod 'https://astral.sh/uv/install.ps1') }
    finally { Remove-Item Env:UV_UNMANAGED_INSTALL -ErrorAction SilentlyContinue; Remove-Item Env:INSTALLER_NO_MODIFY_PATH -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $local) { return $local }
    $any = Get-ChildItem -LiteralPath $target -Recurse -Filter 'uv.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($any) { return $any.FullName }
    throw "uv could not be installed. Install it yourself (https://docs.astral.sh/uv/) and run this installer again."
}

function New-DesktopShortcut($dir) {
    try {
        $ws = New-Object -ComObject WScript.Shell
        $lnk = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'SessionForge.lnk'))
        $lnk.TargetPath = Join-Path $dir 'run.bat'
        $lnk.WorkingDirectory = $dir
        $icon = Join-Path $dir 'assets\logo.ico'
        if (Test-Path -LiteralPath $icon) { $lnk.IconLocation = $icon }
        $lnk.Description = 'SessionForge - isolated browser sessions'
        $lnk.Save()
        Ok 'Desktop shortcut created (the only file outside the install folder).'
    } catch { Warn ("Could not create the shortcut: " + $_.Exception.Message) }
}

# ---------------------------------------------------------------- main
function Install-SessionForge {
    Show-Banner
    $dir = Choose-InstallDir
    $script:LogFile = Join-Path $dir 'logs\install.log'
    New-Item -ItemType Directory -Force -Path (Split-Path $script:LogFile) | Out-Null
    foreach ($l in $script:LogBuffer) { Add-Content -LiteralPath $script:LogFile -Value $l -Encoding UTF8 }
    $script:LogBuffer.Clear()
    Info "Install folder: $dir"
    Info "Full details are written to $($script:LogFile)"

    Info 'Scanning what is present and what is missing ...'
    $missing = Show-Requirements $dir
    foreach ($m in $missing) { Bad ("Missing: " + $m.Item + " - " + $m.Detail) }
    if ($missing.Count -gt 0) {
        Bad 'Fix the red items above, then run the installer again. Nothing has been downloaded yet.'
        return
    }
    if (-not (AskYes '  Everything above marked WILL INSTALL / AUTO is installed inside the folder. Continue?' $true)) {
        Warn 'Cancelled. Nothing was changed except creating the empty folder.'
        return
    }

    Info 'Step 1/4  getting SessionForge ...'
    Get-Source $dir
    Ok 'SessionForge files are in place.'

    if ($env:SF_SKIP_SETUP) { Warn 'SF_SKIP_SETUP is set - stopping before the Python setup.'; return }
    $env:UV_CACHE_DIR = Join-Path $dir '.uv_cache'
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $dir '.tools\python'
    $env:UV_LINK_MODE = 'copy'

    Info 'Step 2/4  making sure uv is available ...'
    $uv = Ensure-Uv $dir
    Ok "uv: $uv"

    Info 'Step 3/4  creating the Python environment and installing packages (first time takes a few minutes) ...'
    if ($script:IsWin) {
        $p = Start-Process -FilePath (Join-Path $dir 'setup.bat') -ArgumentList 'nopause' -WorkingDirectory $dir -Wait -NoNewWindow -PassThru
        if ($p.ExitCode -ne 0) { throw "setup.bat failed (exit code $($p.ExitCode)). The messages above say why; details are in $($script:LogFile)." }
    } else {
        Push-Location $dir
        try {
            if ((Invoke-Native $uv @('venv', '.venv', '--python', '3.12')) -ne 0) { throw 'uv venv failed' }
            if ((Invoke-Native $uv @('pip', 'install', '-r', 'requirements.txt', '--python', '.venv/bin/python')) -ne 0) { throw 'package install failed' }
        } finally { Pop-Location }
    }
    Ok 'Environment ready.'

    Info 'Step 4/4  finishing ...'
    if ($script:IsWin -and -not $env:SF_NO_SHORTCUT) {
        if (AskYes '  Create a SessionForge shortcut on the desktop?' $true) { New-DesktopShortcut $dir }
    }
    Write-Host ''
    Ok 'INSTALLED SUCCESSFULLY.'
    Write-Host "  Folder : $dir" -ForegroundColor Green
    Write-Host "  Start  : double-click run.bat in that folder (or the desktop shortcut)" -ForegroundColor Green
    Write-Host "  Update : run the same installer line again - your sessions and logs are kept" -ForegroundColor Green
    Write-Host ''
    if ($script:IsWin -and -not $env:SF_NO_LAUNCH) {
        if (AskYes '  Start SessionForge now?' $true) { Start-Process -FilePath (Join-Path $dir 'run.bat') -WorkingDirectory $dir }
    }
}

try { Install-SessionForge }
catch {
    Bad ("INSTALL FAILED: " + $_.Exception.Message)
    if ($script:LogFile) { Bad "Details: $($script:LogFile)" }
    Write-Host '  Nothing outside the chosen folder was changed. Fix the problem and run the installer again.' -ForegroundColor Yellow
}
