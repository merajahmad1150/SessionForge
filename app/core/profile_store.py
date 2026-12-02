"""
profile_store.py
-----------------
Data model + persistence for browser session "profiles".

Each Profile is one isolated browser identity: its own --user-data-dir
folder, where Chromium/Brave keeps cookies, local storage and logins
completely separate from every other profile.

v1.1 robustness changes (found by analysing the real log):
  - atomic writes (temp file + os.replace) and a .bak copy, so a force-kill
    in the middle of a save can never wipe the profile list
  - corrupt files are renamed (never silently overwritten) and the .bak is tried
  - orphan profile folders (folders on disk not in profiles.json) are reported
  - duplicate-name detection helper
"""

import json
import logging
import os
import shutil
import uuid
from dataclasses import dataclass, field, asdict, fields
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Tuple

logger = logging.getLogger("profile_store")

APP_DIR = Path(__file__).resolve().parent.parent.parent  # SessionForge/
DATA_DIR = APP_DIR / "data"
PROFILES_ROOT = APP_DIR / "profiles"  # one subfolder per profile id
DATA_DIR.mkdir(parents=True, exist_ok=True)
PROFILES_ROOT.mkdir(parents=True, exist_ok=True)

PROFILES_JSON = DATA_DIR / "profiles.json"
SETTINGS_JSON = DATA_DIR / "settings.json"

# Platform presets: default start URL, a badge glyph and a colour.
PLATFORM_PRESETS = {
    "Instagram": {"url": "https://www.instagram.com/", "badge": "\U0001F4F7", "color": "#E1306C"},
    "Facebook": {"url": "https://www.facebook.com/", "badge": "\U0001F4D8", "color": "#1877F2"},
    "ChatGPT": {"url": "https://chatgpt.com/", "badge": "\U0001F916", "color": "#10A37F"},
    "Claude": {"url": "https://claude.ai/", "badge": "\u2728", "color": "#D97757"},
    "Gemini": {"url": "https://gemini.google.com/", "badge": "\u2726", "color": "#8E75FF"},
    "X / Twitter": {"url": "https://x.com/", "badge": "\U0001F426", "color": "#1DA1F2"},
    "TikTok": {"url": "https://www.tiktok.com/", "badge": "\U0001F3B5", "color": "#25F4EE"},
    "YouTube": {"url": "https://www.youtube.com/", "badge": "\u25B6", "color": "#FF3B3B"},
    "LinkedIn": {"url": "https://www.linkedin.com/", "badge": "\U0001F4BC", "color": "#0A66C2"},
    "Gmail": {"url": "https://mail.google.com/", "badge": "\u2709", "color": "#EA4335"},
    "WhatsApp Web": {"url": "https://web.whatsapp.com/", "badge": "\U0001F4AC", "color": "#25D366"},
    "Telegram Web": {"url": "https://web.telegram.org/", "badge": "\u2708", "color": "#2AABEE"},
    "Reddit": {"url": "https://www.reddit.com/", "badge": "\U0001F47D", "color": "#FF4500"},
    "Pinterest": {"url": "https://www.pinterest.com/", "badge": "\U0001F4CC", "color": "#E60023"},
    "Threads": {"url": "https://www.threads.net/", "badge": "@", "color": "#B0B0C8"},
    "Custom": {"url": "https://", "badge": "\U0001F310", "color": "#8E93B8"},
}


def human_size(num_bytes: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num_bytes < 1024 or unit == "GB":
            return f"{num_bytes:.0f} {unit}" if unit == "B" else f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.1f} GB"


