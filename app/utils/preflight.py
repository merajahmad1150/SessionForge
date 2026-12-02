r"""
preflight.py
-------------
"What is needed and what is missing?" report. Run it any time:

    .venv\Scripts\python.exe -m app.utils.preflight

Exit code 0 = everything required is present, 1 = something required is missing.
SessionForge uses NO AI models or weights, so nothing of that kind is checked.
"""

import importlib
import os
import shutil
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent.parent
REQUIRED_PACKAGES = [("customtkinter", "modern GUI widgets"), ("psutil", "finds and closes browser processes")]
OPTIONAL_PACKAGES = [("colorama", "coloured console output")]
MIN_FREE_MB = 300


def _row(status, name, detail):
    print(f"  [{status:^9}] {name:<28} {detail}")


def run() -> int:
    missing_required = 0
    print("\nSessionForge - requirements check")
    print("-" * 78)

    ok = sys.version_info >= (3, 10)
    _row("OK" if ok else "MISSING", "Python 3.10 or newer", f"found {sys.version.split()[0]} ({sys.executable})")
    missing_required += 0 if ok else 1

    try:
        import tkinter
        _row("OK", "tkinter (window toolkit)", f"Tk {tkinter.TkVersion}")
    except Exception as exc:
        _row("MISSING", "tkinter (window toolkit)", f"{exc} - reinstall Python with 'tcl/tk' or let uv fetch Python")
        missing_required += 1

    for name, why in REQUIRED_PACKAGES:
        try:
            mod = importlib.import_module(name)
            _row("OK", f"package {name}", f"{getattr(mod, '__version__', '')}  ({why})")
        except Exception:
            _row("MISSING", f"package {name}", f"run setup.bat  ({why})")
            missing_required += 1
    for name, why in OPTIONAL_PACKAGES:
        try:
            importlib.import_module(name)
            _row("OK", f"package {name}", f"optional - {why}")
        except Exception:
            _row("OPTIONAL", f"package {name}", f"not installed - {why}")

    try:
        sys.path.insert(0, str(APP_DIR))
        from app.core.browsers import quick_find
        found = quick_find()
    except Exception:
        found = []
    if found:
        _row("OK", "a supported browser", ", ".join(b["name"] for b in found))
    else:
        _row("CHECK", "a supported browser", "none in the standard folders - portable browsers are found by the "
                                            "app's 'Find installed browsers' button")

    free_mb = shutil.disk_usage(APP_DIR).free // (1024 * 1024)
    _row("OK" if free_mb >= MIN_FREE_MB else "LOW", "free disk space", f"{free_mb} MB free on {APP_DIR.anchor or APP_DIR}")
    _row("OK", "AI models / weights", "none needed - SessionForge uses no models")
    print("-" * 78)
    if missing_required:
        print(f"  {missing_required} required item(s) missing. Run setup.bat to fix.\n")
        return 1
    print("  Everything required is present.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
