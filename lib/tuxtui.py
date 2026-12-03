"""tuxtui — the small terminal UI kit behind tux-settings and tux-calc.

Pure Python 3 standard library, no curses: it draws in true colour straight from the tuxcraft
palette (~/.config/tuxcraft/colors.sh, written by tux-theme) and follows theme changes while it
runs. What is in here:

  Theme      the palette, reloaded when tux-theme rewrites it
  Canvas     a grid of cells to draw on (text, colours, bold/dim/...), wide characters handled
  Screen     sends only what changed since the last frame to the terminal
  read keys  keys, mouse (click, drag, wheel, hover) and paste from the terminal, parsed
  VT / Embedded
             a small terminal emulator: runs another TUI (wiremix, bluetui, wifitui, btop, ...)
             in a pseudo-terminal and draws its screen inside a rectangle of ours, so it looks
             like part of the app; keys and mouse go through to it
  App        the event loop: input, child programs, timers, resize, redraw (at most ~60 fps)

Installed at /usr/share/tuxcraft/lib/tuxtui.py; the tools find it there, or next to them in a
checkout (../lib).
"""
import base64
import codecs
import errno
import fcntl
import os
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import termios
import time
import tty
import unicodedata
from functools import lru_cache

# --------------------------------------------------------------------------- colours

DEFAULT_PALETTE = {   # Everforest, for a system without tux-theme's colors.sh
    "bg": "#2d353b", "bg_dark": "#232a2e", "bg_alt": "#343f44", "bg_hl": "#475258",
    "fg": "#d3c6aa", "fg_dim": "#9da9a0", "muted": "#7a8478", "accent": "#a7c080",
    "accent_fg": "#2d353b", "red": "#e67e80", "orange": "#e69875", "yellow": "#dbbc7f",
    "green": "#a7c080", "cyan": "#83c092", "blue": "#7fbbb3", "magenta": "#d699b6",
}


