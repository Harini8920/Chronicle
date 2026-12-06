"""
CHRONICLE report engine.

Draws every page of an event report at the coordinates measured from the
original 49-page AR/VR Club master report (A4, points, origin top-left in the
helpers below).  The engine is deliberately free of database code: it receives
plain dictionaries so it can be unit-tested and reused by the DOCX exporter.

Standard event structure
    1  Cover                         2  Official circular
    3  Event poster + resource persons
    4  Event highlights              5  Event snapshots + approval
Optional extra pages (only when content exists)
    extra posters, more resource persons, photo gallery, event details,
    supporting documents, continuation of long text.
"""
from __future__ import annotations

import datetime as dt
import io
import re
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from PIL import Image, ImageOps
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import registerFontFamily
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

# --------------------------------------------------------------------------
# Fonts
# --------------------------------------------------------------------------
FONT_DIR = Path(__file__).parent / "fonts"


def _register_fonts():
    if "Sans" in pdfmetrics.getRegisteredFontNames():
        return
    spec = {
        "Sans": "LiberationSans-Regular.ttf",
        "Sans-Bold": "LiberationSans-Bold.ttf",
        "Sans-Italic": "LiberationSans-Italic.ttf",
        "Sans-BoldItalic": "LiberationSans-BoldItalic.ttf",
        "Serif": "LiberationSerif-Regular.ttf",
        "Serif-Bold": "LiberationSerif-Bold.ttf",
        "Serif-Italic": "LiberationSerif-Italic.ttf",
        "Serif-BoldItalic": "LiberationSerif-BoldItalic.ttf",
        "Black": "ArchivoBlack-Regular.ttf",
    }
    for name, filename in spec.items():
        pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / filename)))
    registerFontFamily("Sans", normal="Sans", bold="Sans-Bold",
                       italic="Sans-Italic", boldItalic="Sans-BoldItalic")
    registerFontFamily("Serif", normal="Serif", bold="Serif-Bold",
                       italic="Serif-Italic", boldItalic="Serif-BoldItalic")
    registerFontFamily("Black", normal="Black", bold="Black",
                       italic="Black", boldItalic="Black")


_register_fonts()

# --------------------------------------------------------------------------
# Design constants (measured from the master PDF)
# --------------------------------------------------------------------------
W, H = A4  # 595.28 x 841.89
INK = colors.HexColor("#111827")
INK2 = colors.HexColor("#192133")
GREY = colors.HexColor("#6B7280")
BLUE = colors.HexColor("#2563EB")
BLUE2 = colors.HexColor("#2566FF")
LINE = colors.HexColor("#E5E7EB")
MARGIN_L = 39.6
MARGIN_R = 555.8
CONTENT_W = MARGIN_R - MARGIN_L

DEFAULT_TAGLINE = "Interaction \u2022 Participation \u2022 Learning"

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def esc(value) -> str:
    return xml_escape(str(value or "")).replace("\n", "<br/>")


def parse_date(value):
    """Return datetime.date for ISO (YYYY-MM-DD) or DD/MM/YYYY style input."""
    s = (value or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return dt.datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def date_slash(value) -> str:
    d = parse_date(value)
    return d.strftime("%d/%m/%Y") if d else (value or "")


def date_dash(value) -> str:
    d = parse_date(value)
    return d.strftime("%d-%m-%Y") if d else (value or "")


def date_long(start, end=None) -> str:
    a, b = parse_date(start), parse_date(end)
    if a and b and b != a:
        return f"{a.day:02d} {MONTHS[a.month - 1]} {a.year} \u2013 {b.day:02d} {MONTHS[b.month - 1]} {b.year}"
    if a:
        return f"{a.day} {MONTHS[a.month - 1]}, {a.year}"
    return start or ""


def ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return suffix


def circular_default_date(start):
    d = parse_date(start)
    return (d - dt.timedelta(days=1)).strftime("%d-%m-%Y") if d else ""


def time_upper(value) -> str:
    s = (value or "").strip()
    s = re.sub(r"\s*[\u2013\u2014-]\s*", " TO ", s)
    return s.upper() if s else ""


def split_title_text(line: str):
    """'Title - text' / 'Title – text' -> (title, text).  No separator -> ('', line)."""
    m = re.match(r"^\s*(.+?)\s+[\u2013\u2014-]\s+(.*)$", line)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return "", line.strip()


def non_empty_lines(text):
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip()]


def is_auto_caption(asset) -> bool:
    cap = (asset.get("caption") or "").strip()
    if not cap:
        return True
    stem = Path(asset.get("filename") or "").stem
    norm = lambda s: re.sub(r"[\s_\-]+", " ", s).strip().lower()
    return norm(cap) == norm(stem)


# --------------------------------------------------------------------------
# Image preparation (EXIF-aware, size-capped, never distorted)
# --------------------------------------------------------------------------
@lru_cache(maxsize=512)
def _prepared_image(path: str, mtime: float, max_edge: int, keep_alpha: bool):
    with Image.open(path) as src:
        img = ImageOps.exif_transpose(src)
        has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
        if keep_alpha and has_alpha:
            img = img.convert("RGBA")
            fmt = "PNG"
        else:
            if has_alpha:
                base = Image.new("RGB", img.size, (255, 255, 255))
                rgba = img.convert("RGBA")
                base.paste(rgba, mask=rgba.split()[3])
                img = base
            else:
                img = img.convert("RGB")
            fmt = "JPEG"
        if max(img.size) > max_edge:
            img.thumbnail((max_edge, max_edge), Image.LANCZOS)
        buf = io.BytesIO()
        if fmt == "PNG":
            img.save(buf, format="PNG", optimize=True)
        else:
            img.save(buf, format="JPEG", quality=88, optimize=True)
        return buf.getvalue(), img.size[0], img.size[1]


