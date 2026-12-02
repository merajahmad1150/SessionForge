<p align="center"><img src="assets/logo.svg" width="120" alt="SessionForge logo"></p>

# SessionForge

**Run many independent browser sessions side by side.** Each session has its
own cookies, logins, history and cache, so you can stay logged in to several
accounts of the same site (Instagram, Facebook, ChatGPT, Claude, X, TikTok
and any other) at the same time, each in its own window.

It is not a new browser. It starts the browser you already have (Brave,
Chrome, Edge, Firefox, Tor Browser and more) with a separate profile folder
per session.

## Install on any Windows PC (one line)

Open **PowerShell** and paste:

```powershell
irm https://raw.githubusercontent.com/merajahmad1150/SessionForge/main/install.ps1 | iex
```

The installer **asks where to install** (for example D:\Tools\SessionForge),
**shows what is present and what is missing**, then downloads the program
and sets up Python and the packages **inside that folder**. Nothing is added
to PATH and no administrator rights are needed. Run the same line again
later to **update**; your sessions, logs and settings are kept.

You can read the installer first: it is the plain text file install.ps1 in
this repository.

## Install from a clone (manual way)

```
git clone https://github.com/merajahmad1150/SessionForge.git
cd SessionForge
setup.bat
run.bat
```

- **setup.bat** creates the environment with uv, installs the packages,
  copies .env.example to .env and checks the requirements. It prints a
  timestamp for every step and stays open if something fails.
- **.env** is optional. SessionForge needs no secrets today. If you ever add
  a key, put the real value only in .env (it is git-ignored) and keep fake
  values in .env.example.
- **run.bat** starts the program (and runs setup.bat first on a fresh copy).

## What SessionForge needs

The installer and setup.bat check all of this and show what is missing:

- **Windows 10 or 11** and **PowerShell 5.1+** (already part of Windows).
- **uv** and **Python 3.10 or newer with tkinter**: installed automatically
  inside the folder if missing.
- **Python packages**: customtkinter, psutil, colorama (about 60 MB).
- **At least one browser**: Brave, Chrome, Edge, Firefox, Vivaldi, Opera or
  Tor Browser. Portable copies work; the app has a Find installed browsers
  button.
- **AI models or weights: none.** SessionForge uses no models, so nothing
  large is downloaded. (If a future feature needs weights, they will
  download to a cache on first use and never be committed to this
  repository.)

Check at any time with:  .venv\Scripts\python.exe -m app.utils.preflight

## Hardware assumptions

Built and tuned for a **low-spec laptop**: dual-core CPU, 8 to 12 GB RAM, no
dedicated GPU. SessionForge itself is light. Each open session is a **full
browser**, so memory use grows with the number of open sessions (every card
shows its live memory). Saved but closed sessions cost nothing. The app
warns above a limit you choose (default 4).

## How it works

Every session has its own profile folder. The browser **type** decides how
that folder is used, so any browser works:

- **Chromium family** (Brave, Chrome, Edge, Vivaldi, Opera): --user-data-dir
- **Firefox family** (Firefox, LibreWolf, Waterfox, Floorp): -no-remote
  -profile
- **Tor Browser**: like Firefox, plus an optional separate Tor connection
  per session
- **Other**: your own command line using {profile_dir} and {url}

Each session can use a different browser. A running browser is matched to
its session by the profile folder in its command line, so sessions are
recognised even if they were started before the app. Closing is polite (the
browser is asked to close its windows) so it can save the newest cookies.

## Tor Browser sessions

By default every Tor session gets its **own tor.exe** (taken from the Tor
Browser folder) with its own data folder and port, and the app waits for
Bootstrapped 100% before opening the browser. This follows the documented
TOR_SKIP_LAUNCH, TOR_SOCKS_PORT and TOR_SKIP_CONTROLPORTTEST variables.

**Limits:** Tor Browser forgets cookies and history when it closes, by
design, so logins do not persist in Tor sessions. The Tor Project advises
against running several Tor Browsers at once. The New Identity button does
not work in this mode.