def hex2rgb(h):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def mix(a, b, t):
    """Blend colour a towards b by t (0..1)."""
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def luminance(c):
    return (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255


def parse_palette(text):
    return {k: v for k, v in re.findall(r"\b(\w+)=[\"']?(#[0-9a-fA-F]{6})\b", text)}


class Theme:
    """The tuxcraft palette as RGB tuples: theme.bg, theme.accent, ... Reloads itself."""

    def __init__(self, path=None):
        self.path = path or os.path.expanduser("~/.config/tuxcraft/colors.sh")
        self.mtime = None
        self.load()

    def load(self):
        pal = dict(DEFAULT_PALETTE)
        try:
            with open(self.path) as f:
                pal.update(parse_palette(f.read()))
            self.mtime = os.stat(self.path).st_mtime
        except OSError:
            pass
        for k, v in pal.items():
            setattr(self, k, hex2rgb(v))
        self.hex = pal
        self.light = luminance(self.bg) > 0.5
        # A few derived shades: a selection that is visible on every palette, a soft card.
        self.sel = self.bg_hl
        self.card = mix(self.bg, self.fg, 0.045)
        self.border = mix(self.bg, self.fg, 0.22)

    def changed(self):
        try:
            m = os.stat(self.path).st_mtime
        except OSError:
            return False
        if m != self.mtime:
            self.load()
            return True
        return False


# --------------------------------------------------------------------------- text width

@lru_cache(maxsize=8192)
def cwidth(ch):
    o = ord(ch[0])
    if 0x20 <= o < 0x300:
        return 1
    if o < 0x20 or 0x7F <= o < 0xA0:
        return 0
    if 0xFE00 <= o <= 0xFE0F or o in (0x200B, 0x200C, 0x200D, 0x2060):
        return 0
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def swidth(s):
    return sum(cwidth(c) for c in s)


def clip(s, w, ell="…"):
    """s cut to w columns, with … when it had to be cut."""
    if w <= 0:
        return ""
    if swidth(s) <= w:
        return s
    out, used = [], 0
    for c in s:
        cw = cwidth(c)
        if used + cw > w - 1:
            break
        out.append(c)
        used += cw
    return "".join(out) + ell


def wrap(s, w):
    """Word-wrap s to lines of at most w columns."""
    if w <= 1:
        return [s]
    lines = []
    for para in s.split("\n"):
        line = ""
        for word in para.split(" "):
            cand = word if not line else line + " " + word
            if swidth(cand) <= w:
                line = cand
                continue
            if line:
                lines.append(line)
            while swidth(word) > w:
                lines.append(clip(word, w, ""))
                word = word[len(clip(word, w, "")):]
            line = word
        lines.append(line)
    return lines


# --------------------------------------------------------------------------- canvas

BOLD, DIM, ITALIC, UNDER, BLINK, REVERSE, HIDDEN, STRIKE = 1, 2, 4, 8, 16, 32, 64, 128
KEEP = -1          # "leave the background as it is" for Canvas.put
BLANK = (" ", None, None, 0)
WIDE = ""          # the cell to the right of a double-width character


class Canvas:
    """A grid of cells (char, fg, bg, attrs). Colours: None = the terminal's own, 0-255 = its
    palette, (r, g, b) = true colour. Drawing is clipped to the current clip rectangle."""

    def __init__(self, w, h):
        self.w, self.h = w, h
        self.rows = [[BLANK] * w for _ in range(h)]
        self.clips = [(0, 0, w, h)]

    # clip rectangle stack
    def push_clip(self, x, y, w, h):
        cx, cy, cw, ch = self.clips[-1]
        x0, y0 = max(x, cx), max(y, cy)
        x1, y1 = min(x + w, cx + cw), min(y + h, cy + ch)
        self.clips.append((x0, y0, max(0, x1 - x0), max(0, y1 - y0)))

    def pop_clip(self):
        if len(self.clips) > 1:
            self.clips.pop()

    def _set(self, row, x, cell):
        old = row[x]
        if old[0] == WIDE and x > 0 and row[x - 1][0] != WIDE:
            p = row[x - 1]
            row[x - 1] = (" ", p[1], p[2], p[3])
        if old[0] != WIDE and x + 1 < len(row) and row[x + 1][0] == WIDE and cell[0] != WIDE:
            n = row[x + 1]
            row[x + 1] = (" ", n[1], n[2], n[3])
        row[x] = cell

    def fill(self, x, y, w, h, bg=None, ch=" ", fg=None, attr=0):
        cx, cy, cw, chh = self.clips[-1]
        x0, y0 = max(x, cx), max(y, cy)
        x1, y1 = min(x + w, cx + cw), min(y + h, cy + chh)
        if x0 >= x1 or y0 >= y1:
            return
        cell = (ch, fg, bg, attr)
        for yy in range(y0, y1):
            row = self.rows[yy]
            if x0 > 0 and row[x0][0] == WIDE:
                p = row[x0 - 1]
                row[x0 - 1] = (" ", p[1], p[2], p[3])
            if x1 < self.w and row[x1][0] == WIDE:
                n = row[x1]
                row[x1] = (" ", n[1], n[2], n[3])
            row[x0:x1] = [cell] * (x1 - x0)

    def put(self, x, y, s, fg=None, bg=KEEP, attr=0):
        """Write s at x, y. Returns the column after it."""
        cx, cy, cw, chh = self.clips[-1]
        if not (cy <= y < cy + chh) or not s:
            return x + swidth(s)
        row = self.rows[y]
        right = cx + cw
        for c in s:
            w = cwidth(c)
            if w == 0:
                if c == "\t":
                    c, w = " ", 1
                elif cx <= x - 1 < right:   # combining mark: onto the previous character
                    p = row[x - 1]
                    if p[0] == WIDE and x - 2 >= 0:
                        p2 = row[x - 2]
                        row[x - 2] = (p2[0] + c, p2[1], p2[2], p2[3])
                    else:
                        row[x - 1] = (p[0] + c, p[1], p[2], p[3])
                    continue
                else:
                    continue
            if x >= right:
                break
            if x >= cx:
                b = row[x][2] if bg is KEEP else bg
                if w == 2:
                    if x + 1 < right:
                        self._set(row, x, (c, fg, b, attr))
                        self._set(row, x + 1, (WIDE, fg, b, attr))
                    else:
                        self._set(row, x, (" ", fg, b, attr))
                else:
                    self._set(row, x, (c, fg, b, attr))
            elif w == 2 and x + 1 == cx:
                b = row[cx][2] if bg is KEEP else bg
                self._set(row, cx, (" ", fg, b, attr))
            x += w
        return x

    def put_center(self, x, y, w, s, fg=None, bg=KEEP, attr=0):
        s = clip(s, w)
        return self.put(x + (w - swidth(s)) // 2, y, s, fg, bg, attr)

    def put_right(self, x, y, w, s, fg=None, bg=KEEP, attr=0):
        s = clip(s, w)
        return self.put(x + w - swidth(s), y, s, fg, bg, attr)

    def box(self, x, y, w, h, fg=None, bg=KEEP, title=None, title_fg=None, rounded=True, attr=0):
        if w < 2 or h < 2:
            return
        tl, tr, bl, br = ("╭", "╮", "╰", "╯") if rounded else ("┌", "┐", "└", "┘")
        self.put(x, y, tl + "─" * (w - 2) + tr, fg, bg, attr)
        for yy in range(y + 1, y + h - 1):
            self.put(x, yy, "│", fg, bg, attr)
            self.put(x + w - 1, yy, "│", fg, bg, attr)
        self.put(x, y + h - 1, bl + "─" * (w - 2) + br, fg, bg, attr)
        if title and w > 6:
            self.put(x + 2, y, " " + clip(title, w - 6) + " ", title_fg or fg, bg, BOLD)

    def hline(self, x, y, w, fg=None, ch="─", bg=KEEP):
        if w > 0:
            self.put(x, y, ch * w, fg, bg)

    def vline(self, x, y, h, fg=None, ch="│", bg=KEEP):
        for yy in range(y, y + h):
            self.put(x, yy, ch, fg, bg)

    def text(self):
        """The canvas as plain text (tests)."""
        return "\n".join("".join(c[0] for c in row) for row in self.rows)


# --------------------------------------------------------------------------- output

def _color(c, fg):
    if c is None:
        return "39" if fg else "49"
    if isinstance(c, tuple):
        return f"{38 if fg else 48};2;{c[0]};{c[1]};{c[2]}"
    if c < 8:
        return str((30 if fg else 40) + c)
    if c < 16:
        return str((90 if fg else 100) + c - 8)
    return f"{38 if fg else 48};5;{c}"


@lru_cache(maxsize=4096)
def sgr(fg, bg, attr):
    p = ["0"]
    if attr:
        if attr & BOLD: p.append("1")
        if attr & DIM: p.append("2")
        if attr & ITALIC: p.append("3")
        if attr & UNDER: p.append("4")
        if attr & BLINK: p.append("5")
        if attr & REVERSE: p.append("7")
        if attr & HIDDEN: p.append("8")
        if attr & STRIKE: p.append("9")
    p.append(_color(fg, True))
    p.append(_color(bg, False))
    return "\x1b[" + ";".join(p) + "m"


class Screen:
    """Puts a Canvas on the terminal, sending only the rows/cells that changed."""

    def __init__(self, fd):
        self.fd = fd
        self.front = None
        self.placed = ()        # the kitty images on screen now

    def invalidate(self):
        self.front = None
        self.placed = None

    def flush(self, cv, cursor=None, cursor_shape=None, images=()):
        out = ["\x1b[?2026h"]   # synchronized update: no tearing in terminals that know it
        if self.front is None or len(self.front) != cv.h or (cv.h and len(self.front[0]) != cv.w):
            out.append("\x1b[0m\x1b[H\x1b[2J")
            self.front = [[None] * cv.w for _ in range(cv.h)]
        last = None
        for y, row in enumerate(cv.rows):
            f = self.front[y]
            if row == f:
                continue
            x0 = 0
            while x0 < cv.w and row[x0] == f[x0]:
                x0 += 1
            x1 = cv.w - 1
            while x1 > x0 and row[x1] == f[x1]:
                x1 -= 1
            while x0 > 0 and row[x0][0] == WIDE:
                x0 -= 1
            if x1 + 1 < cv.w and row[x1 + 1][0] == WIDE:
                x1 += 1
            out.append(f"\x1b[{y + 1};{x0 + 1}H")
            for x in range(x0, x1 + 1):
                c = row[x]
                if c[0] == WIDE:
                    continue
                key = (c[1], c[2], c[3])
                if key != last:
                    out.append(sgr(*key))
                    last = key
                out.append(c[0])
            self.front[y] = list(row)
        out.append("\x1b[0m")
        images = tuple(images)
        if images != self.placed:
            # kitty graphics protocol: forget the old pictures, then load each PNG from its file
            # and put it at its cell, sized in cells (C=1: the cursor stays where it is).
            out.append("\x1b_Ga=d,d=A,q=2\x1b\\")
            for n, (path, x, y, cols, rows) in enumerate(images, 1):
                b = base64.b64encode(path.encode()).decode()
                out.append(f"\x1b[{y + 1};{x + 1}H\x1b_Ga=T,t=f,f=100,i={n},c={cols},r={rows},C=1,q=2;{b}\x1b\\")
            self.placed = images
        if cursor:
            if cursor_shape is not None:
                out.append(f"\x1b[{cursor_shape} q")
            out.append(f"\x1b[{cursor[1] + 1};{cursor[0] + 1}H\x1b[?25h")
        else:
            out.append("\x1b[?25l")
        out.append("\x1b[?2026l")
        write_all(self.fd, "".join(out).encode("utf-8", "replace"))


def write_all(fd, data):
    while data:
        try:
            n = os.write(fd, data)
            data = data[n:]
        except BlockingIOError:
            select.select([], [fd], [], 0.5)
        except InterruptedError:
            continue


# --------------------------------------------------------------------------- input

class Key:
    __slots__ = ("key", "raw")

    def __init__(self, key, raw):
        self.key, self.raw = key, raw

    def __repr__(self):
        return f"Key({self.key!r})"

    @property
    def char(self):
        """The printable character typed, or None."""
        k = self.key
        return k if len(k) == 1 and k.isprintable() else (" " if k == "space" else None)


class Mouse:
    __slots__ = ("kind", "button", "x", "y", "mods", "raw")
    # kind: press, release, drag, move, scroll; button: 1 left, 2 middle, 3 right,
    # "up" / "down" / "left" / "right" for the wheel

    def __init__(self, kind, button, x, y, mods, raw):
        self.kind, self.button, self.x, self.y, self.mods, self.raw = kind, button, x, y, mods, raw

    def __repr__(self):
        return f"Mouse({self.kind},{self.button},{self.x},{self.y})"


class Paste:
    __slots__ = ("text", "raw")

    def __init__(self, text, raw):
        self.text, self.raw = text, raw


class Resize:
    pass


_CSI_KEYS = {"A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end",
             "P": "f1", "Q": "f2", "R": "f3", "S": "f4", "E": "begin"}
_TILDE_KEYS = {1: "home", 2: "insert", 3: "delete", 4: "end", 5: "pgup", 6: "pgdn", 7: "home",
               8: "end", 11: "f1", 12: "f2", 13: "f3", 14: "f4", 15: "f5", 17: "f6", 18: "f7",
               19: "f8", 20: "f9", 21: "f10", 23: "f11", 24: "f12"}
_CSI_RE = re.compile(r"\x1b\[([0-?]*)([ -/]*)([@-~])")


def _mods(n):
    m = max(0, n - 1)
    s = ""
    if m & 4: s += "ctrl+"
    if m & 2: s += "alt+"
    if m & 1: s += "shift+"
    return s


class InputParser:
    """Bytes from the terminal in, Key / Mouse / Paste events out."""

    def __init__(self):
        self.dec = codecs.getincrementaldecoder("utf-8")("replace")
        self.buf = ""
        self.paste = None

    def feed(self, data):
        self.buf += self.dec.decode(data)
        return self._parse(final=False)

    def flush(self):
        """No more bytes came after a lone Esc: it was the Esc key."""
        return self._parse(final=True)

    def pending(self):
        return bool(self.buf)

    def _parse(self, final):
        ev, b, i = [], self.buf, 0
        n = len(b)
        while i < n:
            if self.paste is not None:
                j = b.find("\x1b[201~", i)
                if j < 0:
                    self.paste += b[i:]
                    i = n
                    break
                self.paste += b[i:j]
                ev.append(Paste(self.paste, "\x1b[200~" + self.paste + "\x1b[201~"))
                self.paste = None
                i = j + 6
                continue
            c = b[i]
            if c != "\x1b":
                ev.append(self._plain(c))
                i += 1
                continue
            if i + 1 >= n:
                if final:
                    ev.append(Key("esc", c))
                    i += 1
                break
            c2 = b[i + 1]
            if c2 == "[":
                if b.startswith("\x1b[<", i):   # SGR mouse
                    m = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])").match(b, i)
                    if not m:
                        if final or len(b) - i > 32:
                            i += 3
                            continue
                        break
                    ev.append(self._mouse(m))
                    i = m.end()
                    continue
                m = _CSI_RE.match(b, i)
                if not m:
                    if final or len(b) - i > 64:
                        ev.append(Key("alt+[", b[i:i + 2]))
                        i += 2
                        continue
                    break
                raw = m.group(0)
                i = m.end()
                if raw == "\x1b[200~":
                    self.paste = ""
                    continue
                k = self._csi(m.group(1), m.group(3))
                if k:
                    ev.append(Key(k, raw))
                continue
            if c2 == "O":
                if i + 2 >= n:
                    if final:
                        ev.append(Key("alt+O", b[i:i + 2]))
                        i += 2
                        continue
                    break
                c3 = b[i + 2]
                k = _CSI_KEYS.get(c3) or {"M": "enter", "j": "*", "k": "+", "m": "-", "o": "/"}.get(c3)
                if k is None and "p" <= c3 <= "y":
                    k = str(ord(c3) - ord("p"))   # keypad digits in application mode
                ev.append(Key(k or "esc", b[i:i + 3]))
                i += 3
                continue
            if c2 == "\x1b":
                ev.append(Key("esc", c))
                i += 1
                continue
            k = self._plain(c2)
            ev.append(Key("alt+" + k.key, b[i:i + 2]))
            i += 2
        self.buf = b[i:]
        return ev

    @staticmethod
    def _plain(c):
        o = ord(c)
        if c == "\r" or c == "\n":
            return Key("enter", c)
        if c == "\t":
            return Key("tab", c)
        if c == "\x7f" or c == "\x08":
            return Key("backspace", c)
        if c == " ":
            return Key("space", c)
        if o == 0:
            return Key("ctrl+space", c)
        if o < 27:
            return Key("ctrl+" + chr(o + 96), c)
        if o < 32:
            return Key("ctrl+" + "\\]^_"[o - 28], c)
        return Key(c, c)

    @staticmethod
    def _csi(params, final):
        ps = [int(p) if p.isdigit() else 0 for p in params.split(";")] if params and params[0] not in "<=>?" else []
        mod = _mods(ps[1]) if len(ps) > 1 else ""
        if final == "~":
            name = _TILDE_KEYS.get(ps[0] if ps else 0)
            return mod + name if name else None
        if final == "Z":
            return "shift+tab"
        if final in _CSI_KEYS:
            return mod + _CSI_KEYS[final]
        if final == "u" and ps:   # CSI u (fixterms): code;mods
            code = ps[0]
            name = {13: "enter", 9: "tab", 27: "esc", 127: "backspace", 32: "space"}.get(code, chr(code) if code < 0x110000 else "")
            return mod + name
        return None

    @staticmethod
    def _mouse(m):
        b, x, y, up = int(m.group(1)), int(m.group(2)) - 1, int(m.group(3)) - 1, m.group(4) == "m"
        mods = b & 0x1C
        motion = b & 32
        base = b & 3
        if b & 64:
            button = {0: "up", 1: "down", 2: "left", 3: "right"}[base]
            return Mouse("scroll", button, x, y, mods, m.group(0))
        if motion:
            if base == 3:
                return Mouse("move", 0, x, y, mods, m.group(0))
            return Mouse("drag", base + 1, x, y, mods, m.group(0))
        return Mouse("release" if up else "press", base + 1, x, y, mods, m.group(0))


