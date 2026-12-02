"""
dialogs.py
----------
Popup dialogs: New/Edit session, Settings, Browsers (add any browser), Delete choice.

Keyboard: Enter moves to the next field (Enter in the last field saves), Ctrl+Enter
saves from anywhere, Esc cancels, Tab works as usual. Right-click / Ctrl+C/V/X/A
behaviour comes from app.ui.textmenu (app-wide).
"""

import logging
import re
import threading
import tkinter.colorchooser as cc
import tkinter.filedialog as fd
from contextlib import nullcontext
from pathlib import Path

import customtkinter as ctk

from app.core.browsers import ENGINE_LABELS, detect_engine, find_installed, friendly_name
from app.core.profile_store import PLATFORM_PRESETS
from app.ui import theme
from app.utils import winutil

logger = logging.getLogger("ui.dialogs")

SWATCHES = ["#E1306C", "#14B8A6", "#4361EE", "#00B4D8", "#2CB67D", "#F9A826", "#F25F5C", "#D97757"]
CUSTOM_TEMPLATE = "--user-data-dir={profile_dir} {url}"


def _normalise_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return "https://"
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", url):
        url = "https://" + url
    return url


def _enter_chain(widgets, on_last):
    """Enter jumps to the next widget; Enter on the last one calls on_last."""
    for i, w in enumerate(widgets):
        nxt = widgets[i + 1] if i + 1 < len(widgets) else None

        def handler(_e, nxt=nxt):
            if nxt is not None:
                nxt.focus_set()
                try:
                    nxt.select_range(0, "end")
                except Exception:
                    pass
            else:
                on_last()
            return "break"
        w.bind("<Return>", handler)
        w.bind("<KP_Enter>", handler)