def prepare(path, max_edge=2200, keep_alpha=False):
    p = Path(path)
    return _prepared_image(str(p), p.stat().st_mtime, max_edge, keep_alpha)


def image_size(path):
    try:
        _, w, h = prepare(path)
        return w, h
    except Exception:
        return None


def fit(w, h, bw, bh):
    s = min(bw / w, bh / h)
    return w * s, h * s


# --------------------------------------------------------------------------
# Paragraph styles
# --------------------------------------------------------------------------
def _style(name, font, size, leading, color=colors.black, align=0, **kw):
    return ParagraphStyle(name, fontName=font, fontSize=size, leading=leading,
                          textColor=color, alignment=align, **kw)


ST_CIRC = _style("circ", "Serif", 9, 10, colors.black)
ST_SERIF = _style("serif", "Serif", 9.9, 12.05, colors.black)
ST_SANS = _style("sans", "Sans", 9.9, 12.0, colors.black)
ST_KEY = _style("key", "Serif", 9.9, 12.05, colors.black)


# --------------------------------------------------------------------------
# Renderer
# --------------------------------------------------------------------------
class Renderer:
    """Stateful page writer.  Coordinates passed in are measured from the TOP."""

    def __init__(self, ctx: dict, page_start: int = 1, total_pages: int = 1):
        self.ctx = ctx
        self.page_start = page_start
        self.total = total_pages
        self.buf = io.BytesIO()
        self.c = canvas.Canvas(self.buf, pagesize=A4, pageCompression=1)
        self.c.setTitle(ctx.get("pdf_title", "Monthly Activity Report"))
        self.c.setAuthor(f'{ctx["institution"]} \u2014 {ctx["club"]}')
        self.count = 0
        self.club = ctx["club"].upper()
        self.inst = ctx["institution"].upper()

    # ---- page management ------------------------------------------------
    def new_page(self):
        if self.count:
            self.c.showPage()
        self.count += 1
        self._chrome()

    def finish(self) -> bytes:
        if self.count:
            self.c.showPage()
        self.c.save()
        return self.buf.getvalue()

    @property
    def page_no(self):
        return self.page_start + self.count - 1

    def _chrome(self):
        c = self.c
        c.setFillColor(colors.white)
        c.rect(0, 0, W, H, stroke=0, fill=1)
        # header text
        c.setFillColor(INK)
        c.setFont("Black", 9)
        c.drawString(46.7, H - 35.6, self.club)
        c.setFillColor(GREY)
        c.setFont("Black", 8.1)
        c.drawRightString(555.1, H - 35.6, f"{self.page_no:02d} / {self.total:02d}")
        # soft rules (master uses a thin line with a faint shadow strip)
        for y, wd in ((51.8, 0.9), (799.2, 0.8)):
            c.setStrokeColor(LINE)
            c.setLineWidth(wd)
            c.line(MARGIN_L, H - y, MARGIN_R, H - y)
            for i, alpha in enumerate((0.10, 0.07, 0.045, 0.025, 0.012), start=1):
                c.saveState()
                c.setStrokeColor(colors.HexColor("#6B7280"))
                c.setStrokeAlpha(alpha)
                c.setLineWidth(1.1)
                c.line(MARGIN_L + 1.5, H - (y + i * 1.1), MARGIN_R - 1.5, H - (y + i * 1.1))
                c.restoreState()
        # footer
        c.setFillColor(GREY)
        c.setFont("Black", 7.5)
        c.drawString(46.6, H - 816.0, self.inst)
        c.setFont("Sans", 7.5)
        c.drawRightString(547.5, H - 816.0, f"{self.club} \u2022 MONTHLY ACTIVITY REPORT")

    # ---- primitives -------------------------------------------------------
    def text(self, x, ybase, s, font="Sans", size=10, color=colors.black, align="l"):
        c = self.c
        c.setFont(font, size)
        c.setFillColor(color)
        y = H - ybase
        if align == "c":
            c.drawCentredString(x, y, s)
        elif align == "r":
            c.drawRightString(x, y, s)
        else:
            c.drawString(x, y, s)

    def hline(self, x0, x1, ytop, width=0.5, color=colors.black):
        self.c.setStrokeColor(color)
        self.c.setLineWidth(width)
        self.c.line(x0, H - ytop, x1, H - ytop)

    def vline(self, x, y0, y1, width=0.5, color=colors.black):
        self.c.setStrokeColor(color)
        self.c.setLineWidth(width)
        self.c.line(x, H - y0, x, H - y1)

    def rect(self, x, ytop, w, h, fill=None, stroke=None, width=0.5):
        c = self.c
        if fill is not None:
            c.setFillColor(fill)
        if stroke is not None:
            c.setStrokeColor(stroke)
            c.setLineWidth(width)
        c.rect(x, H - ytop - h, w, h, stroke=1 if stroke is not None else 0,
               fill=1 if fill is not None else 0)

    def para(self, markup, x, ytop, width, style) -> float:
        p = Paragraph(markup, style)
        _, h = p.wrap(width, 100000)
        p.drawOn(self.c, x, H - ytop - h)
        return h

    def para_height(self, markup, width, style) -> float:
        _, h = Paragraph(markup, style).wrap(width, 100000)
        return h

    def image(self, path, x, ytop, bw, bh, halign="c", valign="t", keep_alpha=False,
              max_edge=2200):
        """Draw an image contained in the box (no distortion). Returns (x,y,w,h) or None."""
        try:
            data, iw, ih = prepare(path, max_edge=max_edge, keep_alpha=keep_alpha)
        except Exception:
            return None
        w, h = fit(iw, ih, bw, bh)
        ox = x + {"l": 0, "c": (bw - w) / 2, "r": bw - w}[halign]
        oy = ytop + {"t": 0, "c": (bh - h) / 2, "b": bh - h}[valign]
        self.c.drawImage(ImageReader(io.BytesIO(data)), ox, H - oy - h, w, h, mask="auto")
        return ox, oy, w, h

    # ---- shared page furniture -------------------------------------------
    def bracket(self):
        c = self.c
        c.setStrokeColor(BLUE)
        c.setLineWidth(1.39)
        c.line(525.6, H - 66.3, 555.8, H - 66.3)
        c.line(555.8, H - 66.3, 555.8, H - 96.5)

    def heading_a(self, title):
        """Large page heading (OFFICIAL / EVENT POSTER / INDEX style)."""
        self.bracket()
        self.text(46.7, 99.8, title, "Black", 24, INK)
        self.rect(39.6, 120.9, 51.8, 4.3, fill=BLUE)
        return 150

    def heading_b(self, title):
        """Medium page heading (EVENT HIGHLIGHTS / EVENT SNAPSHOTS style)."""
        self.bracket()
        self.text(39.6, 97.8, title, "Black", 20, INK)
        self.rect(39.6, 111.2, 51.8, 4.3, fill=BLUE)
        return 126

    def subhead(self, title, ybase, size=13, color=INK, x=39.6):
        self.text(x, ybase, title, "Black", size, color)


