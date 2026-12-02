"""
tor_support.py
---------------
Optional "own Tor connection per session" for Tor Browser.

Why: Tor Browser normally starts ONE tor process that every window shares, and
the Tor Project warns that running several Tor Browsers at once may not work.
So for each Tor session SessionForge starts a separate tor.exe (the one that
ships inside the Tor Browser folder) with its own data folder and its own
SOCKS port, waits until it reports "Bootstrapped 100%", and then starts
Tor Browser pointed at that port (TOR_SKIP_LAUNCH / TOR_SOCKS_PORT).

Everything lives in profiles/<id>/tor/ (torrc, tor.log, data). Progress is
parsed from tor.log and reported live, with timestamps in the log.
"""

import logging
import re
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger("tor_support")

BOOTSTRAP_RE = re.compile(r"Bootstrapped (\d+)%")
SOCKS_RE = re.compile(r"^\s*SocksPort\s+127\.0\.0\.1:(\d+)", re.MULTILINE)


@dataclass
class TorResult:
    ok: bool
    socks_port: int = 0
    message: str = ""
    reused: bool = False


def find_tor_exe(browser_path: str) -> Optional[Path]:
    """Tor Browser layout: <...>/Browser/firefox.exe and <...>/Browser/TorBrowser/Tor/tor.exe"""
    base = Path(browser_path).parent
    for candidate in (base / "TorBrowser" / "Tor" / "tor.exe", base / "TorBrowser" / "Tor" / "tor",
                      base.parent / "TorBrowser" / "Tor" / "tor.exe"):
        if candidate.is_file():
            return candidate
    return None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def port_open(port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def tor_dir(profile) -> Path:
    return profile.data_dir / "tor"


def read_socks_port(profile) -> int:
    try:
        m = SOCKS_RE.search((tor_dir(profile) / "torrc").read_text(encoding="utf-8"))
        return int(m.group(1)) if m else 0
    except OSError:
        return 0


def _write_torrc(profile, tor_exe: Path, port: int) -> Path:
    d = tor_dir(profile)
    (d / "data").mkdir(parents=True, exist_ok=True)
    lines = [
        f"DataDirectory {d / 'data'}",
        f"SocksPort 127.0.0.1:{port} IPv6Traffic PreferIPv6 KeepAliveIsolateSOCKSAuth",
        f"Log notice file {d / 'tor.log'}",
        "ClientOnly 1",
    ]
    geo_dir = tor_exe.parent.parent / "Data" / "Tor"
    for key, name in (("GeoIPFile", "geoip"), ("GeoIPv6File", "geoip6")):
        if (geo_dir / name).is_file():
            lines.append(f"{key} {geo_dir / name}")
    torrc = d / "torrc"
    torrc.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return torrc


def _tail(path: Path, n: int = 6) -> str:
    try:
        return " | ".join(path.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-n:])
    except OSError:
        return "(no tor.log)"


def _progress(log_path: Path) -> int:
    try:
        found = BOOTSTRAP_RE.findall(log_path.read_text(encoding="utf-8", errors="replace"))
        return int(found[-1]) if found else 0
    except OSError:
        return 0


def start_tor(profile, tor_exe: Path, progress_cb: Optional[Callable[[str], None]] = None,
              timeout: float = 150.0) -> TorResult:
    """Start a fresh tor for this session and wait until it is fully connected."""
    port = free_port()
    d = tor_dir(profile)
    d.mkdir(parents=True, exist_ok=True)
    log_path = d / "tor.log"
    try:
        log_path.unlink()
    except OSError:
        pass
    torrc = _write_torrc(profile, tor_exe, port)
    logger.info("Starting Tor for '%s': %s -f %s (SocksPort %d)", profile.name, tor_exe, torrc, port)
    kwargs = {"cwd": str(tor_exe.parent), "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
              "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    try:
        proc = subprocess.Popen([str(tor_exe), "-f", str(torrc)], **kwargs)
    except Exception as exc:
        logger.exception("Could not start tor")
        return TorResult(False, message=f"Could not start tor: {exc}")

    t0 = time.monotonic()
    last_pct = -1
    while time.monotonic() - t0 < timeout:
        time.sleep(0.5)
        if proc.poll() is not None:
            tail = _tail(log_path)
            logger.error("tor exited early (code %s). Last log lines: %s", proc.returncode, tail)
            return TorResult(False, message=f"Tor stopped immediately (exit code {proc.returncode}). "
                                            f"Last lines of tor.log: {tail}")
        pct = _progress(log_path)
        if pct != last_pct:
            last_pct = pct
            logger.info("Tor for '%s': Bootstrapped %d%% (%.0fs)", profile.name, pct, time.monotonic() - t0)
            if progress_cb:
                progress_cb(f"Connecting to Tor... {pct}%")
        if pct >= 100 and port_open(port):
            logger.info("Tor for '%s' is ready on 127.0.0.1:%d after %.1fs.", profile.name, port,
                        time.monotonic() - t0)
            return TorResult(True, port)
    tail = _tail(log_path)
    logger.error("Tor did not finish connecting within %.0fs (stuck at %d%%). Last lines: %s",
                 timeout, last_pct, tail)
    try:
        proc.terminate()
        proc.wait(timeout=8)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    return TorResult(False, message=f"Tor did not finish connecting within {timeout:.0f} s "
                                    f"(reached {max(last_pct, 0)}%). Check your internet/firewall. "
                                    f"Details: {tor_dir(profile) / 'tor.log'}")


def reuse_running(profile) -> TorResult:
    """If this session's tor daemon is still alive, use it instead of starting another."""
    port = read_socks_port(profile)
    if port and port_open(port) and _progress(tor_dir(profile) / "tor.log") >= 100:
        logger.info("Reusing the running Tor for '%s' on port %d.", profile.name, port)
        return TorResult(True, port, reused=True)
    return TorResult(False)