class _BaseDialog(ctk.CTkToplevel):
    """Dialog shell. With scroll=True the content sits in a scrollable body and the buttons stay pinned in
    a footer, so nothing is ever cut off on a small screen. Height is clamped to the screen."""

    def __init__(self, master, title, size, scroll=False):
        super().__init__(master)
        self.title(title)
        width, height = (int(v) for v in size.split("x"))
        height = min(height, max(360, self.winfo_screenheight() - 120))
        self.geometry(f"{width}x{height}")
        self.resizable(False, False)
        self.configure(fg_color=theme.BG_PANEL)
        self.transient(master)
        if scroll:
            self.footer = ctk.CTkFrame(self, fg_color="transparent")
            self.footer.pack(side="bottom", fill="x")
            self.body = ctk.CTkScrollableFrame(self, fg_color="transparent")
            self.body.pack(side="top", fill="both", expand=True)
        else:
            self.body = self.footer = self
        self.bind("<Escape>", lambda _e: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        logger.debug("Dialog opened: %s (%dx%d)", title, width, height)
        self.after(120, self._activate)
        self.after(320, lambda: theme.apply_window_icon(self))  # CTk sets its own icon at ~200 ms

    def native(self):
        """Context for native Windows dialogs (file picker): tells the main window not to
        report 'UI stall' while the system dialog is open."""
        fn = getattr(self.master, "native_dialog", None)
        return fn() if fn else nullcontext()

    def _activate(self):
        try:
            self.grab_set()
            self.lift()
            self.focus_force()
        except Exception:
            logger.exception("Could not activate dialog")
        self._after_activate()

    def _after_activate(self):
        pass

    def _cancel(self):
        logger.debug("Dialog closed without saving: %s", self.title())
        self.destroy()


def _label(parent, text, **pack):
    ctk.CTkLabel(parent, text=text, anchor="w", font=ctk.CTkFont(size=12, weight="bold"),
                 text_color=theme.TEXT_MUTED).pack(fill="x", **pack)


def _buttons(parent, on_cancel, on_save, save_text="Save  (Ctrl+Enter)"):
    btns = ctk.CTkFrame(parent, fg_color="transparent")
    btns.pack(fill="x", padx=24, pady=18, side="bottom")
    ctk.CTkButton(btns, text="Cancel  (Esc)", fg_color="#33466D", hover_color="#425A8A",
                  command=on_cancel).pack(side="left", expand=True, padx=(0, 6), fill="x")
    ctk.CTkButton(btns, text=save_text, fg_color=theme.GREEN, hover_color="#37CE92",
                  command=on_save).pack(side="left", expand=True, padx=(6, 0), fill="x")


# ====================================================================== new / edit session
class ProfileDialog(_BaseDialog):
    def __init__(self, master, on_submit, store, browsers, existing_profile=None):
        super().__init__(master, "Edit Session" if existing_profile else "New Session", "470x690", scroll=True)
        body = self.body
        self.on_submit = on_submit
        self.store = store
        self.browsers = browsers
        self.existing = existing_profile
        self.selected_color = existing_profile.color if existing_profile else PLATFORM_PRESETS["Instagram"]["color"]
        self._dup_warned_for = None
        self._last_preset_url = PLATFORM_PRESETS["Instagram"]["url"]
        pad = {"padx": 24, "pady": (12, 0)}

        _label(body, "Session name", **pad)
        self.name_entry = ctk.CTkEntry(body, placeholder_text="e.g. Instagram - Client A", height=34)
        self.name_entry.pack(fill="x", padx=24, pady=(4, 0))

        _label(body, "Platform", **pad)
        self.platform_var = ctk.StringVar(value=existing_profile.platform if existing_profile else "Instagram")
        ctk.CTkOptionMenu(body, values=list(PLATFORM_PRESETS.keys()), variable=self.platform_var,
                          command=self._on_platform_change, height=34, fg_color=theme.ACCENT,
                          button_color=theme.BLUE).pack(fill="x", padx=24, pady=(4, 0))

        _label(body, "Browser for this session", **pad)
        default = browsers.default()
        self._browser_labels = {f"Default ({default.name})" if default else "Default (none set)": ""}
        for b in browsers.items:
            self._browser_labels[f"{b.name}  \u00B7  {b.engine}"] = b.id
        current = next((lbl for lbl, bid in self._browser_labels.items()
                        if existing_profile and bid == existing_profile.browser_id), next(iter(self._browser_labels)))
        self.browser_var = ctk.StringVar(value=current)
        ctk.CTkOptionMenu(body, values=list(self._browser_labels), variable=self.browser_var, height=34,
                          fg_color=theme.CYAN, button_color=theme.BLUE, text_color="#00141C").pack(
            fill="x", padx=24, pady=(4, 0))

        _label(body, "Start URL", **pad)
        self.url_entry = ctk.CTkEntry(body, height=34)
        self.url_entry.pack(fill="x", padx=24, pady=(4, 0))

        _label(body, "Notes (optional)", **pad)
        self.notes_entry = ctk.CTkEntry(body, placeholder_text="e.g. client account, posts reels", height=34)
        self.notes_entry.pack(fill="x", padx=24, pady=(4, 0))

        _label(body, "Badge colour", **pad)
        color_row = ctk.CTkFrame(body, fg_color="transparent")
        color_row.pack(fill="x", padx=24, pady=(6, 0))
        self.color_preview = ctk.CTkButton(color_row, text="", width=34, height=34, corner_radius=8,
                                           fg_color=self.selected_color, hover=False, command=self._pick_color)
        self.color_preview.pack(side="left")
        for sw in SWATCHES:
            ctk.CTkButton(color_row, text="", width=24, height=24, corner_radius=12, fg_color=sw, hover=False,
                          command=lambda c=sw: self._set_color(c)).pack(side="left", padx=(8, 0))

        self.message = ctk.CTkLabel(body, text="", anchor="w", text_color=theme.AMBER, wraplength=410, justify="left")
        self.message.pack(fill="x", padx=24, pady=(12, 0))

        if existing_profile:
            self.name_entry.insert(0, existing_profile.name)
            self.url_entry.insert(0, existing_profile.start_url)
            self.notes_entry.insert(0, existing_profile.notes)
        else:
            self.url_entry.insert(0, self._last_preset_url)

        _buttons(self.footer, self._cancel, self._submit)
        _enter_chain([self.name_entry, self.url_entry, self.notes_entry], self._submit)
        self.bind("<Control-Return>", lambda _e: self._submit())

    def _after_activate(self):
        self.name_entry.focus_set()

    def _set_color(self, color):
        self.selected_color = color
        self.color_preview.configure(fg_color=color)

    def _on_platform_change(self, platform_name):
        preset = PLATFORM_PRESETS.get(platform_name, PLATFORM_PRESETS["Custom"])
        current = self.url_entry.get().strip()
        if current in ("", "https://", self._last_preset_url):  # never clobber a URL you typed yourself
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, preset["url"])
        self._last_preset_url = preset["url"]
        self._set_color(preset["color"])
        logger.debug("Platform changed to %s", platform_name)

    def _pick_color(self):
        with self.native():
            result = cc.askcolor(title="Choose badge colour", initialcolor=self.selected_color, parent=self)
        if result and result[1]:
            self._set_color(result[1])

    def _submit(self):
        name = self.name_entry.get().strip()
        if not name:
            self.name_entry.configure(border_color=theme.CORAL)
            self.message.configure(text="Please enter a session name.", text_color=theme.CORAL)
            self.name_entry.focus_set()
            logger.warning("Save rejected: session name was empty.")
            return
        exclude = self.existing.id if self.existing else None
        if self.store.name_exists(name, exclude) and self._dup_warned_for != name.casefold():
            self._dup_warned_for = name.casefold()
            self.message.configure(
                text=f"A session named '{name}' already exists. Press Save again to create it anyway "
                     f"(or change the name so you can tell them apart).", text_color=theme.AMBER)
            logger.warning("Duplicate session name '%s' - waiting for confirmation.", name)
            return
        data = {"name": name, "platform": self.platform_var.get(), "start_url": _normalise_url(self.url_entry.get()),
                "color": self.selected_color, "notes": self.notes_entry.get().strip(),
                "browser_id": self._browser_labels.get(self.browser_var.get(), "")}
        logger.info("Dialog save: name=%r platform=%s browser_id=%r url=%s notes=%d chars", data["name"],
                    data["platform"], data["browser_id"], data["start_url"], len(data["notes"]))
        self.on_submit(data, self.existing)
        self.destroy()