# --------------------------------------------------------------------------
# Cover
# --------------------------------------------------------------------------
LOGO_SLOTS = {
    # slot: (x, y_top, box_w, box_h, valign)  - from master page 2
    "university": (76.5, 83.2, 93.8, 112.2, "t"),
    "arvr_club": (198.4, 90.4, 69.2, 62.6, "c"),
    "csi": (303.3, 92.2, 57.3, 57.3, "c"),
    "iaeng": (405.4, 105.3, 87.3, 27.7, "c"),
}


def participation_markup(ev):
    reg, att = (ev.get("registered") or "").strip(), (ev.get("attended") or "").strip()
    if reg and att:
        return [("b", reg), ("r", " Registered | "), ("b", att), ("r", " Attended")]
    if att:
        return [("b", att), ("r", " Attended")]
    if reg:
        return [("b", reg), ("r", " Registered")]
    part = (ev.get("participants") or "").strip()
    return [("r", part)] if part else []


def participants_for_index(ev) -> str:
    return (ev.get("attended") or ev.get("participants") or ev.get("registered") or "").strip()


def draw_cover(r: Renderer, ev: dict):
    ctx = r.ctx
    r.new_page()
    for slot, (x, y, bw, bh, va) in LOGO_SLOTS.items():
        path = ctx.get("logos", {}).get(slot)
        if path and Path(path).is_file():
            r.image(path, x, y, bw, bh, "c", va, keep_alpha=True, max_edge=900)

    cx = W / 2
    r.text(cx, 228.5, r.club, "Sans-Bold", 20, colors.black, "c")
    r.text(cx, 272.0, "MONTHLY ACTIVITY REPORT", "Sans-Bold", 27.9, colors.black, "c")

    title = (ev.get("title") or "Untitled Event").strip()
    lines = simpleSplit(title, "Sans-Bold", 17, 450)[:3]
    base = 302.2
    for i, ln in enumerate(lines):
        r.text(cx, base + i * 19.5, ln, "Sans-Bold", 17, colors.black, "c")
    shift = (len(lines) - 1) * 19.5

    # banner (falls back to the event's own poster - never to an app logo)
    banner = ev.get("banner") or (ev.get("posters") or [None])[0]
    top = 316.1 + shift
    bottom = top
    if banner:
        placed = r.image(banner["path"], 59.6, top, 476.0, 264.0 - shift, "c", "t")
        if placed:
            bottom = placed[1] + placed[3]
    else:
        bottom = top - 14

    # metadata rows (aligned label / value)
    y = max(bottom + 31.0, 340)
    rows = [("DATE", None), ("TIME", ev.get("start_time")),
            ("VENUE", ev.get("venue")), ("PARTICIPATION", "PART")]
    rows[0] = ("DATE", date_long(ev.get("event_date"), ev.get("end_date")))
    for label, value in rows:
        if label == "PARTICIPATION":
            runs = participation_markup(ev)
            if not runs:
                continue
            r.text(79.9, y, label, "Sans-Bold", 12)
            x = 185.0
            for kind, s in runs:
                font = "Sans-Bold" if kind == "b" else "Sans"
                size = 12 if kind == "b" else 11.1
                r.text(x, y, s, font, size)
                x += pdfmetrics.stringWidth(s, font, size)
            y += 21.05
            continue
        if not (value or "").strip():
            continue
        r.text(79.9, y, label, "Sans-Bold", 12)
        r.text(184.8, y, value.strip(), "Sans", 11.1)
        y += 21.05
    y += 22.7
    for label, value in (("Organized By:", ev.get("organized_by") or ctx["club_title"]),
                         ("Academic Year:", ev.get("academic_year") or ctx.get("academic_year"))):
        if not (value or "").strip():
            continue
        r.text(45.7, y, label, "Sans-Bold", 11.1)
        x = 45.7 + pdfmetrics.stringWidth(label, "Sans-Bold", 11.1) + 3.4
        r.text(x, y, value.strip(), "Sans", 11.1)
        y += 26.6