## Keyboard shortcuts

- **Ctrl+N** new session, **Enter** launch, **Ctrl+W** close,
  **Ctrl+Shift+W** close all
- **F2** edit, **Delete** delete, **F5** refresh, **Ctrl+F** search,
  **Ctrl+A** select all
- **Arrow keys** move the selection, **Shift/Ctrl+click** multi-select
- **Ctrl+L** show or hide the log, **Ctrl+B** browsers, **Ctrl+,** settings,
  **Ctrl+Q** quit
- In text fields: **Ctrl+C/X/V/A** work even with an Urdu, Arabic or Hindi
  keyboard. **Right-click** pastes at the cursor (menu if text is selected).
  **Enter** moves to the next field in dialogs.

Point at any button for a short explanation. The gear icon (top right) opens
Settings: default browser, what to show or hide, refresh, and folder
locations.

## Folder structure

```
SessionForge/
  install.ps1        one-line installer (PowerShell)
  setup.bat          one-click setup (uv venv + packages + check)
  run.bat            start the program
  publish.bat        one-click publish to GitHub (maintainer)
  pyproject.toml     project + dependencies (uv)   requirements.txt  same list
  .env.example       optional settings template    .gitignore  keeps private data out
  README.md  CHANGELOG.md  LICENSE
  app/
    main.py          entry point (never closes silently)
    version.py
    core/            profile_store, browsers, engines, browser_launcher,
                     tor_support, maintenance
    ui/              main_window, dialogs, theme, textmenu, tooltip
    utils/           logger_setup, winutil, envfile, preflight
  assets/            logo (svg, png, ico)
  scripts/           secret_scan.py, publish.ps1, make_logo.py
  data/  profiles/  logs/     created at run time, git-ignored (your sessions live here)

```

## Logs

Everything is recorded in **logs\sessionforge.log** with millisecond
timestamps: actions, timings, memory per session, system information, a list
of installed files and any error. The CMD window shows only the important
lines; the in-app log panel highlights key events and dims routine ones. A
hang of 12 seconds or more writes thread stacks to logs\faulthandler.log,
and crashes to logs\CRASH_*.log.

## Privacy and safety

- **Your sessions never leave your PC.** Cookies and logins live in
  profiles\, settings in data\, logs in logs\. All three are git-ignored.
- **publish.bat runs scripts\secret_scan.py before every upload** and stops
  if it finds a login/cookie file, .env, key, log, media or model file, an
  API key or password, an e-mail address, a phone number, a personal user
  path, or any word from your own private list in .personal-terms.txt (git-
  ignored).
- The code contains no keys or personal data (verified by scanning every
  file).

## Known limitations

- Windows only for launching and focusing windows (graceful close and Focus
  use Windows APIs). The code imports and tests on other systems.
- Tor sessions do not keep logins (Tor Browser design) and were tested with
  stand-in programs plus the real tor program, not yet widely with real Tor
  Browser builds.
- Windows may refuse to bring a window to the front if another program holds
  focus.
- Several full browsers at once need RAM. The shown memory counts shared
  pages in every process, so it can look higher than Task Manager.
- No automatic backup of session folders yet (see ideas in CHANGELOG).

## For the maintainer: publish to GitHub

**First time (about two minutes):**

- Put this folder where you keep your tools (for example
  D:\Tools\SessionForge).
- Double-click **publish.bat**. It checks Git, runs the safety scan and
  creates the local repository.
- When asked, create an **empty** repository named SessionForge on GitHub
  (the page opens for you; do not tick README, .gitignore or license), then
  press Enter. If the GitHub CLI is installed it does this step itself.
- It commits and pushes. You are already signed in through Git, so no
  password is asked. At the end it prints the install line for other
  computers.

**Every later change (one line):**

```
publish.bat "what I changed"
```

Plain Git alternative:

```powershell
git add -A; git commit -m "what I changed"; git push
```

Tip: use your GitHub no-reply e-mail for commits so your real address stays
private (GitHub, Settings, Emails).

## License

MIT. See LICENSE.