# ====================================================================== settings
class SettingsDialog(_BaseDialog):
    """Customisation: browsers, warnings, refresh, right-click behaviour, what is shown or hidden, folders."""
    RC_LABELS = {"smart": "Smart: right-click pastes (menu if text is selected)",
                 "menu": "Always show the menu on right-click"}

    def __init__(self, master, settings, browsers, on_save, on_manage, folders):
        super().__init__(master, "Settings", "600x780", scroll=True)
        body = self.body
        self.settings = settings
        self.browsers = browsers
        self.on_save = on_save

        _label(body, "Default browser (used by sessions that do not pick their own)", padx=24, pady=(14, 0))
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", padx=24, pady=(4, 0))
        names = {b.name: b.id for b in browsers.items} or {"(none yet)": ""}
        self._browser_ids = names
        default = browsers.default()
        self.default_var = ctk.StringVar(value=default.name if default else next(iter(names)))
        ctk.CTkOptionMenu(row, values=list(names), variable=self.default_var, height=34, fg_color=theme.TEAL,
                          button_color=theme.BLUE).pack(side="left", fill="x", expand=True)
        ctk.CTkButton(row, text="Manage browsers...", width=150, height=34, fg_color=theme.ACCENT,
                      command=lambda: (self.destroy(), on_manage())).pack(side="left", padx=(8, 0))
        ctk.CTkLabel(body, text="Add any browser there: Brave, Chrome, Edge, Firefox, Tor Browser, LibreWolf ...",
                     anchor="w", text_color=theme.TEXT_DIM).pack(fill="x", padx=24, pady=(2, 0))

        _label(body, "Show or hide", padx=24, pady=(18, 0))
        self.log_var = ctk.BooleanVar(value=bool(settings.get("log_visible")))
        self.hints_var = ctk.BooleanVar(value=bool(settings.get("hints_visible")))
        self.stats_var = ctk.BooleanVar(value=bool(settings.get("banner_stats_visible")))
        for text, var in (("Activity log panel", self.log_var), ("Keyboard-shortcut hint bar", self.hints_var),
                          ("Running / sessions / memory summary in the header", self.stats_var)):
            ctk.CTkSwitch(body, text=text, variable=var, progress_color=theme.GREEN).pack(anchor="w", padx=24,
                                                                                           pady=(6, 0))

        _label(body, "Warn when more than this many sessions are open", padx=24, pady=(18, 0))
        self.max_entry = ctk.CTkEntry(body, width=90, height=34)
        self.max_entry.pack(anchor="w", padx=24, pady=(4, 0))
        self.max_entry.insert(0, str(settings.get("warn_max_sessions")))

        _label(body, "Auto-refresh status every N seconds  (0 = off, recommended)", padx=24, pady=(18, 0))
        self.refresh_entry = ctk.CTkEntry(body, width=90, height=34)
        self.refresh_entry.pack(anchor="w", padx=24, pady=(4, 0))
        self.refresh_entry.insert(0, str(settings.get("auto_refresh_seconds")))
        ctk.CTkLabel(body, text="Status also refreshes when you return to this window, after every action, "
                                "and with F5.", anchor="w", text_color=theme.TEXT_DIM, wraplength=520,
                     justify="left").pack(fill="x", padx=24, pady=(2, 0))

        _label(body, "Right-click in text fields", padx=24, pady=(18, 0))
        self.rc_var = ctk.StringVar(value=self.RC_LABELS.get(settings.get("right_click_mode"), self.RC_LABELS["smart"]))
        ctk.CTkOptionMenu(body, values=list(self.RC_LABELS.values()), variable=self.rc_var, height=34,
                          fg_color=theme.TEAL, button_color=theme.BLUE).pack(fill="x", padx=24, pady=(4, 0))

        _label(body, "Locations (click Open to see the folder)", padx=24, pady=(18, 0))
        for label, path in folders:
            line = ctk.CTkFrame(body, fg_color=theme.BG_CARD, corner_radius=8)
            line.pack(fill="x", padx=24, pady=(5, 0))
            ctk.CTkLabel(line, text=label, anchor="w", font=ctk.CTkFont(size=12, weight="bold")).pack(
                anchor="w", padx=10, pady=(6, 0))
            ctk.CTkLabel(line, text=str(path), anchor="w", text_color=theme.TEXT_DIM, wraplength=430,
                         justify="left", font=ctk.CTkFont(size=11)).pack(side="left", padx=10, pady=(0, 6))
            ctk.CTkButton(line, text="Open", width=60, height=26, fg_color=theme.BLUE,
                          command=lambda p=path: winutil.open_folder(p)).pack(side="right", padx=8, pady=(0, 6))

        self.message = ctk.CTkLabel(body, text="", anchor="w", text_color=theme.CORAL)
        self.message.pack(fill="x", padx=24, pady=(10, 0))
        _buttons(self.footer, self._cancel, self._submit)
        _enter_chain([self.max_entry, self.refresh_entry], self._submit)
        self.bind("<Control-Return>", lambda _e: self._submit())

    def _after_activate(self):
        self.max_entry.focus_set()

    def _submit(self):
        try:
            max_sessions = max(1, int(self.max_entry.get().strip()))
            refresh = max(0, int(self.refresh_entry.get().strip()))
        except ValueError:
            self.message.configure(text="The two number fields must contain whole numbers.")
            logger.warning("Settings rejected: non-numeric value.")
            return
        values = {
            "warn_max_sessions": max_sessions, "auto_refresh_seconds": refresh,
            "right_click_mode": next((k for k, v in self.RC_LABELS.items() if v == self.rc_var.get()), "smart"),
            "default_browser_id": self._browser_ids.get(self.default_var.get(), ""),
            "log_visible": bool(self.log_var.get()), "hints_visible": bool(self.hints_var.get()),
            "banner_stats_visible": bool(self.stats_var.get()),
        }
        logger.info("Settings dialog saved.")
        self.on_save(values)
        self.destroy()


