"""The Agreed Wrapped card: a member's year in fine print as a shareable PNG, in three looks.

It draws numbers from `WrappedStats` and fixed copy only, never model output, and the same stats
always give the same bytes.
"""

from __future__ import annotations

import io
import math
import re
from functools import cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.wrapped import WrappedStats

SIZE = (1080, 1350)
STYLES = ("docket", "poster", "receipt")
DEFAULT_STYLE = "docket"
DISSENT = "I respectfully dissent."
FOOTER = "Fine Print · information, not legal advice"

FONTS = Path(__file__).parent / "assets" / "fonts"
SERIF, SERIF_ITALIC = "DMSerifDisplay-Regular.ttf", "DMSerifDisplay-Italic.ttf"
SANS, SANS_BOLD = "IBMPlexSans-Regular.ttf", "IBMPlexSans-Bold.ttf"
MONO, MONO_BOLD = "IBMPlexMono-Regular.ttf", "IBMPlexMono-Bold.ttf"
ELLIPSIS = "…"
W, H = SIZE


# --- The words ------------------------------------------------------------------------------------

def _plural(n: int, word: str) -> str:
    return f"{n:,} {word}" + ("" if n == 1 else "s")


def _hours(h: float) -> tuple[str, str]:
    """The reading time in words, and as the receipt's short tally, from `h` rounded to a tenth."""
    tenths = math.floor(h * 10 + 0.5)
    if tenths >= 100:
        n = str(math.floor(tenths / 10 + 0.5))
        return f"{n} hours", f"{n} HRS"
    if tenths > 10:
        return f"{tenths / 10:.1f} hours", f"{tenths / 10:.1f} HRS"
    return ("1 hour", "1 HR") if tenths == 10 else ("under an hour", "<1 HR")


def _items(stats: WrappedStats) -> list[tuple[str, str]]:
    """Each sentence with its tally, the figure the receipt prints in its price column."""
    hours, tally = _hours(stats.hours)
    out = [
        (f"You agreed to {stats.words:,} words across {_plural(stats.services, 'service')}.", f"{stats.words:,}"),
        (f"Reading them would take {hours}.", tally),
    ]
    if stats.changes:
        verb = "change that mattered" if stats.changes == 1 else "changes that mattered"
        cats = "".join(f" · {n} {cat.replace('_', ' ')}" for cat, n in stats.top)
        out.append((f"{stats.changes:,} {verb}{cats}", f"{stats.changes:,}"))
    else:
        out.append(("Nothing that mattered changed this year.", "0"))
    if stats.deadlines:
        out.append((f"{_plural(stats.deadlines, 'opt-out deadline')} caught", f"{stats.deadlines:,}"))
    if stats.comparison:
        percent = re.search(r"\d+(?:\.\d+)?%", stats.comparison)
        out.append((stats.comparison, percent.group() if percent else "*"))
    return out


def lines(stats: WrappedStats) -> list[str]:
    """The sentences every look draws, in order."""
    return [text for text, _ in _items(stats)]


def _harshest(stats: WrappedStats, name: str, upper: bool = False) -> str:
    """The harshest change's line, or nothing when there is none or the font cannot draw all of it
    (it quotes a heading from a real document, so it can hold anything)."""
    text = f"Harshest change: {stats.harshest}" if stats.harshest else ""
    text = text.upper() if upper else text
    return text if drawable(text, name) else ""


# --- Type -----------------------------------------------------------------------------------------

@cache
def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), size)


@cache
def _has_glyph(name: str, char: str) -> bool:
    """Whether the font draws `char` itself rather than its empty box."""
    f = font(name, 32)
    box = f.getmask("\U0010fffd")  # a private-use code point no font here maps
    mask = f.getmask(char)
    return char.isspace() or (mask.size, bytes(mask)) != (box.size, bytes(box))


def drawable(text: str, name: str) -> bool:
    return all(_has_glyph(name, c) for c in set(text))