# --------------------------------------------------------------------------- terminal emulator

_DEC_GRAPHICS = dict(zip("`abcdefghijklmnopqrstuvwxyz{|}~",
                         "◆▒␉␌␍␊°±␤␋┘┐┌└┼⎺⎻─⎼⎽├┤┴┬│≤≥π≠£·"))
_PRINT_RE = re.compile(r"[^\x00-\x1f\x7f\x1b]+")


class VT:
    """A VT100/xterm screen: feed it a program's output, read its cells. Enough of xterm for
    full-screen TUIs (ratatui, ncurses, newt/slang): cursor movement, scroll regions, insert /
    delete, 256 and true colours, the alternate screen, mouse and paste modes, line drawing."""

    def __init__(self, cols, rows, scrollback=2000):
        self.cols, self.rows = max(1, cols), max(1, rows)
        self.dec = codecs.getincrementaldecoder("utf-8")("replace")
        self.replies = []
        self.title = ""
        self.max_sb = scrollback
        self.reset()

    def reset(self):
        self.main = self._blank_screen()
        self.alt = self._blank_screen()
        self.buf = self.main
        self.scrollback = []
        self.in_alt = False
        self.x = self.y = 0
        self.wrap_next = False
        self.fg = self.bg = None
        self.attr = 0
        self.top, self.bot = 0, self.rows - 1
        self.saved = (0, 0, None, None, 0)
        self.autowrap = True
        self.origin = False
        self.insert = False
        self.app_cursor = False
        self.cursor_visible = True
        self.cursor_shape = None
        self.mouse = 0             # 0 off, 1000 clicks, 1002 + drag, 1003 + motion
        self.mouse_sgr = False
        self.bracketed = False
        self.charsets = ["B", "B"]
        self.shift_out = False
        self.state = "ground"
        self.seq = ""
        self.tabs = set(range(8, 1000, 8))
        self.dirty = True

    def _blank_row(self):
        return [(" ", None, self.bg if hasattr(self, "bg") else None, 0)] * self.cols

    def _blank_screen(self):
        return [[BLANK] * self.cols for _ in range(self.rows)]

    def resize(self, cols, rows):
        cols, rows = max(1, cols), max(1, rows)
        if (cols, rows) == (self.cols, self.rows):
            return
        for name in ("main", "alt"):
            scr = getattr(self, name)
            if name == "main" and rows < len(scr):
                # Keep the bottom of the main screen (where the shell output is), like xterm.
                cut = max(0, min(len(scr) - rows, self.y - rows + 1 if self.buf is scr else len(scr) - rows))
                self.scrollback.extend(scr[:cut])
                scr = scr[cut:]
                if self.buf is self.main:
                    self.y -= cut
            scr = [r[:cols] + [BLANK] * (cols - len(r)) if len(r) != cols else r for r in scr[:rows]]
            while len(scr) < rows:
                scr.append([BLANK] * cols)
            setattr(self, name, scr)
        self.buf = self.alt if self.in_alt else self.main
        self.scrollback = [r[:cols] + [BLANK] * (cols - len(r)) for r in self.scrollback[-self.max_sb:]]
        self.cols, self.rows = cols, rows
        self.top, self.bot = 0, rows - 1
        self.x = min(self.x, cols - 1)
        self.y = max(0, min(self.y, rows - 1))
        self.wrap_next = False
        self.dirty = True

    # -- feeding
    def feed(self, data):
        s = self.dec.decode(data)
        i, n = 0, len(s)
        self.dirty = True
        while i < n:
            st = self.state
            if st == "ground":
                m = _PRINT_RE.match(s, i)
                if m:
                    self._print(m.group())
                    i = m.end()
                    continue
                c = s[i]
                i += 1
                if c == "\x1b":
                    self.state, self.seq = "esc", ""
                else:
                    self._control(c)
            elif st == "esc":
                c = s[i]
                i += 1
                self._esc(c)
            elif st == "csi":
                c = s[i]
                i += 1
                if "@" <= c <= "~":
                    self.state = "ground"
                    self._csi(self.seq, c)
                elif c == "\x1b":
                    self.state, self.seq = "esc", ""
                elif c < " ":
                    self._control(c)
                else:
                    self.seq += c
                    if len(self.seq) > 256:
                        self.state = "ground"
            elif st in ("osc", "str"):
                # Until BEL or ST (ESC \).
                j = i
                while j < n and s[j] not in "\x07\x1b":
                    j += 1
                self.seq += s[i:j]
                if j >= n:
                    i = n
                    if len(self.seq) > 65536:
                        self.seq = ""
                    continue
                if s[j] == "\x07":
                    i = j + 1
                    self._string_done(st)
                else:
                    if j + 1 >= n:
                        self.state = st + "_esc"
                        i = n
                        continue
                    i = j + 2 if s[j + 1] == "\\" else j + 1
                    self._string_done(st)
            elif st in ("osc_esc", "str_esc"):
                if s[i] == "\\":
                    i += 1
                self._string_done(st[:-4])
            elif st == "charset":
                self.charsets[0 if self.seq == "(" else 1] = s[i]
                i += 1
                self.state = "ground"
            elif st == "esc_skip":   # ESC # 8, ESC % G, ...: one more character
                i += 1
                self.state = "ground"
        return self.dirty

    def _string_done(self, kind):
        seq, self.seq, self.state = self.seq, "", "ground"
        if kind != "osc":
            return
        num, _, arg = seq.partition(";")
        if num in ("0", "2"):
            self.title = arg
        elif num in ("10", "11", "12") and arg == "?" and getattr(self, "colors", None):
            c = self.colors[{"10": 0, "11": 1, "12": 0}[num]]
            self.replies.append(f"\x1b]{num};rgb:{c[0]:02x}{c[0]:02x}/{c[1]:02x}{c[1]:02x}/{c[2]:02x}{c[2]:02x}\x1b\\")

    def _control(self, c):
        if c == "\n" or c == "\x0b" or c == "\x0c":
            self._lf()
        elif c == "\r":
            self.x = 0
            self.wrap_next = False
        elif c == "\x08":
            if self.x > 0:
                self.x -= 1
            self.wrap_next = False
        elif c == "\t":
            nx = next((t for t in sorted(self.tabs) if t > self.x), self.cols - 1)
            self.x = min(nx, self.cols - 1)
        elif c == "\x0e":
            self.shift_out = True
        elif c == "\x0f":
            self.shift_out = False
        # BEL and the rest: ignored

    def _esc(self, c):
        self.state = "ground"
        if c == "[":
            self.state, self.seq = "csi", ""
        elif c == "]":
            self.state, self.seq = "osc", ""
        elif c in "P_^X":
            self.state, self.seq = "str", ""
        elif c in "()*+":
            self.state, self.seq = "charset", c
        elif c in "#% ":
            self.state = "esc_skip"
        elif c == "7":
            self.saved = (self.x, self.y, self.fg, self.bg, self.attr)
        elif c == "8":
            self.x, self.y, self.fg, self.bg, self.attr = self.saved
            self.wrap_next = False
        elif c == "D":
            self._lf()
        elif c == "E":
            self.x = 0
            self._lf()
        elif c == "M":
            self._ri()
        elif c == "H":
            self.tabs.add(self.x)
        elif c == "c":
            self.reset()

    def _print(self, s):
        cs = self.charsets[1 if self.shift_out else 0]
        if cs == "0":
            s = "".join(_DEC_GRAPHICS.get(ch, ch) for ch in s)
        buf, cols = self.buf, self.cols
        pen_fg, pen_bg, pen_attr = self.fg, self.bg, self.attr
        for ch in s:
            w = cwidth(ch)
            if w == 0:
                if self.x > 0 or self.wrap_next:
                    px = self.x if self.wrap_next else self.x - 1
                    row = buf[self.y]
                    if row[px][0] == WIDE and px > 0:
                        px -= 1
                    p = row[px]
                    row[px] = (p[0] + ch, p[1], p[2], p[3])
                continue
            if self.wrap_next:
                if self.autowrap:
                    self.x = 0
                    self._lf()
                self.wrap_next = False
            if w == 2 and self.x == cols - 1:
                if self.autowrap:
                    buf[self.y][self.x] = (" ", pen_fg, pen_bg, pen_attr)
                    self.x = 0
                    self._lf()
                else:
                    continue
            row = buf[self.y]
            if self.insert:
                del row[cols - w:]
                row[self.x:self.x] = [BLANK] * w
            x = self.x
            if row[x][0] == WIDE and x > 0:
                p = row[x - 1]
                row[x - 1] = (" ", p[1], p[2], p[3])
            row[x] = (ch, pen_fg, pen_bg, pen_attr)
            if w == 2:
                row[x + 1] = (WIDE, pen_fg, pen_bg, pen_attr)
            elif x + 1 < cols and row[x + 1][0] == WIDE:
                n = row[x + 1]
                row[x + 1] = (" ", n[1], n[2], n[3])
            x += w
            if x >= cols:
                self.x = cols - 1
                self.wrap_next = True
            else:
                self.x = x

    def _erase_cell(self):
        return (" ", None, self.bg, 0)

    def _lf(self):
        if self.y == self.bot:
            self._scroll_up(1)
        elif self.y < self.rows - 1:
            self.y += 1

    def _ri(self):
        if self.y == self.top:
            self._scroll_down(1)
        elif self.y > 0:
            self.y -= 1

    def _scroll_up(self, n):
        t, b = self.top, self.bot
        n = min(n, b - t + 1)
        removed = self.buf[t:t + n]
        if self.buf is self.main and t == 0 and self.max_sb:
            self.scrollback.extend(removed)
            if len(self.scrollback) > self.max_sb:
                del self.scrollback[:len(self.scrollback) - self.max_sb]
        del self.buf[t:t + n]
        e = self._erase_cell()
        for _ in range(n):
            self.buf.insert(b - n + 1, [e] * self.cols)

    def _scroll_down(self, n):
        t, b = self.top, self.bot
        n = min(n, b - t + 1)
        del self.buf[b - n + 1:b + 1]
        e = self._erase_cell()
        for _ in range(n):
            self.buf.insert(t, [e] * self.cols)

    def _csi(self, seq, final):
        priv = ""
        if seq and seq[0] in "?<=>":
            priv, seq = seq[0], seq[1:]
        inter = ""
        while seq and seq[-1] in " !\"#$%&'()*+,-./":
            inter = seq[-1] + inter
            seq = seq[:-1]
        if final == "m" and not priv and not inter:
            self._sgr(seq)
            return
        ps = []
        for p in seq.split(";") if seq else []:
            p = p.split(":")[0]
            ps.append(int(p) if p.isdigit() else 0)

        def arg(i, d=1):
            v = ps[i] if i < len(ps) else 0
            return v if v else d

        self.wrap_next = False if final not in "mnctpq" else self.wrap_next
        rows, cols = self.rows, self.cols
        if priv == "?":
            if final in "hl":
                for p in ps:
                    self._mode(p, final == "h")
            elif final == "p" and inter == "$":   # DECRQM: report "not recognised"
                self.replies.append(f"\x1b[?{arg(0, 0)};0$y")
            elif final == "u":   # kitty keyboard protocol query: say nothing (DA1 follows)
                pass
            return
        if priv == ">":
            if final == "c":
                self.replies.append("\x1b[>0;10;1c")
            return
        if priv:
            return
        if final in "Hf":
            y = arg(0) - 1 + (self.top if self.origin else 0)
            self.y = max(0, min(y, rows - 1))
            self.x = max(0, min(arg(1) - 1, cols - 1))
        elif final == "A":
            self.y = max(self.top if self.y >= self.top else 0, self.y - arg(0))
        elif final in "Be":
            self.y = min(self.bot if self.y <= self.bot else rows - 1, self.y + arg(0))
        elif final in "Ca":
            self.x = min(cols - 1, self.x + arg(0))
        elif final == "D":
            self.x = max(0, self.x - arg(0))
        elif final == "E":
            self.y = min(rows - 1, self.y + arg(0))
            self.x = 0
        elif final == "F":
            self.y = max(0, self.y - arg(0))
            self.x = 0
        elif final in "G`":
            self.x = max(0, min(arg(0) - 1, cols - 1))
        elif final == "d":
            self.y = max(0, min(arg(0) - 1, rows - 1))
        elif final == "J":
            self._erase_display(arg(0, 0))
        elif final == "K":
            self._erase_line(arg(0, 0))
        elif final == "X":
            n = min(arg(0), cols - self.x)
            self.buf[self.y][self.x:self.x + n] = [self._erase_cell()] * n
        elif final == "@":
            n = min(arg(0), cols - self.x)
            row = self.buf[self.y]
            row[self.x:self.x] = [self._erase_cell()] * n
            del row[cols:]
        elif final == "P":
            n = min(arg(0), cols - self.x)
            row = self.buf[self.y]
            del row[self.x:self.x + n]
            row.extend([self._erase_cell()] * n)
        elif final == "L":
            if self.top <= self.y <= self.bot:
                n = min(arg(0), self.bot - self.y + 1)
                del self.buf[self.bot - n + 1:self.bot + 1]
                for _ in range(n):
                    self.buf.insert(self.y, [self._erase_cell()] * cols)
                self.x = 0
        elif final == "M":
            if self.top <= self.y <= self.bot:
                n = min(arg(0), self.bot - self.y + 1)
                del self.buf[self.y:self.y + n]
                for _ in range(n):
                    self.buf.insert(self.bot - n + 1, [self._erase_cell()] * cols)
                self.x = 0
        elif final == "S":
            self._scroll_up(arg(0))
        elif final == "T":
            self._scroll_down(arg(0))
        elif final == "r":
            t, b = arg(0) - 1, arg(1, rows) - 1
            if 0 <= t < b < rows:
                self.top, self.bot = t, b
            else:
                self.top, self.bot = 0, rows - 1
            self.x, self.y = 0, self.top if self.origin else 0
        elif final == "s":
            self.saved = (self.x, self.y, self.fg, self.bg, self.attr)
        elif final == "u":
            self.x, self.y, self.fg, self.bg, self.attr = self.saved
        elif final == "h" or final == "l":
            if 4 in ps:
                self.insert = final == "h"
        elif final == "n":
            if arg(0) == 6:
                self.replies.append(f"\x1b[{self.y + 1};{self.x + 1}R")
            elif arg(0) == 5:
                self.replies.append("\x1b[0n")
        elif final == "c":
            self.replies.append("\x1b[?62;22c")
        elif final == "t":
            if arg(0) == 18:
                self.replies.append(f"\x1b[8;{rows};{cols}t")
        elif final == "g":
            if arg(0, 0) == 3:
                self.tabs.clear()
            else:
                self.tabs.discard(self.x)
        elif final == "q" and inter == " ":
            self.cursor_shape = arg(0, 0)
        elif final == "b" and self.x > 0:   # repeat the last character
            last = self.buf[self.y][self.x - 1][0]
            if last and last != WIDE:
                self._print(last * min(arg(0), 2000))

    def _mode(self, p, on):
        if p == 1:
            self.app_cursor = on
        elif p == 6:
            self.origin = on
            self.x, self.y = 0, self.top if on else 0
        elif p == 7:
            self.autowrap = on
        elif p == 25:
            self.cursor_visible = on
        elif p in (9, 1000, 1002, 1003):
            self.mouse = (1000 if p == 9 else p) if on else 0
        elif p == 1006:
            self.mouse_sgr = on
        elif p == 2004:
            self.bracketed = on
        elif p in (47, 1047, 1049):
            if on and not self.in_alt:
                if p == 1049:
                    self.saved_main = (self.x, self.y, self.fg, self.bg, self.attr)
                self.alt = self._blank_screen()
                self.buf = self.alt
                self.in_alt = True
            elif not on and self.in_alt:
                self.buf = self.main
                self.in_alt = False
                if p == 1049 and hasattr(self, "saved_main"):
                    self.x, self.y, self.fg, self.bg, self.attr = self.saved_main
            self.top, self.bot = 0, self.rows - 1

    def _erase_display(self, mode):
        e = self._erase_cell()
        if mode == 0:
            self._erase_line(0)
            for y in range(self.y + 1, self.rows):
                self.buf[y] = [e] * self.cols
        elif mode == 1:
            self._erase_line(1)
            for y in range(0, self.y):
                self.buf[y] = [e] * self.cols
        elif mode in (2, 3):
            for y in range(self.rows):
                self.buf[y] = [e] * self.cols
            if mode == 3:
                self.scrollback.clear()

    def _erase_line(self, mode):
        e = self._erase_cell()
        row = self.buf[self.y]
        if mode == 0:
            row[self.x:] = [e] * (self.cols - self.x)
        elif mode == 1:
            row[:self.x + 1] = [e] * (self.x + 1)
        else:
            row[:] = [e] * self.cols

    def _sgr(self, seq):
        if not seq:
            self.fg = self.bg = None
            self.attr = 0
            return
        # Colons separate sub-parameters (38:2::r:g:b); turn them into a flat list.
        parts = []
        for p in seq.split(";"):
            if ":" in p:
                sub = p.split(":")
                if sub[0] in ("38", "48", "58") and len(sub) > 1:
                    if sub[1] == "2":
                        rgb = [x for x in sub[2:] if x != ""][-3:]
                        parts += [int(sub[0]), 2] + [int(x or 0) for x in rgb]
                        continue
                    parts += [int(x or 0) for x in sub]
                    continue
                parts.append(int(sub[0] or 0))   # 4:3 (curly underline) -> 4
                continue
            parts.append(int(p) if p.isdigit() else 0)
        i, n = 0, len(parts)
        while i < n:
            p = parts[i]
            if p == 0:
                self.fg = self.bg = None
                self.attr = 0
            elif p == 1: self.attr |= BOLD
            elif p == 2: self.attr |= DIM
            elif p == 3: self.attr |= ITALIC
            elif p == 4: self.attr |= UNDER
            elif p in (5, 6): self.attr |= BLINK
            elif p == 7: self.attr |= REVERSE
            elif p == 8: self.attr |= HIDDEN
            elif p == 9: self.attr |= STRIKE
            elif p == 21: self.attr |= UNDER
            elif p == 22: self.attr &= ~(BOLD | DIM)
            elif p == 23: self.attr &= ~ITALIC
            elif p == 24: self.attr &= ~UNDER
            elif p == 25: self.attr &= ~BLINK
            elif p == 27: self.attr &= ~REVERSE
            elif p == 28: self.attr &= ~HIDDEN
            elif p == 29: self.attr &= ~STRIKE
            elif 30 <= p <= 37: self.fg = p - 30
            elif 40 <= p <= 47: self.bg = p - 40
            elif 90 <= p <= 97: self.fg = p - 90 + 8
            elif 100 <= p <= 107: self.bg = p - 100 + 8
            elif p == 39: self.fg = None
            elif p == 49: self.bg = None
            elif p in (38, 48, 58):
                col = None
                if i + 1 < n and parts[i + 1] == 5 and i + 2 < n:
                    col = parts[i + 2] & 255
                    i += 2
                elif i + 1 < n and parts[i + 1] == 2 and i + 4 < n:
                    col = (parts[i + 2] & 255, parts[i + 3] & 255, parts[i + 4] & 255)
                    i += 4
                if p == 38:
                    self.fg = col
                elif p == 48:
                    self.bg = col
            i += 1

    # -- reading
    def view(self, offset=0):
        """The rows to show: the screen, or (offset > 0) that many lines back in the scrollback."""
        if offset <= 0 or self.in_alt:
            return self.buf
        sb = self.scrollback
        offset = min(offset, len(sb))
        return (sb[len(sb) - offset:] + self.buf)[:self.rows]