# ====================================================================== browsers
class BrowserEditDialog(_BaseDialog):
    """Add or edit one browser. The engine decides how sessions are isolated."""

    def __init__(self, master, browsers, on_done, existing=None, prefill=None):
        super().__init__(master, "Edit browser" if existing else "Add browser", "560x600", scroll=True)
        body = self.body
        self.browsers = browsers
        self.on_done = on_done
        self.existing = existing
        data = prefill or (existing.to_dict() if existing else {})
        self._engine_by_label = {v: k for k, v in ENGINE_LABELS.items()}

        _label(body, "Name (shown in the lists)", padx=24, pady=(20, 0))
        self.name_entry = ctk.CTkEntry(body, height=34, placeholder_text="e.g. Brave, Firefox, Tor Browser")
        self.name_entry.pack(fill="x", padx=24, pady=(4, 0))

        _label(body, "Program file (.exe)", padx=24, pady=(12, 0))
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", padx=24, pady=(4, 0))
        self.path_entry = ctk.CTkEntry(row, height=34)
        self.path_entry.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(row, text="Browse", width=84, height=34, fg_color=theme.BLUE,
                      command=self._browse).pack(side="left", padx=(8, 0))

        _label(body, "Type (how sessions are isolated)", padx=24, pady=(12, 0))
        self.engine_var = ctk.StringVar(value=ENGINE_LABELS.get(data.get("engine", "chromium")))
        ctk.CTkOptionMenu(body, values=list(ENGINE_LABELS.values()), variable=self.engine_var, height=34,
                          fg_color=theme.ACCENT, button_color=theme.BLUE,
                          command=lambda _v: self._on_engine_change()).pack(fill="x", padx=24, pady=(4, 0))

        self.args_label = ctk.CTkLabel(body, text="", anchor="w", font=ctk.CTkFont(size=12, weight="bold"),
                                       text_color=theme.TEXT_MUTED)
        self.args_label.pack(fill="x", padx=24, pady=(12, 0))
        self.args_entry = ctk.CTkEntry(body, height=34)
        self.args_entry.pack(fill="x", padx=24, pady=(4, 0))

        self.tor_var = ctk.BooleanVar(value=bool(data.get("own_tor", True)))
        self.tor_check = ctk.CTkCheckBox(
            body, text="Give every session its own Tor connection (recommended: lets several Tor sessions\n"
                       "run at once; uses the tor.exe inside the Tor Browser folder)",
            variable=self.tor_var, fg_color=theme.GREEN)
        self.tor_note = ctk.CTkLabel(
            self, anchor="w", justify="left", wraplength=500, text_color=theme.TEXT_DIM,
            text="Note: Tor Browser is designed to forget cookies and history when it closes, so logins in Tor "
                 "sessions do not persist. The Tor Project also advises against running many Tor Browsers at once.")

        self.message = ctk.CTkLabel(body, text="", anchor="w", text_color=theme.CORAL, wraplength=500, justify="left")
        self.message.pack(fill="x", padx=24, pady=(10, 0), side="bottom")
        _buttons(self.footer, self._cancel, self._submit)

        self.name_entry.insert(0, data.get("name", ""))
        self.path_entry.insert(0, data.get("path", ""))
        self.args_entry.insert(0, data.get("args", ""))
        self._on_engine_change()
        _enter_chain([self.name_entry, self.path_entry, self.args_entry], self._submit)
        self.bind("<Control-Return>", lambda _e: self._submit())

    def _after_activate(self):
        self.name_entry.focus_set()

    def _engine(self):
        return self._engine_by_label.get(self.engine_var.get(), "chromium")

    def _on_engine_change(self):
        engine = self._engine()
        if engine == "custom":
            self.args_label.configure(text="Command-line arguments  (use {profile_dir} and {url})")
            if not self.args_entry.get().strip():
                self.args_entry.insert(0, CUSTOM_TEMPLATE)
        else:
            self.args_label.configure(text="Extra arguments (optional)")
        if engine == "tor":
            self.tor_check.pack(anchor="w", padx=24, pady=(14, 0))
            self.tor_note.pack(fill="x", padx=24, pady=(6, 0))
        else:
            self.tor_check.pack_forget()
            self.tor_note.pack_forget()

    def _browse(self):
        with self.native():
            path = fd.askopenfilename(title="Select the browser program", parent=self,
                                      filetypes=[("Program", "*.exe"), ("All files", "*.*")])
        if not path:
            return
        self.path_entry.delete(0, "end")
        self.path_entry.insert(0, path)
        engine = detect_engine(path)
        self.engine_var.set(ENGINE_LABELS[engine])
        if not self.name_entry.get().strip():
            self.name_entry.insert(0, friendly_name(path, engine))
        self._on_engine_change()
        logger.info("Browser picked: %s -> detected engine %s", path, engine)

    def _submit(self):
        name, path, engine = self.name_entry.get().strip(), self.path_entry.get().strip(), self._engine()
        args = self.args_entry.get().strip()
        problem = None
        if not name:
            problem = "Please enter a name."
        elif self.browsers.name_taken(name, self.existing.id if self.existing else None):
            problem = f"A browser named '{name}' already exists."
        elif not path or not Path(path).is_file():
            problem = "The program file was not found. Use Browse to select the .exe."
        elif engine == "custom" and "{profile_dir}" not in args:
            problem = "For a custom browser the arguments must contain {profile_dir}, otherwise sessions cannot be kept apart."
        if problem:
            self.message.configure(text=problem)
            logger.warning("Browser save rejected: %s", problem)
            return
        if self.existing:
            self.browsers.update(self.existing.id, name=name, path=path, engine=engine, args=args,
                                 own_tor=bool(self.tor_var.get()))
        else:
            self.browsers.add(name, path, engine, args, bool(self.tor_var.get()))
        self.on_done()
        self.destroy()