def width(text: str, f: ImageFont.FreeTypeFont, tracking: float = 0) -> float:
    return f.getlength(text) + tracking * max(len(text) - 1, 0)


# More characters than any line of the card could hold: it is 1,080 px wide and even a space is 3 px
# at 12 px, the smallest size any look uses. Text this long is cut before it is measured.
LONGEST = 1_000


def cut(text: str, f: ImageFont.FreeTypeFont, room: float) -> str:
    """The text, cut with an ellipsis so it fits in `room` pixels.

    It keeps the longest prefix that fits with the ellipsis, found by halving, so it measures at
    most a dozen or so times whatever the length of `text`."""
    if len(text) <= LONGEST and width(text, f) <= room:
        return text
    text = text[:LONGEST]
    lo, hi = 0, len(text)  # the longest prefix that fits has a length in lo..hi; an empty one always does
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if width(text[:mid].rstrip() + ELLIPSIS, f) <= room:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ELLIPSIS


_NUMBER = re.compile(r"[<\d][\d,.%]*")
_WORD = re.compile(r"under an hour\S*|\S+", re.IGNORECASE)  # "under an hour" reads as one quantity


def _units(text: str) -> list[str]:
    """The pieces a line may break between. A count stays with the word it counts, and each item
    after a ` · ` (a category with its count, such as "· 120 data sharing") is one piece."""
    head, *items = text.split(" · ")
    units: list[str] = []
    glue = False
    for word in _WORD.findall(head):
        if units and glue:
            units[-1] += " " + word
        else:
            units.append(word)
        glue = bool(_NUMBER.fullmatch(word))
    return units + [f"· {item}" for item in items]


def _row(units: list[str]) -> str:
    """A row of pieces as text: a row that starts with an item drops its `·`, as the break already
    separates it from the item before."""
    text = " ".join(units)
    return text.removeprefix("· ")


def _greedy(units: list[str], f: ImageFont.FreeTypeFont, room: float) -> list[list[str]]:
    """Fill rows piece by piece, then keep a lone last piece company if it fits and the row above
    keeps at least two pieces."""
    rows: list[list[str]] = []
    for unit in units:
        if rows and width(_row([*rows[-1], unit]), f) <= room:
            rows[-1].append(unit)
        else:
            rows.append([unit])
    if len(rows) > 1 and len(rows[-1]) == 1 and len(rows[-2]) > 2:
        moved = [rows[-2][-1], *rows[-1]]
        if width(_row(moved), f) <= room:
            rows[-2], rows[-1] = rows[-2][:-1], moved
    return rows


def wrap(text: str, f: ImageFont.FreeTypeFont, room: float) -> list[str]:
    """Word wrap to `room` pixels, cutting anything wider than the room on its own. A line with
    items breaks before its first item when that costs no extra row, so the items read together."""
    units = _units(text)
    rows = _greedy(units, f, room)
    first = next((i for i, u in enumerate(units) if u.startswith("· ")), 0)
    if len(rows) > 1 and first:
        split = _greedy(units[:first], f, room) + _greedy(units[first:], f, room)
        rows = split if len(split) <= len(rows) else rows
    return [cut(_row(r), f, room) for r in rows]


def fitted(text: str, name: str, room: float, size: int, smallest: int = 12, tracking: float = 0) -> ImageFont.FreeTypeFont:
    """The font at `size`, or smaller (down to `smallest`) until `text` fits in `room` pixels."""
    while size > smallest and width(text, font(name, size), tracking) > room:
        size -= 1
    return font(name, size)