# --------------------------------------------------------------------------
# Official circular
# --------------------------------------------------------------------------
def circular_paragraph(ev, ctx) -> str:
    custom = (ev.get("circular_text") or "").strip()
    if custom:
        return esc(custom)
    inst = ctx["institution"].title()
    club = ctx["club"].replace("/", "-")
    title = esc(ev.get("title") or "")
    a, b = parse_date(ev.get("event_date")), parse_date(ev.get("end_date"))
    if a and b and b != a:
        when = (f'from {a.day}<super>{ordinal(a.day)}</super> of {MONTHS[a.month - 1]} to '
                f'{b.day}<super>{ordinal(b.day)}</super> of {MONTHS[b.month - 1]}')
    elif a:
        when = f'on {a.day}<super>{ordinal(a.day)}</super> of {MONTHS[a.month - 1]}'
    else:
        when = ""
    return (f'It is hereby informed to all the students of {esc(inst)} that \u201c{esc(club)}\u201d '
            f'is organising an event <b>\u201c{title}\u201d</b> {when}. '
            f'All the club members are informed to participate in this event.')


def draw_circular(r: Renderer, ev: dict):
    ctx = r.ctx
    r.new_page()
    r.heading_a("OFFICIAL")
    logo = ctx.get("logos", {}).get("university")
    if logo and Path(logo).is_file():
        r.image(logo, 66.0, 138.0, 84.0, 104.0, "c", "t", keep_alpha=True, max_edge=900)
    r.text(327.5, 177.5, ctx["institution"].upper(), "Serif-Bold", 20, colors.black, "c")
    circ_date = ev.get("circular_date") or circular_default_date(ev.get("event_date"))
    if circ_date:
        r.text(512.0, 207.9, f"Date: {date_dash(circ_date)}", "Serif", 8.1, colors.black, "r")
    r.text(300.3, 238.5, "CIRCULAR", "Serif-Bold", 14.1, colors.black, "c")
    cw = pdfmetrics.stringWidth("CIRCULAR", "Serif-Bold", 14.1)
    r.rect(300.3 - cw / 2, 242.9, cw, 1.3, fill=colors.black)

    r.para(circular_paragraph(ev, ctx), 69.5, 249.5, 457.0, ST_CIRC)
    h = r.para_height(circular_paragraph(ev, ctx), 457.0, ST_CIRC)
    y = 249.5 + h + 17.0
    activity = ev.get("title") or ""
    date_txt = date_slash(ev.get("event_date"))
    if ev.get("end_date") and parse_date(ev.get("end_date")) != parse_date(ev.get("event_date")):
        date_txt = f'{date_slash(ev.get("event_date"))} to {date_slash(ev.get("end_date"))}'
    for label, value in (("ACTIVITY:", activity), ("DATE:", date_txt),
                         ("TIME:", time_upper(ev.get("start_time")))):
        if not (value or "").strip():
            continue
        r.text(70.6, y, label, "Serif-Bold", 9)
        r.text(127.4, y, value, "Serif", 9)
        y += 18.0

    y += 24.0
    r.text(70.4, y, "For Further Details Contact:-", "Serif-Bold", 9.9)
    uw = pdfmetrics.stringWidth("For Further Details Contact:-", "Serif-Bold", 9.9)
    r.rect(70.4, y + 1.2, uw, 1.0, fill=colors.black)

    leadership = [p for p in ev.get("leadership", []) if any((p.get(k) or "").strip() for k in ("name", "phone", "designation"))]
    if leadership:
        top = y + 9.6
        row_h = 16.6
        xs = [71.3, 171.1, 270.9, 370.8, 470.6]
        for i, person in enumerate(leadership):
            ry = top + i * row_h
            cells = [person.get("role", ""), person.get("name", ""), person.get("phone", ""),
                     person.get("designation", "")]
            for j, val in enumerate(cells):
                font = "Serif-Bold" if j == 0 else "Serif"
                r.text((xs[j] + xs[j + 1]) / 2, ry + 11.8, val or "", font, 9.9, colors.black, "c")
        bottom = top + len(leadership) * row_h
        r.hline(xs[0], xs[-1], top, 0.5)
        for i in range(1, len(leadership) + 1):
            r.hline(xs[0], xs[-1], top + i * row_h, 0.5)
        for x in xs:
            r.vline(x, top, bottom, 0.5)
        y = bottom + 26.0
    else:
        y += 26.0

    coords = [p for p in ev.get("coordinators", []) if (p.get("name") or "").strip()]
    if coords:
        r.text(69.6, y, "Student Coordinators:", "Serif-Bold", 9.9)
        uw = pdfmetrics.stringWidth("Student Coordinators:", "Serif-Bold", 9.9)
        r.rect(69.6, y + 1.2, uw, 1.0, fill=colors.black)
        y += 17.3
        half = (len(coords) + 1) // 2
        pitch = 17.1 if half <= 9 else 14.0
        cols = [coords[:half], coords[half:]]
        col_x = [(75.5, 171.1, 210.2), (302.4, 397.7, 437.0)]
        for ci, col in enumerate(cols):
            for ri, person in enumerate(col):
                by = y + ri * pitch
                nx, dx, rx = col_x[ci]
                r.text(nx, by, person.get("name", ""), "Serif", 9.9)
                if person.get("roll"):
                    r.text(dx, by, "-", "Serif", 9.9)
                    r.text(rx, by, person["roll"], "Serif", 9.9)
        y += (half - 1) * pitch + (29.6 if half <= 9 else 24.0)

    copy_to = [c for c in ev.get("copy_to", []) if (c or "").strip()]
    if copy_to:
        step = 26.0 if y < 640 else 19.0
        needed = 19 + step * len(copy_to)
        if y + needed > 790:
            r.new_page()
            r.heading_a("OFFICIAL")
            y = 160
        r.text(69.6, y, "Copy to:", "Serif-Bold", 9.9)
        uw = pdfmetrics.stringWidth("Copy to:", "Serif-Bold", 9.9)
        r.rect(69.6, y + 1.2, uw, 1.0, fill=colors.black)
        y += 19.2
        for i, item in enumerate(copy_to, 1):
            r.text(94.3, y, f"{i})", "Serif", 9)
            r.text(126.5, y, item, "Serif", 9.9)
            y += step


