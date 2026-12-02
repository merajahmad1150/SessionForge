"""
logger_setup.py
----------------
Central logging for SessionForge. Goal: nothing is hidden.

What is captured (console + file + in-app log panel):
  - every action, setting change, profile change, launch/close step
  - system info and timings at startup (so slow starts can be analysed)
  - UI stalls (event loop blocked), Tk callback errors, thread errors
  - uncaught exceptions anywhere (also written to a CRASH_*.log file)
  - hard hangs / native crashes via faulthandler (logs/faulthandler.log)
"""

import atexit
import faulthandler
import logging
import logging.handlers
import os
import shutil
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent.parent  # SessionForge/
LOG_DIR = APP_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

LOG_FORMAT = ("%(asctime)s.%(msecs)03d | %(levelname)-7s | %(name)-18s | "
              "%(threadName)-10s | %(message)s")
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
# The CMD window stays short and readable (INFO and above). Every detail, including
# DEBUG, always goes to logs/sessionforge.log.
CONSOLE_FORMAT = "%(asctime)s %(levelname)-7s %(message)s"
CONSOLE_DATE_FORMAT = "%H:%M:%S"
_sysinfo_logged = False

_fault_file = None


class QueueLogHandler(logging.Handler):
    """Pushes formatted lines into a thread-safe queue for the GUI panel."""

    def __init__(self, log_queue):
        super().__init__()
        self.log_queue = log_queue

    def emit(self, record):
        try:
            self.log_queue.put_nowait(self.format(record))
        except Exception:
            pass  # logging must never crash the app


class ColorFormatter(logging.Formatter):
    """Coloured console output (ANSI; colorama makes it work on Windows)."""
    COLORS = {
        logging.DEBUG: "\033[90m",
        logging.INFO: "\033[96m",
        logging.WARNING: "\033[93m",
        logging.ERROR: "\033[91m",
        logging.CRITICAL: "\033[95m",
    }
    RESET = "\033[0m"

    def format(self, record):
        text = super().format(record)
        return f"{self.COLORS.get(record.levelno, '')}{text}{self.RESET}"


def _enable_console_colors():
    try:
        import colorama
        colorama.just_fix_windows_console()
        return True
    except Exception:
        return False


