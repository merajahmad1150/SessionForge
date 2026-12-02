"""
main.py
-------
SessionForge entry point.

Startup order matters:
  1. Logging is initialised FIRST so even a failure while importing the GUI
     libraries is captured in logs/sessionforge.log.
  2. Any startup exception is logged with a full traceback, shown in a
     message box AND the console waits for Enter - the window never just
     vanishes.
"""

import queue
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.utils.logger_setup import log_system_info, setup_logging  # noqa: E402
from app.version import VERSION  # noqa: E402

from app.utils.envfile import load_env  # noqa: E402

load_env()  # optional .env (git-ignored); sets SESSIONFORGE_* tuning values before logging starts
START = time.perf_counter()
log_queue = queue.Queue()
logger = setup_logging(log_queue)


def main():
    logger.info("SessionForge v%s starting up...", VERSION)
    log_system_info(logger)
    try:
        t = time.perf_counter()
        import tkinter
        import customtkinter
        logger.info("Imported GUI libraries in %.0f ms | Tk %s | customtkinter %s",
                    (time.perf_counter() - t) * 1000, tkinter.TkVersion, customtkinter.__version__)
        from app.ui.main_window import MainWindow
        t = time.perf_counter()
        window = MainWindow(log_queue)
        logger.info("Window created in %.0f ms. Total startup %.0f ms. Entering event loop.",
                    (time.perf_counter() - t) * 1000, (time.perf_counter() - START) * 1000)
        window.mainloop()
        logger.info("SessionForge exited normally.")
    except Exception:
        tb = traceback.format_exc()
        logger.critical("FATAL STARTUP ERROR:\n%s", tb)
        try:
            import tkinter as tk
            from tkinter import messagebox
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("SessionForge failed to start",
                                 f"SessionForge hit an error on startup.\n\n{tb}\n\n"
                                 "Full details are in the 'logs' folder.")
        except Exception:
            print("Could not even show an error dialog.")
        print(tb)
        input("\nPress Enter to close this window...")
        sys.exit(1)


if __name__ == "__main__":
    main()