# --------------------------------------------------------------------------
# Poster + resource persons
# --------------------------------------------------------------------------
CARD_W, CARD_H_FULL, CARD_H_NOPHOTO = 162.0, 245.8, 118.0
CARD_X = (104.5, 330.1)


def section_label(section: str) -> str:
    s = (section or "").strip()
    if not s:
        return ""
    if len(s) <= 3 and " " not in s:
        return f"SECTION - {s.upper()}"
    return s


def draw_person_card(r: Renderer, person: dict, x: float, ytop: float, height: float):
    c = r.c
    # soft shadow, then card
    c.saveState()
    c.setFillColor(colors.HexColor("#6B7280"))
    c.setFillAlpha(0.20)
    c.roundRect(x + 1.5, H - ytop - height - 4.2, CARD_W, height, 20, stroke=0, fill=1)
    c.restoreState()
    c.setFillColor(colors.white)
    c.setStrokeColor(LINE)
    c.setLineWidth(0.8)
    c.roundRect(x, H - ytop - height, CARD_W, height, 20, stroke=1, fill=1)

    cx = x + CARD_W / 2
    y = ytop + 14.7
    portrait = person.get("portrait_path")
    if portrait:
        placed = r.image(portrait, x + 15.5, y, CARD_W - 31.0, 135.0, "c", "t")
        y = ytop + 168.0 + 6.0 if placed else ytop + 28.0
    else:
        y = ytop + 28.0
    name = (person.get("name") or "").strip()
    size = 9.5
    lines = simpleSplit(name, "Black", size, CARD_W - 20)
    if len(lines) > 2:
        size = 8.2
        lines = simpleSplit(name, "Black", size, CARD_W - 20)[:2]
    for ln in lines:
        r.text(cx, y, ln, "Black", size, INK, "c")
        y += 11.0
    y += 8.0
    details = []
    if person.get("roll_number"):
        details.append(person["roll_number"].strip())
    for ln in simpleSplit((person.get("department") or "").upper(), "Sans", 7.5, CARD_W - 24):
        details.append(ln)
    sec = section_label(person.get("section"))
    if sec:
        details.append(sec)
    if person.get("designation"):
        for ln in simpleSplit(person["designation"].strip(), "Sans", 7.5, CARD_W - 24):
            details.append(ln)
    for ln in details:
        r.text(cx, y, ln, "Sans", 7.5, colors.black, "c")
        y += 9.1


def card_height(person):
    return CARD_H_FULL if person.get("portrait_path") else CARD_H_NOPHOTO


def draw_person_rows(r: Renderer, persons: list, ytop: float, max_rows: int):
    """Draw up to max_rows rows of 2 cards. Returns the number of persons drawn."""
    drawn = 0
    y = ytop
    for _ in range(max_rows):
        row = persons[drawn:drawn + 2]
        if not row:
            break
        h = max(card_height(p) for p in row)
        xs = CARD_X if len(row) == 2 else ((W - CARD_W) / 2,)
        for p, x in zip(row, xs):
            draw_person_card(r, p, x, y, h)
        drawn += len(row)
        y += h + 28.0
    return drawn


def is_landscape(path) -> bool:
    size = image_size(path)
    return bool(size) and size[0] / size[1] >= 1.15


def draw_poster_and_people(r: Renderer, ev: dict):
    posters = ev.get("posters", [])
    people = list(ev.get("resource_persons", []))
    if not posters and not people:
        return

    first = posters[0] if posters else None
    pending = people[:]
    r.new_page()
    top = r.heading_a("EVENT POSTER" if first else "RESOURCE PERSONS")

    if first:
        if is_landscape(first["path"]):
            r.image(first["path"], 52.3, 151.6, 488.2, 274.6, "c", "t")
            if pending:
                r.subhead("RESOURCE PERSONS", 467.3, 13, INK, 46.7)
                n = draw_person_rows(r, pending, 505.4, 1)
                pending = pending[n:]
        else:
            r.image(first["path"], 50, 150, 495, 622, "c", "t")
    elif pending:
        n = draw_person_rows(r, pending, 160, 2)
        pending = pending[n:]

    # additional posters get their own pages
    for extra in posters[1:]:
        r.new_page()
        r.heading_a("EVENT POSTER")
        r.image(extra["path"], 50, 150, 495, 622, "c", "t")

    first_people_page = bool(first) and not is_landscape(first["path"]) and bool(pending)
    while pending:
        r.new_page()
        r.heading_a("RESOURCE PERSONS")
        n = draw_person_rows(r, pending, 160, 2)
        if n == 0:
            break
        pending = pending[n:]


