"""
browsers.py
------------
The list of browsers SessionForge can drive, and how each one is isolated.

Any browser works, because the isolation method depends on the browser's
ENGINE (what it is built on), not on its brand:

  chromium  Brave, Chrome, Edge, Vivaldi, Opera ...   --user-data-dir=<folder>
  firefox   Firefox, LibreWolf, Waterfox, Floorp ...  -no-remote -profile <folder>
  tor       Tor Browser (a Firefox build)             like firefox, plus an
                                                      optional own Tor per session
  custom    anything else                             your own argument template
                                                      using {profile_dir} and {url}

Each session can use its own browser (or the default one), so Brave, Firefox
and Tor sessions can sit side by side.
"""

import logging
import os
import uuid
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Dict, List, Optional, Set

logger = logging.getLogger("browsers")

ENGINE_LABELS = {
    "chromium": "Chromium family (Brave, Chrome, Edge, Vivaldi, Opera)",
    "firefox": "Firefox family (Firefox, LibreWolf, Waterfox, Floorp)",
    "tor": "Tor Browser",
    "custom": "Other (custom command line)",
}
CHROMIUM_EXES = {"brave.exe", "chrome.exe", "msedge.exe", "chromium.exe", "vivaldi.exe", "opera.exe",
                 "launcher.exe", "yandex.exe", "iron.exe", "thorium.exe", "arc.exe"}
FIREFOX_EXES = {"firefox.exe", "librewolf.exe", "waterfox.exe", "floorp.exe", "zen.exe", "palemoon.exe",
                "basilisk.exe", "mullvadbrowser.exe"}
# Names we search for when looking for installed browsers ("launcher.exe" is too generic to search for).
SEARCHABLE = {"brave.exe": "Brave", "chrome.exe": "Google Chrome", "msedge.exe": "Microsoft Edge",
              "chromium.exe": "Chromium", "vivaldi.exe": "Vivaldi", "opera.exe": "Opera",
              "firefox.exe": "Firefox", "librewolf.exe": "LibreWolf", "waterfox.exe": "Waterfox",
              "floorp.exe": "Floorp", "zen.exe": "Zen Browser", "thorium.exe": "Thorium"}
# v1/v1.1 only knew one global browser and only handled Chromium flags. If that old setting points at a
# Firefox-type browser (for example Tor Browser), also look for a Chromium browser in these standard places so
# the sessions that were made for it keep working.
LEGACY_CHROMIUM_FALLBACKS = [
    r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
]


def _search_roots():
    """Where to look for browsers. Override with SESSIONFORGE_SEARCH_ROOTS (separated by ;).
    Defaults: Apps/Tools/Portable folders on the drive SessionForge lives on, plus the usual Windows locations."""
    env = os.environ.get("SESSIONFORGE_SEARCH_ROOTS", "").strip()
    roots = [r for r in env.split(";") if r.strip()] if env else []
    drive = Path(__file__).resolve().anchor  # e.g. "D:\\" on Windows, "/" elsewhere
    for name in ("Apps", "Tools", "Portable", "PortableApps"):
        roots.append(str(Path(drive) / name))
    roots += [r"%ProgramFiles%", r"%ProgramFiles(x86)%", r"%LOCALAPPDATA%\Programs"]
    out, seen = [], set()
    for r in roots:
        r = os.path.expandvars(r)
        if "%" not in r and r.lower() not in seen:  # skip variables that do not exist on this system
            seen.add(r.lower())
            out.append(r)
    return out


SKIP_DIRS = {"profiles", "user data", "cache", "node_modules", ".venv", "windowsapps", "$recycle.bin",
             "system volume information", "windows kits", "common files", "dotnet", "windows defender",
             "installer", "crashpad", "extensions", "locales", "resources", "swiftshader"}


def looks_like_tor(path: Path) -> bool:
    try:
        return "tor browser" in str(path).lower() or (path.parent / "TorBrowser").is_dir()
    except OSError:
        return False


def detect_engine(path: str) -> str:
    p = Path(path)
    name = p.name.lower()
    if name in FIREFOX_EXES:
        return "tor" if name == "firefox.exe" and looks_like_tor(p) else "firefox"
    if name in CHROMIUM_EXES:
        return "chromium"
    return "custom"


def friendly_name(path: str, engine: str) -> str:
    name = Path(path).name.lower()
    if engine == "tor":
        return "Tor Browser"
    return SEARCHABLE.get(name) or Path(path).stem.replace("-", " ").title()


@dataclass
class Browser:
    id: str
    name: str
    path: str
    engine: str = "chromium"
    args: str = ""         # extra arguments (or the full template for engine "custom")
    own_tor: bool = True   # engine "tor": run a separate Tor connection per session

    def to_dict(self):
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "Browser":
        known = {f.name for f in fields(Browser)}
        return Browser(**{k: v for k, v in d.items() if k in known})

    @property
    def exe_name(self) -> str:
        return Path(self.path).name.lower()


