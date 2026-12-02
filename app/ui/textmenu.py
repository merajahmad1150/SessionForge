"""
textmenu.py
------------
App-wide text editing behaviour for EVERY text field (Entry and Text widgets,
including the ones inside CustomTkinter widgets and dialogs):

  * Right-click  (mode "smart"):
        - nothing selected + clipboard has text -> pastes right there at the
          click position, WITHOUT overwriting existing text
        - text selected -> small menu (Cut / Copy / Paste-replaces-selection / Select all)
  * Right-click  (mode "menu"): always the menu.
  * Ctrl+C / Ctrl+X / Ctrl+V / Ctrl+A work even with an Urdu/Arabic/Hindi
    keyboard layout active (matched by physical key code, not by letter).
  * Paste always inserts at the cursor; it only replaces text if you selected it.

Installed once with install(root, get_mode) via bind_class, so dialogs created
later are covered automatically.
"""

import logging
import sys
import tkinter as tk

from app.ui import theme

logger = logging.getLogger("ui.textmenu")

_KEYCODE_ACTIONS = {65: "select_all", 67: "copy", 86: "paste", 88: "cut"}  # Windows virtual-key codes
_get_mode = lambda: "smart"


def _is_text(w):
    return isinstance(w, (tk.Entry, tk.Text))


def _editable(w):
    try:
        return str(w.cget("state")) == "normal"
    except tk.TclError:
        return False


def _has_selection(w):
    try:
        if isinstance(w, tk.Entry):
            return bool(w.selection_present())
        return bool(w.tag_ranges("sel"))
    except tk.TclError:
        return False


def _selected_text(w):
    try:
        if isinstance(w, tk.Entry):
            return w.selection_get()
        return w.get("sel.first", "sel.last")
    except tk.TclError:
        return ""


def _clipboard(w):
    try:
        return w.clipboard_get()
    except tk.TclError:
        return ""


def do_copy(w):
    text = _selected_text(w)
    if text:
        w.clipboard_clear()
        w.clipboard_append(text)
        logger.debug("copy: %d chars from %s", len(text), w.winfo_class())
    return "break"


def do_cut(w):
    if not _editable(w):
        return do_copy(w)
    text = _selected_text(w)
    if text:
        w.clipboard_clear()
        w.clipboard_append(text)
        if isinstance(w, tk.Entry):
            w.delete("sel.first", "sel.last")
        else:
            w.delete("sel.first", "sel.last")
        logger.debug("cut: %d chars from %s", len(text), w.winfo_class())
    return "break"


def do_paste(w):
    """Insert clipboard at the cursor. Replace text ONLY if it is selected."""
    if not _editable(w):
        return "break"
    text = _clipboard(w)
    if not text:
        return "break"
    if isinstance(w, tk.Entry):
        text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
        if _has_selection(w):
            start = w.index("sel.first")
            w.delete("sel.first", "sel.last")
            w.icursor(start)
        w.insert(w.index("insert"), text)
    else:
        if _has_selection(w):
            w.delete("sel.first", "sel.last")
        w.insert("insert", text)
    logger.debug("paste: %d chars into %s", len(text), w.winfo_class())
    return "break"


def do_select_all(w):
    try:
        if isinstance(w, tk.Entry):
            w.select_range(0, "end")
            w.icursor("end")
        else:
            w.tag_add("sel", "1.0", "end-1c")
            w.mark_set("insert", "end-1c")
    except tk.TclError:
        pass
    return "break"


def _place_cursor(w, event):
    try:
        if isinstance(w, tk.Entry):
            w.icursor(w.index(f"@{event.x}"))
        else:
            w.mark_set("insert", f"@{event.x},{event.y}")
    except tk.TclError:
        pass


def _show_menu(w, event):
    menu = tk.Menu(w, tearoff=0, bg=theme.BG_PANEL, fg=theme.TEXT, activebackground=theme.ACCENT,
                   activeforeground="#FFFFFF", bd=0, relief="flat")
    editable, has_sel, has_clip = _editable(w), _has_selection(w), bool(_clipboard(w))
    menu.add_command(label="Cut          Ctrl+X", command=lambda: do_cut(w),
                     state="normal" if editable and has_sel else "disabled")
    menu.add_command(label="Copy        Ctrl+C", command=lambda: do_copy(w),
                     state="normal" if has_sel else "disabled")
    menu.add_command(label="Paste       Ctrl+V", command=lambda: do_paste(w),
                     state="normal" if editable and has_clip else "disabled")
    menu.add_separator()
    menu.add_command(label="Select all   Ctrl+A", command=lambda: do_select_all(w))
    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        menu.grab_release()


def _on_right_click(event):
    w = event.widget
    if not _is_text(w):
        return None
    try:
        w.focus_set()
    except tk.TclError:
        pass
    if _get_mode() == "smart" and _editable(w) and not _has_selection(w) and _clipboard(w):
        _place_cursor(w, event)
        return do_paste(w)
    _show_menu(w, event)
    return "break"


def _on_ctrl_key(event):
    """Layout-independent Ctrl+C/V/X/A (Windows virtual-key codes)."""
    if sys.platform != "win32":
        return None
    action = _KEYCODE_ACTIONS.get(event.keycode)
    if not action:
        return None
    return {"copy": do_copy, "cut": do_cut, "paste": do_paste, "select_all": do_select_all}[action](event.widget)


def install(root, get_mode=None):
    """Bind the behaviour on the Entry and Text widget classes, app-wide."""
    global _get_mode
    if get_mode:
        _get_mode = get_mode
    for cls in ("Entry", "Text"):
        root.bind_class(cls, "<Button-3>", _on_right_click)
        root.bind_class(cls, "<<Paste>>", lambda e: do_paste(e.widget))
        root.bind_class(cls, "<<Cut>>", lambda e: do_cut(e.widget))
        root.bind_class(cls, "<Control-KeyPress>", _on_ctrl_key)
        root.bind_class(cls, "<Control-a>", lambda e: do_select_all(e.widget))
        root.bind_class(cls, "<Control-A>", lambda e: do_select_all(e.widget))
    logger.info("Text-field behaviour installed (right-click paste/menu, layout-independent Ctrl+C/V/X/A).")
