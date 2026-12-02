"""
tooltip.py
-----------
Hover explanations. Point at a button/icon for about half a second and a small
note appears. Cheap: only two bindings per widget; the popup is created lazily.
"""

import tkinter as tk

from app.ui import theme

DELAY_MS = 450


class Tooltip:
    def __init__(self, widget, text, delay=DELAY_MS):
        self.widget, self.text, self.delay = widget, text, delay
        self._after = None
        self._tip = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _event=None):
        self._cancel()
        self._after = self.widget.after(self.delay, self._show)

    def _cancel(self):
        if self._after:
            try:
                self.widget.after_cancel(self._after)
            except Exception:
                pass
            self._after = None

    def _show(self):
        self._after = None
        if self._tip or not self.text:
            return
        try:
            x = self.widget.winfo_rootx() + 12
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 8
            tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            tip.attributes("-topmost", True)
            tk.Label(tip, text=self.text, justify="left", wraplength=300, bg="#0F1B33", fg=theme.TEXT,
                     font=(theme.FONT, 9), padx=10, pady=7, bd=0, highlightthickness=1,
                     highlightbackground=theme.ACCENT).pack()
            tip.update_idletasks()
            # keep the tip on screen
            sw, sh = tip.winfo_screenwidth(), tip.winfo_screenheight()
            x = min(x, sw - tip.winfo_reqwidth() - 8)
            if y + tip.winfo_reqheight() > sh - 40:
                y = self.widget.winfo_rooty() - tip.winfo_reqheight() - 8
            tip.wm_geometry(f"+{max(x, 0)}+{max(y, 0)}")
            self._tip = tip
        except Exception:
            self._tip = None

    def _hide(self, _event=None):
        self._cancel()
        if self._tip:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None


def tip(widget, text):
    """Attach a tooltip and return the widget (handy inline)."""
    Tooltip(widget, text)
    return widget
