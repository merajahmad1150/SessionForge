"""
main_window.py
---------------
Main SessionForge window.

Why v1 lagged with ~9 profiles (found by analysing the real log + code):
  * every 1.5 s the whole card grid was DESTROYED and REBUILT (~100+
    CustomTkinter widgets, each redrawing on a canvas) on the UI thread;
  * close/launch work ran on the UI thread and froze the window.

v1.1 design:
  * cards are built ONCE; status text/buttons are updated in place
  * process scanning runs in a background thread; results are handed to the
    UI through a queue
  * NO periodic refresh by default. Status refreshes when you come back to
    the window, after any action, with F5, or optionally every N seconds
  * plain tk widgets + cached gradient images for the cards
  * launch/close run in worker threads; the UI never waits for the browser
  * UI stalls are measured and logged, and a hang watchdog writes thread
    stacks to logs/faulthandler.log
"""

import logging
import os
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.messagebox as mb
import re
import traceback
from contextlib import contextmanager
from pathlib import Path
from tkinter import ttk

import customtkinter as ctk

from app.core import maintenance
from app.utils import logger_setup
from app.core.browser_launcher import SessionManager
from app.core.browsers import BrowserRegistry
from app.core.profile_store import (PLATFORM_PRESETS, ProfileStore, Settings, dir_stats, human_size)
from app.ui import textmenu, theme
from app.ui.dialogs import BrowsersDialog, DeleteDialog, ProfileDialog, SettingsDialog
from app.ui.theme import FlatButton
from app.ui.tooltip import tip
from app.version import VERSION

logger = logging.getLogger("ui.main_window")

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

ASSETS = Path(__file__).resolve().parent.parent.parent / "assets"
CARD_MIN_WIDTH = 310
PUMP_MS = 200            # idle queue check (does no work when nothing is queued)
MAX_LOG_LINES = 900
SCAN_MIN_GAP_S = 3.0     # focus-triggered scans are throttled to this
SHIFT, CONTROL = 0x0001, 0x0004