class BrowsersDialog(_BaseDialog):
    """List of browsers: add, edit, remove, choose the default, or search the PC."""

    def __init__(self, master, browsers, on_change):
        super().__init__(master, "Browsers", "760x560")
        self.browsers = browsers
        self.on_change = on_change
        self._searching = False

        ctk.CTkLabel(self, text="Browsers SessionForge can use", font=ctk.CTkFont(size=16, weight="bold"),
                     anchor="w").pack(fill="x", padx=24, pady=(18, 0))
        ctk.CTkLabel(self, text="Each session can use any of these. Pick the browser when you create or edit a session.",
                     anchor="w", text_color=theme.TEXT_MUTED).pack(fill="x", padx=24)
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=24, pady=(12, 0))
        self.find_btn = ctk.CTkButton(bar, text="Find installed browsers", fg_color=theme.CYAN, text_color="#00141C",
                                      command=self._find)
        self.find_btn.pack(side="left")
        ctk.CTkButton(bar, text="+ Add manually", fg_color=theme.ACCENT,
                      command=lambda: BrowserEditDialog(self, browsers, self._changed)).pack(side="left", padx=(8, 0))
        self.list_frame = ctk.CTkScrollableFrame(self, fg_color=theme.BG, height=300)
        self.list_frame.pack(fill="both", expand=True, padx=24, pady=(12, 0))
        self.message = ctk.CTkLabel(self, text="", anchor="w", text_color=theme.AMBER, wraplength=700, justify="left")
        self.message.pack(fill="x", padx=24, pady=(8, 0))
        ctk.CTkButton(self, text="Close  (Esc)", fg_color="#33466D", hover_color="#425A8A",
                      command=self._cancel).pack(pady=14)
        self._render()

    def _render(self):
        for w in self.list_frame.winfo_children():
            w.destroy()
        if not self.browsers.items:
            ctk.CTkLabel(self.list_frame, text="No browser yet. Press 'Find installed browsers' or add one manually.",
                         text_color=theme.TEXT_MUTED).pack(pady=30)
            return
        for b in self.browsers.items:
            row = ctk.CTkFrame(self.list_frame, fg_color=theme.BG_CARD, corner_radius=8)
            row.pack(fill="x", pady=4, padx=2)
            star = "\u2605 " if b.id == self.browsers.default_id else ""
            ctk.CTkLabel(row, text=f"{star}{b.name}", font=ctk.CTkFont(size=13, weight="bold"), anchor="w",
                         text_color=theme.AMBER if star else theme.TEXT).pack(anchor="w", padx=12, pady=(8, 0))
            ctk.CTkLabel(row, text=f"{ENGINE_LABELS.get(b.engine, b.engine).split(' (')[0]}  \u00B7  {b.path}",
                         anchor="w", text_color=theme.TEXT_DIM, font=ctk.CTkFont(size=11)).pack(anchor="w", padx=12)
            btns = ctk.CTkFrame(row, fg_color="transparent")
            btns.pack(anchor="w", padx=10, pady=(4, 8))
            if b.id != self.browsers.default_id:
                ctk.CTkButton(btns, text="Set default", width=90, height=26, fg_color=theme.GREEN,
                              command=lambda i=b.id: self._set_default(i)).pack(side="left")
            ctk.CTkButton(btns, text="Edit", width=60, height=26, fg_color=theme.AMBER, text_color="#241800",
                          command=lambda x=b: BrowserEditDialog(self, self.browsers, self._changed, existing=x)
                          ).pack(side="left", padx=(6, 0))
            ctk.CTkButton(btns, text="Remove", width=70, height=26, fg_color=theme.ROSE,
                          command=lambda i=b.id: self._remove(i)).pack(side="left", padx=(6, 0))

    def _changed(self):
        self._render()
        self.on_change()

    def _set_default(self, browser_id):
        self.browsers.set_default(browser_id)
        self._changed()

    def _remove(self, browser_id):
        self.browsers.remove(browser_id)
        self.message.configure(text="Sessions that used the removed browser will use the default browser.")
        self._changed()

    def _find(self):
        if self._searching:
            return
        self._searching = True
        self.find_btn.configure(text="Searching...", state="disabled")
        self.message.configure(text="Searching Apps/Tools folders and Program Files ... this can take a few seconds.")
        known = {b.path for b in self.browsers.items}
        result = {}

        def work():
            try:
                result["found"] = find_installed(known)
            except Exception:
                logger.exception("Browser search failed")
                result["found"] = []

        threading.Thread(target=work, daemon=True, name="find-browsers").start()
        self.after(300, lambda: self._poll_find(result))

    def _poll_find(self, result):
        if "found" not in result:
            self.after(300, lambda: self._poll_find(result))
            return
        self._searching = False
        self.find_btn.configure(text="Find installed browsers", state="normal")
        added = []
        for item in result["found"]:
            name, n = item["name"], 2
            while self.browsers.name_taken(name):
                name, n = f"{item['name']} ({n})", n + 1
            self.browsers.add(name, item["path"], item["engine"])
            added.append(name)
        self.message.configure(
            text=(f"Added {len(added)}: {', '.join(added)}. Remove any you do not want." if added
                  else "No new browsers found. Use '+ Add manually' for a portable browser in another folder."))
        self._changed()


