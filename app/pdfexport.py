"""Arabic RTL PDF rendering (summary sheets and exams) with reportlab.

Arabic needs shaping + bidi before it can be drawn, so every string goes through
`shape()` and every line is measured after shaping.
"""
import os

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib.colors import HexColor, Color
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = os.path.join(HERE, "fonts")

INK = HexColor("#1F2A28")
MUTED = HexColor("#5B6B67")
ACCENT = HexColor("#1E7A63")
ACCENT_SOFT = HexColor("#E7F3EE")
LINE = HexColor("#DCE5E1")
PAPER = HexColor("#FFFFFF")

W, H = A4
M = 52

_reshaper = arabic_reshaper.ArabicReshaper(
    configuration={"delete_harakat": True, "support_ligatures": True, "shift_harakat_position": False}
)
_REGISTERED = False


def register_fonts():
    global _REGISTERED
    if _REGISTERED:
        return
    # reportlab cannot subset the Kufi faces (every glyph renders as a box),
    # so headings use the bold Naskh face, which shapes correctly.
    pairs = [
        ("NoorBody", "DejaVuSans.ttf"),
        ("NoorBodyBold", "DejaVuSans-Bold.ttf"),
        ("NoorHead", "DejaVuSans-Bold.ttf"),
        ("NoorHeadReg", "DejaVuSans.ttf"),
        ("NoorLatin", "DejaVuSans.ttf"),
    ]
    for name, fn in pairs:
        path = os.path.join(FONTS, fn)
        if os.path.exists(path):
            pdfmetrics.registerFont(TTFont(name, path))
    _REGISTERED = True


_CHARMAP = {
    "\u2013": "-", "\u2014": "-", "\u2012": "-", "\u2212": "-",
    "\u00b7": "\u2022", "\u2022": "-", "\u200f": "", "\u200e": "",
    "\u00a0": " ", "\u2066": "", "\u2067": "", "\u2069": "",
}


_BIDI_CTRL = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f"


def shape(text):
    """Shape Arabic and resolve the bidi order, then strip the control
    characters python-bidi inserts (they are not in the font and print as boxes)."""
    if text is None:
        return ""
    text = str(text)
    for k, v in _CHARMAP.items():
        text = text.replace(k, v)
    try:
        out = get_display(_reshaper.reshape(text))
    except Exception:
        out = text
    for ch in _BIDI_CTRL:
        out = out.replace(ch, "")
    return out


def _width(txt, font, size):
    return pdfmetrics.stringWidth(txt, font, size)


def wrap(text, font, size, max_w):
    """Wrap logical text into visual lines, measured after shaping."""
    lines = []
    for para in str(text).split("\n"):
        words = para.split()
        if not words:
            lines.append("")
            continue
        cur = ""
        for w in words:
            cand = f"{cur} {w}".strip()
            if _width(shape(cand), font, size) <= max_w or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
    return lines


