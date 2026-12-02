"""
browser_launcher.py
--------------------
Launches, finds and closes isolated browser sessions for ANY supported browser
(Chromium family, Firefox family, Tor Browser, custom). See browsers.py/engines.py.

How a session is recognised: every session has its own profile folder. A running
browser belongs to a session if its command line contains that folder. This works
for every engine (--user-data-dir=..., -profile ...), survives launcher hand-offs,
and finds sessions that were started before SessionForge itself.

v1.2: only ROOT processes (whose parent is not a browser process) have their
command line read; child processes are attached through the parent chain. That
is far fewer Windows calls than reading every renderer/GPU process.
"""

import logging
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set

import psutil

from app.core import engines, tor_support
from app.utils import winutil

logger = logging.getLogger("browser_launcher")

DEFAULT_BROWSER_NAMES = {"brave.exe", "chrome.exe", "msedge.exe", "chromium.exe", "firefox.exe",
                         "vivaldi.exe", "opera.exe", "librewolf.exe", "waterfox.exe", "floorp.exe"}
DAEMON_NAMES = {"tor.exe", "tor"}


def _nc(text: str) -> str:
    return os.path.normcase(text)


@dataclass
class SessionInfo:
    main_pid: int
    pids: Set[int] = field(default_factory=set)
    daemon_pids: Set[int] = field(default_factory=set)   # e.g. this session's own tor.exe
    rss_mb: float = 0.0
    windows: int = 0

    @property
    def proc_count(self) -> int:
        return len(self.pids)

    @property
    def browser_pids(self) -> Set[int]:
        return self.pids - self.daemon_pids


@dataclass
class LaunchResult:
    status: str                 # "started" | "focused" | "error"
    message: str = ""
    popen: Optional[subprocess.Popen] = None


