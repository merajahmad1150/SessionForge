"""
theme.py
---------
Colours, gradient helpers and a lightweight flat button.

Performance note: the session cards are built from plain tk widgets (not
CustomTkinter's canvas-drawn widgets). CTk widgets are pretty but each one
redraws itself on a canvas; with 9+ cards that made the old version lag.
Gradients here are tiny cached images stretched with PhotoImage.zoom()
(done in C), so they cost almost nothing.
"""

import sys
import tkinter as tk
from pathlib import Path

BG = "#0B1220"
BG_PANEL = "#111A2E"
BG_CARD = "#16223B"
BG_CARD_HOVER = "#1D2C4B"
BG_INPUT = "#0D1526"
BORDER = "#26365A"
TEXT = "#EAF2FF"
TEXT_MUTED = "#8FA3C7"
TEXT_DIM = "#5B6F96"

ACCENT = "#0EA5E9"      # sky blue (selection, primary buttons)
BLUE = "#2F80ED"
CYAN = "#06B6D4"
TEAL = "#14B8A6"
GREEN = "#2BB673"
AMBER = "#F59E0B"
CORAL = "#F25F5C"
ROSE = "#F43F5E"
PINK = ROSE             # old name kept for compatibility

BANNER_STOPS = [ACCENT, TEAL, GREEN, AMBER]   # sky -> teal -> green -> amber (no purple)
TOOLBAR_BUTTON_FONT = ("Segoe UI", 10, "bold")
BUTTON_NEUTRAL = "#233253"
DISABLED_BG = "#1B2744"

FONT = "Segoe UI"
FONT_EMOJI = "Segoe UI Emoji"
FONT_MONO = "Consolas"


def hex_to_rgb(color):
    color = color.lstrip("#")
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def rgb_to_hex(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in rgb)


def mix(c1, c2, t):
    a, b = hex_to_rgb(c1), hex_to_rgb(c2)
    return rgb_to_hex([a[i] + (b[i] - a[i]) * t for i in range(3)])


def lighten(color, amount=0.25):
    return mix(color, "#FFFFFF", amount)


def darken(color, amount=0.25):
    return mix(color, "#000000", amount)


def gradient_colors(stops, n):
    """n colours evenly spread across the given gradient stops."""
    if n <= 1:
        return [stops[0]]
    segs = len(stops) - 1
    out = []
    for i in range(n):
        pos = i / (n - 1) * segs
        idx = min(int(pos), segs - 1)
        out.append(mix(stops[idx], stops[idx + 1], pos - idx))
    return out


_gradient_cache = {}


def gradient_image(master, stops, src_w=160, zoom_x=4, height=6):
    """A horizontal gradient image (cached). Built 1px tall then zoomed in C."""
    key = (tuple(stops), src_w, zoom_x, height)
    img = _gradient_cache.get(key)
    if img is None:
        base = tk.PhotoImage(master=master, width=src_w, height=1)
        base.put("{" + " ".join(gradient_colors(list(stops), src_w)) + "}", to=(0, 0))
        img = base.zoom(zoom_x, height)
        _gradient_cache[key] = img
    return img


class FlatButton(tk.Label):
    """Cheap flat button with hover colour, enable/disable and release-to-click."""

    DISABLED_BG = "#1B2744"

    def __init__(self, master, text, command, bg, fg="#FFFFFF", hover=None,
                 font=None, padx=12, pady=5, **kw):
        super().__init__(master, text=text, bg=bg, fg=fg, font=font or (FONT, 10, "bold"),
                         padx=padx, pady=pady, cursor="hand2", **kw)
        self._command = command
        self._bg = bg
        self._fg = fg
        self._hover = hover or lighten(bg, 0.18)
        self._enabled = True
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_release)

    def _on_enter(self, _e):
        if self._enabled:
            self.configure(bg=self._hover)

    def _on_leave(self, _e):
        self.configure(bg=self._bg if self._enabled else self.DISABLED_BG)

    def _on_release(self, event):
        if self._enabled and 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height():
            self._command()

    def set_enabled(self, enabled):
        if enabled == self._enabled:
            return
        self._enabled = enabled
        self.configure(bg=self._bg if enabled else self.DISABLED_BG,
                       fg=self._fg if enabled else TEXT_DIM,
                       cursor="hand2" if enabled else "arrow")

    def set_text(self, text):
        if self.cget("text") != text:
            self.configure(text=text)


ASSETS_DIR = Path(__file__).resolve().parent.parent.parent / "assets"


def apply_window_icon(window):
    """Logo in the title bar and taskbar (ICO on Windows, PNG elsewhere). Safe to call twice."""
    try:
        if sys.platform == "win32":
            window.iconbitmap(str(ASSETS_DIR / "logo.ico"))
        else:
            img = tk.PhotoImage(file=str(ASSETS_DIR / "logo_64.png"))
            window.iconphoto(True, img)
            window._sf_icon_ref = img  # keep a reference or Tk drops the image
    except Exception:
        pass