class Pen:
    """Draws on an image, or with no image only measures, so a look can lay itself out first."""

    def __init__(self, image: Image.Image | None) -> None:
        self.d = ImageDraw.Draw(image) if image else None

    def text(self, xy: tuple[float, float], text: str, f: ImageFont.FreeTypeFont, fill: str,
             anchor: str = "la", tracking: float = 0) -> None:
        """Draw text; `tracking` spaces the letters, and the anchor's first letter (l, m or r) still
        places the whole run."""
        if not self.d:
            return
        if not tracking:
            self.d.text(xy, text, font=f, fill=fill, anchor=anchor)
            return
        x, y = xy
        x -= {"l": 0, "m": width(text, f, tracking) / 2, "r": width(text, f, tracking)}[anchor[0]]
        for ch in text:
            self.d.text((x, y), ch, font=f, fill=fill, anchor="l" + anchor[1])
            x += f.getlength(ch) + tracking

    def rows(self, x: float, y: float, rows: list[str], f: ImageFont.FreeTypeFont, fill: str, leading: float) -> float:
        """Draw wrapped rows from the top `y`; return the y below the last row."""
        for row in rows:
            self.text((x, y), row, f, fill)
            y += leading
        return y

    def rule(self, x0: float, x1: float, y: float, fill: str, w: int = 2) -> None:
        if self.d:
            self.d.line([(x0, y), (x1, y)], fill=fill, width=w)

    def box(self, xy: tuple[float, float, float, float], fill: str) -> None:
        if self.d:
            self.d.rectangle(xy, fill=fill)


def _harsh_line(p: Pen, stats: WrappedStats, x: float, y: float, room: float, name: str, fill: str,
                size: int = 28, upper: bool = False) -> float:
    """Draw the harshest change as one line, if there is one to draw; return the y below."""
    if not (text := _harshest(stats, name, upper)):
        return y
    f = fitted(text, name, room, size, smallest=size - 2)
    p.text((x, y), cut(text, f, room), f, fill)
    return y + size * 1.6


def _png(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, "PNG", optimize=True)
    return buf.getvalue()


# --- docket: a court filing -----------------------------------------------------------------------

def _docket(stats: WrappedStats, body: int, extra: float) -> tuple[Image.Image, float]:
    paper, ink, faint, red = "#F3EDDF", "#1F1B16", "#968D7E", "#7B2424"
    im = Image.new("RGB", SIZE, paper)
    p = Pen(im)
    left, right = 190, 900

    # Pleading paper: numbered lines down a double rule on the left, a single rule on the right.
    for x in (150, 157, 940):
        p.d.line([(x, 0), (x, H)], fill=faint, width=2)
    for i in range(1, 29):
        p.text((128, 64 + (i - 1) * 44), str(i), font(MONO, 20), faint, "ra")

    # Caption block.
    p.text((left, 88), "IN THE COURT OF FINE PRINT", font(SANS_BOLD, 22), ink, tracking=4)
    p.rule(left, right, 128, ink)
    cap, y = font(SERIF, 38), 150
    p.text((left, y), "In the matter of", font(SERIF_ITALIC, 34), ink)
    p.text((left, y + 50), "YOUR TERMS OF", cap, ink)
    p.text((left, y + 98), "SERVICE", cap, ink)
    for k in range(4):
        p.text((560, y + k * 42), ")", font(SERIF, 34), ink)
    p.text((610, y + 4), "Docket No.", font(SANS, 24), faint)
    p.text((610, y + 38), f"FP-{stats.year}", font(SERIF, 38), ink)
    p.text((610, y + 100), _plural(stats.services, "service"), font(SANS, 24), faint)
    p.text((610, y + 130), _plural(stats.documents, "document"), font(SANS, 24), faint)
    p.rule(left, right, 336, ink)

    title = f"AGREED WRAPPED {stats.year}"
    p.text(((left + right) / 2, 366), title, fitted(title, SERIF, right - left, 84), ink, "mt")
    p.rule(left, right, 462, ink, 3)
    p.rule(left, right, 470, ink, 1)

    # Findings, as numbered paragraphs.
    f, lead, y = font(SERIF, body), body * 1.3, 510 + extra
    for n, line in enumerate(lines(stats), 1):
        p.text((left, y), f"{n}.", f, red)
        y = p.rows(left + 56, y, wrap(line, f, right - left - 56), f, ink, lead) + body * 0.55 + extra
    y = _harsh_line(p, stats, left + 56, y + 6, right - left - 56, SANS, "#5E574C")

    # The dissent, signed.
    sig = font(SERIF_ITALIC, 64)
    p.text((right, 1150), DISSENT, sig, ink, "rs")
    p.rule(right - sig.getlength(DISSENT) - 24, right, 1172, ink)
    p.text((right, 1188), "THE UNDERSIGNED MEMBER", font(SANS_BOLD, 18), faint, "ra", tracking=3)
    p.text(((left + right) / 2, 1268), FOOTER, font(SANS, 24), faint, "ms")
    return im, y