class BrowserRegistry:
    """Browsers are stored inside settings.json (keys: browsers, default_browser_id)."""

    def __init__(self, settings):
        self.settings = settings
        self.items: List[Browser] = []
        self.default_id = ""
        self._load()

    def _load(self):
        try:
            self.items = [Browser.from_dict(d) for d in (self.settings.get("browsers") or [])]
        except Exception:
            logger.exception("Could not read the browser list from settings - starting empty.")
            self.items = []
        legacy = self.settings.get("browser_path")
        if not self.items and legacy:
            engine = detect_engine(legacy)
            b = Browser(id=uuid.uuid4().hex[:8], name=friendly_name(legacy, engine), path=legacy, engine=engine)
            self.items.append(b)
            self.default_id = b.id
            logger.info("Migrated the old single browser setting to the browser list: %s (%s) %s",
                        b.name, b.engine, b.path)
            if engine != "chromium":
                for fallback in LEGACY_CHROMIUM_FALLBACKS:
                    fallback = os.path.expandvars(fallback)
                    if Path(fallback).is_file():
                        fb_engine = detect_engine(fallback)
                        fb = Browser(id=uuid.uuid4().hex[:8], name=friendly_name(fallback, fb_engine),
                                     path=fallback, engine=fb_engine)
                        self.items.insert(0, fb)
                        self.default_id = fb.id  # sessions made before v1.2 were all Chromium sessions
                        logger.warning("The old browser setting was a %s browser, but older sessions were made "
                                       "for Chromium. Added %s and made it the default; pick '%s' per session "
                                       "where you want it.", engine, fb.name, b.name)
                        break
            self.save()
        self.default_id = self.settings.get("default_browser_id") or self.default_id
        if self.items and self.default_id not in {b.id for b in self.items}:
            self.default_id = self.items[0].id
        logger.info("Browsers configured: %s | default: %s",
                    [(b.name, b.engine) for b in self.items], self.default().name if self.default() else None)

    def save(self):
        self.settings.set("browsers", [b.to_dict() for b in self.items])
        self.settings.set("default_browser_id", self.default_id)

    # ---- access ----
    def get(self, browser_id: str) -> Optional[Browser]:
        return next((b for b in self.items if b.id == browser_id), None)

    def default(self) -> Optional[Browser]:
        return self.get(self.default_id) or (self.items[0] if self.items else None)

    def resolve(self, profile) -> Optional[Browser]:
        """The browser a session uses: its own choice, else the default."""
        return (self.get(getattr(profile, "browser_id", "")) if getattr(profile, "browser_id", "") else None) \
            or self.default()

    def exe_names(self) -> Set[str]:
        return {b.exe_name for b in self.items}

    def name_taken(self, name: str, exclude_id: Optional[str] = None) -> bool:
        return any(b.name.casefold() == name.strip().casefold() and b.id != exclude_id for b in self.items)

    # ---- changes ----
    def add(self, name, path, engine, args="", own_tor=True) -> Browser:
        b = Browser(id=uuid.uuid4().hex[:8], name=name.strip(), path=path.strip(), engine=engine,
                    args=args.strip(), own_tor=own_tor)
        self.items.append(b)
        if not self.default_id:
            self.default_id = b.id
        self.save()
        logger.info("Browser added: %s | engine=%s | path=%s | args=%r | own_tor=%s", b.name, b.engine, b.path,
                    b.args, b.own_tor)
        return b

    def update(self, browser_id, **kw):
        b = self.get(browser_id)
        if b:
            for k, v in kw.items():
                if hasattr(b, k):
                    setattr(b, k, v)
            self.save()
            logger.info("Browser updated: %s", b.to_dict())

    def remove(self, browser_id):
        b = self.get(browser_id)
        if b:
            self.items = [x for x in self.items if x.id != browser_id]
            if self.default_id == browser_id:
                self.default_id = self.items[0].id if self.items else ""
            self.save()
            logger.info("Browser removed: %s", b.name)

    def set_default(self, browser_id):
        if self.get(browser_id) and browser_id != self.default_id:
            self.default_id = browser_id
            self.save()
            logger.info("Default browser is now: %s", self.default().name)


def find_installed(skip_paths: Set[str], max_depth: int = 5) -> List[Dict[str, str]]:
    """Search the usual places for browsers. Slow-ish: run in a thread."""
    found: List[Dict[str, str]] = []
    seen = {s.lower() for s in skip_paths}
    for root in _search_roots():
        root_path = Path(root)
        if not root_path.is_dir():
            continue
        base = len(root_path.parts)
        for dirpath, dirnames, filenames in os.walk(root):
            if len(Path(dirpath).parts) - base >= max_depth:
                dirnames[:] = []
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS]
            for f in filenames:
                if f.lower() in SEARCHABLE:
                    full = str(Path(dirpath) / f)
                    if full.lower() in seen:
                        continue
                    seen.add(full.lower())
                    engine = detect_engine(full)
                    found.append({"name": friendly_name(full, engine), "path": full, "engine": engine})
    logger.info("Browser search finished: %d new browser(s) found: %s", len(found),
                [(x["name"], x["path"]) for x in found])
    return found


def quick_find() -> List[Dict[str, str]]:
    """Fast check of the standard install folders only (used by the preflight report)."""
    rel = {"Brave": r"BraveSoftware\Brave-Browser\Application\brave.exe",
           "Google Chrome": r"Google\Chrome\Application\chrome.exe",
           "Microsoft Edge": r"Microsoft\Edge\Application\msedge.exe",
           "Firefox": r"Mozilla Firefox\firefox.exe",
           "Vivaldi": r"Vivaldi\Application\vivaldi.exe",
           "Opera": r"Opera\opera.exe"}
    bases = [os.environ.get(v, "") for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
    found = []
    for name, tail in rel.items():
        for base in bases:
            if base and (Path(base) / tail).is_file():
                found.append({"name": name, "path": str(Path(base) / tail)})
                break
    return found
