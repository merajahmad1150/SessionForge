"""
maintenance.py
---------------
Disk clean-up that never touches logins: removes only regenerable CACHE folders
(your own log showed 300-600 MB per session, mostly cache).
"""

import logging
import shutil
from pathlib import Path
from typing import List, Tuple

from app.core.profile_store import dir_stats, human_size

logger = logging.getLogger("maintenance")

CACHE_DIRS = {
    "chromium": ["Default/Cache", "Default/Code Cache", "Default/GPUCache", "Default/DawnCache",
                 "Default/DawnGraphiteCache", "Default/DawnWebGPUCache", "GrShaderCache", "ShaderCache",
                 "GraphiteDawnCache"],
    "firefox": ["cache2", "startupCache", "shader-cache", "thumbnails", "jumpListCache"],
}
CACHE_DIRS["tor"] = CACHE_DIRS["firefox"]


def clear_cache(profile, engine: str) -> Tuple[int, List[str]]:
    """Delete cache folders (only call when the session is closed). Returns (bytes freed, notes)."""
    freed, notes = 0, []
    for rel in CACHE_DIRS.get(engine, []):
        target = profile.data_dir / rel
        if not target.is_dir():
            continue
        size, files = dir_stats(target)
        try:
            shutil.rmtree(target)
            freed += size
            notes.append(f"{rel}: {human_size(size)}")
            logger.info("Cache removed for '%s': %s (%s, %d files)", profile.name, rel, human_size(size), files)
        except Exception:
            logger.exception("Could not remove cache folder %s", target)
    logger.info("Cache clean-up for '%s' freed %s in total.", profile.name, human_size(freed))
    return freed, notes
