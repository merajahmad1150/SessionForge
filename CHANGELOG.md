# SessionForge - Changelog

Newest version at the bottom.

## v1 Aug 28, 2026

**First release.** Create named sessions with a platform, launch each in its
own isolated Brave profile, close them, and see a timestamped activity log.
Packaged with run.bat and requirements.txt.

## v1.1 Oct 16, 2026

**Speed and robustness**, found by analysing real log files.

- **Lag fix.** Cards are built once and updated in place instead of
  rebuilding the whole grid every 1.5 seconds. A status refresh over 30
  cards takes under 1 millisecond in a test; the old rebuild took about 380
  milliseconds.
- **No timer refresh by default.** Status refreshes on window focus, after
  actions, with F5 or the Refresh button, and optionally on a timer.
- **Background work.** Process scanning, launching and closing run in
  threads, so the window never freezes.
- **Reliable detection.** Sessions are found by scanning for their profile
  folder instead of trusting a launcher process id that Chromium can hand
  off.
- **Polite close** so cookies are saved; a second click forces it. The Focus
  button really brings the window to the front.
- **Safer files.** profiles.json and settings.json are written atomically
  with a .bak copy; a damaged file is kept aside and the backup restored.
- **Search, multi-select, arrow keys, right-click menu**, memory per
  session, right-click paste and layout-independent Ctrl+C/X/V/A in every
  text field.
- **Logging.** System information, timings, UI stall detection, a hang
  watchdog, thread and callback errors, folder sizes and orphan folder
  report.

## v1.2 Nov 19, 2026

**Any browser.**

- Browsers are a list (Settings, Manage browsers, Ctrl+B). Each session
  picks its own browser or uses the default. Chromium family, Firefox
  family, Tor Browser and custom command lines are supported.
- **Find installed browsers** searches the usual folders and adds what it
  finds.
- Windows of Firefox-type browsers are recognised, so Focus and polite Close
  work for them too.
- The old single-browser setting is migrated automatically.

**Tor Browser sessions.** Optional separate tor.exe per session with its own
data folder and port, progress shown on the card, stopped when the session
closes.

**Disk space.** Right-click a session, Clear cache (keeps logins).

**Logging.** The CMD window shows INFO and above in a short format; every
detail still goes to the log file. The in-app panel hides details by
default. The log lists every installed file with a short hash, so a partly
applied update is obvious. False UI-stall warnings during native file
pickers were removed, the first status scan reads far fewer command lines,
and notes text is no longer written to the log.

## v1.3 Dec 1, 2026

**Published on GitHub, installable with one line.**

- **install.ps1**: one-line PowerShell installer. Asks the install folder,
  scans requirements and shows what is missing, downloads the program (git
  or plain ZIP), installs uv, Python and packages inside the folder, offers
  a desktop shortcut. Re-running it updates and keeps sessions, logs and
  settings.
- **publish.bat**: one-click publish. Runs a secret and personal-data scan
  first, creates the repository on first use, then commits and pushes.
  Later: publish.bat "message".
- **scripts/secret_scan.py**: blocks logins, .env, keys, logs, media, model
  files, API keys, passwords, e-mails, phone numbers, personal paths and
  your own private words.
- **setup.bat** (uv venv, packages, check, timestamps, pauses on error),
  **pyproject.toml** and **requirements.txt** (verified against the real
  imports), .gitignore, .gitattributes, .env.example, MIT LICENSE.
- **app.utils.preflight**: requirement check you can run any time.

**Folder organisation.** logger_setup.py and winutil.py moved from app/core
to app/utils. New files: app/utils/envfile.py, app/utils/preflight.py,
app/ui/tooltip.py, assets/, scripts/. SETUP_GUIDE.md was merged into
README.md.

**Look and feel.** New logo (window icon, header, README, shortcut). The
purple theme was replaced by a navy, sky, teal, green and amber palette. The
gear icon for Settings moved to the top right corner. Settings can hide the
log panel, the shortcut bar and the header summary, and shows folder
locations. Hover tooltips explain the buttons. Dialogs scroll and clamp to
the screen height so nothing is cut off. The log panel highlights important
lines and dims routine ones.

**Privacy.** No hard-coded personal paths remain: browser search folders
derive from the drive the program is on, or from SESSIONFORGE_SEARCH_ROOTS
in .env.

**Ideas for later.** Back up and restore a session folder, session groups
with Launch group, restore last tabs per session, auto-close idle sessions,
a per-session window colour, and drag-and-drop of a browser program into the
Browsers window.

## v1.3.1 Dec 1, 2026

**Fix: publish.bat stopped with 'fatal: Needed a single revision'.** On
Windows PowerShell 5.1, any text a Git command writes to the error stream
becomes a script error. Checking for an existing commit on a brand-new
repository writes such text, so the first publish failed. The checks now use
quiet Git options and run with safe error handling, and the repository is
created with git init plus symbolic-ref so it also works with older Git
versions.

Changed file: scripts/publish.ps1. Nothing else needs to be touched; an
already created, still empty local repository is detected and reused.