class ProfileCard(tk.Frame):
    """One session card. Built once; set_state() only touches what changed."""

    def __init__(self, master, profile, win):
        super().__init__(master, bg=theme.BG_CARD, highlightthickness=2,
                         highlightbackground=theme.BORDER, highlightcolor=theme.BORDER)
        self.profile = profile
        self.win = win
        self._view = None  # last rendered (status, selected) tuple

        strip = tk.Canvas(self, height=6, bg=theme.BG_CARD, highlightthickness=0, bd=0)
        strip.pack(fill="x")
        self._strip_stops = [theme.darken(profile.color, 0.1), profile.color, theme.lighten(profile.color, 0.45)]
        self._strip_item = strip.create_image(0, 0, anchor="nw")
        self._strip_width = 0
        strip.bind("<Configure>", lambda e, s=strip: self._fit_strip(s, e.width))

        preset = PLATFORM_PRESETS.get(profile.platform, PLATFORM_PRESETS["Custom"])
        top = tk.Frame(self, bg=theme.BG_CARD)
        top.pack(fill="x", padx=12, pady=(10, 0))
        self.badge = tk.Label(top, text=preset["badge"], bg=theme.BG_CARD, fg=profile.color,
                              font=(theme.FONT_EMOJI, 22))
        self.badge.pack(side="left")
        col = tk.Frame(top, bg=theme.BG_CARD)
        col.pack(side="left", padx=(10, 0), fill="x", expand=True)
        self.name_lbl = tk.Label(col, text=profile.name, bg=theme.BG_CARD, fg=theme.TEXT, anchor="w",
                                 justify="left", wraplength=230, font=(theme.FONT, 12, "bold"))
        self.name_lbl.pack(fill="x")
        browser = win.browsers.resolve(profile)
        plat_text = profile.platform + (f"  \u00B7  {browser.name}" if browser else "  \u00B7  no browser set")
        self.plat_lbl = tk.Label(col, text=plat_text, bg=theme.BG_CARD, fg=profile.color,
                                 anchor="w", font=(theme.FONT, 9))
        self.plat_lbl.pack(fill="x")

        self.status_lbl = tk.Label(self, text="", bg=theme.BG_CARD, anchor="w", font=(theme.FONT, 9, "bold"))
        self.status_lbl.pack(fill="x", padx=12, pady=(6, 0))

        extras = []
        if profile.notes:
            extras.append(profile.notes)
        extras.append("Last opened: " + (profile.last_opened.replace("T", " ") if profile.last_opened else "never"))
        self.info_lbl = tk.Label(self, text="\n".join(extras), bg=theme.BG_CARD, fg=theme.TEXT_DIM, anchor="w",
                                 justify="left", wraplength=262, font=(theme.FONT, 8))
        self.info_lbl.pack(fill="x", padx=12, pady=(2, 0))

        btns = tk.Frame(self, bg=theme.BG_CARD)
        btns.pack(fill="x", padx=12, pady=(8, 12))
        self.launch_btn = FlatButton(btns, "\u25B6  Launch", lambda: win.launch_ids([profile.id]),
                                     bg=theme.GREEN, font=(theme.FONT, 9, "bold"), padx=10, pady=4)
        self.launch_btn.pack(side="left")
        tip(self.launch_btn, "Open this session in its browser. If it is already open, bring its window to the front.")
        self.close_btn = FlatButton(btns, "\u25A0  Close", lambda: win.close_ids([profile.id]),
                                    bg=theme.CORAL, font=(theme.FONT, 9, "bold"), padx=10, pady=4)
        self.close_btn.pack(side="left", padx=(6, 0))
        tip(self.close_btn, "Close this session politely so cookies and logins are saved.")
        tip(FlatButton(btns, "\u270E", lambda: win.edit_profile(profile.id), bg=theme.AMBER, fg="#241800",
                       font=(theme.FONT, 10, "bold"), padx=9, pady=3), "Edit name, website, browser, notes "
            "and colour. (F2)").pack(side="left", padx=(6, 0))
        tip(FlatButton(btns, "\u2716", lambda: win.delete_ids([profile.id]), bg=theme.ROSE,
                       font=(theme.FONT, 10, "bold"), padx=9, pady=3), "Delete this session. You choose whether to "
            "keep or erase its saved logins.").pack(side="left", padx=(6, 0))

        for w in (self, strip, top, self.badge, col, self.name_lbl, self.plat_lbl, self.status_lbl, self.info_lbl):
            w.bind("<Button-1>", self._on_click)
            w.bind("<Double-Button-1>", lambda _e: win.launch_ids([profile.id]))
            w.bind("<Button-3>", self._on_right_click)
        self.set_state(None, False)

    def _fit_strip(self, strip, width):
        bucket = max(40, (width // 40 + 1) * 40)  # rounded UP; shared, cached images -> cheap for many cards
        if bucket != self._strip_width:
            self._strip_width = bucket
            img = theme.gradient_image(self, self._strip_stops, src_w=bucket, zoom_x=1, height=6)
            strip.itemconfigure(self._strip_item, image=img)
            strip.image = img

    def _on_click(self, event):
        self.win.on_card_click(self.profile.id, event.state)

    def _on_right_click(self, event):
        self.win.on_card_right_click(self.profile.id, event)

    def set_state(self, status, selected, busy_text=None):
        """status: None (stopped) or a SessionInfo. Only re-renders on change."""
        if busy_text:
            key = ("busy", busy_text, selected)
        elif status is None:
            key = ("stopped", selected)
        else:
            key = ("run", status.windows > 0, int(status.rss_mb), status.proc_count, selected)
        if key == self._view:
            return
        self._view = key

        if busy_text:
            self.status_lbl.configure(text=f"\u25CC  {busy_text}", fg=theme.AMBER)
        elif status is None:
            self.status_lbl.configure(text="\u25CB  Stopped", fg=theme.TEXT_MUTED)
        elif status.windows == 0:
            self.status_lbl.configure(
                text=f"\u25CF  Background process, no window  \u00B7  {status.rss_mb:.0f} MB", fg=theme.AMBER)
        else:
            self.status_lbl.configure(
                text=f"\u25CF  Running  \u00B7  {status.rss_mb:.0f} MB  \u00B7  {status.proc_count} processes",
                fg=theme.GREEN)
        running = status is not None
        self.launch_btn.set_text("\u25B6  Focus" if running and status.windows > 0 else "\u25B6  Launch")
        self.launch_btn.set_enabled(not busy_text)
        self.close_btn.set_enabled(running and not busy_text)
        border = theme.ACCENT if selected else theme.BORDER
        self.configure(highlightbackground=border, highlightcolor=border)


class MainWindow(ctk.CTk):
    def __init__(self, log_queue):
        super().__init__()
        t_init = time.perf_counter()
        self.log_queue = log_queue
        self._ui_q = queue.Queue()
        self.store = ProfileStore()
        self.settings = Settings()
        self.browsers = BrowserRegistry(self.settings)
        self.sessions = SessionManager()
        self.sessions.set_browser_names(self.browsers.exe_names())
        self._modal_depth = 0
        logger_setup.log_system_info(logger)       # no-op if main.py already did it
        logger_setup.log_file_fingerprints(logger)
        logger.info("SessionForge v%s | profiles=%d browsers=%d", VERSION, len(self.store.list_profiles()),
                    len(self.browsers.items))

        self.cards = {}
        self.selected = set()
        self.anchor_id = None
        self.busy = {}                 # profile_id -> text shown on the card
        self.force_next_close = set()  # ids whose last graceful close timed out
        self._scan_inflight = False
        self._last_scan = 0.0
        self._last_states = {}
        self._cols = 0
        self._last_pump = None
        self._pump_count = 0
        self._auto_after = None
        self._search_placeholder = True
        self._layout_after = None

        self.title(f"SessionForge v{VERSION} - Multi-Session Manager")
        self.configure(fg_color=theme.BG)
        self.geometry(self.settings.get("geometry") or "1120x740")
        self.minsize(900, 560)
        theme.apply_window_icon(self)

        textmenu.install(self, lambda: self.settings.get("right_click_mode"))
        self._build_layout()
        self._bind_shortcuts()
        self._apply_view_settings()
        self._check_browsers_on_start()
        self.build_cards()
        logger.info("MainWindow ready in %.0f ms.", (time.perf_counter() - t_init) * 1000)

        if self.store.recovery_note:
            self.after(500, lambda: self.warn("Session list recovered", self.store.recovery_note))

        self.protocol("WM_DELETE_WINDOW", self._on_close_app)
        self.bind("<FocusIn>", self._on_focus_in)
        self.after(PUMP_MS, self._pump)
        self.after(1200, lambda: self.request_scan("startup", force=True))
        self.after(6000, self._start_background_stats)
        self._schedule_auto_scan()

    # ------------------------------------------------------------------ native dialogs
    @contextmanager
    def native_dialog(self):
        """Windows message boxes / file pickers pause Tk's timers on purpose. Tell the stall
        detector so it does not log false 'UI STALL' warnings while one is open."""
        self._modal_depth += 1
        try:
            yield
        finally:
            self._modal_depth -= 1
            self._last_pump = None

    def ask_yes_no(self, title, message):
        with self.native_dialog():
            return mb.askyesno(title, message)

    def warn(self, title, message):
        with self.native_dialog():
            mb.showwarning(title, message)

    def error(self, title, message):
        with self.native_dialog():
            mb.showerror(title, message)

    # ------------------------------------------------------------------ errors
    def report_callback_exception(self, exc, val, tb):
        """Tk swallows exceptions raised in callbacks (they only reached stderr
        in v1). Now they are fully logged."""
        text = "".join(traceback.format_exception(exc, val, tb))
        logger.error("ERROR inside a GUI callback (app keeps running):\n%s", text)
        self.set_status("An internal error occurred - details are in the log.", theme.CORAL)

    # ------------------------------------------------------------------ layout
    def _build_layout(self):
        # Gradient banner with logo, title, live stats and the Settings gear (top right)
        banner = tk.Canvas(self, height=62, bg=theme.BG, highlightthickness=0, bd=0)
        banner.pack(fill="x")
        self._banner_item = banner.create_image(0, 0, anchor="nw")
        self._banner_w = 0
        try:
            self._logo_img = tk.PhotoImage(file=str(ASSETS / "logo_48.png"))
            banner.create_image(14, 7, anchor="nw", image=self._logo_img)
            text_x = 72
        except tk.TclError:
            logger.warning("Logo image could not be loaded from %s", ASSETS)
            text_x = 22
        banner.create_text(text_x, 24, text="SessionForge", anchor="w", fill="#FFFFFF", font=(theme.FONT, 19, "bold"))
        banner.create_text(text_x + 2, 47, text="isolated logins \u00B7 one click each", anchor="w",
                           fill="#EAF6FF", font=(theme.FONT, 9))
        self.stats_text = banner.create_text(0, 31, anchor="e", fill="#FFFFFF", font=(theme.FONT, 11, "bold"), text="")
        self.gear_btn = FlatButton(banner, "\u2699", self.open_settings, bg="#0B1B33", fg="#FFFFFF",
                                   font=(theme.FONT, 15, "bold"), padx=10, pady=1)
        self._gear_window = banner.create_window(0, 31, anchor="e", window=self.gear_btn)
        tip(self.gear_btn, "Settings (Ctrl+,): customise the window, show or hide parts, browsers, folder locations.")
        banner.bind("<Configure>", self._on_banner_configure)
        self.banner = banner

        # Toolbar
        bar = tk.Frame(self, bg=theme.BG)
        bar.pack(fill="x", padx=16, pady=(12, 4))
        tip(FlatButton(bar, "\uFF0B  New", self.open_new_profile, bg=theme.ACCENT), "Create a new session: its own "
            "cookies, logins and history. Choose the website and the browser it should use. (Ctrl+N)").pack(side="left")
        tip(FlatButton(bar, "\u25B6  Launch selected", lambda: self.launch_ids(list(self.selected)), bg=theme.GREEN),
            "Open every selected session. Sessions that are already open are brought to the front. (Enter)"
            ).pack(side="left", padx=(8, 0))
        tip(FlatButton(bar, "\u25A0  Close selected", lambda: self.close_ids(list(self.selected)), bg=theme.CORAL),
            "Close the selected sessions politely so logins are saved. Click again to force it if a window "
            "does not close. (Ctrl+W)").pack(side="left", padx=(8, 0))
        tip(FlatButton(bar, "\u2716  Close all", self.close_all, bg="#B4233C"),
            "Close every running session. (Ctrl+Shift+W)").pack(side="left", padx=(8, 0))
        tip(FlatButton(bar, "\u27F3  Refresh", lambda: self.request_scan("button", force=True), bg=theme.CYAN,
                       fg="#00141C"), "Check which sessions are running right now. Nothing refreshes by itself, "
            "to keep the window fast. (F5)").pack(side="left", padx=(8, 0))

        search_box = tk.Frame(bar, bg=theme.BG_INPUT, highlightthickness=1, highlightbackground=theme.BORDER)
        search_box.pack(side="right")
        tip(search_box, "Type to filter sessions by name, platform or notes. (Ctrl+F; Esc clears)")
        tk.Label(search_box, text="\U0001F50D", bg=theme.BG_INPUT, fg=theme.TEXT_MUTED,
                 font=(theme.FONT_EMOJI, 10)).pack(side="left", padx=(8, 0))
        self.search_entry = tk.Entry(search_box, bg=theme.BG_INPUT, fg=theme.TEXT_DIM, relief="flat", width=24,
                                     insertbackground=theme.TEXT, font=(theme.FONT, 10))
        self.search_entry.pack(side="left", padx=6, pady=6)
        self._show_search_placeholder()
        self.search_entry.bind("<FocusIn>", self._search_focus_in)
        self.search_entry.bind("<FocusOut>", self._search_focus_out)
        self.search_entry.bind("<KeyRelease>", lambda _e: self._debounced_layout())

        # Hints + status
        info = tk.Frame(self, bg=theme.BG)
        info.pack(fill="x", padx=18, pady=(0, 4), side="bottom")

        # Log panel
        log_frame = tk.Frame(self, bg=theme.BG_PANEL, highlightthickness=1, highlightbackground=theme.BORDER)
        log_frame.pack(fill="x", padx=16, pady=(0, 8), side="bottom")
        head = tk.Frame(log_frame, bg=theme.BG_PANEL)
        head.pack(fill="x", padx=8, pady=(4, 0))
        tk.Label(head, text="\u25A0 Activity log  (timestamped, nothing hidden)", bg=theme.BG_PANEL, fg=theme.CYAN,
                 font=(theme.FONT, 9, "bold")).pack(side="left")
        tip(FlatButton(head, "Open logs folder", self.open_logs_folder, bg="#233253", font=(theme.FONT, 8, "bold"),
                       padx=8, pady=1), "Open the folder with the log files. Send sessionforge.log when reporting a "
            "problem.").pack(side="right")
        tip(FlatButton(head, "Clear view", self._clear_log_view, bg="#233253", font=(theme.FONT, 8, "bold"),
                       padx=8, pady=1), "Empty this panel only. The log file on disk is not touched."
            ).pack(side="right", padx=(0, 6))
        self.debug_toggle = FlatButton(head, "", self.toggle_debug, bg="#233253", font=(theme.FONT, 8, "bold"),
                                       padx=8, pady=1)
        self.debug_toggle.pack(side="right", padx=(0, 6))
        tip(self.debug_toggle, "Show or hide the small technical lines in this panel. The log FILE always "
                               "contains every detail.")
        self.debug_toggle.set_text("Details: on" if self.settings.get("log_show_debug") else "Details: off")
        self.log_toggle = FlatButton(head, "Hide (Ctrl+L)", self.toggle_log, bg="#233253",
                                     font=(theme.FONT, 8, "bold"), padx=8, pady=1)
        self.log_toggle.pack(side="right", padx=(0, 6))
        tip(self.log_toggle, "Hide or show this log panel (Ctrl+L). Logging to the file continues either way.")
        self.log_body = tk.Frame(log_frame, bg=theme.BG_PANEL)
        self.log_body.pack(fill="x")
        self.log_box = tk.Text(self.log_body, height=6, bg="#070C18", fg="#B6C6E6", relief="flat", wrap="none",
                               font=(theme.FONT_MONO, 9), insertbackground="#FFFFFF", state="disabled",
                               selectbackground=theme.ACCENT, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(self.log_body, orient="vertical", command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", padx=(0, 2), pady=4)
        self.log_box.pack(fill="x", padx=(8, 0), pady=(2, 6))
        for tag, color in (("DEBUG", "#3E4E6E"), ("ROUTINE", "#4F6285"), ("INFO", "#B6C6E6"),
                           ("WARNING", theme.AMBER), ("ERROR", theme.CORAL), ("CRITICAL", theme.ROSE)):
            self.log_box.tag_configure(tag, foreground=color)
        bold = (theme.FONT_MONO, 9, "bold")
        self.log_box.tag_configure("IMPORTANT", foreground="#7CF5C0", font=bold)
        for tag in ("WARNING", "ERROR", "CRITICAL"):
            self.log_box.tag_configure(tag, font=bold)

        self.hint_lbl = tk.Label(
            info, bg=theme.BG, fg=theme.TEXT_DIM, anchor="w", font=(theme.FONT, 8),
            text="Ctrl+N new  \u00B7  Enter launch  \u00B7  Ctrl+W close  \u00B7  F2 edit  \u00B7  Del delete  \u00B7  "
                 "Ctrl+F search  \u00B7  F5 refresh  \u00B7  Ctrl+A all  \u00B7  Shift/Ctrl+click multi-select  "
                 "\u00B7  arrows move  \u00B7  Ctrl+L log  \u00B7  Ctrl+B browsers")
        self.status_lbl = tk.Label(info, bg=theme.BG, fg=theme.TEXT_MUTED, anchor="w", font=(theme.FONT, 9, "bold"))
        self.status_lbl.pack(fill="x")
        self.hint_lbl.pack(fill="x")

        # Scrollable card grid (plain Canvas: much faster than CTkScrollableFrame)
        wrap = tk.Frame(self, bg=theme.BG)
        wrap.pack(fill="both", expand=True, padx=10, pady=4)
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Vertical.TScrollbar", background="#233253", troughcolor=theme.BG, bordercolor=theme.BG,
                        arrowcolor=theme.TEXT_MUTED, lightcolor="#233253", darkcolor="#233253")
        self.canvas = tk.Canvas(wrap, bg=theme.BG, highlightthickness=0, bd=0)
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.grid_frame = tk.Frame(self.canvas, bg=theme.BG)
        self._grid_window = self.canvas.create_window(0, 0, anchor="nw", window=self.grid_frame)
        self.grid_frame.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.bind_all("<MouseWheel>", self._on_mousewheel)
        self.empty_lbl = tk.Label(self.grid_frame, bg=theme.BG, fg=theme.TEXT_MUTED, font=(theme.FONT, 12))

    def _on_banner_configure(self, event):
        self.banner.coords(self._gear_window, event.width - 14, 31)
        self.banner.coords(self.stats_text, event.width - 72, 31)
        bucket = max(200, (event.width // 50 + 1) * 50)
        if bucket != self._banner_w:
            self._banner_w = bucket
            img = theme.gradient_image(self, theme.BANNER_STOPS, src_w=bucket, zoom_x=1, height=62)
            self.banner.itemconfigure(self._banner_item, image=img)
            self.banner.image = img

    # ------------------------------------------------------------------ shortcuts
    def _bind_shortcuts(self):
        self.bind("<Control-KeyPress>", self._on_ctrl_key)
        self.bind("<F5>", lambda _e: self.request_scan("F5", force=True))
        self.bind("<F2>", lambda _e: self._guard_text(self._edit_selected))
        self.bind("<Delete>", lambda _e: self._guard_text(lambda: self.delete_ids(list(self.selected))))
        self.bind("<Return>", lambda _e: self._guard_text(lambda: self.launch_ids(list(self.selected))))
        self.bind("<Escape>", self._on_escape)
        for key, dx, dy in (("<Left>", -1, 0), ("<Right>", 1, 0), ("<Up>", 0, -1), ("<Down>", 0, 1)):
            self.bind(key, lambda e, dx=dx, dy=dy: self._guard_text(lambda: self._move_selection(dx, dy, e.state)))

    def _focus_in_text(self):
        w = self.focus_get()
        return isinstance(w, (tk.Entry, tk.Text))

    def _guard_text(self, fn):
        """Run a main-window shortcut only when the user is not typing in a field."""
        if self._focus_in_text():
            return None
        logger.debug("Shortcut triggered")
        fn()
        return "break"

    def _on_ctrl_key(self, event):
        """Layout-independent Ctrl shortcuts (works with an Urdu keyboard too)."""
        if sys.platform == "win32":
            action = {78: "n", 70: "f", 87: "w", 65: "a", 81: "q", 76: "l", 66: "b", 188: "comma"}.get(event.keycode)
        else:
            action = (event.keysym or "").lower()
        shift = bool(event.state & SHIFT)
        if action == "n":
            logger.info("Shortcut: Ctrl+N")
            self.open_new_profile()
        elif action == "f":
            self.search_entry.focus_set()
        elif action == "w":
            logger.info("Shortcut: Ctrl+%sW", "Shift+" if shift else "")
            self.close_all() if shift else self.close_ids(list(self.selected))
        elif action == "a" and not self._focus_in_text():
            self.select_all()
        elif action == "l":
            self.toggle_log()
        elif action == "b":
            self.open_browsers()
        elif action == "q":
            self._on_close_app()
        elif action in ("comma",):
            self.open_settings()
        else:
            return None
        return "break"

    def _on_escape(self, _event):
        if self._focus_in_text():
            self.search_entry.delete(0, "end")
            self._show_search_placeholder()
            self.focus_set()
            self._debounced_layout()
        else:
            self.selected.clear()
            self._refresh_card_states()

    # ------------------------------------------------------------------ search
    def _show_search_placeholder(self):
        self._search_placeholder = True
        self.search_entry.delete(0, "end")
        self.search_entry.insert(0, "Search sessions...  (Ctrl+F)")
        self.search_entry.configure(fg=theme.TEXT_DIM)

    def _search_focus_in(self, _e):
        if self._search_placeholder:
            self.search_entry.delete(0, "end")
            self.search_entry.configure(fg=theme.TEXT)
            self._search_placeholder = False

    def _search_focus_out(self, _e):
        if not self.search_entry.get().strip():
            self._show_search_placeholder()

    def _search_text(self):
        return "" if self._search_placeholder else self.search_entry.get().strip().casefold()

    # ------------------------------------------------------------------ cards
    def build_cards(self):
        """Create all cards. Only called at start and after add/edit/delete."""
        t0 = time.perf_counter()
        for card in self.cards.values():
            card.destroy()
        self.cards = {}
        for p in self.store.list_profiles():
            self.cards[p.id] = ProfileCard(self.grid_frame, p, self)
        self.selected &= set(self.cards)
        self._layout_cards(force=True)
        self._refresh_card_states()
        ms = (time.perf_counter() - t0) * 1000
        logger.info("Built %d session card(s) in %.0f ms.", len(self.cards), ms)

    def _visible_ids(self):
        q = self._search_text()
        out = []
        for p in self.store.list_profiles():
            if not q or q in p.name.casefold() or q in p.platform.casefold() or q in (p.notes or "").casefold():
                out.append(p.id)
        return out

    def _on_canvas_configure(self, event):
        self.canvas.itemconfigure(self._grid_window, width=event.width)
        self._debounced_layout()

    def _debounced_layout(self):
        if self._layout_after:
            self.after_cancel(self._layout_after)
        self._layout_after = self.after(120, self._layout_cards)

    def _layout_cards(self, force=False):
        self._layout_after = None
        width = max(self.canvas.winfo_width(), CARD_MIN_WIDTH)
        cols = max(1, width // CARD_MIN_WIDTH)
        visible = self._visible_ids()
        signature = (cols, tuple(visible))
        if not force and signature == getattr(self, "_layout_sig", None):
            return
        self._layout_sig = signature
        self._cols = cols
        for card in self.cards.values():
            card.grid_forget()
        for c in range(max(cols, 6)):
            self.grid_frame.grid_columnconfigure(c, weight=1 if c < cols else 0, uniform="cards" if c < cols else "")
        for idx, pid in enumerate(visible):
            self.cards[pid].grid(row=idx // cols, column=idx % cols, padx=8, pady=8, sticky="nsew")
        if not visible:
            text = ("No sessions yet.  Press Ctrl+N or click  \uFF0B New  to create your first one."
                    if not self.cards else "No session matches your search.")
            self.empty_lbl.configure(text=text)
            self.empty_lbl.grid(row=0, column=0, columnspan=cols, pady=60)
        else:
            self.empty_lbl.grid_forget()
        logger.debug("Layout: %d visible of %d card(s), %d column(s)", len(visible), len(self.cards), cols)

    def _refresh_card_states(self):
        snap = self.sessions.snapshot()
        for pid, card in self.cards.items():
            card.set_state(snap.get(pid), pid in self.selected, self.busy.get(pid))
        running = len(snap)
        total_mb = sum(i.rss_mb for i in snap.values())
        ram = f"{total_mb / 1024:.1f} GB" if total_mb >= 1024 else f"{total_mb:.0f} MB"
        self.banner.itemconfigure(
            self.stats_text, text=f"\u25CF {running} running   \u00B7   {len(self.cards)} sessions   \u00B7   RAM {ram}")

    def _on_mousewheel(self, event):
        w = self.winfo_containing(event.x_root, event.y_root)
        while w is not None:
            if w is self.canvas:
                break
            w = w.master
        else:
            return
        if self.grid_frame.winfo_reqheight() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-event.delta / 120) or (-1 if event.delta > 0 else 1), "units")

    # ------------------------------------------------------------------ selection
    def on_card_click(self, pid, state):
        visible = self._visible_ids()
        if state & SHIFT and self.anchor_id in visible and pid in visible:
            a, b = visible.index(self.anchor_id), visible.index(pid)
            lo, hi = sorted((a, b))
            self.selected = set(visible[lo:hi + 1])
        elif state & CONTROL:
            self.selected.symmetric_difference_update({pid})
            self.anchor_id = pid
        else:
            self.selected = {pid}
            self.anchor_id = pid
        logger.debug("Selection: %s", [self.store.get(i).name for i in self.selected if self.store.get(i)])
        self.focus_set()
        self._refresh_card_states()

    def select_all(self):
        self.selected = set(self._visible_ids())
        logger.info("Selected all %d visible session(s).", len(self.selected))
        self._refresh_card_states()

    def _move_selection(self, dx, dy, state):
        visible = self._visible_ids()
        if not visible:
            return
        if not self.selected or self.anchor_id not in visible:
            new = visible[0]
        else:
            idx = visible.index(self.anchor_id)
            idx = max(0, min(len(visible) - 1, idx + dx + dy * self._cols))
            new = visible[idx]
        if state & SHIFT and self.anchor_id in visible:
            a, b = visible.index(self.anchor_id), visible.index(new)
            lo, hi = sorted((a, b))
            self.selected |= set(visible[lo:hi + 1])
        else:
            self.selected = {new}
            self.anchor_id = new
        self._refresh_card_states()
        self._ensure_visible(self.cards[new])

    def _ensure_visible(self, card):
        self.update_idletasks()
        total = max(self.grid_frame.winfo_height(), 1)
        top, bottom = card.winfo_y(), card.winfo_y() + card.winfo_height()
        view_top = self.canvas.canvasy(0)
        view_bottom = view_top + self.canvas.winfo_height()
        if top < view_top:
            self.canvas.yview_moveto(max(0, (top - 8) / total))
        elif bottom > view_bottom:
            self.canvas.yview_moveto(min(1, (bottom + 8 - self.canvas.winfo_height()) / total))

    def on_card_right_click(self, pid, event):
        if pid not in self.selected:
            self.selected = {pid}
            self.anchor_id = pid
            self._refresh_card_states()
        menu = tk.Menu(self, tearoff=0, bg=theme.BG_PANEL, fg=theme.TEXT, activebackground=theme.ACCENT,
                       activeforeground="#FFFFFF", bd=0)
        ids = list(self.selected)
        menu.add_command(label="Launch / Focus     Enter", command=lambda: self.launch_ids(ids))
        menu.add_command(label="Close                    Ctrl+W", command=lambda: self.close_ids(ids))
        menu.add_separator()
        menu.add_command(label="Edit                       F2", command=lambda: self.edit_profile(pid))
        menu.add_command(label="Open login-data folder", command=lambda: self.open_profile_folder(pid))
        menu.add_command(label="Clear cache (keeps logins)", command=lambda: self.clear_cache_ids(ids))
        menu.add_separator()
        menu.add_command(label="Delete                    Del", command=lambda: self.delete_ids(ids))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    # ------------------------------------------------------------------ actions
    def set_status(self, text, color=None):
        self.status_lbl.configure(text=text, fg=color or theme.TEXT_MUTED)

    def open_new_profile(self):
        logger.info("UI: New session dialog")
        ProfileDialog(self, self._save_profile, self.store, self.browsers)

    def edit_profile(self, pid):
        p = self.store.get(pid)
        if p:
            logger.info("UI: Edit session '%s'", p.name)
            ProfileDialog(self, self._save_profile, self.store, self.browsers, existing_profile=p)

    def _edit_selected(self):
        if len(self.selected) == 1:
            self.edit_profile(next(iter(self.selected)))
        else:
            self.set_status("Select exactly one session to edit (F2).", theme.AMBER)

    def _save_profile(self, data, existing):
        if existing:
            self.store.update(existing.id, **data)
        else:
            self.store.add(**data)
        self.build_cards()

    def open_profile_folder(self, pid):
        p = self.store.get(pid)
        if p and sys.platform == "win32":
            p.data_dir.mkdir(parents=True, exist_ok=True)
            logger.info("UI: Open folder %s", p.data_dir)
            os.startfile(str(p.data_dir))

    def open_logs_folder(self):
        if sys.platform == "win32":
            logger.info("UI: Open logs folder")
            os.startfile(str(logger_setup.LOG_DIR))

    def toggle_debug(self):
        show = not bool(self.settings.get("log_show_debug"))
        self.settings.set("log_show_debug", show)
        self.debug_toggle.set_text("Details: on" if show else "Details: off")
        logger.info("UI: log panel details %s (the log FILE always has every detail)", "shown" if show else "hidden")

    def toggle_log(self):
        visible = not bool(self.settings.get("log_visible"))
        self.settings.set("log_visible", visible)
        self._apply_log_visibility()
        logger.info("UI: log panel %s", "shown" if visible else "hidden (still written to logs/)")

    def _apply_log_visibility(self):
        if self.settings.get("log_visible"):
            self.log_body.pack(fill="x")
            self.log_toggle.set_text("Hide (Ctrl+L)")
        else:
            self.log_body.pack_forget()
            self.log_toggle.set_text("Show (Ctrl+L)")

    def _clear_log_view(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def delete_ids(self, ids):
        profiles = [self.store.get(i) for i in ids if self.store.get(i)]
        if not profiles:
            return
        running = [p.name for p in profiles if self.sessions.get(p.id)]
        if running:
            self.error("Session running", "Close these sessions before deleting them:\n\n" + "\n".join(running))
            return
        logger.info("UI: Delete requested for %s", [p.name for p in profiles])

        def chosen(choice):
            for p in profiles:
                self.store.delete(p.id, delete_browser_data=(choice == "erase"))
            self.build_cards()

        DeleteDialog(self, [p.name for p in profiles], chosen)

    # ---- launch ----
    def launch_ids(self, ids):
        ids = [i for i in ids if i in self.cards]
        if not ids:
            self.set_status("Nothing selected. Click a session first.", theme.AMBER)
            return
        profiles = [self.store.get(i) for i in ids]
        if any(self.browsers.resolve(p) is None for p in profiles):
            self.warn("No browser", "No browser is set up yet. Add one in Settings > Manage browsers (Ctrl+B).")
            self.open_browsers()
            return
        names = [p.name for p in profiles]
        logger.info("UI: Launch requested for %s", names)
        new_ones = [p for p in profiles if not self.sessions.get(p.id)]
        limit = int(self.settings.get("warn_max_sessions"))
        if self.sessions.running_count() + len(new_ones) > limit:
            if not self.ask_yes_no("Heads up", f"This would make {self.sessions.running_count() + len(new_ones)} sessions "
                                           f"open (your warning limit is {limit}).\n\nEach one is a full browser. "
                                           f"On this laptop many windows can slow everything down.\n\nContinue?"):
                logger.info("Launch cancelled by user at the session-limit warning.")
                return
        for p in profiles:
            self.busy[p.id] = "Starting..."
        self._refresh_card_states()
        threading.Thread(target=self._launch_worker, args=(profiles,), daemon=True, name="launch").start()

    def _set_busy(self, pid, text):
        if pid in self.busy:
            self.busy[pid] = text
            self._refresh_card_states()

    def _launch_worker(self, profiles):
        stagger = float(self.settings.get("launch_stagger_seconds"))
        started = 0
        for p in profiles:
            try:
                if started and self.sessions.get(p.id) is None:
                    time.sleep(stagger)  # avoid starting many browsers at the same instant
                browser = self.browsers.resolve(p)
                res = self.sessions.launch(p, browser, lambda text, pid=p.id: self._ui(self._set_busy, pid, text))
                if res.status == "started":
                    started += 1
                    info = self.sessions.verify_started(p, res.popen)
                    self._ui(self._launch_done, p, "ok" if info else "unconfirmed", res.message)
                elif res.status == "focused":
                    self._ui(self._launch_done, p, "focused", res.message)
                else:
                    self._ui(self._launch_done, p, "error", res.message)
            except Exception:
                logger.exception("Launch worker failed for '%s'", p.name)
                self._ui(self._launch_done, p, "error", "Unexpected error - see the log.")

    def _launch_done(self, p, outcome, message):
        self.busy.pop(p.id, None)
        if outcome in ("ok", "unconfirmed", "focused"):
            if outcome != "focused":
                self.store.touch_last_opened(p.id)
                self._refresh_info_label(p.id)
        if outcome == "ok":
            self.set_status(f"'{p.name}' is running.", theme.GREEN)
        elif outcome == "focused":
            self.set_status(f"'{p.name}' brought to front.", theme.CYAN)
        elif outcome == "unconfirmed":
            self.set_status(f"'{p.name}': browser did not appear - see the log.", theme.AMBER)
        else:
            self.set_status(message, theme.CORAL)
            self.error("Launch failed", message + "\n\nSee the Activity Log for details.")
        self._refresh_card_states()

    def _refresh_info_label(self, pid):
        p, card = self.store.get(pid), self.cards.get(pid)
        if p and card:
            lines = ([p.notes] if p.notes else []) + [
                "Last opened: " + (p.last_opened.replace("T", " ") if p.last_opened else "never")]
            card.info_lbl.configure(text="\n".join(lines))

    # ---- close ----
    def close_ids(self, ids):
        ids = [i for i in ids if i in self.cards and self.sessions.get(i)]
        if not ids:
            self.set_status("None of the selected sessions is running.", theme.AMBER)
            return
        profiles = [self.store.get(i) for i in ids]
        logger.info("UI: Close requested for %s", [p.name for p in profiles])
        for p in profiles:
            self.busy[p.id] = "Closing..."
            threading.Thread(target=self._close_worker, args=(p, p.id in self.force_next_close),
                             daemon=True, name=f"close-{p.id[:4]}").start()
        self._refresh_card_states()

    def close_all(self):
        running = [pid for pid in self.cards if self.sessions.get(pid)]
        logger.info("UI: Close ALL requested (%d running)", len(running))
        if not running:
            self.set_status("No running sessions.", theme.AMBER)
            return
        self.close_ids(running)

    def _close_worker(self, p, force):
        try:
            result = self.sessions.close(p, force=force)
        except Exception:
            logger.exception("Close worker failed for '%s'", p.name)
            result = "error"
        self._ui(self._close_done, p, result)

    def _close_done(self, p, result):
        self.busy.pop(p.id, None)
        if result == "timeout":
            self.force_next_close.add(p.id)
            self.set_status(f"'{p.name}' is still open (maybe a prompt is showing). Click Close again to force it.",
                            theme.AMBER)
        else:
            self.force_next_close.discard(p.id)
            self.set_status(f"'{p.name}' closed ({result}).", theme.GREEN if result != "error" else theme.CORAL)
        self._refresh_card_states()

    # ---- settings ----
    def open_settings(self):
        logger.info("UI: Settings dialog")
        from app.core.profile_store import APP_DIR, PROFILES_ROOT, SETTINGS_JSON
        folders = [("Program folder", APP_DIR), ("Session data (cookies and logins)", PROFILES_ROOT),
                   ("Log files", logger_setup.LOG_DIR), ("Settings file folder", SETTINGS_JSON.parent)]
        SettingsDialog(self, self.settings, self.browsers, self._save_settings, self.open_browsers, folders)

    def open_browsers(self):
        logger.info("UI: Browsers dialog")
        BrowsersDialog(self, self.browsers, self._browsers_changed)

    def _browsers_changed(self):
        self.sessions.set_browser_names(self.browsers.exe_names())
        self.build_cards()  # cards show which browser each session uses
        self.request_scan("browsers changed", force=True)

    def _save_settings(self, values):
        default_id = values.pop("default_browser_id", "")
        if default_id:
            self.browsers.set_default(default_id)
            self._browsers_changed()
        for key, value in values.items():
            self.settings.set(key, value)
        self._schedule_auto_scan()
        self._apply_view_settings()

    def _apply_view_settings(self):
        """Show/hide the parts the user chose to hide (Settings > Show or hide)."""
        self._apply_log_visibility()
        if self.settings.get("hints_visible"):
            self.hint_lbl.pack(fill="x")
        else:
            self.hint_lbl.pack_forget()
        self.banner.itemconfigure(self.stats_text, state="normal" if self.settings.get("banner_stats_visible")
                                  else "hidden")

    def _check_browsers_on_start(self):
        """Log every configured browser; if none is set up, open the Browsers dialog and search."""
        from pathlib import Path
        if not self.browsers.items:
            logger.warning("No browser configured yet - opening the Browsers dialog.")
            self.after(700, self._first_run_browsers)
            return
        for b in self.browsers.items:
            p = Path(b.path)
            if p.is_file():
                st = p.stat()
                logger.info("Browser '%s' (%s): %s | %.1f MB | modified %s", b.name, b.engine, b.path,
                            st.st_size / 2**20, time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)))
            else:
                logger.error("Browser '%s' not found at %s", b.name, b.path)
                self.after(700, lambda b=b: self.warn(
                    "Browser not found", f"'{b.name}' was not found:\n{b.path}\n\nOpen Settings > Manage browsers to fix it."))

    def _first_run_browsers(self):
        dlg = BrowsersDialog(self, self.browsers, self._browsers_changed)
        dlg.after(400, dlg._find)  # start searching for installed browsers right away

    def clear_cache_ids(self, ids):
        profiles = [self.store.get(i) for i in ids if self.store.get(i)]
        running = [p.name for p in profiles if self.sessions.get(p.id)]
        if running:
            self.set_status("Close these first, then clear the cache: " + ", ".join(running), theme.AMBER)
            return
        if not profiles:
            return
        logger.info("UI: Clear cache requested for %s", [p.name for p in profiles])
        self.set_status("Clearing cache...", theme.AMBER)

        def work():
            total = 0
            for p in profiles:
                browser = self.browsers.resolve(p)
                try:
                    freed, _notes = maintenance.clear_cache(p, browser.engine if browser else "chromium")
                    total += freed
                except Exception:
                    logger.exception("Cache clean-up failed for '%s'", p.name)
            self._ui(lambda: self.set_status(f"Cache cleared: {human_size(total)} freed (logins untouched).",
                                             theme.GREEN))

        threading.Thread(target=work, daemon=True, name="cache").start()

    # ------------------------------------------------------------------ scanning / refresh
    def _ui(self, fn, *args):
        """Called from worker threads: run fn(*args) on the UI thread."""
        self._ui_q.put((fn, args))

    def _on_focus_in(self, event):
        if event.widget is self:
            self.request_scan("window focus")

    def request_scan(self, reason, force=False):
        now = time.monotonic()
        if self._scan_inflight or (not force and now - self._last_scan < SCAN_MIN_GAP_S):
            return
        self._scan_inflight = True
        self._last_scan = now
        threading.Thread(target=self._scan_worker, args=(reason,), daemon=True, name="scan").start()

    def _scan_worker(self, reason):
        try:
            t0 = time.perf_counter()
            result = self.sessions.scan(self.store.list_profiles())
            self._ui(self._apply_scan, result, reason, (time.perf_counter() - t0) * 1000)
        except Exception:
            logger.exception("Scan worker failed")
        finally:
            self._scan_inflight = False

    def _apply_scan(self, result, reason, ms):
        now_running = {pid: (i.windows > 0) for pid, i in result.items()}
        for pid, card in self.cards.items():
            was, is_now = pid in self._last_states, pid in now_running
            if was != is_now:
                logger.info("State change: '%s' is now %s", card.profile.name, "RUNNING" if is_now else "STOPPED")
        self._last_states = now_running
        summary = ", ".join(f"{self.store.get(pid).name if self.store.get(pid) else pid}: {i.rss_mb:.0f}MB/"
                            f"{i.proc_count}p/{i.windows}w" for pid, i in result.items()) or "none"
        logger.debug("STATUS (%s, %.0f ms): running = %s", reason, ms, summary)
        self._refresh_card_states()

    def _schedule_auto_scan(self):
        if self._auto_after:
            self.after_cancel(self._auto_after)
            self._auto_after = None
        secs = int(self.settings.get("auto_refresh_seconds") or 0)
        if secs > 0:
            logger.info("Auto-refresh enabled every %d s.", secs)
            self._auto_after = self.after(secs * 1000, self._auto_scan)
        else:
            logger.info("Auto-refresh is OFF (refresh on focus / actions / F5).")

    def _auto_scan(self):
        self.request_scan("auto timer", force=True)
        self._schedule_auto_scan()

    def _start_background_stats(self):
        def work():
            try:
                for p in self.store.list_profiles():
                    size, files = dir_stats(p.data_dir)
                    logger.info("STAT profile '%s' [%s]: login-data folder %s in %d files", p.name, p.id[:6], human_size(size), files)
                    time.sleep(0.05)
                for orphan in self.store.find_orphan_folders():
                    size, files = dir_stats(orphan)
                    logger.warning("ORPHAN folder (not in the session list): %s (%s, %d files)",
                                   orphan.name, human_size(size), files)
            except Exception:
                logger.exception("Background stats failed")
        threading.Thread(target=work, daemon=True, name="stats").start()

    # ------------------------------------------------------------------ pump (queue + stall detection)
    def _pump(self):
        try:
            now = time.monotonic()
            if self._last_pump is not None and not self._modal_depth:
                gap = now - self._last_pump
                if gap > 1.0:
                    logger.warning("UI STALL: the window was unresponsive for ~%.2f s (expected ~%.1f s).",
                                   gap, PUMP_MS / 1000)
            self._last_pump = now
            self._pump_count += 1
            if self._pump_count % 10 == 1:
                logger_setup.arm_watchdog(12)

            for _ in range(60):
                try:
                    fn, args = self._ui_q.get_nowait()
                except queue.Empty:
                    break
                try:
                    fn(*args)
                except Exception:
                    logger.exception("Error in queued UI call %s", getattr(fn, "__name__", fn))

            self._drain_log()
        except Exception:
            logger.exception("Pump error")
        finally:
            self.after(PUMP_MS, self._pump)

    IMPORTANT_RE = re.compile(r"CONFIRMED|State change|is ready on|Bootstrapped 100|closed \(|freed|Created profile|"
                              r"Deleted profile|Browser added|Browser removed|RECOVERED|SessionForge v|Launching '|"
                              r"Cache removed|STAT profile|NOT CONFIRMED|UI STALL|ORPHAN|Stopping the Tor")
    ROUTINE_RE = re.compile(r"Layout:|Dialog opened|Selection:|Text-field|TIMING|scan:|Saved \d+ profile|Shortcut|"
                            r"paste:|copy:|cut:|Platform changed|STATUS \(|verify '|Auto-refresh|Installed files|"
                            r"Loaded settings|Loaded \d+ profile|Dialog closed|Built \d+ session|MainWindow ready")

    def _log_tag(self, level, line):
        """Warnings/errors keep their colour; key events are bright and bold; routine chatter is dimmed."""
        if level in ("WARNING", "ERROR", "CRITICAL", "DEBUG"):
            return level
        message = line.split("|", 4)[-1]
        if self.IMPORTANT_RE.search(message):
            return "IMPORTANT"
        if self.ROUTINE_RE.search(message):
            return "ROUTINE"
        return "INFO"

    def _drain_log(self):
        if self.log_queue.empty():
            return
        at_bottom = self.log_box.yview()[1] > 0.98
        self.log_box.configure(state="normal")
        for _ in range(200):
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            level = line.split("|")[1].strip() if line.count("|") >= 4 else "INFO"
            if level == "DEBUG" and not self.settings.get("log_show_debug"):
                continue
            self.log_box.insert("end", line.replace("\r", "") + "\n", self._log_tag(level, line))
        lines = int(self.log_box.index("end-1c").split(".")[0])
        if lines > MAX_LOG_LINES:
            self.log_box.delete("1.0", f"{lines - MAX_LOG_LINES + 1}.0")
        if at_bottom:
            self.log_box.see("end")
        self.log_box.configure(state="disabled")

    # ------------------------------------------------------------------ shutdown
    def _on_close_app(self):
        n = self.sessions.running_count()
        if n and not self.ask_yes_no("Sessions still open",
                                 f"{n} browser session(s) are still running.\n\nClosing SessionForge will NOT close "
                                 f"them - they keep running on their own.\n\nClose SessionForge anyway?"):
            logger.info("Exit cancelled by user (%d sessions open).", n)
            return
        try:
            self.settings.set("geometry", self.geometry())
        except Exception:
            logger.exception("Could not save window geometry")
        logger.info("SessionForge window closed by user (%d session(s) left running).", n)
        logger_setup.disarm_watchdog()
        self.destroy()