# ====================================================================== delete
class DeleteDialog(_BaseDialog):
    """One dialog, three clear choices."""

    def __init__(self, master, names, on_choice):
        super().__init__(master, "Delete session(s)", "520x250")
        self.on_choice = on_choice
        shown = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
        ctk.CTkLabel(self, text=f"Delete: {shown}", font=ctk.CTkFont(size=14, weight="bold"),
                     wraplength=470, justify="left", anchor="w").pack(fill="x", padx=24, pady=(22, 4))
        ctk.CTkLabel(self, text="Keeping the login data lets you re-add the session later without logging "
                                "in again. Erasing it is permanent.", wraplength=470, justify="left",
                     anchor="w", text_color=theme.TEXT_MUTED).pack(fill="x", padx=24)
        col = ctk.CTkFrame(self, fg_color="transparent")
        col.pack(fill="x", padx=24, pady=18)
        ctk.CTkButton(col, text="Remove from list, KEEP login data", fg_color=theme.BLUE,
                      command=lambda: self._choose("keep")).pack(fill="x", pady=3)
        ctk.CTkButton(col, text="Delete everything, ERASE login data", fg_color=theme.CORAL,
                      hover_color="#FF7A77", command=lambda: self._choose("erase")).pack(fill="x", pady=3)
        ctk.CTkButton(col, text="Cancel  (Esc)", fg_color="#33466D", hover_color="#425A8A",
                      command=self._cancel).pack(fill="x", pady=3)

    def _choose(self, choice):
        logger.info("Delete dialog choice: %s", choice)
        self.on_choice(choice)
        self.destroy()
