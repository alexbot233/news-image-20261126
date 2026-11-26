#!/usr/bin/env python3
"""Deterministic, stdlib-only front page of 26 November 2026.

Renders a single newspaper-style PNG to $OUT_DIR/entry.png (default /output).
No randomness, no clock, no network: identical input always yields identical bytes.

All captions are short, uppercase, and taken only from NEWS.md.  The only date
rendered anywhere in the picture is the masthead date, 26 NOVEMBER 2026.
"""

from __future__ import annotations

import hashlib
import math
import os
import struct
import zlib
from pathlib import Path

# ---------------------------------------------------------------------------
# Canvas and hand-rolled PNG writer
# ---------------------------------------------------------------------------

W = 1024
H = 1024

PAPER = (244, 237, 222)
INK = (23, 29, 36)
WHITE = (250, 247, 238)
RED = (166, 41, 46)
GOLD = (190, 139, 45)
MUTED = (103, 105, 101)


def mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    """Deterministic linear colour blend (0.0 = a, 1.0 = b)."""
    return tuple(int(round(a[i] * (1.0 - t) + b[i] * t)) for i in range(3))


class Canvas:
    def __init__(self, width: int, height: int, bg: tuple[int, int, int]) -> None:
        self.w = width
        self.h = height
        self.buf = bytearray(bytes(bg) * (width * height))

    def dot(self, x: int, y: int, color: tuple[int, int, int]) -> None:
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.buf[i : i + 3] = bytes(color)

    def rect(self, x: int, y: int, w: int, h: int, color: tuple[int, int, int]) -> None:
        if w <= 0 or h <= 0:
            return
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.w, x + w), min(self.h, y + h)
        row = bytes(color) * (x1 - x0)
        for yy in range(y0, y1):
            i = (yy * self.w + x0) * 3
            self.buf[i : i + len(row)] = row

    def frame(self, x: int, y: int, w: int, h: int, color: tuple[int, int, int], t: int = 1) -> None:
        self.rect(x, y, w, t, color)
        self.rect(x, y + h - t, w, t, color)
        self.rect(x, y, t, h, color)
        self.rect(x + w - t, y, t, h, color)

    def line(self, x0: int, y0: int, x1: int, y1: int, color: tuple[int, int, int], t: int = 2) -> None:
        """Bresenham line with square thickness."""
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx - dy
        while True:
            self.rect(x0 - t // 2, y0 - t // 2, t, t, color)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 > -dy:
                err -= dy
                x0 += sx
            if e2 < dx:
                err += dx
                y0 += sy

    def disc(self, cx: int, cy: int, r: int, color: tuple[int, int, int]) -> None:
        for yy in range(cy - r, cy + r + 1):
            for xx in range(cx - r, cx + r + 1):
                if (xx - cx) ** 2 + (yy - cy) ** 2 <= r * r:
                    self.dot(xx, yy, color)

    def ring(self, cx: int, cy: int, r: int, color: tuple[int, int, int], t: int = 2) -> None:
        inner = (r - t / 2) ** 2
        outer = (r + t / 2) ** 2
        for yy in range(cy - r - t, cy + r + t + 1):
            for xx in range(cx - r - t, cx + r + t + 1):
                d2 = (xx - cx) ** 2 + (yy - cy) ** 2
                if inner <= d2 <= outer:
                    self.dot(xx, yy, color)

    def arc(self, cx: int, cy: int, rx: int, ry: int, phi: float,
            start: float, end: float, color: tuple[int, int, int], t: int = 2) -> None:
        steps = max(12, int(abs(end - start) * 30))
        prev = None
        for i in range(steps + 1):
            a = start + (end - start) * i / steps
            u, v = rx * math.cos(a), ry * math.sin(a)
            x = int(round(cx + u * math.cos(phi) - v * math.sin(phi)))
            y = int(round(cy + u * math.sin(phi) + v * math.cos(phi)))
            if prev is not None:
                self.line(prev[0], prev[1], x, y, color, t)
            prev = (x, y)

    def polygon(self, points: list[tuple[int, int]], color: tuple[int, int, int]) -> None:
        ys = [p[1] for p in points]
        ymin, ymax = max(0, min(ys)), min(self.h - 1, max(ys))
        for y in range(ymin, ymax + 1):
            xs: list[float] = []
            for i in range(len(points)):
                x1, y1 = points[i]
                x2, y2 = points[(i + 1) % len(points)]
                if y1 == y2:
                    continue
                if (y1 <= y < y2) or (y2 <= y < y1):
                    xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
            xs.sort()
            for k in range(0, len(xs) - 1, 2):
                a = max(0, math.ceil(xs[k]))
                b = min(self.w - 1, math.floor(xs[k + 1]))
                if b >= a:
                    self.rect(a, y, b - a + 1, 1, color)

    def png_bytes(self) -> bytes:
        raw = bytearray()
        stride = self.w * 3
        for y in range(self.h):
            raw.append(0)  # filter type 0: none
            raw += self.buf[y * stride : (y + 1) * stride]
        return (
            b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + _chunk(b"IEND", b"")
        )


def _chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


# ---------------------------------------------------------------------------
# Embedded 5x7 bitmap font.  Zero has a diagonal slash so 0 never reads as O.
# Advance is six pixels per character at scale 1.
# ---------------------------------------------------------------------------

FONT: dict[str, tuple[str, ...]] = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01111", "10000", "10000", "10000", "10000", "10000", "01111"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01111", "10000", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("11111", "00100", "00100", "00100", "00100", "00100", "11111"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    # Slashed zero: the diagonal inside the bowl distinguishes it from O.
    "0": ("01110", "10011", "10011", "10101", "11001", "11001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "10000", "11110", "00001", "00001", "11110"),
    "6": ("01110", "10000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
    " ": ("00000",) * 7,
    ".": ("00000", "00000", "00000", "00000", "00000", "00110", "00110"),
    ",": ("00000", "00000", "00000", "00000", "00110", "00110", "00100"),
    ":": ("00000", "00110", "00110", "00000", "00110", "00110", "00000"),
    ";": ("00000", "00110", "00110", "00000", "00110", "00110", "00100"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "/": ("00001", "00001", "00010", "00100", "01000", "10000", "10000"),
    "%": ("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "'": ("00110", "00110", "00100", "00000", "00000", "00000", "00000"),
    "!": ("00100", "00100", "00100", "00100", "00100", "00000", "00100"),
    "?": ("01110", "10001", "00001", "00010", "00100", "00000", "00100"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "|": ("00100", "00100", "00100", "00100", "00100", "00100", "00100"),
    "=": ("00000", "11111", "00000", "11111", "00000", "00000", "00000"),
}


def measure(text: str, scale: int) -> int:
    """Exact pixel width of a rendered string, including trailing advance."""
    return (len(text) * 6 - 1) * scale


def draw_text(canvas: Canvas, text: str, x: int, y: int, scale: int,
              color: tuple[int, int, int],
              bounds: tuple[int, int, int, int] | None = None) -> None:
    """Draw one uppercase string; assert it fits its declared container."""
    text = text.upper()
    missing = sorted(set(text) - set(FONT))
    if missing:
        raise ValueError(f"missing glyphs: {missing} in {text!r}")
    w, h = measure(text, scale), 7 * scale
    if bounds is not None:
        x0, y0, x1, y1 = bounds
        if not (x >= x0 and y >= y0 and x + w <= x1 and y + h <= y1):
            raise ValueError(
                f"text {text!r} bbox {(x, y, x + w, y + h)} escapes {bounds}"
            )
    for i, ch in enumerate(text):
        glyph = FONT[ch]
        gx = x + i * 6 * scale
        for ry, row in enumerate(glyph):
            for rx, bit in enumerate(row):
                if bit == "1":
                    canvas.rect(gx + rx * scale, y + ry * scale, scale, scale, color)


# ---------------------------------------------------------------------------
# Flat pictograms.  Each stays inside a 148 px tall, 207 px wide panel.
# ---------------------------------------------------------------------------


def pic_ebola(c: Canvas, cx: int, cy: int, accent: tuple[int, int, int],
              ink: tuple[int, int, int], light: tuple[int, int, int]) -> None:
    for k in range(12):
        a = 2 * math.pi * k / 12
        x0 = cx + int(round(40 * math.cos(a)))
        y0 = cy + int(round(40 * math.sin(a)))
        x1 = cx + int(round(55 * math.cos(a)))
        y1 = cy + int(round(55 * math.sin(a)))
        c.line(x0, y0, x1, y1, accent, 3)
        c.disc(x1, y1, 3, accent)
    c.ring(cx, cy, 38, accent, 4)
    c.ring(cx, cy, 27, mix(accent, light, 0.35), 2)
    c.disc(cx, cy, 17, accent)
    c.rect(cx - 10, cy - 3, 20, 6, light)
    c.rect(cx - 3, cy - 10, 6, 20, light)


def pic_no_fly(c: Canvas, cx: int, cy: int, accent: tuple[int, int, int],
               ink: tuple[int, int, int], light: tuple[int, int, int]) -> None:
    # Drone silhouette with four rotors, crossed by a restriction ring.
    c.line(cx - 38, cy - 18, cx + 38, cy + 18, ink, 4)
    c.line(cx - 38, cy + 18, cx + 38, cy - 18, ink, 4)
    for dx, dy in ((-38, -18), (38, -18), (-38, 18), (38, 18)):
        c.ring(cx + dx, cy + dy, 9, ink, 3)
    c.rect(cx - 18, cy - 9, 36, 18, ink)
    c.rect(cx - 7, cy - 4, 14, 8, light)
    c.ring(cx, cy, 53, accent, 5)
    c.line(cx - 37, cy - 37, cx + 37, cy + 37, accent, 5)


def pic_gaza(c: Canvas, cx: int, cy: int, accent: tuple[int, int, int],
             ink: tuple[int, int, int], light: tuple[int, int, int]) -> None:
    # Homes on one side, a long arrow, and three people on the other side.
    bx = cx - 82
    for i in range(2):
        x = bx + i * 31
        c.rect(x, cy - 10, 27, 42, mix(ink, light, 0.25))
        c.polygon([(x - 3, cy - 10), (x + 13, cy - 25), (x + 30, cy - 10)], ink)
        c.rect(x + 9, cy + 9, 9, 23, light)
    c.line(cx - 15, cy + 3, cx + 42, cy + 3, accent, 6)
    c.polygon([(cx + 54, cy + 3), (cx + 38, cy - 8), (cx + 38, cy + 14)], accent)
    for i in range(3):
        px = cx + 56 + i * 16
        c.disc(px, cy - 17, 6, ink)
        c.rect(px - 6, cy - 10, 12, 21, ink)
        c.line(px - 4, cy + 11, px - 6, cy + 25, ink, 3)
        c.line(px + 4, cy + 11, px + 6, cy + 25, ink, 3)


def pic_tariffs(c: Canvas, cx: int, cy: int, accent: tuple[int, int, int],
                ink: tuple[int, int, int], light: tuple[int, int, int]) -> None:
    # Container ship: stacked cargo boxes above a solid hull.
    for row in range(2):
        for col in range(4):
            x = cx - 66 + col * 34
            y = cy - 35 + row * 25
            c.rect(x, y, 30, 21, accent if (row + col) % 2 == 0 else mix(accent, ink, 0.25))
            c.line(x + 4, y + 4, x + 26, y + 4, light, 2)
    c.polygon(
        [(cx - 88, cy + 19), (cx + 88, cy + 19), (cx + 70, cy + 48), (cx - 68, cy + 48)],
        ink,
    )
    c.rect(cx - 88, cy + 16, 176, 5, accent)
    c.rect(cx + 40, cy - 51, 4, 66, ink)
    c.rect(cx + 44, cy - 51, 35, 4, ink)


def pic_nukes(c: Canvas, cx: int, cy: int, accent: tuple[int, int, int],
              ink: tuple[int, int, int], light: tuple[int, int, int]) -> None:
    for phi in (0.0, math.pi / 3, 2 * math.pi / 3):
        c.arc(cx, cy, 55, 22, phi, 0.0, 2 * math.pi, accent, 3)
    c.disc(cx, cy, 12, ink)
    c.disc(cx - 3, cy - 3, 4, light)


def pic_court(c: Canvas, cx: int, cy: int, accent: tuple[int, int, int],
              ink: tuple[int, int, int], light: tuple[int, int, int]) -> None:
    # Balanced scales of justice on a broad plinth.
    c.rect(cx - 4, cy - 36, 8, 74, ink)
    c.rect(cx - 52, cy + 36, 104, 9, ink)
    c.rect(cx - 60, cy + 45, 120, 7, accent)
    c.line(cx - 62, cy - 29, cx + 62, cy - 29, accent, 5)
    c.disc(cx, cy - 29, 7, accent)
    for side in (-1, 1):
        px = cx + side * 62
        c.line(px, cy - 26, px - 18, cy + 17, ink, 3)
        c.line(px, cy - 26, px + 18, cy + 17, ink, 3)
        c.line(px - 23, cy + 17, px + 23, cy + 17, accent, 5)
        c.line(px - 18, cy + 17, px - 12, cy + 28, ink, 3)
        c.line(px + 18, cy + 17, px + 12, cy + 28, ink, 3)
        c.line(px - 12, cy + 28, px + 12, cy + 28, ink, 3)


def pic_satellite(c: Canvas, cx: int, cy: int, accent: tuple[int, int, int],
                  ink: tuple[int, int, int], light: tuple[int, int, int]) -> None:
    # Central bus, two gridded solar wings and a dish antenna.
    c.rect(cx - 91, cy - 16, 60, 32, mix(accent, ink, 0.15))
    c.rect(cx + 31, cy - 16, 60, 32, mix(accent, ink, 0.15))
    for wx in (cx - 91, cx + 31):
        for k in range(1, 4):
            c.line(wx + k * 15, cy - 16, wx + k * 15, cy + 16, light, 2)
        c.line(wx, cy, wx + 60, cy, light, 2)
    c.rect(cx - 28, cy - 22, 56, 44, ink)
    c.rect(cx - 18, cy - 12, 36, 24, accent)
    c.line(cx, cy - 22, cx, cy - 44, ink, 3)
    c.arc(cx + 22, cy - 46, 24, 20, -0.5, math.pi * 1.05, math.pi * 1.95, accent, 4)
    c.disc(cx + 24, cy - 42, 4, ink)


def pic_trophy(c: Canvas, cx: int, cy: int, accent: tuple[int, int, int],
               ink: tuple[int, int, int], light: tuple[int, int, int]) -> None:
    # Cup, handles, plinth, and a ball with panel marks.
    c.polygon(
        [(cx - 34, cy - 37), (cx + 34, cy - 37), (cx + 22, cy + 8),
         (cx - 22, cy + 8)],
        accent,
    )
    c.arc(cx - 35, cy - 17, 17, 16, 0.0, math.pi * 0.5, math.pi * 1.5, accent, 4)
    c.arc(cx + 35, cy - 17, 17, 16, 0.0, -math.pi * 0.5, math.pi * 0.5, accent, 4)
    c.rect(cx - 6, cy + 8, 12, 24, ink)
    c.rect(cx - 28, cy + 32, 56, 8, accent)
    c.rect(cx - 34, cy + 40, 68, 7, ink)
    # Ball at the right edge of the panel.
    bx, by = cx + 78, cy + 13
    c.disc(bx, by, 20, ink)
    c.disc(bx, by, 8, light)
    for a in (0.0, 2.094, 4.189):
        c.line(
            bx + int(round(8 * math.cos(a))), by + int(round(8 * math.sin(a))),
            bx + int(round(19 * math.cos(a))), by + int(round(19 * math.sin(a))),
            light, 2,
        )


# ---------------------------------------------------------------------------
# Editorial content: eight grid stories, eight more in the ticker.
# Every visible word is a compressed statement of a fact reported in NEWS.md.
# ---------------------------------------------------------------------------

STORIES = [
    {
        "region": "CONGO",
        "accent": (31, 108, 114),
        "keyword": "EBOLA",
        "lines": ("12,000 CASES", "AID WORKERS OUT", "REBELS VS ARMY"),
        "pic": pic_ebola,
    },
    {
        "region": "EUROPE",
        "accent": (42, 63, 102),
        "keyword": "NO-FLY",
        "lines": ("POLAND PLANS ZONE", "DRONE INCURSIONS", "BLAMES RUSSIA"),
        "pic": pic_no_fly,
    },
    {
        "region": "MIDEAST",
        "accent": (168, 50, 50),
        "keyword": "GAZA",
        "lines": ("ISRAEL THREATENS", "TO DISPLACE 1M", "IF HAMAS DISARMS"),
        "pic": pic_gaza,
    },
    {
        "region": "US / TRADE",
        "accent": (163, 107, 27),
        "keyword": "TARIFFS",
        "lines": ("TRUMP PROPOSES", "20-40% ON 14", "TRADING PARTNERS"),
        "pic": pic_tariffs,
    },
    {
        "region": "N KOREA",
        "accent": (76, 74, 101),
        "keyword": "NUKES",
        "lines": ("KIM VOWS MORE", "NUCLEAR WEAPONS", "OVERTURE IGNORED"),
        "pic": pic_nukes,
    },
    {
        "region": "US COURTS",
        "accent": (53, 80, 107),
        "keyword": "GUILTY",
        "lines": ("HUAWEI CONVICTED", "TRADE SECRET PLOT", "BANK FRAUD"),
        "pic": pic_court,
    },
    {
        "region": "SPACE",
        "accent": (86, 59, 107),
        "keyword": "SPACEX",
        "lines": ("FCC OKS 1M", "SATELLITES", "FOR DATA CENTRES"),
        "pic": pic_satellite,
    },
    {
        "region": "SPORT",
        "accent": (46, 107, 79),
        "keyword": "SENEGAL",
        "lines": ("AFRICA CUP TITLE", "RETURNED", "COURT VS MOROCCO"),
        "pic": pic_trophy,
    },
]

TICKER_LINES = [
    "EGYPT HIGHWAY FIRE KILLS 31 | MYANMAR REJECTS ICJ ORDERS",
    "TECH INDEX NEARS BEAR MARKET | CHINA PROBES SHANGHAI CHIEF",
    "DEPARDIEU TRIAL: DENIAL | SPAIN SNAP VOTE: HOUSING",
    "STORMS HIT US THANKSGIVING | COLOMBIA: 20 HOSTAGES FREED",
]

# Layout constants (all inclusive of the explicit bounds checks below).
CARD_X0 = 29
CARD_W = 231
CARD_GAP_X = 14
ROW_Y = (200, 540)
CARD_H = 322
ROW_GAP_Y = 18
INNER_PAD = 12
HEADER_H = 36
PANEL_TOP = 36
PANEL_H = 148
TICKER_TOP = 878
TICKER_BOTTOM = 1014


def draw_masthead(c: Canvas) -> None:
    c.rect(0, 0, W, 104, INK)
    c.rect(0, 104, W, 4, GOLD)
    c.rect(0, 108, W, 58, RED)
    c.rect(0, 166, W, 3, GOLD)

    title = "WORLD NEWS"
    draw_text(c, title, (W - measure(title, 8)) // 2, 22, 8, WHITE,
              bounds=(0, 0, W, 104))
    date = "26 NOVEMBER 2026"
    draw_text(c, date, (W - measure(date, 5)) // 2, 119, 5, WHITE,
              bounds=(0, 108, W, 166))

    strap = "THE DAY IN EIGHT HEADLINES"
    draw_text(c, strap, (W - measure(strap, 2)) // 2, 176, 2, MUTED,
              bounds=(0, 169, W, 197))


def draw_card(c: Canvas, story: dict, col: int, row: int) -> None:
    x = CARD_X0 + col * (CARD_W + CARD_GAP_X)
    y = ROW_Y[row]
    accent = story["accent"]
    light = mix(accent, PAPER, 0.88)

    # Card shell and colour-coded region bar.
    c.rect(x, y, CARD_W, CARD_H, WHITE)
    c.frame(x, y, CARD_W, CARD_H, mix(INK, PAPER, 0.72), 2)
    c.rect(x + 2, y + 2, CARD_W - 4, HEADER_H - 2, accent)
    region_bounds = (x + INNER_PAD, y + 9,
                     x + CARD_W - INNER_PAD, y + HEADER_H - 4)
    draw_text(c, story["region"], x + INNER_PAD, y + 11, 2, WHITE,
              bounds=region_bounds)

    # Pictogram panel.
    px, py = x + 2, y + PANEL_TOP
    pw = CARD_W - 4
    c.rect(px, py, pw, PANEL_H, light)
    c.frame(px, py, pw, PANEL_H, mix(accent, PAPER, 0.62), 2)
    story["pic"](c, x + CARD_W // 2, y + 110, accent, INK, WHITE)

    # Keyword and three compact fact lines; each is measured before drawing.
    kw = story["keyword"]
    draw_text(c, kw, x + INNER_PAD, y + 194, 4, accent,
              bounds=(x + INNER_PAD, y + 190,
                      x + CARD_W - INNER_PAD, y + 224))
    for i, line in enumerate(story["lines"]):
        ly = y + 232 + i * 22
        draw_text(c, line, x + INNER_PAD, ly, 2, INK,
                  bounds=(x + INNER_PAD, ly - 2,
                          x + CARD_W - INNER_PAD, ly + 16))
    c.rect(x + INNER_PAD, y + 306, CARD_W - 2 * INNER_PAD, 3, accent)


def draw_ticker(c: Canvas) -> None:
    c.rect(0, TICKER_TOP, W, TICKER_BOTTOM - TICKER_TOP, INK)
    c.rect(0, TICKER_TOP, W, 4, RED)
    c.rect(0, TICKER_BOTTOM, W, 3, GOLD)

    c.rect(20, TICKER_TOP + 24, 5, 86, RED)
    draw_text(c, "MORE", 38, TICKER_TOP + 28, 3, WHITE,
              bounds=(32, TICKER_TOP + 20, 180, TICKER_TOP + 58))
    draw_text(c, "HEADLINES", 38, TICKER_TOP + 68, 2, GOLD,
              bounds=(32, TICKER_TOP + 60, 180, TICKER_TOP + 92))

    tx = 196
    tw = W - tx - 18
    for i, line in enumerate(TICKER_LINES):
        ty = TICKER_TOP + 12 + i * 28
        draw_text(c, line, tx, ty, 2, WHITE,
                  bounds=(tx, ty - 2, tx + tw, ty + 16))
        if i < len(TICKER_LINES) - 1:
            c.rect(tx, ty + 20, tw, 1, mix(INK, WHITE, 0.22))


def render() -> Canvas:
    c = Canvas(W, H, PAPER)
    draw_masthead(c)
    for i, story in enumerate(STORIES):
        draw_card(c, story, i % 4, i // 4)
    draw_ticker(c)
    return c


def main() -> None:
    out_dir = Path(os.environ.get("OUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    png = render().png_bytes()
    if len(png) > 1024 * 1024:
        raise RuntimeError(f"PNG too large: {len(png)} bytes")
    destination = out_dir / "entry.png"
    destination.write_bytes(png)
    digest = hashlib.sha256(png).hexdigest()
    print(f"wrote {destination} ({len(png)} bytes, sha256 {digest})")


if __name__ == "__main__":
    main()