# Keys as a terminal sends them, for programs in an Embedded terminal.
def encode_key(k, app_cursor=False):
    if k.raw and not (app_cursor and k.key in ("up", "down", "left", "right", "home", "end")):
        return k.raw
    return {"up": "\x1bOA", "down": "\x1bOB", "right": "\x1bOC", "left": "\x1bOD",
            "home": "\x1bOH", "end": "\x1bOF"}.get(k.key, k.raw)


class Embedded:
    """Another TUI running inside a rectangle of ours (pseudo-terminal + VT)."""

    def __init__(self, cmd, cols=80, rows=24, env=None, cwd=None, colors=None):
        self.cmd = cmd
        self.vt = VT(cols, rows)
        self.vt.colors = colors      # (fg, bg) for programs that ask the terminal's colours
        self.env, self.cwd = env, cwd
        self.pid = None
        self.fd = None
        self.status = None
        self.started = 0.0
        self.scroll = 0
        self.charmap = {}           # characters to draw differently ("▶" -> "►")
        self.colormap = {}          # true colours to draw differently ((0, 0, 0) -> the theme's fg)
        self.start()

    def start(self):
        env = dict(os.environ)
        for k in ("KITTY_WINDOW_ID", "KITTY_PID", "KITTY_LISTEN_ON", "TERM_PROGRAM", "TMUX",
                  "ALACRITTY_WINDOW_ID", "WINDOWID", "COLUMNS", "LINES"):
            env.pop(k, None)
        env.update(TERM="xterm-256color", COLORTERM="truecolor", TUX_EMBEDDED="1")
        if self.env:
            env.update(self.env)
        pid, fd = pty.fork()
        if pid == 0:
            try:
                if self.cwd:
                    os.chdir(self.cwd)
                cmd = self.cmd
                argv = ["/bin/sh", "-c", cmd] if isinstance(cmd, str) else list(cmd)
                os.execvpe(argv[0], argv, env)
            except Exception as e:   # noqa: BLE001
                os.write(2, f"could not start {self.cmd}: {e}\n".encode())
            os._exit(127)
        self.pid, self.fd = pid, fd
        fl = fcntl.fcntl(fd, fcntl.F_GETFL)
        fcntl.fcntl(fd, fcntl.F_SETFL, fl | os.O_NONBLOCK)
        self._winsize()
        self.status = None
        self.started = time.monotonic()

    def _winsize(self):
        if self.fd is not None:
            try:
                fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", self.vt.rows, self.vt.cols, 0, 0))
            except OSError:
                pass

    @property
    def alive(self):
        return self.fd is not None

    def fileno(self):
        return self.fd

    def read(self):
        """Read what the program wrote. False when it has ended."""
        try:
            data = os.read(self.fd, 262144)
        except BlockingIOError:
            return True
        except OSError:
            data = b""
        if not data:
            self._ended()
            return False
        self.vt.feed(data)
        if self.vt.replies:
            r, self.vt.replies = "".join(self.vt.replies), []
            self.write(r)
        return True

    def _ended(self):
        try:
            os.close(self.fd)
        except OSError:
            pass
        self.fd = None
        try:
            _, st = os.waitpid(self.pid, 0)
            self.status = os.waitstatus_to_exitcode(st)
        except ChildProcessError:
            self.status = 0

    def write(self, data):
        if self.fd is None:
            return
        if isinstance(data, str):
            data = data.encode("utf-8", "replace")
        try:
            write_all(self.fd, data)
        except OSError:
            pass

    def resize(self, cols, rows):
        cols, rows = max(2, cols), max(2, rows)
        if (cols, rows) != (self.vt.cols, self.vt.rows):
            self.vt.resize(cols, rows)
            self._winsize()

    def kill(self):
        if self.pid and self.fd is not None:
            for sig in (signal.SIGHUP, signal.SIGTERM):
                try:
                    os.killpg(os.getpgid(self.pid), sig)
                except (ProcessLookupError, PermissionError):
                    break
                t = time.monotonic() + 0.3
                while time.monotonic() < t:
                    if os.waitpid(self.pid, os.WNOHANG)[0]:
                        break
                    time.sleep(0.02)
                else:
                    continue
                break
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
            try:
                os.waitpid(self.pid, os.WNOHANG)
            except ChildProcessError:
                pass

    # -- input to the program
    def send_key(self, k):
        self.scroll = 0
        self.write(encode_key(k, self.vt.app_cursor))

    def send_paste(self, p):
        self.write(p.raw if self.vt.bracketed else p.text)

    def send_mouse(self, m, x, y):
        """m at x, y inside the program's screen. True when the program took it."""
        vt = self.vt
        if not vt.mouse:
            if m.kind == "scroll" and not vt.in_alt:   # scroll back through its output
                n = len(vt.scrollback)
                if m.button == "up":
                    self.scroll = min(n, self.scroll + 3)
                elif m.button == "down":
                    self.scroll = max(0, self.scroll - 3)
                return True
            if m.kind == "scroll" and vt.in_alt:   # wheel as arrow keys (less, man, ...)
                self.write(("\x1bOA" if vt.app_cursor else "\x1b[A") * 3 if m.button == "up"
                           else ("\x1bOB" if vt.app_cursor else "\x1b[B") * 3)
                return True
            return False
        if m.kind == "move" and vt.mouse != 1003:
            return True
        if m.kind == "drag" and vt.mouse == 1000:
            return True
        if m.kind == "scroll":
            b = {"up": 64, "down": 65, "left": 66, "right": 67}[m.button]
        elif m.kind == "move":
            b = 35
        elif m.kind == "drag":
            b = (m.button - 1) + 32
        else:
            b = m.button - 1
        b |= m.mods
        if vt.mouse_sgr:
            fin = "m" if m.kind == "release" else "M"
            self.write(f"\x1b[<{b};{x + 1};{y + 1}{fin}")
        else:
            if m.kind == "release":
                b = 3 | m.mods
            if x < 223 and y < 223:
                self.write(b"\x1b[M" + bytes([32 + b, 33 + x, 33 + y]))
        return True

    # -- drawing
    def draw(self, cv, x0, y0, fg=None, bg=None, focused=True):
        """Copy the program's screen onto the canvas at x0, y0; default colours become fg / bg.
        Returns the cursor position on the canvas (or None)."""
        vt = self.vt
        rows = vt.view(self.scroll)
        cx, cy, cw, ch = cv.clips[-1]
        for yy, row in enumerate(rows):
            y = y0 + yy
            if not (cy <= y < cy + ch):
                continue
            line = cv.rows[y]
            x_start = max(x0, cx)
            x_end = min(x0 + len(row), cx + cw)
            if x_start >= x_end:
                continue
            seg = row[x_start - x0:x_end - x0]
            if self.charmap or self.colormap:
                cm, km = self.charmap, self.colormap
                seg = [(cm.get(c[0], c[0]), km.get(c[1], c[1]), c[2], c[3]) for c in seg]
            if fg is not None or bg is not None:
                seg = [(c[0], fg if c[1] is None else c[1], bg if c[2] is None else c[2], c[3])
                       if (c[1] is None or c[2] is None) else c for c in seg]
            if seg and seg[0][0] == WIDE:
                c = seg[0]
                seg[0] = (" ", c[1], c[2], c[3])
            line[x_start:x_end] = seg
            if x_end < cv.w and line[x_end][0] == WIDE:
                n = line[x_end]
                line[x_end] = (" ", n[1], n[2], n[3])
            if line[x_end - 1][0] != WIDE and x_end - 1 >= x_start and cwidth(line[x_end - 1][0][:1] or " ") == 2:
                c = line[x_end - 1]
                line[x_end - 1] = (" ", c[1], c[2], c[3])
        if self.scroll:
            tag = f" ↑ {self.scroll} lines back · any key returns "
            cv.put(x0 + max(0, vt.cols - swidth(tag)), y0, tag, None, None, REVERSE)
            return None
        if focused and vt.cursor_visible and self.alive:
            return (x0 + vt.x, y0 + vt.y)
        return None