# --- poster: a bold year in review ----------------------------------------------------------------

def _poster(stats: WrappedStats, body: int, extra: float) -> tuple[Image.Image, float]:
    bg, ink, dim, line, lime = "#101114", "#F4F4F0", "#9A9CA3", "#2C2E35", "#D4FF3A"
    im = Image.new("RGB", SIZE, bg)
    p = Pen(im)
    left, right = 80, 1000

    p.text((W - 10, 300), "§", font(SERIF, 900), "#191B20", "rs")
    title = f"AGREED WRAPPED {stats.year}"
    p.text((left, 92), title, fitted(title, SANS_BOLD, right - left, 40, tracking=5), lime, tracking=5)

    number = f"{stats.words:,}"
    big = fitted(number, SANS_BOLD, right - left, 270)
    p.text((left - big.size * 0.04, 160), number, big, ink)
    y = 160 + big.getbbox(number)[3] + 24
    p.text((left, y), "WORDS OF FINE PRINT, AGREED TO", font(SANS_BOLD, 30), lime, tracking=4)
    y += 84 + extra

    f, lead = font(SANS, body), body * 1.32
    for text in lines(stats):
        p.rule(left, right, y, line)
        y = p.rows(left, y + body * 0.6 + extra / 2, wrap(text, f, right - left), f, ink, lead) + body * 0.45 + extra / 2
    if _harshest(stats, SANS):
        p.rule(left, right, y, line)
        y = _harsh_line(p, stats, left, y + 26, right - left, SANS, dim)

    p.text((left, 1180), DISSENT, fitted(DISSENT, SANS_BOLD, right - left, 76), lime, "ls")
    p.text((left, 1268), FOOTER, font(SANS, 24), dim, "ls")
    return im, y


# --- receipt: a till receipt ----------------------------------------------------------------------

