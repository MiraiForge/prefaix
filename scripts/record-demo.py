#!/usr/bin/env python3
"""Repeatable headless PTY test runner and video recorder for Prefaix.

Drives the real `prefaix` binary inside a real interactive shell (zsh, fish, or
bash) over a Unix PTY against FakeAgent with deterministic pacing (zero paid
model calls), verifies live and settled terminal states through an accurate
ANSI/VT100 emulator, and renders the recorded session to:
  - MP4 video (H.264 yuv420p via ffmpeg, playable in GitHub PR artifacts)
  - Optional animated GIF (2-pass palette via ffmpeg)
  - Optional asciinema v2 `.cast` recording
  - Optional keyframe contact-sheet PNG for quick visual review
"""

from __future__ import annotations

import argparse
import codecs
import dataclasses
import fcntl
import json
import math
import os
import pty
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unicodedata
from pathlib import Path
from typing import Callable, Optional


# ---------------------------------------------------------------------------
# Color palette (Tokyo-Night / Ghostty charcoal — high contrast on dark ground)
# ---------------------------------------------------------------------------

BG_OUTER = (11, 14, 20)
BG_WINDOW = (18, 22, 31)
BG_TITLEBAR = (23, 28, 39)
BORDER_WINDOW = (39, 48, 66)
FG_DEFAULT = (230, 237, 243)
FG_TITLE = (152, 166, 189)
FG_BADGE = (110, 231, 242)
BG_BADGE = (28, 42, 56)
CURSOR_COLOR = (110, 231, 242)
PROGRESS_BG = (30, 37, 52)
PROGRESS_FG = (110, 231, 242)

ANSI_16 = [
    (31, 38, 51),     # 0 black
    (247, 118, 142),  # 1 red
    (126, 231, 135),  # 2 green
    (224, 175, 104),  # 3 yellow
    (122, 162, 247),  # 4 blue
    (187, 154, 247),  # 5 magenta
    (110, 231, 242),  # 6 cyan
    (216, 222, 233),  # 7 white
    (110, 123, 145),  # 8 bright black / grey
    (255, 137, 157),  # 9 bright red
    (158, 240, 165),  # 10 bright green
    (240, 196, 127),  # 11 bright yellow
    (141, 180, 255),  # 12 bright blue
    (203, 174, 255),  # 13 bright magenta
    (142, 242, 250),  # 14 bright cyan
    (255, 255, 255),  # 15 bright white
]


