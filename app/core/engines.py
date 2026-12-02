"""
engines.py
-----------
Builds the command line (and environment) that starts a browser with an
isolated profile folder, for each supported engine. See browsers.py.
"""

import logging
import os
import shlex
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger("engines")

CHROMIUM_FLAGS = ["--no-first-run", "--no-default-browser-check", "--disable-session-crashed-bubble"]

# Harmless first-run quieting for plain Firefox-family browsers (never used for Tor Browser:
# its privacy settings are left exactly as the Tor Project ships them).
FIREFOX_USER_JS = """\
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.aboutwelcome.enabled", false);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("datareporting.policy.dataSubmissionPolicyBypassNotification", true);
"""


def tokenize(template: str) -> List[str]:
    """Split an argument string on spaces, keeping "quoted parts" together (Windows-path safe)."""
    if not template.strip():
        return []
    # quotes only group words here; subprocess re-adds quoting where a path needs it
    return [t.replace('"', "") for t in shlex.split(template, posix=False)]


def _fill(tokens: List[str], profile_dir: str, url: str) -> List[str]:
    return [t.replace("{profile_dir}", profile_dir).replace("{url}", url) for t in tokens]


def prepare_profile(browser, profile):
    """Create/prepare the profile folder before the first launch."""
    profile.data_dir.mkdir(parents=True, exist_ok=True)
    if browser.engine == "firefox":
        user_js = profile.data_dir / "user.js"
        if not user_js.exists():
            user_js.write_text(FIREFOX_USER_JS, encoding="utf-8")
            logger.debug("Wrote first-run user.js into %s", profile.data_dir)


def build_command(browser, profile, url: str) -> List[str]:
    ddir = str(profile.data_dir)
    url = url or "https://"
    extra = _fill(tokenize(browser.args), ddir, url) if browser.engine != "custom" else []
    if browser.engine == "chromium":
        return [browser.path, f"--user-data-dir={ddir}", *CHROMIUM_FLAGS, *extra, "--new-window", url]
    if browser.engine in ("firefox", "tor"):
        return [browser.path, "-no-remote", "-profile", ddir, *extra, "-new-window", url]
    template = browser.args or "--user-data-dir={profile_dir} {url}"
    return [browser.path, *_fill(tokenize(template), ddir, url)]


def tor_environment(socks_port: int) -> Dict[str, str]:
    """Environment that makes Tor Browser use an already-running tor instead of starting its own
    (documented variables: TOR_SKIP_LAUNCH, TOR_SOCKS_PORT, TOR_SKIP_CONTROLPORTTEST)."""
    env = dict(os.environ)
    env.update({"TOR_SKIP_LAUNCH": "1", "TOR_SOCKS_HOST": "127.0.0.1",
                "TOR_SOCKS_PORT": str(socks_port), "TOR_SKIP_CONTROLPORTTEST": "1"})
    return env