# --------------------------------------------------------------------------
# Highlights, gallery, details, documents
# --------------------------------------------------------------------------
def flow_text(r: Renderer, markup, style, x, y, width, limit, cont_heading, heading_fn):
    """Flow a Paragraph from y downward, continuing on new pages. Returns new y."""
    p = Paragraph(markup, style)
    avail = limit - y
    parts = [p]
    while parts:
        cur = parts.pop(0)
        _, h = cur.wrap(width, 100000)
        if h <= avail:
            cur.drawOn(r.c, x, H - y - h)
            return y + h
        split = cur.split(width, avail)
        if len(split) < 2 or avail < style.leading * 2:
            r.new_page()
            y = heading_fn(cont_heading)
            avail = limit - y
            parts.insert(0, cur)
            continue
        first, rest = split[0], split[1:]
        _, fh = first.wrap(width, 100000)
        first.drawOn(r.c, x, H - y - fh)
        r.new_page()
        y = heading_fn(cont_heading)
        avail = limit - y
        parts = rest + parts
    return y


def draw_highlights(r: Renderer, ev: dict):
    main = ev.get("main_photo")
    action = ev.get("action_photos", [])
    text = (ev.get("highlights") or "").strip()
    if not (main or action or text):
        return
    r.new_page()
    top = r.heading_b("EVENT HIGHLIGHTS")
    r.text(39.6, 135.3, ev.get("tagline") or DEFAULT_TAGLINE, "Sans", 9.9, GREY)
    y = 150.0
    if main:
        placed = r.image(main["path"], 52.0, y, 491.0, 250.0, "c", "t")
        if placed:
            y = placed[1] + placed[3]
        y += 24.5 if (action or text) else 0
    shown = action[:2]
    if shown:
        r.subhead("EVENT IN ACTION", y + 11.8, 13, INK)
        y += 27.5
        cell_w, gap = 236.0, 18.0
        total_w = len(shown) * cell_w + (len(shown) - 1) * gap
        x0 = 50.2 if len(shown) == 2 else (W - cell_w * 1.45) / 2
        bw = cell_w if len(shown) == 2 else cell_w * 1.45
        row_h = 172.0
        for i, a in enumerate(shown):
            r.image(a["path"], x0 + i * (cell_w + gap), y, bw, row_h, "c", "t")
        y += row_h + 14.5
    if text:
        r.subhead("HIGHLIGHTS", y + 12.5, 13, INK)
        y += 26.5
        flow_text(r, esc(text), ST_SANS, 39.6, y, 472.0, 770, "EVENT HIGHLIGHTS", r.heading_b)


def gallery_items(ev):
    return list(ev.get("action_photos", [])[2:]) + list(ev.get("gallery", []))


def draw_gallery(r: Renderer, ev: dict):
    items = gallery_items(ev)
    if not items:
        return
    cell_w, cell_h, gap_x, gap_y = 248.1, 185.0, 19.9, 16.0
    per_page = 6
    for start in range(0, len(items), per_page):
        chunk = items[start:start + per_page]
        r.new_page()
        r.heading_b("EVENT GALLERY")
        r.text(39.6, 135.3, ev.get("tagline") or DEFAULT_TAGLINE, "Sans", 9.9, GREY)
        for i, item in enumerate(chunk):
            row, col = divmod(i, 2)
            x = MARGIN_L + col * (cell_w + gap_x)
            if col == 0 and i == len(chunk) - 1:  # lone last photo is centred
                x = (W - cell_w) / 2
            y = 150.0 + row * (cell_h + gap_y)
            cap = "" if is_auto_caption(item) else item["caption"].strip()
            box_h = cell_h - (13 if cap else 0)
            placed = r.image(item["path"], x, y, cell_w, box_h, "c", "c")
            if cap and placed:
                r.text(x + cell_w / 2, y + box_h + 9.5, cap[:90], "Sans", 7.5, GREY, "c")


def draw_details(r: Renderer, ev: dict):
    sections = [s for s in ev.get("extra_sections", [])
                if (s.get("heading") or "").strip() or (s.get("text") or "").strip()]
    if not sections:
        return
    r.new_page()
    y = r.heading_b("EVENT DETAILS") + 18
    for sec in sections:
        head = (sec.get("heading") or "").strip()
        body = (sec.get("text") or "").strip()
        if y > 735:
            r.new_page()
            y = r.heading_b("EVENT DETAILS") + 18
        if head:
            r.text(39.6, y + 12, head.upper(), "Black", 11.1, BLUE2)
            y += 20.5
        if body:
            y = flow_text(r, esc(body), ST_SERIF, 39.6, y, 506.0, 775, "EVENT DETAILS", lambda t: r.heading_b(t) + 18)
        y += 22