# --------------------------------------------------------------------------- app loop

# kitty shows real pictures (its graphics protocol); everything else gets half-block previews.
KITTY = os.environ.get("TERM") == "xterm-kitty" or bool(os.environ.get("KITTY_WINDOW_ID"))


def cell_pixels(fd):
    """The size of one character cell in pixels (w, h), or None when the terminal won't say."""
    try:
        rows, cols, xp, yp = struct.unpack("HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\0" * 8))
        if xp and yp and cols and rows:
            return xp / cols, yp / rows
    except OSError:
        pass
    return None


class Hit:
    __slots__ = ("x", "y", "w", "h", "action", "data")

    def __init__(self, x, y, w, h, action, data=None):
        self.x, self.y, self.w, self.h, self.action, self.data = x, y, w, h, action, data

    def has(self, x, y):
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h


class App:
    """Event loop. Subclass and fill in draw(cv) and on_event(ev); register clickable areas
    while drawing with self.hit(x, y, w, h, callback)."""

    FRAME = 1 / 60

    def __init__(self):
        self.theme = Theme()
        self.fd_in = sys.stdin.fileno()
        self.fd_out = sys.stdout.fileno()
        self.screen = Screen(self.fd_out)
        self.parser = InputParser()
        self.w, self.h = 80, 24
        self.dirty = True
        self.running = True
        self.hits = []
        self.mouse = (-1, -1)
        self.timers = []            # (when, callback)
        self.children = {}          # fd -> callback(fd) for programs we read from
        self.cursor = None
        self.cursor_shape = None
        self._wake_r, self._wake_w = os.pipe()
        self._resized = True
        self._last_draw = 0.0
        self._theme_check = 0.0
        self._esc_since = None

    # -- helpers for subclasses
    def hit(self, x, y, w, h, action, data=None):
        self.hits.append(Hit(x, y, w, h, action, data))

    def image(self, path, x, y, cols, rows):
        """Show a PNG file over cells x, y .. +cols, +rows (kitty only)."""
        self.images.append((path, x, y, cols, rows))

    def hovered(self, x, y, w, h):
        mx, my = self.mouse
        return x <= mx < x + w and y <= my < y + h

    def redraw(self):
        self.dirty = True

    def after(self, seconds, callback):
        self.timers.append((time.monotonic() + seconds, callback))

    def quit(self):
        self.running = False

    def watch_fd(self, fd, callback):
        self.children[fd] = callback

    def unwatch_fd(self, fd):
        self.children.pop(fd, None)

    # -- override
    def draw(self, cv):
        pass

    def on_event(self, ev):
        pass

    def on_theme(self):
        pass

    def on_exit(self):
        pass

    def on_wake(self):
        """Something woke the loop (a signal, a thread's write to self._wake_w)."""

    # -- terminal
    def _setup(self):
        self._saved_tty = termios.tcgetattr(self.fd_in)
        tty.setraw(self.fd_in)
        write_all(self.fd_out, b"\x1b[?1049h\x1b[?25l\x1b[?1003h\x1b[?1006h\x1b[?2004h\x1b[?7l\x1b[22;0t")
        signal.signal(signal.SIGWINCH, self._on_winch)
        signal.signal(signal.SIGTERM, lambda *_: self.quit() or os.write(self._wake_w, b"x"))
        signal.signal(signal.SIGHUP, lambda *_: self.quit() or os.write(self._wake_w, b"x"))
        signal.signal(signal.SIGCHLD, lambda *_: os.write(self._wake_w, b"c"))
        for fd in (self._wake_r, self._wake_w):
            fcntl.fcntl(fd, fcntl.F_SETFL, fcntl.fcntl(fd, fcntl.F_GETFL) | os.O_NONBLOCK)

    def _restore(self):
        if KITTY:
            write_all(self.fd_out, b"\x1b_Ga=d,d=A,q=2\x1b\\")
            self.screen.placed = None
        write_all(self.fd_out, b"\x1b[0m\x1b[?1003l\x1b[?1006l\x1b[?1002l\x1b[?1000l\x1b[?2004l\x1b[?7h"
                               b"\x1b[0 q\x1b[?25h\x1b[?1049l\x1b[23;0t")
        termios.tcsetattr(self.fd_in, termios.TCSAFLUSH, self._saved_tty)

    def _on_winch(self, *_):
        self._resized = True
        try:
            os.write(self._wake_w, b"w")
        except OSError:
            pass

    def suspend(self, argv, pause=True):
        """Leave the screen to a program in the foreground (sudo password, an editor), then come back."""
        self._restore()
        try:
            subprocess.call(argv)
            if pause:
                sys.stdout.write("\n\x1b[2mPress any key to go back…\x1b[0m")
                sys.stdout.flush()
                tty.setraw(self.fd_in)
                os.read(self.fd_in, 64)
        except OSError as e:
            sys.stdout.write(f"{e}\n")
        finally:
            self._setup()
            self.screen.invalidate()
            self._resized = True
            self.dirty = True

    def _size(self):
        try:
            sz = os.get_terminal_size(self.fd_out)
            return sz.columns, sz.lines
        except OSError:
            return 80, 24

    def run(self):
        if not os.isatty(self.fd_in):
            print("This needs a terminal.", file=sys.stderr)
            return 1
        self._setup()
        try:
            self._loop()
        finally:
            try:
                self.on_exit()
            finally:
                self._restore()
        return 0

    def _loop(self):
        while self.running:
            now = time.monotonic()
            if self._resized:
                self._resized = False
                self.w, self.h = self._size()
                self.screen.invalidate()
                self.on_event(Resize())
                self.dirty = True
            if now - self._theme_check > 1.0:
                self._theme_check = now
                if self.theme.changed():
                    self.on_theme()
                    self.dirty = True
            due = [t for t in self.timers if t[0] <= now]
            if due:
                self.timers = [t for t in self.timers if t[0] > now]
                for _, cb in due:
                    cb()
                self.dirty = True
            if self.dirty and now - self._last_draw >= self.FRAME:
                self._draw()
            timeout = 1.0
            if self.timers:
                timeout = min(timeout, max(0, min(t[0] for t in self.timers) - now))
            if self.dirty:
                timeout = min(timeout, max(0, self.FRAME - (now - self._last_draw)))
            if self.parser.pending():
                timeout = min(timeout, 0.03)
            fds = [self.fd_in, self._wake_r] + list(self.children)
            try:
                r, _, _ = select.select(fds, [], [], timeout)
            except InterruptedError:
                continue
            except (OSError, ValueError):
                # A child fd went away under us: drop the dead ones.
                for fd in list(self.children):
                    try:
                        os.fstat(fd)
                    except OSError:
                        self.children.pop(fd, None)
                continue
            if self._wake_r in r:
                try:
                    os.read(self._wake_r, 4096)
                except OSError:
                    pass
                self.on_wake()
                self.dirty = True
            for fd in r:
                cb = self.children.get(fd)
                if cb:
                    cb(fd)
                    self.dirty = True
            if self.fd_in in r:
                try:
                    data = os.read(self.fd_in, 65536)
                except OSError:
                    data = b""
                if not data:
                    break
                for ev in self.parser.feed(data):
                    self._dispatch(ev)
            elif self.parser.pending() and not r:
                for ev in self.parser.flush():
                    self._dispatch(ev)

    def _dispatch(self, ev):
        if isinstance(ev, Mouse):
            if ev.kind in ("move", "drag"):
                if self.mouse != (ev.x, ev.y):
                    self.mouse = (ev.x, ev.y)
                    self.dirty = True
            else:
                self.mouse = (ev.x, ev.y)
        self.on_event(ev)
        self.dirty = True

    def click(self, ev):
        """The topmost hit area under a mouse press, or None."""
        for h in reversed(self.hits):
            if h.has(ev.x, ev.y):
                return h
        return None

    def _draw(self):
        self.w, self.h = self._size() if self._resized else (self.w, self.h)
        cv = Canvas(self.w, self.h)
        self.hits = []
        self.cursor = None
        self.images = []
        self.draw(cv)
        self.screen.flush(cv, self.cursor, self.cursor_shape, self.images)
        self.dirty = False
        self._last_draw = time.monotonic()