class SessionManager:
    """Knows which profiles currently have a live browser process tree."""

    def __init__(self):
        self._lock = threading.Lock()
        self._info: Dict[str, SessionInfo] = {}
        self._names: Set[str] = set()

    def set_browser_names(self, names: Set[str]):
        self._names = {n.lower() for n in names}

    # ---------- state ----------
    def snapshot(self) -> Dict[str, SessionInfo]:
        with self._lock:
            return dict(self._info)

    def get(self, profile_id: str) -> Optional[SessionInfo]:
        with self._lock:
            return self._info.get(profile_id)

    def running_count(self) -> int:
        with self._lock:
            return len(self._info)

    def scan(self, profiles) -> Dict[str, SessionInfo]:
        """Match running processes to `profiles` (only those profiles' entries are updated)."""
        t0 = time.perf_counter()
        names = self._names | DEFAULT_BROWSER_NAMES | DAEMON_NAMES
        dir_keys = {_nc(str(p.data_dir)): p.id for p in profiles}

        snap: Dict[int, tuple] = {}          # pid -> (ppid, name)
        for proc in psutil.process_iter(["pid", "ppid", "name"]):
            try:
                snap[proc.info["pid"]] = (proc.info.get("ppid"), (proc.info.get("name") or "").lower())
            except Exception:
                continue
        t_iter = time.perf_counter()

        matched = {pid for pid, (_pp, nm) in snap.items() if nm in names}
        roots = [pid for pid in matched if snap[pid][0] not in matched]
        children: Dict[int, List[int]] = {}
        for pid, (pp, _nm) in snap.items():
            children.setdefault(pp, []).append(pid)

        root_owner: Dict[int, str] = {}
        for pid in roots:
            try:
                cmd = _nc(" ".join(psutil.Process(pid).cmdline()))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            except Exception:
                logger.exception("Could not read the command line of pid=%s", pid)
                continue
            for key, prof_id in dir_keys.items():
                if key in cmd:
                    root_owner[pid] = prof_id
                    break
        t_cmd = time.perf_counter()

        owned: Dict[str, Set[int]] = {}
        main_of: Dict[str, int] = {}
        for pid, prof_id in root_owner.items():
            tree, stack = set(), [pid]
            while stack:
                cur = stack.pop()
                if cur in tree:
                    continue
                tree.add(cur)
                stack.extend(children.get(cur, []))
            owned.setdefault(prof_id, set()).update(tree)
            if snap[pid][1] not in DAEMON_NAMES:
                main_of[prof_id] = min(main_of.get(prof_id, pid), pid)

        found: Dict[str, SessionInfo] = {}
        for prof_id, pids in owned.items():
            rss = 0
            for pid in pids:
                try:
                    rss += psutil.Process(pid).memory_info().rss
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
            daemons = {pid for pid in pids if snap.get(pid, (0, ""))[1] in DAEMON_NAMES}
            found[prof_id] = SessionInfo(main_pid=main_of.get(prof_id, min(pids)), pids=set(pids),
                                         daemon_pids=daemons, rss_mb=rss / (1024 * 1024))
        t_mem = time.perf_counter()
        for info in found.values():
            info.windows = len(winutil.find_windows(info.browser_pids))
        t_win = time.perf_counter()

        with self._lock:
            for p in profiles:
                if p.id in found:
                    self._info[p.id] = found[p.id]
                else:
                    self._info.pop(p.id, None)
            result = dict(self._info)

        total_ms = (t_win - t0) * 1000
        msg = ("scan: %d process(es) in system, %d browser process(es), %d root(s), %d session(s) matched | "
               "%.0f ms total (list %.0f, cmdline %.0f for %d roots, memory %.0f, windows %.0f)" % (
                   len(snap), len(matched), len(roots), len(found), total_ms, (t_iter - t0) * 1000,
                   (t_cmd - t_iter) * 1000, len(roots), (t_mem - t_cmd) * 1000, (t_win - t_mem) * 1000))
        logger.log(logging.WARNING if total_ms > 1500 else logging.DEBUG, ("SLOW " if total_ms > 1500 else "") + msg)
        return result

    # ---------- launch ----------
    def launch(self, profile, browser, progress: Optional[Callable[[str], None]] = None) -> LaunchResult:
        if browser is None:
            msg = "No browser is configured. Open Settings > Browsers and add one."
            logger.error(msg)
            return LaunchResult("error", msg)
        if not Path(browser.path).is_file():
            msg = f"Browser '{browser.name}' was not found at '{browser.path}'. Fix it in Settings > Browsers."
            logger.error(msg)
            return LaunchResult("error", msg)

        info = self.get(profile.id)
        if info and info.windows > 0:
            hwnds = winutil.find_windows(info.browser_pids)
            if hwnds:
                ok = winutil.focus_window(hwnds[0])
                logger.info("'%s' already running (pid=%s, %d window(s)) - focus %s.", profile.name,
                            info.main_pid, len(hwnds), "OK" if ok else "refused by Windows")
                return LaunchResult("focused", "Brought the existing window to the front.")
        if info and info.browser_pids:
            logger.info("'%s' has a background process (pid=%s) but no window - opening a window.",
                        profile.name, info.main_pid)

        engines.prepare_profile(browser, profile)
        env = None
        if browser.engine == "tor":
            if browser.own_tor:
                tor_exe = tor_support.find_tor_exe(browser.path)
                if tor_exe is None:
                    logger.warning("tor.exe not found next to '%s' - starting Tor Browser with the install's "
                                   "shared Tor (only ONE Tor session can run at a time this way).", browser.path)
                else:
                    res = tor_support.reuse_running(profile) if (info and info.daemon_pids) else tor_support.TorResult(False)
                    if not res.ok:
                        res = tor_support.start_tor(profile, tor_exe, progress)
                    if not res.ok:
                        return LaunchResult("error", res.message)
                    env = engines.tor_environment(res.socks_port)
            else:
                logger.info("Tor Browser started with its shared Tor (own Tor per session is off).")

        args = engines.build_command(browser, profile, profile.start_url)
        logger.info("Launching '%s' with %s (%s) -> %s", profile.name, browser.name, browser.engine,
                    profile.start_url)
        logger.debug("Launch command: %s | extra env: %s", " ".join(f'"{a}"' if " " in a else a for a in args),
                     {k: v for k, v in (env or {}).items() if k.startswith("TOR_")})
        kwargs = {"close_fds": True, "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                  "stderr": subprocess.DEVNULL, "cwd": str(Path(browser.path).parent)}
        if env:
            kwargs["env"] = env
        if sys.platform == "win32":
            kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        try:
            popen = subprocess.Popen(args, **kwargs)
        except Exception as exc:
            logger.exception("Failed to start the browser for '%s'", profile.name)
            return LaunchResult("error", f"Could not start the browser: {exc}")
        logger.info("Launcher process started for '%s' (pid=%s). Verifying a browser appears...",
                    profile.name, popen.pid)
        return LaunchResult("started", "Launching...", popen)

    def verify_started(self, profile, popen, timeout: float = 15.0) -> Optional[SessionInfo]:
        """Poll until a browser process for this profile is visible (or timeout)."""
        t0 = time.monotonic()
        attempt = 0
        while time.monotonic() - t0 < timeout:
            attempt += 1
            time.sleep(1.0)
            self.scan([profile])
            info = self.get(profile.id)
            rc = popen.poll() if popen else None
            logger.debug("verify '%s' attempt %d: running=%s launcher_exit_code=%s", profile.name, attempt,
                         bool(info and info.browser_pids), rc)
            if info and info.browser_pids:
                logger.info("CONFIRMED '%s' is running: main pid=%s, %d process(es), %.0f MB, %d window(s), "
                            "after %.1fs (launcher exit code=%s)", profile.name, info.main_pid, info.proc_count,
                            info.rss_mb, info.windows, time.monotonic() - t0, rc)
                return info
        logger.warning("NOT CONFIRMED: no browser process for '%s' appeared within %.0fs (launcher exit code=%s). "
                       "Check the browser path, engine and arguments in Settings > Browsers.",
                       profile.name, timeout, popen.poll() if popen else None)
        return None

    # ---------- close ----------
    def close(self, profile, force: bool = False, graceful_timeout: float = 12.0) -> str:
        """Returns: 'not_running' | 'graceful' | 'forced' | 'timeout'."""
        self.scan([profile])
        info = self.get(profile.id)
        if not info:
            logger.info("Close requested for '%s' but nothing is running.", profile.name)
            return "not_running"

        def procs_of(pids):
            out = []
            for pid in pids:
                try:
                    out.append(psutil.Process(pid))
                except psutil.NoSuchProcess:
                    pass
            return out

        browser_procs = procs_of(info.browser_pids)
        hwnds = [] if force else winutil.find_windows(info.browser_pids)
        method = "forced"

        if hwnds:
            sent = winutil.post_close(hwnds)
            logger.info("Asked '%s' to close politely: WM_CLOSE sent to %d/%d window(s); waiting up to %.0fs so "
                        "cookies/logins are saved...", profile.name, sent, len(hwnds), graceful_timeout)
            _gone, alive = psutil.wait_procs(browser_procs, timeout=graceful_timeout)
            if alive:
                logger.warning("'%s' still has %d process(es) after %.0fs - it may be showing a prompt "
                               "(e.g. unsaved form). Not killing it automatically.", profile.name, len(alive),
                               graceful_timeout)
                self.scan([profile])
                return "timeout"
            method = "graceful"
        elif browser_procs:
            reason = "force requested" if force else "no visible window (background process / non-Windows)"
            logger.warning("Ending '%s' by terminating %d process(es): %s", profile.name, len(browser_procs), reason)
            self._terminate(browser_procs)

        daemons = procs_of(info.daemon_pids)
        if daemons:
            logger.info("Stopping the Tor connection that belonged to '%s' (%d process).", profile.name, len(daemons))
            self._terminate(daemons)
        self.scan([profile])
        logger.info("Profile '%s' closed (%s).", profile.name, method)
        return method

    @staticmethod
    def _terminate(procs):
        for p in procs:
            try:
                p.terminate()
            except psutil.NoSuchProcess:
                pass
        _gone, still = psutil.wait_procs(procs, timeout=5)
        for p in still:
            logger.warning("pid %s ignored terminate - killing.", p.pid)
            try:
                p.kill()
            except psutil.NoSuchProcess:
                pass