def draw_documents(r: Renderer, ev: dict):
    docs = ev.get("documents", [])
    if not docs:
        return
    slot = 0  # landscape documents share a page, two per page
    for d in docs:
        size = image_size(d["path"])
        landscape = bool(size) and size[0] / size[1] >= 1.15
        if landscape and slot == 1:
            r.image(d["path"], 50, 470, 495, 300, "c", "c")
            cap = "" if is_auto_caption(d) else d["caption"].strip()
            if cap:
                r.text(W / 2, 782, cap[:100], "Sans", 7.5, GREY, "c")
            slot = 0
            continue
        r.new_page()
        r.heading_b("SUPPORTING DOCUMENTS")
        if landscape:
            r.image(d["path"], 50, 150, 495, 300, "c", "c")
            slot = 1
        else:
            r.image(d["path"], 50, 150, 495, 610, "c", "t")
            cap = "" if is_auto_caption(d) else d["caption"].strip()
            if cap:
                r.text(W / 2, 782, cap[:100], "Sans", 7.5, GREY, "c")
            slot = 0


# --------------------------------------------------------------------------
# Snapshots + approval
# --------------------------------------------------------------------------
def draw_signature_block(r: Renderer, ev: dict):
    r.text(39.6, 642.6, "APPROVAL & SIGNATURES", "Sans-Bold", 11.1, INK2)
    r.text(550.0, 641.5, "Approved as the official monthly activity report.", "Sans", 8.1,
           colors.HexColor("#69707E"), "r")
    sigs = [s for s in ev.get("signatories", [])][:3]
    xs = [(39.6, 187.2), (212.4, 360.0), (385.2, 532.8)]
    for (x0, x1), sig in zip(xs, sigs):
        r.text(x0 + 0.1, 665.6, (sig.get("title") or "").upper(), "Sans-Bold", 8.1, INK2)
        r.hline(x0, x1, 706.8, 0.8, colors.HexColor("#6B7280"))
        lines = [(sig.get("name") or "").strip()] + non_empty_lines(sig.get("details"))
        y = 734.4
        for ln in lines[:4]:
            wrapped = simpleSplit(ln, "Sans", 9, (x1 - x0) + 10)
            for w_ln in wrapped[:2]:
                r.text((x0 + x1) / 2, y, w_ln, "Sans", 9, colors.black, "c")
                y += 13.0


def draw_snapshots(r: Renderer, ev: dict):
    r.new_page()
    r.heading_b("EVENT SNAPSHOTS")
    r.text(39.6, 135.4, "EVENT NAME", "Black", 13, colors.black)
    title_lines = simpleSplit((ev.get("title") or "").strip(), "Black", 9.9, 510)[:2]
    y = 149.2
    for ln in title_lines:
        r.text(39.7, y, ln, "Black", 9.9, colors.black)
        y += 12.5
    y += 20.0

    key_lines = non_empty_lines(ev.get("key_highlights"))
    if key_lines:
        r.text(39.6, y, "KEY HIGHLIGHTS", "Black", 13, INK)
        y += 20.2
        for i, ln in enumerate(key_lines, 1):
            title, body = split_title_text(ln)
            markup = (f"<b>{esc(title)} \u2013</b> {esc(body)}" if title else esc(body))
            h = r.para_height(markup, 478.0, ST_KEY)
            if y + h > 600:
                r.new_page()
                r.heading_b("EVENT SNAPSHOTS")
                y = 150.0
            r.rect(36.8, y - 9.9, 4.3, 11.5, fill=BLUE)
            r.text(45.5, y, f"[{i:02d}]", "Black", 9.9, INK)
            r.para(markup, 70.0, y - 8.8, 478.0, ST_KEY)
            y += h + 9.7
        y += 15.7

    blocks = [("EVENT OVERVIEW", ev.get("description")), ("OBJECTIVE", ev.get("objective")),
              ("ACTIVITIES & INTERACTION", ev.get("activities")), ("OUTCOME", ev.get("outcomes"))]
    blocks = [(t, (v or "").strip()) for t, v in blocks if (v or "").strip()]
    if blocks:
        if y > 560:
            r.new_page()
            y = r.heading_b("EVENT SNAPSHOTS") + 24
        r.text(39.6, y, "CONTENT COVERED", "Black", 16, INK2)
        y += 22.5
        for t, body in blocks:
            h = r.para_height(esc(body), 512.0, ST_SERIF)
            if y + 17.5 + min(h, 36) > 610:
                r.new_page()
                y = r.heading_b("EVENT SNAPSHOTS") + 24
            r.text(38.2, y, t, "Black", 11.1, BLUE2)
            y += 17.5 - 0.0
            y = flow_text(r, esc(body), ST_SERIF, 38.2, y - 8.8, 512.0, 610,
                          "EVENT SNAPSHOTS", lambda hd: r.heading_b(hd) + 24) + 21.5
    # signature block anchored at the page foot; new page if the text reaches it
    if y > 618:
        r.new_page()
        r.heading_b("EVENT SNAPSHOTS")
    draw_signature_block(r, ev)


# --------------------------------------------------------------------------
# Public: event pages
# --------------------------------------------------------------------------
def render_event(ev: dict, ctx: dict, page_start: int = 1, total_pages: int = 5):
    """Return (pdf_bytes, page_count) for one event report."""
    ctx = dict(ctx)
    ctx["pdf_title"] = ev.get("title") or "Event report"
    r = Renderer(ctx, page_start, total_pages)
    draw_cover(r, ev)
    draw_circular(r, ev)
    draw_poster_and_people(r, ev)
    draw_highlights(r, ev)
    draw_gallery(r, ev)
    draw_details(r, ev)
    draw_documents(r, ev)
    draw_snapshots(r, ev)
    data = r.finish()
    return data, r.count