def xterm256_color(idx: int) -> tuple[int, int, int]:
    idx = max(0, min(255, idx))
    if idx < 16:
        return ANSI_16[idx]
    if idx < 232:
        n = idx - 16
        r = (n // 36) % 6
        g = (n // 6) % 6
        b = n % 6
        levels = (0, 95, 135, 175, 215, 255)
        return (levels[r], levels[g], levels[b])
    grey = 8 + (idx - 232) * 10
    return (grey, grey, grey)


def blend_dim(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> tuple[int, int, int]:
    # Blend foreground 58% toward background for legible dim text.
    return (
        int(fg[0] * 0.56 + bg[0] * 0.44),
        int(fg[1] * 0.56 + bg[1] * 0.44),
        int(fg[2] * 0.56 + bg[2] * 0.44),
    )


def char_width(ch: str) -> int:
    if not ch:
        return 0
    cp = ord(ch)
    if cp < 0x20 or (0x7F <= cp < 0xA0):
        return 0
    cat = unicodedata.category(ch)
    if cat in ("Mn", "Me", "Cf"):
        return 0
    eaw = unicodedata.east_asian_width(ch)
    if eaw in ("W", "F"):
        return 2
    return 1


# ---------------------------------------------------------------------------
# ANSI / VT100 Terminal Emulator
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class Style:
    fg: Optional[tuple[int, int, int]] = None
    bg: Optional[tuple[int, int, int]] = None
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: bool = False
    inverse: bool = False


DEFAULT_STYLE = Style()


@dataclasses.dataclass(frozen=True)
class Cell:
    ch: str = " "
    style: Style = DEFAULT_STYLE
    wide_cont: bool = False


EMPTY_CELL = Cell()


@dataclasses.dataclass(frozen=True)
class ScreenSnapshot:
    cols: int
    rows: int
    grid: tuple[tuple[Cell, ...], ...]
    cx: int
    cy: int
    cursor_visible: bool
    chapter: str = ""


class TerminalScreen:
    """Compact, faithful ANSI/VT100 emulator for shell + Prefaix PTY streams."""

    def __init__(self, cols: int = 96, rows: int = 28, reply_cb: Optional[Callable[[bytes], None]] = None) -> None:
        self.cols = cols
        self.rows = rows
        self.reply_cb = reply_cb
        self.grid: list[list[Cell]] = [[EMPTY_CELL] * cols for _ in range(rows)]
        self.scrollback: list[str] = []
        self.cx = 0
        self.cy = 0
        self.style = DEFAULT_STYLE
        self.cursor_visible = True
        self.autowrap = True
        self.pending_wrap = False
        self.saved_state: tuple[int, int, Style, bool] = (0, 0, DEFAULT_STYLE, False)
        self._alt_saved: Optional[tuple[list[list[Cell]], int, int, Style, bool]] = None
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._state = "ground"  # ground | esc | csi | osc | osc_esc | dcs | dcs_esc
        self._buf = ""

    def reset(self) -> None:
        self.grid = [[EMPTY_CELL] * self.cols for _ in range(self.rows)]
        self.scrollback = []
        self.cx = 0
        self.cy = 0
        self.style = DEFAULT_STYLE
        self.cursor_visible = True
        self.autowrap = True
        self.pending_wrap = False
        self.saved_state = (0, 0, DEFAULT_STYLE, False)
        self._alt_saved = None
        self._decoder.reset()
        self._state = "ground"
        self._buf = ""

    def feed(self, data: bytes) -> None:
        if not data:
            return
        text = self._decoder.decode(data, final=False)
        for ch in text:
            self._process_char(ch)

    def _scroll_up(self, lines: int = 1) -> None:
        for _ in range(lines):
            top = self.grid.pop(0)
            self.scrollback.append("".join(c.ch for c in top if not c.wide_cont).rstrip())
            if len(self.scrollback) > 2000:
                self.scrollback.pop(0)
            self.grid.append([EMPTY_CELL] * self.cols)

    def _scroll_down(self, lines: int = 1) -> None:
        for _ in range(lines):
            self.grid.pop()
            self.grid.insert(0, [EMPTY_CELL] * self.cols)

    def _newline(self) -> None:
        self.pending_wrap = False
        if self.cy + 1 >= self.rows:
            self._scroll_up(1)
        else:
            self.cy += 1

    def _put_char(self, ch: str) -> None:
        w = char_width(ch)
        if w == 0:
            return
        if self.pending_wrap:
            if self.autowrap:
                self.cx = 0
                self._newline()
            self.pending_wrap = False
        if w == 2 and self.cx == self.cols - 1:
            self.grid[self.cy][self.cx] = Cell(" ", self.style)
            if self.autowrap:
                self.cx = 0
                self._newline()
        self.grid[self.cy][self.cx] = Cell(ch, self.style, wide_cont=False)
        if w == 2 and self.cx + 1 < self.cols:
            self.grid[self.cy][self.cx + 1] = Cell("", self.style, wide_cont=True)
        next_x = self.cx + w
        if next_x >= self.cols:
            self.cx = self.cols - 1
            self.pending_wrap = True
        else:
            self.cx = next_x

    def _process_char(self, ch: str) -> None:
        st = self._state
        if st == "ground":
            if ch == "\x1b":
                self._state = "esc"
            elif ch == "\r":
                self.cx = 0
                self.pending_wrap = False
            elif ch == "\n" or ch == "\x0b" or ch == "\x0c":
                self._newline()
            elif ch == "\b":
                self.pending_wrap = False
                if self.cx > 0:
                    self.cx -= 1
            elif ch == "\t":
                self.pending_wrap = False
                nxt = ((self.cx // 8) + 1) * 8
                self.cx = min(self.cols - 1, nxt)
            elif ch == "\x07" or ord(ch) < 0x20:
                pass
            else:
                self._put_char(ch)
        elif st == "esc":
            if ch == "[":
                self._state = "csi"
                self._buf = ""
            elif ch == "]":
                self._state = "osc"
                self._buf = ""
            elif ch in ("P", "_", "^", "X"):
                self._state = "dcs"
                self._buf = ""
            elif ch == "7":
                self.saved_state = (self.cx, self.cy, self.style, self.pending_wrap)
                self._state = "ground"
            elif ch == "8":
                self.cx, self.cy, self.style, self.pending_wrap = self.saved_state
                self.cx = max(0, min(self.cols - 1, self.cx))
                self.cy = max(0, min(self.rows - 1, self.cy))
                self._state = "ground"
            elif ch == "M":
                self.pending_wrap = False
                if self.cy == 0:
                    self._scroll_down(1)
                else:
                    self.cy -= 1
                self._state = "ground"
            elif ch == "D":
                self._newline()
                self._state = "ground"
            elif ch == "E":
                self.cx = 0
                self._newline()
                self._state = "ground"
            elif ch == "c":
                self.reset()
            elif ch in ("(", ")", "*", "+"):
                # Charset designation takes 1 final byte; ignore cleanly.
                self._state = "esc_skip1"
            else:
                self._state = "ground"
        elif st == "esc_skip1":
            self._state = "ground"
        elif st == "csi":
            cp = ord(ch)
            if 0x40 <= cp <= 0x7E:
                self._handle_csi(self._buf, ch)
                self._state = "ground"
                self._buf = ""
            elif len(self._buf) < 128:
                self._buf += ch
        elif st == "osc":
            if ch == "\x07":
                self._handle_osc(self._buf)
                self._state = "ground"
                self._buf = ""
            elif ch == "\x1b":
                self._state = "osc_esc"
            elif len(self._buf) < 512:
                self._buf += ch
        elif st == "osc_esc":
            if ch == "\\":
                self._handle_osc(self._buf)
            self._state = "ground"
            self._buf = ""
        elif st == "dcs":
            if ch == "\x1b":
                self._state = "dcs_esc"
            elif ch == "\x07":
                self._state = "ground"
        elif st == "dcs_esc":
            self._state = "ground"

    def _handle_osc(self, payload: str) -> None:
        if payload == "11;?" and self.reply_cb:
            self.reply_cb(b"\x1b]11;rgb:1212/1616/1f1f\x1b\\")

    def _parse_params(self, raw: str) -> list[int]:
        if not raw:
            return []
        out: list[int] = []
        for part in raw.split(";"):
            digits = "".join(c for c in part if c.isdigit())
            out.append(int(digits) if digits else 0)
        return out

    def _handle_csi(self, raw: str, final: str) -> None:
        private = raw.startswith("?")
        param_str = raw[1:] if raw[:1] in ("?", ">", "!", "=") else raw
        params = self._parse_params(param_str)
        p0 = params[0] if params else 0

        if private:
            if final in ("h", "l"):
                enable = final == "h"
                for code in params:
                    if code == 25:
                        self.cursor_visible = enable
                    elif code == 7:
                        self.autowrap = enable
                    elif code in (1049, 47, 1047):
                        if enable and self._alt_saved is None:
                            self._alt_saved = (self.grid, self.cx, self.cy, self.style, self.pending_wrap)
                            self.grid = [[EMPTY_CELL] * self.cols for _ in range(self.rows)]
                            self.cx = 0
                            self.cy = 0
                            self.pending_wrap = False
                        elif not enable and self._alt_saved is not None:
                            self.grid, self.cx, self.cy, self.style, self.pending_wrap = self._alt_saved
                            self._alt_saved = None
            return

        if final == "m":
            self._apply_sgr(params if params else [0])
        elif final == "A":
            self.pending_wrap = False
            self.cy = max(0, self.cy - max(1, p0))
        elif final == "B":
            self.pending_wrap = False
            self.cy = min(self.rows - 1, self.cy + max(1, p0))
        elif final == "C":
            self.pending_wrap = False
            self.cx = min(self.cols - 1, self.cx + max(1, p0))
        elif final == "D":
            self.pending_wrap = False
            self.cx = max(0, self.cx - max(1, p0))
        elif final == "E":
            self.pending_wrap = False
            self.cx = 0
            self.cy = min(self.rows - 1, self.cy + max(1, p0))
        elif final == "F":
            self.pending_wrap = False
            self.cx = 0
            self.cy = max(0, self.cy - max(1, p0))
        elif final in ("G", "`"):
            self.pending_wrap = False
            self.cx = max(0, min(self.cols - 1, max(1, p0) - 1))
        elif final == "d":
            self.pending_wrap = False
            self.cy = max(0, min(self.rows - 1, max(1, p0) - 1))
        elif final in ("H", "f"):
            self.pending_wrap = False
            row = max(1, params[0] if len(params) >= 1 and params[0] else 1) - 1
            col = max(1, params[1] if len(params) >= 2 and params[1] else 1) - 1
            self.cy = max(0, min(self.rows - 1, row))
            self.cx = max(0, min(self.cols - 1, col))
        elif final == "J":
            mode = p0
            if mode == 0:
                for x in range(self.cx, self.cols):
                    self.grid[self.cy][x] = EMPTY_CELL
                for y in range(self.cy + 1, self.rows):
                    self.grid[y] = [EMPTY_CELL] * self.cols
            elif mode == 1:
                for y in range(0, self.cy):
                    self.grid[y] = [EMPTY_CELL] * self.cols
                for x in range(0, self.cx + 1):
                    self.grid[self.cy][x] = EMPTY_CELL
            elif mode in (2, 3):
                self.grid = [[EMPTY_CELL] * self.cols for _ in range(self.rows)]
        elif final == "K":
            mode = p0
            if mode == 0:
                for x in range(self.cx, self.cols):
                    self.grid[self.cy][x] = EMPTY_CELL
            elif mode == 1:
                for x in range(0, self.cx + 1):
                    self.grid[self.cy][x] = EMPTY_CELL
            elif mode == 2:
                self.grid[self.cy] = [EMPTY_CELL] * self.cols
        elif final == "L":
            n = max(1, p0)
            for _ in range(n):
                self.grid.pop()
                self.grid.insert(self.cy, [EMPTY_CELL] * self.cols)
        elif final == "M":
            n = max(1, p0)
            for _ in range(n):
                if self.cy < self.rows:
                    self.grid.pop(self.cy)
                    self.grid.append([EMPTY_CELL] * self.cols)
        elif final == "P":
            n = max(1, p0)
            row = self.grid[self.cy]
            del row[self.cx : self.cx + n]
            row.extend([EMPTY_CELL] * (self.cols - len(row)))
        elif final == "@":
            n = max(1, p0)
            row = self.grid[self.cy]
            row[self.cx : self.cx] = [EMPTY_CELL] * n
            del row[self.cols :]
        elif final == "X":
            n = max(1, p0)
            for x in range(self.cx, min(self.cols, self.cx + n)):
                self.grid[self.cy][x] = EMPTY_CELL
        elif final == "S":
            self._scroll_up(max(1, p0))
        elif final == "T":
            self._scroll_down(max(1, p0))
        elif final == "s":
            self.saved_state = (self.cx, self.cy, self.style, self.pending_wrap)
        elif final == "u":
            self.cx, self.cy, self.style, self.pending_wrap = self.saved_state
        elif final == "n" and p0 == 6 and self.reply_cb:
            self.reply_cb(f"\x1b[{self.cy + 1};{self.cx + 1}R".encode("ascii"))
        elif final == "c" and self.reply_cb:
            if raw.startswith(">"):
                self.reply_cb(b"\x1b[>1;10;0c")
            elif raw in ("", "0"):
                self.reply_cb(b"\x1b[?62;22c")

    def _apply_sgr(self, params: list[int]) -> None:
        fg = self.style.fg
        bg = self.style.bg
        bold = self.style.bold
        dim = self.style.dim
        italic = self.style.italic
        underline = self.style.underline
        inverse = self.style.inverse
        i = 0
        n = len(params)
        while i < n:
            code = params[i]
            if code == 0:
                fg = None
                bg = None
                bold = dim = italic = underline = inverse = False
            elif code == 1:
                bold = True
            elif code == 2:
                dim = True
            elif code == 3:
                italic = True
            elif code == 4:
                underline = True
            elif code == 7:
                inverse = True
            elif code == 22:
                bold = False
                dim = False
            elif code == 23:
                italic = False
            elif code == 24:
                underline = False
            elif code == 27:
                inverse = False
            elif 30 <= code <= 37:
                fg = ANSI_16[code - 30]
            elif code == 39:
                fg = None
            elif 40 <= code <= 47:
                bg = ANSI_16[code - 40]
            elif code == 49:
                bg = None
            elif 90 <= code <= 97:
                fg = ANSI_16[8 + code - 90]
            elif 100 <= code <= 107:
                bg = ANSI_16[8 + code - 100]
            elif code in (38, 48):
                is_fg = code == 38
                if i + 2 < n and params[i + 1] == 5:
                    col = xterm256_color(params[i + 2])
                    if is_fg:
                        fg = col
                    else:
                        bg = col
                    i += 2
                elif i + 4 < n and params[i + 1] == 2:
                    col = (
                        max(0, min(255, params[i + 2])),
                        max(0, min(255, params[i + 3])),
                        max(0, min(255, params[i + 4])),
                    )
                    if is_fg:
                        fg = col
                    else:
                        bg = col
                    i += 4
            i += 1
        self.style = Style(fg=fg, bg=bg, bold=bold, dim=dim, italic=italic, underline=underline, inverse=inverse)

    def visible_lines(self) -> list[str]:
        return ["".join(c.ch for c in row if not c.wide_cont).rstrip() for row in self.grid]

    def visible_text(self) -> str:
        return "\n".join(self.visible_lines()).rstrip("\n")

    def full_text(self) -> str:
        return "\n".join(self.scrollback + self.visible_lines()).rstrip("\n")

    def snapshot(self, chapter: str = "") -> ScreenSnapshot:
        return ScreenSnapshot(
            cols=self.cols,
            rows=self.rows,
            grid=tuple(tuple(row) for row in self.grid),
            cx=self.cx,
            cy=self.cy,
            cursor_visible=self.cursor_visible,
            chapter=chapter,
        )


# ---------------------------------------------------------------------------
# Font discovery & PIL -> ffmpeg renderer
# ---------------------------------------------------------------------------

FONT_FAMILIES = [
    (
        "/usr/share/fonts/Adwaita/AdwaitaMono-Regular.ttf",
        "/usr/share/fonts/Adwaita/AdwaitaMono-Bold.ttf",
        "/usr/share/fonts/Adwaita/AdwaitaMono-Italic.ttf",
        "/usr/share/fonts/Adwaita/AdwaitaMono-BoldItalic.ttf",
    ),
    (
        "/usr/share/fonts/TTF/MesloLGSNerdFontMono-Regular.ttf",
        "/usr/share/fonts/TTF/MesloLGSNerdFontMono-Bold.ttf",
        "/usr/share/fonts/TTF/MesloLGSNerdFontMono-Italic.ttf",
        "/usr/share/fonts/TTF/MesloLGSNerdFontMono-BoldItalic.ttf",
    ),
    (
        "/usr/share/fonts/TTF/MesloLGMNerdFontMono-Regular.ttf",
        "/usr/share/fonts/TTF/MesloLGMNerdFontMono-Bold.ttf",
        "/usr/share/fonts/TTF/MesloLGMNerdFontMono-Italic.ttf",
        "/usr/share/fonts/TTF/MesloLGMNerdFontMono-BoldItalic.ttf",
    ),
    (
        "/usr/share/fonts/TTF/Hack-Regular.ttf",
        "/usr/share/fonts/TTF/Hack-Bold.ttf",
        "/usr/share/fonts/TTF/Hack-Italic.ttf",
        "/usr/share/fonts/TTF/Hack-BoldItalic.ttf",
    ),
    (
        "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
        "/usr/share/fonts/TTF/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSansMono-Oblique.ttf",
        "/usr/share/fonts/TTF/DejaVuSansMono-BoldOblique.ttf",
    ),
    (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Oblique.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-BoldOblique.ttf",
    ),
    (
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Menlo.ttc",
        "/System/Library/Fonts/Menlo.ttc",
    ),
]

SYMBOL_FALLBACK_FONTS = [
    "/usr/share/fonts/Adwaita/AdwaitaMono-Regular.ttf",
    "/usr/share/fonts/noto/NotoSansSymbols2-Regular.ttf",
    "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/System/Library/Fonts/Apple Symbols.ttf",
]


def discover_fonts() -> tuple[str, str, str, str]:
    for quad in FONT_FAMILIES:
        if os.path.exists(quad[0]):
            reg = quad[0]
            bold = quad[1] if os.path.exists(quad[1]) else reg
            ital = quad[2] if os.path.exists(quad[2]) else reg
            bi = quad[3] if os.path.exists(quad[3]) else bold
            return (reg, bold, ital, bi)
    raise RuntimeError("No monospace TrueType font found; install Meslo Nerd Font, Hack, or DejaVu Sans Mono.")


class VideoFrameRenderer:
    """Renders ScreenSnapshots into crisp dark-bezel terminal RGB frames."""

    def __init__(self, cols: int, rows: int, font_size: int = 20, shell_label: str = "zsh") -> None:
        from PIL import Image, ImageDraw, ImageFont  # noqa: PLC0415

        self.Image = Image
        self.ImageDraw = ImageDraw
        self.cols = cols
        self.rows = rows
        self.shell_label = shell_label

        reg_p, bold_p, ital_p, bi_p = discover_fonts()
        self.fonts = {
            (False, False): ImageFont.truetype(reg_p, font_size),
            (True, False): ImageFont.truetype(bold_p, font_size),
            (False, True): ImageFont.truetype(ital_p, font_size),
            (True, True): ImageFont.truetype(bi_p, font_size),
        }
        self._notdef = {k: bytes(f.getmask("\ufffe")) for k, f in self.fonts.items()}
        self._fallbacks = []
        for fb_path in SYMBOL_FALLBACK_FONTS:
            if fb_path != reg_p and os.path.exists(fb_path):
                try:
                    fb = ImageFont.truetype(fb_path, font_size)
                    self._fallbacks.append((fb, bytes(fb.getmask("\ufffe"))))
                except OSError:
                    pass
        self._glyph_font_cache: dict[tuple[str, bool, bool], object] = {}
        self.title_font = ImageFont.truetype(reg_p, max(13, int(font_size * 0.72)))
        self.badge_font = ImageFont.truetype(bold_p, max(12, int(font_size * 0.68)))

        # Measure cell pitch cleanly from monospace glyph advance & metrics.
        f0 = self.fonts[(False, False)]
        ascent, descent = f0.getmetrics()
        self.cell_w = max(8, int(round(f0.getlength("M"))))
        self.cell_h = max(14, int(round((ascent + descent) * 1.18)))

        self.outer_pad_x = 24
        self.outer_pad_y = 22
        self.win_pad_x = 22
        self.win_pad_y = 18
        self.titlebar_h = 42

        raw_w = (self.outer_pad_x + self.win_pad_x) * 2 + self.cols * self.cell_w
        raw_h = (
            self.outer_pad_y * 2
            + self.titlebar_h
            + self.win_pad_y * 2
            + self.rows * self.cell_h
            + 4
        )
        # Ensure even dimensions for H.264 yuv420p compatibility.
        self.width = raw_w + (raw_w % 2)
        self.height = raw_h + (raw_h % 2)

        self._base_chrome = self._build_base_chrome()

    def _build_base_chrome(self):
        img = self.Image.new("RGB", (self.width, self.height), BG_OUTER)
        draw = self.ImageDraw.Draw(img)
        x0 = self.outer_pad_x
        y0 = self.outer_pad_y
        x1 = self.width - self.outer_pad_x
        y1 = self.height - self.outer_pad_y

        # Subtle window body + border.
        draw.rounded_rectangle([x0, y0, x1, y1], radius=14, fill=BG_WINDOW, outline=BORDER_WINDOW, width=2)
        # Titlebar fill (top corners rounded, bottom square).
        draw.rounded_rectangle(
            [x0 + 1, y0 + 1, x1 - 1, y0 + self.titlebar_h],
            radius=13,
            fill=BG_TITLEBAR,
        )
        draw.rectangle([x0 + 1, y0 + self.titlebar_h - 12, x1 - 1, y0 + self.titlebar_h], fill=BG_TITLEBAR)
        draw.line([x0 + 1, y0 + self.titlebar_h, x1 - 1, y0 + self.titlebar_h], fill=BORDER_WINDOW, width=1)

        # Window controls.
        dot_y = y0 + self.titlebar_h // 2
        for idx, color in enumerate(((255, 95, 86), (255, 189, 46), (39, 201, 63))):
            cx = x0 + 22 + idx * 20
            draw.ellipse([cx - 6, dot_y - 6, cx + 6, dot_y + 6], fill=color)

        title = f"{self.shell_label} — ~/demo"
        tw = draw.textlength(title, font=self.title_font)
        draw.text(((self.width - tw) / 2, y0 + (self.titlebar_h - 16) / 2 - 1), title, font=self.title_font, fill=FG_TITLE)
        return img

    def _font_for(self, ch: str, bold: bool, italic: bool):
        key = (ch, bold, italic)
        cached = self._glyph_font_cache.get(key)
        if cached is not None:
            return cached
        primary = self.fonts[(bold, italic)]
        if ord(ch) >= 128 and bytes(primary.getmask(ch)) == self._notdef[(bold, italic)]:
            for fb, fb_notdef in self._fallbacks:
                if bytes(fb.getmask(ch)) != fb_notdef:
                    self._glyph_font_cache[key] = fb
                    return fb
        self._glyph_font_cache[key] = primary
        return primary

    def render_image(self, snap: ScreenSnapshot, cursor_on: bool = True, progress: float = 0.0):
        img = self._base_chrome.copy()
        draw = self.ImageDraw.Draw(img)

        x0 = self.outer_pad_x
        y0 = self.outer_pad_y
        x1 = self.width - self.outer_pad_x
        y1 = self.height - self.outer_pad_y

        # Right-aligned chapter badge in titlebar.
        if snap.chapter:
            bw = int(round(draw.textlength(snap.chapter, font=self.badge_font)))
            pad_x = 10
            bx1 = x1 - 16
            bx0 = bx1 - bw - pad_x * 2
            by0 = y0 + 9
            by1 = y0 + self.titlebar_h - 9
            draw.rounded_rectangle([bx0, by0, bx1, by1], radius=6, fill=BG_BADGE)
            draw.text((bx0 + pad_x, by0 + 4), snap.chapter, font=self.badge_font, fill=FG_BADGE)

        # Terminal cell grid.
        gx0 = x0 + self.win_pad_x
        gy0 = y0 + self.titlebar_h + self.win_pad_y

        for r_idx, row in enumerate(snap.grid):
            py = gy0 + r_idx * self.cell_h
            for c_idx, cell in enumerate(row):
                if cell.wide_cont:
                    continue
                px = gx0 + c_idx * self.cell_w
                st = cell.style
                fg = st.fg or FG_DEFAULT
                bg = st.bg or BG_WINDOW
                if st.inverse:
                    fg, bg = bg, fg
                if st.dim:
                    fg = blend_dim(fg, bg)

                if bg != BG_WINDOW:
                    w_cells = 2 if (c_idx + 1 < self.cols and row[c_idx + 1].wide_cont) else 1
                    draw.rectangle([px, py, px + self.cell_w * w_cells, py + self.cell_h], fill=bg)

                if cell.ch and cell.ch != " ":
                    font = self._font_for(cell.ch, st.bold, st.italic)
                    draw.text((px, py), cell.ch, font=font, fill=fg)

                if st.underline:
                    uy = py + self.cell_h - 2
                    draw.line([px, uy, px + self.cell_w, uy], fill=fg, width=1)

        # Cursor (only when visible and blinked on).
        if snap.cursor_visible and cursor_on and 0 <= snap.cy < self.rows and 0 <= snap.cx < self.cols:
            cpx = gx0 + snap.cx * self.cell_w
            cpy = gy0 + snap.cy * self.cell_h
            draw.rectangle([cpx, cpy + 2, cpx + max(2, self.cell_w // 5), cpy + self.cell_h - 2], fill=CURSOR_COLOR)

        # Subtle progress bar along bottom edge of window frame.
        if progress > 0.0:
            bar_x0 = x0 + 14
            bar_x1 = x1 - 14
            bar_y = y1 - 3
            draw.line([bar_x0, bar_y, bar_x1, bar_y], fill=PROGRESS_BG, width=2)
            fill_x = bar_x0 + int((bar_x1 - bar_x0) * max(0.0, min(1.0, progress)))
            if fill_x > bar_x0:
                draw.line([bar_x0, bar_y, fill_x, bar_y], fill=PROGRESS_FG, width=2)

        return img


# ---------------------------------------------------------------------------
# Live Shell PTY Session Driver + Timeline Recorder
# ---------------------------------------------------------------------------

PROMPT_PLAIN = "~/demo ❯ "


@dataclasses.dataclass
class Keyframe:
    label: str
    t_sec: float
    snap: ScreenSnapshot


class DemoRecorder:
    """Runs real interactive shell chapters on a PTY, asserts UX invariants, and records timeline."""

    def __init__(
        self,
        prefaix_bin: str,
        shell: str = "zsh",
        cols: int = 96,
        rows: int = 28,
    ) -> None:
        self.prefaix_bin = os.path.abspath(prefaix_bin)
        self.shell = shell
        self.cols = cols
        self.rows = rows
        self.timeline: list[tuple[float, str, bytes]] = []  # (t_sec, kind: data|chapter|clear, payload)
        self.keyframes: list[Keyframe] = []
        self.assertions_passed: list[str] = []
        self.chapter = ""
        self._start_t = time.monotonic()
        self._clock_pause_accum = 0.0
        self._last_t = 0.0
        self._submit_line_idx = -1
        self._master_fd: Optional[int] = None
        self._proc: Optional[subprocess.Popen] = None
        self._tmp_dir: Optional[str] = None
        self._env_base: dict[str, str] = {}
        self.screen = TerminalScreen(cols=cols, rows=rows, reply_cb=self._write_raw)

    def _now(self) -> float:
        t = max(0.0, time.monotonic() - self._start_t - self._clock_pause_accum)
        if t < self._last_t:
            t = self._last_t
        self._last_t = t
        return t

    def _write_raw(self, data: bytes) -> None:
        if self._master_fd is not None:
            try:
                os.write(self._master_fd, data)
            except OSError:
                pass

    def set_chapter(self, title: str, clear_screen: bool = True) -> None:
        self.chapter = title
        t = self._now()
        self.timeline.append((t, "chapter", title.encode("utf-8")))
        if clear_screen:
            self.screen.reset()
            self._submit_line_idx = -1
            self.timeline.append((t, "clear", b""))

    def capture_keyframe(self, label: str) -> None:
        self.keyframes.append(Keyframe(label=label, t_sec=self._now(), snap=self.screen.snapshot(self.chapter)))

    def start_shell(self, extra_env: Optional[dict[str, str]] = None, fresh_daemon: bool = False) -> None:
        setup_t0 = time.monotonic()
        self.stop_shell(stop_daemon=fresh_daemon)

        if self._tmp_dir is None or fresh_daemon:
            if self._tmp_dir is not None:
                shutil.rmtree(self._tmp_dir, ignore_errors=True)
            self._tmp_dir = tempfile.mkdtemp(prefix="prefaix-demo-")

        tmp = self._tmp_dir
        run_dir = os.path.join(tmp, "run")
        cfg_dir = os.path.join(tmp, "cfg")
        state_dir = os.path.join(tmp, "state")
        cache_dir = os.path.join(tmp, "cache")
        bin_dir = os.path.join(tmp, "bin")
        demo_cwd = os.path.join(tmp, "demo")
        for d in (run_dir, cfg_dir, state_dir, cache_dir, bin_dir, demo_cwd):
            os.makedirs(d, exist_ok=True)
        os.chmod(run_dir, 0o700)

        wrapper = os.path.join(bin_dir, "prefaix")
        with open(wrapper, "w", encoding="utf-8") as fh:
            fh.write(f"#!/bin/sh\nexec '{self.prefaix_bin}' \"$@\"\n")
        os.chmod(wrapper, 0o700)

        env = os.environ.copy()
        env.pop("NO_COLOR", None)
        for k in [k for k in env if k.startswith("PREFAIX_")]:
            env.pop(k, None)
        env.update(
            {
                "HOME": tmp,
                "PATH": f"{bin_dir}:{env.get('PATH', '/usr/local/bin:/usr/bin:/bin')}",
                "TERM": "xterm-256color",
                "XDG_RUNTIME_DIR": run_dir,
                "XDG_CONFIG_HOME": cfg_dir,
                "XDG_STATE_HOME": state_dir,
                "XDG_CACHE_HOME": cache_dir,
                "XDG_DATA_HOME": os.path.join(tmp, "data"),
                "PREFAIX_AGENT_BACKEND": "fake",
                "PREFAIX_BACKEND": "fake",
                "PREFAIX_UI_OSC133": "off",
            }
        )
        if extra_env:
            for bk in ("PREFAIX_AGENT_BACKEND", "PREFAIX_BACKEND"):
                val = extra_env.get(bk)
                if val is not None and val != "fake":
                    raise ValueError(
                        f"Offline recorder only permits fake backend; refusing {bk}={val!r}."
                    )
            env.update(extra_env)
        env["PREFAIX_AGENT_BACKEND"] = "fake"
        env["PREFAIX_BACKEND"] = "fake"
        self._env_base = env

        args: list[str]
        if self.shell == "zsh":
            env["ZDOTDIR"] = tmp
            zshrc = (
                "setopt NO_BEEP PROMPT_SUBST\n"
                "unsetopt PROMPT_SP\n"
                "bindkey -e\n"
                "PROMPT='%F{cyan}~/demo%f %F{green}❯%f '\n"
                "RPROMPT=''\n"
                'eval "$(prefaix init zsh)"\n'
            )
            with open(os.path.join(tmp, ".zshrc"), "w", encoding="utf-8") as fh:
                fh.write(zshrc)
            args = [shutil.which("zsh") or "/bin/zsh", "-d", "-i"]
        elif self.shell == "fish":
            rc = os.path.join(tmp, "config.fish")
            fish_rc = (
                "set -g fish_greeting ''\n"
                "function fish_prompt; set_color cyan; printf '~/demo '; set_color green; printf '❯ '; set_color normal; end\n"
                "function fish_right_prompt; end\n"
                "function fish_mode_prompt; end\n"
                "prefaix init fish | source\n"
            )
            with open(rc, "w", encoding="utf-8") as fh:
                fh.write(fish_rc)
            args = [shutil.which("fish") or "/usr/bin/fish", "--no-config", "--interactive", "--init-command", f"source '{rc}'"]
        else:
            rc = os.path.join(tmp, ".bashrc")
            bash_rc = (
                "PS1='\\[\\e[36m\\]~/demo\\[\\e[0m\\] \\[\\e[32m\\]❯\\[\\e[0m\\] '\n"
                "PROMPT_COMMAND=''\n"
                'eval "$(prefaix init bash)"\n'
            )
            with open(rc, "w", encoding="utf-8") as fh:
                fh.write(bash_rc)
            args = [shutil.which("bash") or "/bin/bash", "--rcfile", rc, "-i"]

        master_fd, slave_fd = pty.openpty()
        fcntl.ioctl(slave_fd, termios.TIOCSWINSZ, struct.pack("HHHH", self.rows, self.cols, 0, 0))

        def _attach_ctty() -> None:
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        self._proc = subprocess.Popen(
            args,
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            cwd=demo_cwd,
            env=env,
            preexec_fn=_attach_ctty,
            close_fds=True,
        )
        os.close(slave_fd)
        self._master_fd = master_fd
        self.screen.reset()

        # Drain startup silently until prompt is ready, then settle briefly before recording.
        self._drain_until(PROMPT_PLAIN.strip(), timeout_s=10.0, record=False)
        settle_end = time.monotonic() + 0.08
        while time.monotonic() < settle_end:
            self.pump(0.02, record=False)

        # Exclude shell spawn/teardown latency from the recorded video timeline.
        self._clock_pause_accum += time.monotonic() - setup_t0

        # Re-emit clean initial prompt snapshot into timeline.
        t_now = self._now()
        self.timeline.append((t_now, "clear", b""))
        prompt_ansi = "\x1b[36m~/demo\x1b[0m \x1b[32m❯\x1b[0m ".encode("utf-8")
        self.screen.reset()
        self._submit_line_idx = -1
        self.screen.feed(prompt_ansi)
        self.timeline.append((t_now, "data", prompt_ansi))

    def stop_shell(self, stop_daemon: bool = True) -> None:
        if self._proc is not None:
            try:
                os.killpg(self._proc.pid, signal.SIGTERM)
            except OSError:
                pass
            try:
                self._proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self._proc.pid, signal.SIGKILL)
                except OSError:
                    pass
                self._proc.wait(timeout=1.0)
            self._proc = None
        if self._master_fd is not None:
            try:
                os.close(self._master_fd)
            except OSError:
                pass
            self._master_fd = None
        if stop_daemon and self._env_base:
            try:
                subprocess.run(
                    [self.prefaix_bin, "daemon", "stop"],
                    env=self._env_base,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=3.0,
                )
            except Exception:
                pass

    def close(self) -> None:
        self.stop_shell(stop_daemon=True)
        if self._tmp_dir is not None:
            shutil.rmtree(self._tmp_dir, ignore_errors=True)
            self._tmp_dir = None

    def pump(self, timeout_s: float = 0.025, record: bool = True) -> bool:
        if self._master_fd is None:
            return False
        r, _, _ = select.select([self._master_fd], [], [], timeout_s)
        if not r:
            return False
        try:
            chunk = os.read(self._master_fd, 8192)
        except OSError:
            return False
        if not chunk:
            return False
        self.screen.feed(chunk)
        if record:
            self.timeline.append((self._now(), "data", chunk))
        return True

    def _drain_until(self, needle: str, timeout_s: float, record: bool) -> str:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            txt = self.screen.visible_text()
            if needle in txt:
                return txt
            self.pump(0.02, record=record)
        raise AssertionError(f"Timed out waiting for {needle!r} in {self.shell}.\nScreen:\n{self.screen.visible_text()}")

    def pause(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            self.pump(min(0.03, rem), record=True)
        self.timeline.append((self._now(), "mark", b""))

    def type_text(self, text: str, char_delay_s: float = 0.038) -> None:
        for ch in text:
            self._write_raw(ch.encode("utf-8"))
            self.pause(char_delay_s)

    def send_keys(self, data: bytes, settle_s: float = 0.05) -> None:
        self._write_raw(data)
        self.pause(settle_s)

    def type_line(self, line: str, char_delay_s: float = 0.038) -> None:
        self.type_text(line, char_delay_s=char_delay_s)
        self.pause(0.18)
        self._submit_line_idx = len(self.screen.scrollback) + self.screen.cy
        self._write_raw(b"\r")

    def wait_for(
        self,
        needle: str,
        timeout_s: float = 15.0,
        capture_label: Optional[str] = None,
        also_expect: Optional[list[str]] = None,
    ) -> str:
        seen_extra: set[str] = set()
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            txt = self.screen.visible_text()
            if also_expect:
                for item in also_expect:
                    if item in txt:
                        seen_extra.add(item)
            if needle in txt:
                if also_expect:
                    missing = [x for x in also_expect if x not in seen_extra and x not in txt]
                    if missing:
                        # Keep pumping briefly if an extra expectation appears right alongside needle.
                        self.pump(0.02, record=True)
                        continue
                if capture_label:
                    self.capture_keyframe(capture_label)
                self.assertions_passed.append(f"saw {needle!r}")
                return txt
            self.pump(0.02, record=True)
        raise AssertionError(
            f"Timed out waiting for {needle!r} (chapter={self.chapter!r}).\nScreen:\n{self.screen.visible_text()}"
        )

    def wait_for_prompt_after(
        self,
        needle: str,
        timeout_s: float = 15.0,
        capture_label: Optional[str] = None,
        watch_live: Optional[list[str]] = None,
        live_captures: Optional[dict[str, str]] = None,
    ) -> str:
        """Waits until `needle` appears and a fresh shell prompt is drawn below it."""
        live_seen: set[str] = set()
        captured_live: set[str] = set()
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            txt = self.screen.visible_text()
            if watch_live:
                for w in watch_live:
                    if w in txt:
                        live_seen.add(w)
            if live_captures:
                for w, lbl in live_captures.items():
                    if w in txt and w not in captured_live:
                        captured_live.add(w)
                        self.capture_keyframe(lbl)
            all_lines = self.screen.scrollback + self.screen.visible_lines()
            start_idx = max(0, self._submit_line_idx + 1)
            lines = all_lines[start_idx:]
            prompt_marker = PROMPT_PLAIN.strip()
            needle_row = -1
            for idx in range(len(lines) - 1, -1, -1):
                if needle in lines[idx] and not lines[idx].lstrip().startswith(prompt_marker):
                    needle_row = idx
                    break
            if needle_row >= 0 and any(
                ln.lstrip().startswith(prompt_marker) for ln in lines[needle_row + 1 :]
            ):
                # Brief settle pump so final prompt redraw finishes cleanly.
                self.pause(0.12)
                if watch_live:
                    missing = [w for w in watch_live if w not in live_seen]
                    if missing:
                        raise AssertionError(
                            f"Expected live screen indicators {missing!r} never appeared during turn "
                            f"(chapter={self.chapter!r})."
                        )
                    for w in watch_live:
                        self.assertions_passed.append(f"live saw {w!r}")
                if capture_label:
                    self.capture_keyframe(capture_label)
                return self.screen.visible_text()
            self.pump(0.02, record=True)
        raise AssertionError(
            f"Timed out waiting for settled prompt after {needle!r} (chapter={self.chapter!r}).\n"
            f"Screen:\n{self.screen.visible_text()}"
        )

    def assert_screen(
        self,
        contains: Optional[list[str]] = None,
        absent: Optional[list[str]] = None,
        cursor_visible: Optional[bool] = None,
        include_scrollback: bool = False,
    ) -> None:
        txt = self.screen.full_text() if include_scrollback else self.screen.visible_text()
        if contains:
            for s in contains:
                if s not in txt:
                    raise AssertionError(
                        f"Assertion failed (chapter={self.chapter!r}): expected {s!r} on screen.\nScreen:\n{txt}"
                    )
                self.assertions_passed.append(f"contains {s!r}")
        if absent:
            for s in absent:
                if s in txt:
                    raise AssertionError(
                        f"Assertion failed (chapter={self.chapter!r}): unexpected {s!r} on screen.\nScreen:\n{txt}"
                    )
                self.assertions_passed.append(f"absent {s!r}")
        if cursor_visible is not None and self.screen.cursor_visible != cursor_visible:
            raise AssertionError(
                f"Assertion failed (chapter={self.chapter!r}): expected cursor_visible={cursor_visible}, "
                f"got {self.screen.cursor_visible}."
            )
        if cursor_visible is not None:
            self.assertions_passed.append(f"cursor_visible={cursor_visible}")


# ---------------------------------------------------------------------------
# Built-in Repeatable Suites
# ---------------------------------------------------------------------------

def run_suite_ux_showcase(rec: DemoRecorder) -> None:
    """5-chapter visual test & showcase of Prefaix's terminal UX/UI overhaul."""
    # Chapter 1: Cold start + live spinner + thinking + live tool update + Markdown + model footer
    rec.set_chapter("1/5  Live spinner, tools & Markdown", clear_screen=True)
    rec.start_shell(
        extra_env={
            "PREFAIX_FAKE_SCENARIO": "thinking",
            "PREFAIX_FAKE_PACING_MS": "320",
            "PREFAIX_UI_THINKING": "hidden",
        },
        fresh_daemon=True,
    )
    rec.pause(0.45)
    rec.type_line(": check auth tests")
    rec.wait_for_prompt_after(
        "fake-fast",
        timeout_s=20.0,
        watch_live=["thinking…", "esc abort", "running 4 auth tests..."],
        live_captures={
            "esc abort": "1a. Live thinking spinner + hints",
            "running 4 auth tests...": "1b. Live tool progress preview",
        },
        capture_label="1c. Settled tool + Markdown + footer",
    )
    rec.assert_screen(
        contains=["⏺ bash", "4 passed", "✓ 180ms", "Auth check", "All 4 tests pass in auth.blood.", "1 tool", "fake-fast"],
        absent=["⠋", "⠙", "working…", "thinking…", "## Auth check", "**4 tests**"],
        cursor_visible=True,
    )
    rec.pause(1.4)

    # Chapter 2: Thinking summary mode (live snippet + quiet thought summary)
    rec.set_chapter("2/5  Thinking summary mode", clear_screen=True)
    rec.start_shell(
        extra_env={
            "PREFAIX_FAKE_SCENARIO": "thinking",
            "PREFAIX_FAKE_PACING_MS": "380",
            "PREFAIX_UI_THINKING": "summary",
        },
        fresh_daemon=True,
    )
    rec.pause(0.35)
    rec.type_line(": verify token expiry")
    rec.wait_for_prompt_after(
        "fake-fast",
        timeout_s=20.0,
        watch_live=["Checking repository layout", "thought for"],
        live_captures={"Checking repository layout": "2a. Live thinking snippet"},
        capture_label="2b. Settled thinking summary",
    )
    rec.assert_screen(
        contains=["thought for", "⏺ bash", "Auth check"],
        absent=["⠋", "⠙"],
        cursor_visible=True,
    )
    rec.pause(1.3)

    # Chapter 3: Streaming Markdown (headings, bold/italic/code, lists, quotes, fences, table, rule)
    rec.set_chapter("3/5  Streaming Markdown", clear_screen=True)
    rec.start_shell(
        extra_env={
            "PREFAIX_FAKE_SCENARIO": "markdown",
            "PREFAIX_FAKE_PACING_MS": "140",
        },
        fresh_daemon=True,
    )
    rec.pause(0.35)
    rec.type_line(": show markdown shapes")
    rec.wait_for_prompt_after(
        "fake-fast",
        timeout_s=20.0,
        live_captures={"• first item": "3a. Markdown headings, inline & lists"},
        capture_label="3b. Markdown quote, code fence & table",
    )
    rec.assert_screen(
        contains=["Heading one", "const answer: number = 42;", "• first item", "│ a quote", "That is every shape.", "fake-fast"],
        absent=["# Heading one", "**bold**", "```ts", "⠋"],
        cursor_visible=True,
        include_scrollback=True,
    )
    rec.pause(1.5)

    # Chapter 4: Interactive inline Select dialog (redraws in place on arrow keys!)
    rec.set_chapter("4/5  Inline Select dialog", clear_screen=True)
    rec.start_shell(
        extra_env={
            "PREFAIX_FAKE_SCENARIO": "dialog",
            "PREFAIX_FAKE_PACING_MS": "280",
        },
        fresh_daemon=True,
    )
    rec.pause(0.35)
    rec.type_line(": pick target branch")
    rec.wait_for("Which branch?", timeout_s=15.0, capture_label="4a. Inline Select dialog (initial)")
    rec.pause(0.55)
    # Press Down arrow to move selection in-place to release/2.1, pause, then Enter.
    rec.send_keys(b"\x1b[B", settle_s=0.55)
    rec.capture_keyframe("4b. Inline Select (moved to release/2.1)")
    rec.send_keys(b"\r", settle_s=0.05)
    rec.wait_for_prompt_after(
        "fake-fast",
        timeout_s=15.0,
        capture_label="4c. Dialog selected & completed",
    )
    rec.assert_screen(
        contains=["✓ Which branch?: release/2.1", "Working on release/2.1, as you chose.", "fake-fast"],
        absent=["↑/↓ choose", "⠋"],
        cursor_visible=True,
    )
    rec.pause(1.3)

    # Chapter 5: Instant Esc abort + styled :info + typo hint
    rec.set_chapter("5/5  Esc abort & styled commands", clear_screen=True)
    rec.start_shell(
        extra_env={
            "PREFAIX_FAKE_SCENARIO": "long",
            "PREFAIX_FAKE_PACING_MS": "90",
        },
        fresh_daemon=True,
    )
    rec.pause(0.35)
    rec.type_line(": stream build log")
    rec.wait_for("line 4 of 120", timeout_s=15.0)
    rec.send_keys(b"\x1b", settle_s=0.05)
    rec.wait_for_prompt_after("aborted", timeout_s=15.0, capture_label="5a. Clean Esc abort")
    rec.assert_screen(contains=["aborted"], absent=["⠋"], cursor_visible=True)
    rec.pause(0.5)
    rec.type_line(":i")
    rec.wait_for_prompt_after("daemon:", timeout_s=10.0, capture_label="5b. Styled :info output")
    rec.assert_screen(contains=["model:", "fake/fake-fast", "daemon:"], cursor_visible=True)
    rec.pause(1.3)


def run_suite_quick(rec: DemoRecorder) -> None:
    """Fast 1-chapter smoke test & recording (~5s) for rapid iteration."""
    rec.set_chapter("Prefaix — Live spinner, tools & Markdown", clear_screen=True)
    rec.start_shell(
        extra_env={
            "PREFAIX_FAKE_SCENARIO": "thinking",
            "PREFAIX_FAKE_PACING_MS": "240",
            "PREFAIX_UI_THINKING": "hidden",
        },
        fresh_daemon=True,
    )
    rec.pause(0.3)
    rec.type_line(": check auth tests")
    rec.wait_for_prompt_after(
        "fake-fast",
        timeout_s=15.0,
        watch_live=["thinking…", "running 4 auth tests..."],
        live_captures={"running 4 auth tests...": "Live tool spinner"},
        capture_label="Settled output",
    )
    rec.assert_screen(
        contains=["⏺ bash", "4 passed", "✓ 180ms", "Auth check", "fake-fast"],
        absent=["⠋", "working…", "## Auth check"],
        cursor_visible=True,
    )
    rec.pause(0.9)


def run_custom_scenario_file(rec: DemoRecorder, path: str) -> None:
    """Runs a declarative JSON scenario file for arbitrary repeatable visual tests."""
    with open(path, "r", encoding="utf-8") as fh:
        spec = json.load(fh)
    for chapter in spec.get("chapters", []):
        rec.set_chapter(chapter.get("title", ""), clear_screen=chapter.get("clear", True))
        if chapter.get("start_shell", True):
            ch_env = chapter.get("env", {})
            has_fake_override = any(k.startswith("PREFAIX_FAKE_") for k in ch_env)
            if has_fake_override and chapter.get("fresh_daemon") is False:
                raise ValueError(
                    "Chapter sets PREFAIX_FAKE_* overrides with fresh_daemon=false; "
                    "set fresh_daemon=true (or omit it) so the daemon picks up the new fake settings."
                )
            rec.start_shell(
                extra_env=ch_env,
                fresh_daemon=bool(chapter.get("fresh_daemon", has_fake_override)),
            )
        for step in chapter.get("steps", []):
            action = step["action"]
            if action == "pause":
                rec.pause(float(step.get("seconds", 0.5)))
            elif action == "type_line":
                rec.type_line(step["text"], char_delay_s=float(step.get("char_delay_s", 0.038)))
            elif action == "send_keys":
                raw = step["keys"].encode("utf-8").decode("unicode_escape").encode("latin1")
                rec.send_keys(raw, settle_s=float(step.get("settle_s", 0.05)))
            elif action == "wait_for":
                rec.wait_for(
                    step["needle"],
                    timeout_s=float(step.get("timeout_s", 15.0)),
                    capture_label=step.get("capture"),
                )
            elif action == "wait_for_prompt":
                rec.wait_for_prompt_after(
                    step["needle"],
                    timeout_s=float(step.get("timeout_s", 15.0)),
                    capture_label=step.get("capture"),
                    watch_live=step.get("watch_live"),
                    live_captures=step.get("live_captures"),
                )
            elif action == "assert":
                rec.assert_screen(
                    contains=step.get("contains"),
                    absent=step.get("absent"),
                    cursor_visible=step.get("cursor_visible"),
                    include_scrollback=bool(step.get("include_scrollback", False)),
                )
            else:
                raise ValueError(f"Unknown scenario step action: {action!r}")


SUITES: dict[str, Callable[[DemoRecorder], None]] = {
    "ux-showcase": run_suite_ux_showcase,
    "quick": run_suite_quick,
}


# ---------------------------------------------------------------------------
# Export: asciinema v2 .cast, MP4, GIF, and Keyframe Filmstrip PNG
# ---------------------------------------------------------------------------

def write_asciinema_cast(path: str, cols: int, rows: int, timeline: list[tuple[float, str, bytes]]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    header = {
        "version": 2,
        "width": cols,
        "height": rows,
        "timestamp": int(time.time()),
        "title": "Prefaix terminal demo",
        "env": {"TERM": "xterm-256color"},
    }
    dec = codecs.getincrementaldecoder("utf-8")("replace")
    last_t = 0.0
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(header) + "\n")
        for t, kind, payload in timeline:
            last_t = t
            if kind == "clear":
                tail = dec.decode(b"", final=True)
                if tail:
                    fh.write(json.dumps([round(t, 4), "o", tail]) + "\n")
                dec.reset()
                fh.write(json.dumps([round(t, 4), "o", "\x1b[2J\x1b[H"]) + "\n")
            elif kind == "data" and payload:
                chunk = dec.decode(payload, final=False)
                if chunk:
                    fh.write(json.dumps([round(t, 4), "o", chunk]) + "\n")
        tail = dec.decode(b"", final=True)
        if tail:
            fh.write(json.dumps([round(last_t, 4), "o", tail]) + "\n")


def render_mp4(
    out_path: str,
    cols: int,
    rows: int,
    fps: int,
    font_size: int,
    shell_label: str,
    timeline: list[tuple[float, str, bytes]],
) -> tuple[int, int, float]:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required to encode MP4/GIF video.")

    renderer = VideoFrameRenderer(cols=cols, rows=rows, font_size=font_size, shell_label=shell_label)
    screen = TerminalScreen(cols=cols, rows=rows)
    total_dur = max(0.5, timeline[-1][0] if timeline else 0.5)
    total_frames = max(1, int(math.ceil(total_dur * fps)))

    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{renderer.width}x{renderer.height}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        out_path,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    ev_idx = 0
    ev_count = len(timeline)
    chapter = ""
    last_render_key: Optional[tuple] = None
    last_raw_bytes = b""
    last_data_t = -10.0

    for f_idx in range(total_frames):
        t = f_idx / fps
        dirty = False
        while ev_idx < ev_count and timeline[ev_idx][0] <= t:
            ev_t, kind, payload = timeline[ev_idx]
            if kind == "chapter":
                chapter = payload.decode("utf-8", "replace")
                dirty = True
            elif kind == "clear":
                screen.reset()
                dirty = True
            elif kind == "data":
                screen.feed(payload)
                last_data_t = ev_t
                dirty = True
            ev_idx += 1

        # Keep cursor solid while typing/streaming; gently blink when idle.
        cursor_on = True if (t - last_data_t) < 0.45 else ((int(t / 0.53) % 2) == 0)
        # Quantize progress bar to 2px steps so cached frames reuse cleanly during idle spans.
        prog_step = int((f_idx / max(1, total_frames - 1)) * 200)
        render_key = (dirty, cursor_on, prog_step, chapter)

        if dirty or last_render_key is None or render_key != last_render_key:
            snap = screen.snapshot(chapter=chapter)
            img = renderer.render_image(snap, cursor_on=cursor_on, progress=prog_step / 200.0)
            last_raw_bytes = img.tobytes()
            last_render_key = (False, cursor_on, prog_step, chapter)

        try:
            proc.stdin.write(last_raw_bytes)
        except BrokenPipeError:
            break

    try:
        proc.stdin.close()
    except BrokenPipeError:
        pass
    err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg failed (exit {rc}): {err}")
    return (renderer.width, renderer.height, total_dur)


def render_gif_from_mp4(mp4_path: str, gif_path: str, fps: int = 15) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(gif_path)), exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required to encode GIF.")
    filt = f"fps={fps},scale=960:-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer"
    res = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", mp4_path, "-vf", filt, gif_path],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg gif export failed: {res.stderr}")


def render_filmstrip(
    path: str,
    keyframes: list[Keyframe],
    cols: int,
    rows: int,
    font_size: int,
    shell_label: str,
) -> None:
    if not keyframes:
        return
    from PIL import Image, ImageDraw  # noqa: PLC0415

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    renderer = VideoFrameRenderer(cols=cols, rows=rows, font_size=font_size, shell_label=shell_label)

    # Render up to 12 keyframes into a crisp 2-column contact sheet.
    shown = keyframes[:12]
    grid_cols = 2 if len(shown) > 1 else 1
    grid_rows = int(math.ceil(len(shown) / grid_cols))
    thumb_w = 720
    scale = thumb_w / renderer.width
    thumb_h = int(round(renderer.height * scale))
    caption_h = 30
    gap = 18
    sheet_w = gap + grid_cols * (thumb_w + gap)
    sheet_h = gap + grid_rows * (thumb_h + caption_h + gap)

    sheet = Image.new("RGB", (sheet_w, sheet_h), BG_OUTER)
    draw = ImageDraw.Draw(sheet)

    for idx, kf in enumerate(shown):
        r = idx // grid_cols
        c = idx % grid_cols
        x = gap + c * (thumb_w + gap)
        y = gap + r * (thumb_h + caption_h + gap)
        frame = renderer.render_image(kf.snap, cursor_on=True, progress=0.0)
        thumb = frame.resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
        sheet.paste(thumb, (x, y))
        cap = f"{kf.label}  ({kf.t_sec:.1f}s)"
        draw.text((x + 6, y + thumb_h + 6), cap, font=renderer.title_font, fill=FG_TITLE)

    sheet.save(path)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run repeatable headless Prefaix PTY UX tests and record MP4/GIF/cast demos.",
    )
    parser.add_argument("--bin", default="./build/prefaix", help="Path to prefaix binary (default: ./build/prefaix)")
    parser.add_argument("--suite", default="ux-showcase", choices=sorted(SUITES.keys()), help="Built-in test/demo suite")
    parser.add_argument("--scenario-file", default=None, help="Optional JSON scenario file (overrides --suite)")
    parser.add_argument("--shell", default="zsh", choices=["zsh", "fish", "bash"], help="Interactive shell to drive")
    parser.add_argument("--cols", type=int, default=96, help="Terminal columns (default: 96)")
    parser.add_argument("--rows", type=int, default=24, help="Terminal rows (default: 24)")
    parser.add_argument("--fps", type=int, default=30, help="Video frames per second (default: 30)")
    parser.add_argument("--font-size", type=int, default=20, help="Monospace font size in px (default: 20)")
    parser.add_argument("--out", default="build/demos/prefaix-ux-showcase.mp4", help="Output MP4 path")
    parser.add_argument("--gif", default=None, help="Optional output GIF path")
    parser.add_argument("--cast", default=None, help="Optional output asciinema v2 .cast path")
    parser.add_argument("--filmstrip", default=None, help="Optional output keyframe contact-sheet PNG path")
    parser.add_argument("--no-video", action="store_true", help="Run PTY assertions only without encoding MP4")
    args = parser.parse_args(argv)

    if not os.path.isfile(args.bin) or not os.access(args.bin, os.X_OK):
        print(f"error: prefaix binary not found or not executable at {args.bin!r}", file=sys.stderr)
        print("Build it first: blood build --release prefaix.main -o build/prefaix", file=sys.stderr)
        return 2

    rec = DemoRecorder(prefaix_bin=args.bin, shell=args.shell, cols=args.cols, rows=args.rows)
    try:
        if args.scenario_file:
            run_custom_scenario_file(rec, args.scenario_file)
        else:
            SUITES[args.suite](rec)
    finally:
        rec.close()

    print(f"ok: {len(rec.assertions_passed)} visual/PTY assertions passed ({len(rec.keyframes)} keyframes)")

    if args.cast:
        write_asciinema_cast(args.cast, args.cols, args.rows, rec.timeline)
        print(f"cast: {args.cast}")

    if args.filmstrip:
        render_filmstrip(args.filmstrip, rec.keyframes, args.cols, args.rows, args.font_size, args.shell)
        print(f"filmstrip: {args.filmstrip}")

    if not args.no_video and args.out:
        w, h, dur = render_mp4(args.out, args.cols, args.rows, args.fps, args.font_size, args.shell, rec.timeline)
        size_kb = os.path.getsize(args.out) / 1024.0
        print(f"video: {args.out} ({w}x{h}, {dur:.1f}s @ {args.fps}fps, {size_kb:.1f} KiB)")
        if args.gif:
            render_gif_from_mp4(args.out, args.gif)
            gif_kb = os.path.getsize(args.gif) / 1024.0
            print(f"gif: {args.gif} ({gif_kb:.1f} KiB)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