class Doc:
    def __init__(self, path, title, subtitle="", footer="", accent=ACCENT):
        register_fonts()
        self.c = canvas.Canvas(path, pagesize=A4)
        self.c.setTitle(title)
        self.path = path
        self.title = title
        self.subtitle = subtitle
        self.footer = footer
        self.accent = accent
        self.page = 1
        self.y = H - M
        self._chrome()

    # -- page furniture -----------------------------------------------------
    def _chrome(self):
        c = self.c
        c.setFillColor(self.accent)
        c.rect(0, H - 6, W, 6, stroke=0, fill=1)
        c.setFont("NoorHeadReg", 8.5)
        c.setFillColor(MUTED)
        if self.title:
            t = shape(self.title)[:70]
            c.drawRightString(W - M, H - 26, t)
        c.setStrokeColor(LINE)
        c.setLineWidth(0.7)
        c.line(M, 40, W - M, 40)
        c.setFont("NoorLatin", 8)
        c.setFillColor(MUTED)
        c.drawCentredString(W / 2, 26, f"{self.page}")
        if self.footer:
            c.drawRightString(W - M, 26, shape(self.footer)[:70])
        c.setFont("NoorLatin", 8)
        c.setFillColor(HexColor("#9AA8A4"))
        c.drawString(M, 26, "Noor")
        self.y = H - 56

    def new_page(self):
        self.c.showPage()
        self.page += 1
        self._chrome()

    def need(self, h):
        if self.y - h < 66:
            self.new_page()

    # -- blocks -------------------------------------------------------------
    def title_block(self, kicker, heading, meta_lines):
        self.need(120)
        c = self.c
        c.setFillColor(ACCENT_SOFT)
        c.roundRect(M, self.y - 96, W - 2 * M, 96, 14, stroke=0, fill=1)
        c.setFillColor(self.accent)
        c.setFont("NoorHeadReg", 9)
        c.drawRightString(W - M - 18, self.y - 26, shape(kicker))
        c.setFillColor(INK)
        c.setFont("NoorHead", 17)
        head = shape(heading)
        c.drawRightString(W - M - 18, self.y - 52, head[:70])
        c.setFont("NoorBody", 9.5)
        c.setFillColor(MUTED)
        y = self.y - 72
        for line in meta_lines[:2]:
            c.drawRightString(W - M - 18, y, shape(line)[:95])
            y -= 13
        self.y -= 118

    def h2(self, text, num=None):
        self.need(46)
        c = self.c
        y = self.y
        c.setFillColor(self.accent)
        c.roundRect(W - M - 6, y - 15, 6, 15, 3, stroke=0, fill=1)
        c.setFillColor(INK)
        c.setFont("NoorHead", 12.5)
        c.drawRightString(W - M - 16, y - 13, shape(text)[:80])
        self.y -= 30

    def para(self, text, size=10.5, color=INK, font="NoorBody", leading=None, indent=0):
        leading = leading or size * 1.85
        lines = wrap(text, font, size, W - 2 * M - indent)
        c = self.c
        c.setFont(font, size)
        c.setFillColor(color)
        for line in lines:
            self.need(leading)
            c.setFont(font, size)
            c.setFillColor(color)
            c.drawRightString(W - M - indent, self.y - size, shape(line))
            self.y -= leading
        self.y -= 4

    def bullets(self, items, size=10.3):
        c = self.c
        for it in items:
            lines = wrap(it, "NoorBody", size, W - 2 * M - 22)
            if not lines:
                continue
            self.need(len(lines) * size * 1.8 + 8)
            c.setFillColor(self.accent)
            c.circle(W - M - 6, self.y - size + 2.5, 2.1, stroke=0, fill=1)
            for i, line in enumerate(lines):
                if i:
                    self.need(size * 1.8)
                c.setFont("NoorBody", size)
                c.setFillColor(INK)
                c.drawRightString(W - M - 18, self.y - size, shape(line))
                self.y -= size * 1.8
            self.y -= 5

    def term_table(self, terms):
        c = self.c
        for t in terms:
            term = str(t.get("term", ""))
            meaning = str(t.get("meaning", ""))
            if not term and not meaning:
                continue
            lines = wrap(f"{term}: {meaning}", "NoorBody", 9.8, W - 2 * M - 24)
            h = max(34, len(lines) * 17 + 14)
            self.need(h + 6)
            c.setFillColor(HexColor("#F6FAF8"))
            c.setStrokeColor(LINE)
            c.roundRect(M, self.y - h, W - 2 * M, h, 8, stroke=1, fill=1)
            yy = self.y - 18
            for line in lines:
                c.setFont("NoorBody", 9.8)
                c.setFillColor(INK)
                c.drawRightString(W - M - 12, yy, shape(line))
                yy -= 17
            self.y -= h + 6

    def callout(self, text, label="ملاحظة"):
        lines = wrap(text, "NoorBody", 9.8, W - 2 * M - 40)
        h = len(lines) * 17 + 30
        self.need(h + 8)
        c = self.c
        c.setFillColor(ACCENT_SOFT)
        c.roundRect(M, self.y - h, W - 2 * M, h, 10, stroke=0, fill=1)
        c.setFillColor(self.accent)
        c.setFont("NoorHeadReg", 8.5)
        c.drawRightString(W - M - 14, self.y - 16, shape(label))
        yy = self.y - 32
        for line in lines:
            c.setFont("NoorBody", 9.8)
            c.setFillColor(INK)
            c.drawRightString(W - M - 14, yy, shape(line))
            yy -= 17
        self.y -= h + 10

    def rule(self):
        self.need(14)
        self.c.setStrokeColor(LINE)
        self.c.setLineWidth(0.7)
        self.c.line(M, self.y, W - M, self.y)
        self.y -= 16

    def save(self):
        self.c.save()
        return self.path