def count_event_pages(ev: dict, ctx: dict) -> int:
    return render_event(ev, ctx, 1, 99)[1]


# --------------------------------------------------------------------------
# Index
# --------------------------------------------------------------------------
IDX_X = [31.3, 68.6, 299.8, 362.2, 430.6, 512.1, 567.2]
IDX_HEADER_H = 35.2
IDX_BASE_ROW = 25.9


def _row_layout(row):
    name_lines = simpleSplit(row["title"], "Sans", 10.5, IDX_X[2] - IDX_X[1] - 10)
    if len(name_lines) > 1 and len(name_lines) <= 2:
        # try the master's slightly tighter 10pt first
        tight = simpleSplit(row["title"], "Sans", 10, IDX_X[2] - IDX_X[1] - 6)
        if len(tight) == 1:
            return tight, 10, 1
    date_lines = row["date_lines"]
    venue_lines = simpleSplit(row.get("venue") or "", "Sans", 10.5, IDX_X[3] - IDX_X[2] - 8)
    n = max(len(name_lines), len(date_lines), len(venue_lines), 1)
    return name_lines, 10.5, n


def index_pages(rows):
    """Split rows into pages; first page has less room because of the title block."""
    pages, cur, y, first = [], [], 191.8, True
    limit = 775.0
    for row in rows:
        _, _, n = _row_layout(row)
        h = IDX_BASE_ROW + (n - 1) * 13.0
        if y + h > limit and cur:
            pages.append(cur)
            cur, y, first = [], 150.0 + IDX_HEADER_H, False
        cur.append((row, h))
        y += h
    pages.append(cur)
    return pages


def render_index(rows, ctx, total_pages, page_start=1):
    """rows: [{sno, title, date_lines, venue, participants, prange}] -> (bytes, pages)."""
    r = Renderer(dict(ctx, pdf_title="Index"), page_start, total_pages)
    pages = index_pages(rows)
    for pi, chunk in enumerate(pages):
        r.new_page()
        r.bracket()
        if pi == 0:
            r.text(47.7, 107.6, "INDEX", "Black", 27.9, INK)
            r.rect(39.6, 121.0, 51.8, 4.3, fill=BLUE)
            r.text(40.8, 145.5, f"Monthly Activity Record \u2013 Academic Year {ctx.get('academic_year', '')}".rstrip(" \u2013"),
                   "Serif", 9.9, colors.black)
            top = 156.6
        else:
            r.text(46.7, 99.8, "INDEX (contd.)", "Black", 20, INK)
            r.rect(39.6, 111.2, 51.8, 4.3, fill=BLUE)
            top = 150.0
        # header row
        heads = [("S.", "No."), ("Activity / Event Name",), ("Date",), ("Venue /", "Platform"),
                 ("No. of", "Participants"), ("P. No.",)]
        for j, h in enumerate(heads):
            cx = (IDX_X[j] + IDX_X[j + 1]) / 2
            if len(h) == 2:
                r.text(cx, top + 15.6, h[0], "Black", 10.5, colors.black, "c")
                r.text(cx, top + 30.4, h[1], "Black", 10.5, colors.black, "c")
            else:
                r.text(cx, top + 23.0, h[0], "Black", 10.5, colors.black, "c")
        y = top + IDX_HEADER_H
        ys = [top, y]
        for row, h in chunk:
            name_lines, fsize, _ = _row_layout(row)
            r.text((IDX_X[0] + IDX_X[1]) / 2, y + h / 2 + 3.8, row["sno"], "Black", 10.5, colors.black, "c")
            for k, (cx, lines) in enumerate((
                    ((IDX_X[1] + IDX_X[2]) / 2, name_lines),
                    ((IDX_X[2] + IDX_X[3]) / 2, row["date_lines"]),
                    ((IDX_X[3] + IDX_X[4]) / 2, simpleSplit(row.get("venue") or "", "Sans", 10.5, IDX_X[4] - IDX_X[3] - 8)),
                    ((IDX_X[4] + IDX_X[5]) / 2, [row.get("participants") or ""]),
                    ((IDX_X[5] + IDX_X[6]) / 2, [row.get("prange") or ""]))):
                size = fsize if k == 0 else 10.5
                block = len(lines) * 13.0
                by = y + (h - block) / 2 + 10.1
                for ln in lines:
                    r.text(cx, by, ln, "Sans", size, colors.black, "c")
                    by += 13.0
            y += h
            ys.append(y)
        for yy in ys:
            r.hline(IDX_X[0], IDX_X[-1], yy, 0.5)
        for x in IDX_X:
            r.vline(x, top, y, 0.5)
    return r.finish(), r.count


def index_page_count(rows) -> int:
    return len(index_pages(rows)) if rows else 1


def format_index_row(sno, ev):
    a, b = parse_date(ev.get("event_date")), parse_date(ev.get("end_date"))
    if a and b and b != a:
        date_lines = [a.strftime("%d/%m/%Y") + "-", b.strftime("%d/%m/%Y")]
    else:
        date_lines = [date_slash(ev.get("event_date"))]
    return {
        "sno": f"{sno:02d}",
        "title": (ev.get("title") or "").strip(),
        "date_lines": date_lines,
        "venue": (ev.get("venue") or "").strip(),
        "participants": participants_for_index(ev),
    }


def page_range_text(start, end) -> str:
    return str(start) if start == end else f"{start}-{end}"