# --------------------------------------------------------------------------- misc helpers

STATE = os.path.expanduser("~/.config/tuxcraft/state")


def state_get(key, default=""):
    try:
        with open(STATE) as f:
            for line in f:
                k, eq, v = line.strip().partition("=")
                if eq and k == key:
                    v = v.split(" #")[0].strip()
                    return v.strip("\"'")
    except OSError:
        pass
    return default


def state_set(key, value):
    """KEY="value" in ~/.config/tuxcraft/state (replaced in place, or added)."""
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    try:
        with open(STATE) as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    line = f'{key}="{value}"'
    for i, l in enumerate(lines):
        if l.split("=", 1)[0].strip() == key:
            lines[i] = line
            break
    else:
        lines.append(line)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, STATE)


@lru_cache(maxsize=256)
def have(cmd):
    from shutil import which
    return which(cmd) is not None


def sh(cmd, timeout=5):
    """Output of a command (list or shell string), '' when it fails."""
    try:
        r = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True,
                           timeout=timeout, stdin=subprocess.DEVNULL)
        return r.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def spawn(cmd):
    """Start a program on its own (it outlives us)."""
    try:
        subprocess.Popen(cmd, shell=isinstance(cmd, str), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def copy_to_clipboard(text):
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "-ib"]):
        if cmd[0] == "wl-copy" and not os.environ.get("WAYLAND_DISPLAY"):
            continue
        if cmd[0] != "wl-copy" and not os.environ.get("DISPLAY"):
            continue
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            p.stdin.write(text.encode())
            p.stdin.close()
            return True
        except OSError:
            continue
    # OSC 52: the terminal itself (kitty, foot, alacritty) puts it on the clipboard.
    import base64
    write_all(sys.stdout.fileno(), f"\x1b]52;c;{base64.b64encode(text.encode()).decode()}\x07".encode())
    return True