def _receipt_contents(p: Pen, stats: WrappedStats, body: int, left: float, right: float, y: float) -> float:
    ink, dim = "#24221F", "#86827A"
    mid = (left + right) / 2
    f, bold, small = font(MONO, body), font(MONO_BOLD, body), font(MONO, 24)
    dot = f.getlength(".")

    def dashes(yy: float) -> None:
        p.text((mid, yy), "-" * int((right - left) / small.getlength("-")), small, dim, "mm")

    p.text((mid, y), "FINE PRINT", font(MONO_BOLD, 44), ink, "mt", tracking=6)
    title = f"AGREED WRAPPED {stats.year}"
    p.text((mid, y + 70), title, fitted(title, MONO_BOLD, right - left, 32), ink, "mt")
    p.text((mid, y + 118), "*** MEMBER COPY ***", small, dim, "mt")
    dashes(y + 176)
    y += 216

    for text, tally in _items(stats):
        price = 4 * dot + f.getlength(" " + tally)  # the room a price and a short leader need
        rows = wrap(text.upper(), f, right - left)
        if f.getlength(rows[-1]) + price > right - left:  # no room for the price on the last row:
            narrow = wrap(text.upper(), f, right - left - price)  # wrap narrower, or give it a row
            rows = narrow if len(narrow) <= len(rows) + 1 else [*rows, ""]
        for row in rows[:-1]:
            p.text((left, y), row, f, ink)
            y += body * 1.36
        last = rows[-1]
        p.text((left, y), last, f, ink)
        start = f.getlength(last + " ") if last else 0
        p.text((left + start, y), "." * (int((right - left - start - f.getlength(tally)) / dot) - 1), f, dim)
        p.text((right, y), tally, bold, ink, "ra")
        y += body * 1.36 + body * 0.5

    y += 12  # match the space under the rule above the items
    dashes(y)
    p.text((left, y + 30), "TOTAL", font(MONO_BOLD, 30), ink)
    p.text((left, y + 80), DISSENT.upper(), fitted(DISSENT.upper(), MONO_BOLD, right - left, 42), ink)
    dashes(y + 160)
    y = _harsh_line(p, stats, left, y + 196, right - left, MONO, ink, size=24, upper=True) + 20

    bars, x, seed = [], 0, stats.words * 31 + stats.changes * 7 + stats.year
    while x < right - left - 80:  # a barcode, the same for the same numbers
        seed = (seed * 1103515245 + 12345) % 2**31
        bars.append((x, 2 + seed % 4 * 2))
        x += bars[-1][1] + 3 + (seed >> 8) % 3 * 2
    x0 = mid - x / 2
    for bx, bar in bars:
        p.box((x0 + bx, y, x0 + bx + bar - 1, y + 90), ink)
    p.text((mid, y + 124), FOOTER, fitted(FOOTER, MONO, right - left, 22), dim, "mt")
    return y + 154


def _torn(x0: float, x1: float, y0: float, y1: float, tooth: int = 20) -> list[tuple[float, float]]:
    """The outline of a strip of paper with zig-zag torn ends."""
    n = round((x1 - x0) / tooth)
    step = (x1 - x0) / (2 * n)
    top = [(x0 + i * step, y0 + (i % 2) * tooth / 2) for i in range(2 * n + 1)]
    bottom = [(x0 + i * step, y1 - (i % 2) * tooth / 2) for i in range(2 * n, -1, -1)]
    return top + bottom


def _receipt(stats: WrappedStats, body: int, extra: float) -> tuple[Image.Image, float]:
    bg, paper, shade = "#E4553B", "#FBFAF5", "#9E3523"
    left, right = 210, 870  # the text column; the paper reaches 60 px beyond it each side
    pad = 72
    height = _receipt_contents(Pen(None), stats, body, left, right, 0) + 2 * pad
    top = max((H - height) / 2, 50)
    outline = _torn(left - 60, right + 60, top, top + height)

    im = Image.new("RGB", SIZE, bg)
    shadow = Image.new("L", SIZE, 0)
    ImageDraw.Draw(shadow).polygon([(x + 10, y + 16) for x, y in outline], fill=150)
    im.paste(shade, mask=shadow.filter(ImageFilter.GaussianBlur(14)))
    ImageDraw.Draw(im).polygon(outline, fill=paper)
    _receipt_contents(Pen(im), stats, body, left, right, top + pad)
    return im, top + height


# The body size each look starts from, and how far down its findings may run before the dissent.
_LOOKS = {"docket": (_docket, 40, 1040), "poster": (_poster, 40, 1070), "receipt": (_receipt, 30, H - 50)}


def render(stats: WrappedStats, style: str = DEFAULT_STYLE) -> bytes:
    """The card as PNG bytes, the same for the same stats every time."""
    if style not in STYLES:
        raise ValueError(f"unknown card style {style!r}; expected one of {', '.join(STYLES)}")
    look, body, limit = _LOOKS[style]
    image, bottom = look(stats, body, 0)
    while bottom > limit and body > 26:  # shrink the findings until they clear the dissent
        body -= 2
        image, bottom = look(stats, body, 0)
    if style != "receipt" and bottom < limit:  # spread a short year's findings over the space
        image, _ = look(stats, body, min((limit - bottom) / (len(lines(stats)) + 1), 36))
    return _png(image)