def dir_stats(path: Path) -> Tuple[int, int]:
    """(total bytes, file count) of a folder. Iterative - safe for big profiles."""
    total, count = 0, 0
    stack = [str(path)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                            count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, count


def _atomic_write_text(path: Path, text: str, keep_backup: bool = True):
    """Write via temp file + os.replace so a crash can never leave half a file."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    if keep_backup and path.exists():
        try:
            shutil.copy2(path, path.with_name(path.name + ".bak"))
        except OSError:
            logger.exception("Could not refresh backup copy of %s", path.name)
    os.replace(tmp, path)


@dataclass
class Profile:
    id: str
    name: str
    platform: str = "Custom"
    start_url: str = "https://"
    color: str = "#8E93B8"
    notes: str = ""
    browser_id: str = ""  # "" = use the default browser
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    last_opened: Optional[str] = None

    @property
    def data_dir(self) -> Path:
        """The isolated Brave/Chrome user-data-dir for this profile."""
        return PROFILES_ROOT / self.id

    def to_dict(self):
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "Profile":
        known = {f.name for f in fields(Profile)}
        unknown = set(d) - known
        if unknown:
            logger.warning("Ignoring unknown profile fields %s in entry '%s'", sorted(unknown), d.get("name"))
        return Profile(**{k: v for k, v in d.items() if k in known})


class ProfileStore:
    """JSON-file backed CRUD store (atomic writes, backup, recovery)."""

    def __init__(self):
        self._profiles: List[Profile] = []
        self.recovery_note: Optional[str] = None  # shown to the user by the GUI
        self.load()

    # ---- load / save ----
    def _read_file(self, path: Path) -> List[Profile]:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError("profiles file is not a JSON list")
        return [Profile.from_dict(p) for p in raw]

    def load(self):
        if not PROFILES_JSON.exists():
            logger.info("No profiles.json found - starting fresh.")
            self._profiles = []
            return
        try:
            self._profiles = self._read_file(PROFILES_JSON)
            logger.info("Loaded %d profile(s) from %s", len(self._profiles), PROFILES_JSON)
            return
        except Exception:
            logger.exception("profiles.json is unreadable/corrupt.")

        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        corrupt_copy = PROFILES_JSON.with_name(f"profiles.json.corrupt_{stamp}")
        try:
            shutil.copy2(PROFILES_JSON, corrupt_copy)
            logger.warning("Kept a copy of the corrupt file as %s", corrupt_copy.name)
        except OSError:
            logger.exception("Could not keep a copy of the corrupt file")

        backup = PROFILES_JSON.with_name("profiles.json.bak")
        if backup.exists():
            try:
                self._profiles = self._read_file(backup)
                logger.warning("RECOVERED %d profile(s) from profiles.json.bak", len(self._profiles))
                self.recovery_note = (f"profiles.json was damaged. {len(self._profiles)} session(s) were "
                                      f"recovered from the automatic backup.")
                self.save()
                return
            except Exception:
                logger.exception("Backup file is unreadable too.")
        self._profiles = []
        self.recovery_note = ("profiles.json was damaged and no usable backup exists. Your login data "
                              "folders in 'profiles' are still on disk; see the log for orphan folders.")

    def save(self):
        try:
            _atomic_write_text(
                PROFILES_JSON,
                json.dumps([p.to_dict() for p in self._profiles], indent=2, ensure_ascii=False))
            logger.debug("Saved %d profile(s) to disk (atomic).", len(self._profiles))
        except Exception:
            logger.exception("Failed to save profiles.json")
            raise

    # ---- queries ----
    def list_profiles(self) -> List[Profile]:
        return list(self._profiles)

    def get(self, profile_id: str) -> Optional[Profile]:
        return next((p for p in self._profiles if p.id == profile_id), None)

    def name_exists(self, name: str, exclude_id: Optional[str] = None) -> bool:
        wanted = name.strip().casefold()
        return any(p.name.strip().casefold() == wanted and p.id != exclude_id for p in self._profiles)

    def find_orphan_folders(self) -> List[Path]:
        known = {p.id for p in self._profiles}
        try:
            return sorted(d for d in PROFILES_ROOT.iterdir() if d.is_dir() and d.name not in known)
        except OSError:
            logger.exception("Could not scan for orphan folders")
            return []

    # ---- mutations ----
    def add(self, name, platform, start_url, color, notes="", browser_id="") -> Profile:
        profile = Profile(id=uuid.uuid4().hex[:12], name=name.strip(), platform=platform,
                          start_url=start_url.strip(), color=color, notes=notes.strip(),
                          browser_id=browser_id)
        profile.data_dir.mkdir(parents=True, exist_ok=True)
        self._profiles.append(profile)
        self.save()
        logger.info("Created profile '%s' (id=%s, platform=%s, browser_id=%r, url=%s, folder=%s)",
                    profile.name, profile.id, profile.platform, profile.browser_id, profile.start_url,
                    profile.data_dir)
        return profile

    def update(self, profile_id: str, **kwargs) -> Optional[Profile]:
        profile = self.get(profile_id)
        if not profile:
            logger.warning("update() called for unknown profile_id=%s", profile_id)
            return None
        changed = {}
        for k, v in kwargs.items():
            if hasattr(profile, k) and getattr(profile, k) != v:
                changed[k] = (getattr(profile, k), v)
                setattr(profile, k, v)
        if changed:
            self.save()
            if set(changed) != {"last_opened"}:
                logger.info("Updated profile '%s' (id=%s): %s", profile.name, profile.id,
                            {k: f"{a!r} -> {b!r}" for k, (a, b) in changed.items()})
        return profile

    def touch_last_opened(self, profile_id: str):
        self.update(profile_id, last_opened=datetime.now().isoformat(timespec="seconds"))

    def delete(self, profile_id: str, delete_browser_data: bool = False):
        profile = self.get(profile_id)
        if not profile:
            return
        self._profiles = [p for p in self._profiles if p.id != profile_id]
        self.save()
        logger.info("Deleted profile '%s' (id=%s). Erase login data folder: %s",
                    profile.name, profile.id, delete_browser_data)
        if delete_browser_data:
            try:
                shutil.rmtree(profile.data_dir, ignore_errors=True)
                logger.info("Removed folder %s", profile.data_dir)
            except Exception:
                logger.exception("Failed to remove browser data folder for profile %s", profile.id)


class Settings:
    """Small persisted settings blob."""

    DEFAULTS = {
        "browser_path": "",           # legacy (v1/v1.1): migrated into "browsers" on first start
        "browsers": [],               # list of browsers, see app/core/browsers.py
        "default_browser_id": "",
        "warn_max_sessions": 4,
        "right_click_mode": "smart",   # "smart" = paste on right-click; "menu" = always show menu
        "auto_refresh_seconds": 0,     # 0 = off (status refreshes on focus / actions / F5)
        "launch_stagger_seconds": 0.8, # pause between launches when opening several at once
        "geometry": "",
        "log_visible": True,
        "hints_visible": True,        # shortcut hint bar at the bottom
        "banner_stats_visible": True, # "N running / sessions / RAM" in the header
        "log_show_debug": False,      # in-app log panel only; the log FILE always has everything
    }

    def __init__(self):
        self.values = dict(self.DEFAULTS)
        self.load()

    def load(self):
        if SETTINGS_JSON.exists():
            try:
                self.values.update(json.loads(SETTINGS_JSON.read_text(encoding="utf-8")))
                logger.info("Loaded settings from %s: %s", SETTINGS_JSON,
                            {k: v for k, v in self.values.items() if k != "geometry"})
            except Exception:
                logger.exception("Failed to load settings.json - using defaults.")
        else:
            logger.info("No settings.json found - using defaults.")

    def save(self):
        _atomic_write_text(SETTINGS_JSON, json.dumps(self.values, indent=2))
        logger.debug("Saved settings to disk.")

    def get(self, key):
        return self.values.get(key, self.DEFAULTS.get(key))

    def set(self, key, value):
        if self.values.get(key) == value:
            return
        self.values[key] = value
        self.save()
        if key == "geometry":
            return
        # long structured values (browser list) would flood the console; full detail stays at DEBUG
        level = logging.INFO if isinstance(value, (str, int, float, bool)) else logging.DEBUG
        logger.log(level, "Setting updated: %s = %s", key, value)