def _make_stdout_utf8():
    """Profile names may contain Urdu/emoji; a cp1252 console would raise
    UnicodeEncodeError inside logging. Force UTF-8 with safe replacement."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def setup_logging(log_queue=None):
    """Call once at startup. Returns the root logger."""
    global _fault_file
    _make_stdout_utf8()

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    plain = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(os.environ.get("SESSIONFORGE_CONSOLE_LEVEL", "INFO").upper())
    console_fmt = (ColorFormatter(CONSOLE_FORMAT, datefmt=CONSOLE_DATE_FORMAT) if _enable_console_colors()
                   else logging.Formatter(CONSOLE_FORMAT, datefmt=CONSOLE_DATE_FORMAT))
    console.setFormatter(console_fmt)
    root.addHandler(console)

    log_file = LOG_DIR / "sessionforge.log"
    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=3 * 1024 * 1024, backupCount=5, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(plain)
    root.addHandler(file_handler)

    if log_queue is not None:
        qh = QueueLogHandler(log_queue)
        qh.setLevel(logging.DEBUG)
        qh.setFormatter(plain)
        root.addHandler(qh)

    # Native crashes / hangs: faulthandler writes tracebacks of all threads
    # to this file (also used by the UI watchdog, see arm_watchdog).
    try:
        _fault_file = open(LOG_DIR / "faulthandler.log", "a", encoding="utf-8")
        _fault_file.write(f"\n===== run started {datetime.now().isoformat()} pid={os.getpid()} =====\n")
        _fault_file.flush()
        faulthandler.enable(file=_fault_file, all_threads=True)
    except Exception:
        root.exception("Could not enable faulthandler")

    def _write_crash_file(text):
        try:
            name = f"CRASH_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
            (LOG_DIR / name).write_text(text, encoding="utf-8")
        except Exception:
            pass

    def _handle_uncaught(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        root.critical("UNCAUGHT EXCEPTION (main thread):\n%s", text)
        _write_crash_file(text)

    def _handle_thread_exc(args):
        text = "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
        root.critical("UNCAUGHT EXCEPTION in thread '%s':\n%s",
                      getattr(args.thread, "name", "?"), text)
        _write_crash_file(text)

    sys.excepthook = _handle_uncaught
    threading.excepthook = _handle_thread_exc
    atexit.register(lambda: root.info("Process exiting (atexit hook reached)."))

    root.info("=" * 70)
    root.info("Logging initialized | pid=%s | log file: %s", os.getpid(), log_file)
    return root


def log_system_info(logger):
    """Record the environment so slow starts / odd behaviour can be analysed (once per run)."""
    global _sysinfo_logged
    if _sysinfo_logged:
        return
    _sysinfo_logged = True
    import platform
    logger.info("Python: %s", sys.version.replace("\n", " "))
    logger.info("Executable: %s", sys.executable)
    logger.info("OS: %s | machine=%s | cpu_count=%s", platform.platform(),
                platform.machine(), os.cpu_count())
    try:
        import psutil
        vm = psutil.virtual_memory()
        logger.info("RAM: total=%.1f GB, available=%.1f GB (%.0f%% used) | psutil %s",
                    vm.total / 2**30, vm.available / 2**30, vm.percent, psutil.__version__)
    except Exception:
        logger.exception("Could not read RAM stats")
    try:
        usage = shutil.disk_usage(APP_DIR)
        logger.info("App folder: %s | free on this drive: %.1f GB of %.1f GB",
                    APP_DIR, usage.free / 2**30, usage.total / 2**30)
    except Exception:
        logger.exception("Could not read disk usage")
    preferred = os.environ.get("SESSIONFORGE_PREFERRED_DRIVE", "").strip().upper().rstrip(":\\")
    if preferred and os.name == "nt" and not str(APP_DIR).upper().startswith(preferred + ":"):
        logger.warning("SessionForge is not on the preferred %s: drive (%s).", preferred, APP_DIR)
    for var in ("UV_CACHE_DIR", "TEMP"):
        logger.debug("env %s=%s", var, os.environ.get(var))


def arm_watchdog(timeout_seconds=12):
    """(Re)arm a hang detector: if the UI thread fails to re-arm within
    `timeout_seconds`, faulthandler dumps every thread's stack into
    logs/faulthandler.log - showing exactly where the app was stuck."""
    if _fault_file is None:
        return
    try:
        faulthandler.dump_traceback_later(timeout_seconds, repeat=False, file=_fault_file)
    except Exception:
        pass


def disarm_watchdog():
    try:
        faulthandler.cancel_dump_traceback_later()
    except Exception:
        pass


@contextmanager
def timed(logger, label, warn_over_ms=None):
    """Log how long a block took: `with timed(log, 'build cards'):`"""
    start = time.perf_counter()
    try:
        yield
    finally:
        ms = (time.perf_counter() - start) * 1000
        level = logging.WARNING if (warn_over_ms and ms > warn_over_ms) else logging.DEBUG
        logger.log(level, "TIMING %s took %.1f ms", label, ms)


def log_file_fingerprints(logger):
    """Log size + short hash of every app file, so a partly-applied update is obvious in the log."""
    import hashlib
    rows = []
    for path in sorted((APP_DIR / "app").rglob("*.py")):
        try:
            data = path.read_bytes()
            rows.append(f"{path.relative_to(APP_DIR).as_posix()} {len(data)}B {hashlib.sha1(data).hexdigest()[:8]}")
        except OSError:
            rows.append(f"{path.name} UNREADABLE")
    logger.info("Installed files (%d): %s", len(rows), " | ".join(rows))
