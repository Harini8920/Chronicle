"""
DOCX export that follows the same section order and visual language as the PDF.

* Every image is embedded (no external paths).
* Page headers/footers use Word PAGE / NUMPAGES fields, so numbering stays correct
  if the document is edited.
* Historical pages (copied unchanged from the master PDF) are embedded as page
  images.  They look identical to the original but are NOT editable text.
"""
from __future__ import annotations

import io
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Emu, Pt, RGBColor

from . import assembly
from . import report_engine as E

INK = RGBColor(0x11, 0x18, 0x27)
INK2 = RGBColor(0x19, 0x21, 0x33)
GREY = RGBColor(0x6B, 0x72, 0x80)
BLUE = RGBColor(0x25, 0x63, 0xEB)
BLUE_HEX = "2563EB"
PAGE_W, PAGE_H = 595.28, 841.89
MARGIN = 39.6
TEXT_W = PAGE_W - 2 * MARGIN  # 516.08

HEAD_FONT, SANS, SERIF = "Arial Black", "Arial", "Times New Roman"


# ----------------------------------------------------------------- helpers
def set_font(run, name, size, bold=None, color=None, italic=None):
    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.insert(0, fonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(attr), name)
    run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if italic is not None:
        run.font.italic = italic
    if color is not None:
        run.font.color.rgb = color


def fmt(par, align=None, before=0, after=0, line=None, left=None, right=None, keep=False, page_break=False):
    pf = par.paragraph_format
    if align is not None:
        par.alignment = align
    pf.space_before, pf.space_after = Pt(before), Pt(after)
    if line:
        pf.line_spacing = Pt(line)
    if left is not None:
        pf.left_indent = Pt(left)
    if right is not None:
        pf.right_indent = Pt(right)
    if keep:
        pf.keep_with_next = True
    if page_break:
        pf.page_break_before = True
    return par


def add_text(container, text, font=SANS, size=10, bold=False, color=None, align=WD_ALIGN_PARAGRAPH.LEFT,
             before=0, after=0, italic=False, line=None, left=None, right=None, par=None, underline=False):
    par = par or container.add_paragraph()
    fmt(par, align, before, after, line, left, right)
    if text:
        run = par.add_run(text)
        set_font(run, font, size, bold, color, italic)
        if underline:
            run.font.underline = True
    return par


def add_runs(par, parts):
    """parts: [(text, font, size, bold, color)]"""
    for text, font, size, bold, color in parts:
        set_font(par.add_run(text), font, size, bold, color)
    return par


def cell_borders(cell, **edges):
    """edges: top/bottom/left/right = (size_eighths, hex) or None to clear."""
    tcpr = cell._element.get_or_add_tcPr()
    borders = tcpr.find(qn("w:tcBorders"))
    if borders is None:
        borders = OxmlElement("w:tcBorders")
        tcpr.append(borders)
    for edge in ("top", "left", "bottom", "right"):
        if edge in edges:
            el = borders.find(qn(f"w:{edge}"))
            if el is None:
                el = OxmlElement(f"w:{edge}")
                borders.append(el)
            spec = edges[edge]
            if spec is None:
                el.set(qn("w:val"), "nil")
            else:
                el.set(qn("w:val"), "single")
                el.set(qn("w:sz"), str(spec[0]))
                el.set(qn("w:space"), "0")
                el.set(qn("w:color"), spec[1])


def set_cell_margins(cell, top=0, bottom=0, left=0, right=0):
    tcpr = cell._element.get_or_add_tcPr()
    mar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("left", left), ("bottom", bottom), ("right", right)):
        el = OxmlElement(f"w:{side}")
        el.set(qn("w:w"), str(int(val * 20)))
        el.set(qn("w:type"), "dxa")
        mar.append(el)
    tcpr.append(mar)


def make_table(doc, rows, widths, align=WD_TABLE_ALIGNMENT.CENTER, left_indent=None):
    table = doc.add_table(rows=rows, cols=len(widths))
    table.alignment = align
    table.autofit = False
    tblpr = table._element.tblPr
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tblpr.append(layout)
    if left_indent is not None:
        ind = OxmlElement("w:tblInd")
        ind.set(qn("w:w"), str(int(left_indent * 20)))
        ind.set(qn("w:type"), "dxa")
        tblpr.append(ind)
    grid = table._element.find(qn("w:tblGrid"))
    for gc, w in zip(grid.findall(qn("w:gridCol")), widths):
        gc.set(qn("w:w"), str(int(w * 20)))
    for row in table.rows:
        for cell, w in zip(row.cells, widths):
            cell.width = Pt(w)
            set_cell_margins(cell, 0, 0, 3, 3)
    return table


def row_height(row, pts, exact=False):
    row.height = Pt(pts)
    row.height_rule = WD_ROW_HEIGHT_RULE.EXACTLY if exact else WD_ROW_HEIGHT_RULE.AT_LEAST


def clear_cell(cell):
    """Return the first (empty) paragraph of a cell, zero-spaced."""
    par = cell.paragraphs[0]
    fmt(par)
    return par


def add_picture(par, path, max_w, max_h, keep_alpha=False, max_edge=2000):
    try:
        data, iw, ih = E.prepare(path, max_edge=max_edge, keep_alpha=keep_alpha)
    except Exception:
        return None
    w, h = E.fit(iw, ih, max_w, max_h)
    par.add_run().add_picture(io.BytesIO(data), width=Pt(w), height=Pt(h))
    return w, h


def picture_par(container, path, max_w, max_h, before=0, after=0, align=WD_ALIGN_PARAGRAPH.CENTER, **kw):
    par = container.add_paragraph()
    fmt(par, align, before, after, line=None)
    return par, add_picture(par, path, max_w, max_h, **kw)


def new_page_par(doc):
    """Tiny paragraph that starts a new page (keeps the next element at the top)."""
    par = doc.add_paragraph()
    fmt(par, before=0, after=0, line=1, page_break=True)
    set_font(par.add_run(" "), SANS, 1)
    return par


def add_field(par, instr, cached, font, size, bold, color):
    for kind in ("begin", None, "separate", "text", "end"):
        run = par.add_run()
        set_font(run, font, size, bold, color)
        if kind in ("begin", "separate", "end"):
            fc = OxmlElement("w:fldChar")
            fc.set(qn("w:fldCharType"), kind)
            run._element.append(fc)
        elif kind is None:
            it = OxmlElement("w:instrText")
            it.set(qn("xml:space"), "preserve")
            it.text = f" {instr} "
            run._element.append(it)
        else:
            run._element.append(_text_el(cached))


def _text_el(text):
    el = OxmlElement("w:t")
    el.text = text
    return el


def par_border(par, edge, size=6, color="E5E7EB", space=1):
    ppr = par._element.get_or_add_pPr()
    borders = ppr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
        ppr.append(borders)
    el = OxmlElement(f"w:{edge}")
    el.set(qn("w:val"), "single")
    el.set(qn("w:sz"), str(size))
    el.set(qn("w:space"), str(space))
    el.set(qn("w:color"), color)
    borders.append(el)


# ------------------------------------------------------------- page setup
def configure_content_section(sec, ctx, total):
    sec.page_width, sec.page_height = Pt(PAGE_W), Pt(PAGE_H)
    sec.left_margin = sec.right_margin = Pt(MARGIN)
    sec.top_margin, sec.bottom_margin = Pt(66), Pt(54)
    sec.header_distance, sec.footer_distance = Pt(22), Pt(18)
    sec.header.is_linked_to_previous = False
    sec.footer.is_linked_to_previous = False
    club, inst = ctx["club"].upper(), ctx["institution"].upper()

    hp = sec.header.paragraphs[0]
    for r in list(hp.runs):
        r._element.getparent().remove(r._element)
    fmt(hp, after=0)
    hp.paragraph_format.tab_stops.add_tab_stop(Pt(TEXT_W), WD_TAB_ALIGNMENT.RIGHT)
    set_font(hp.add_run(club), HEAD_FONT, 9, False, INK)
    set_font(hp.add_run("\t"), SANS, 8)
    add_field(hp, 'PAGE \\# "00"', "01", HEAD_FONT, 8, False, GREY)
    set_font(hp.add_run(" / "), HEAD_FONT, 8, False, GREY)
    add_field(hp, 'NUMPAGES \\# "00"', f"{total:02d}", HEAD_FONT, 8, False, GREY)
    par_border(hp, "bottom", 6, "E5E7EB", 6)

    fp = sec.footer.paragraphs[0]
    for r in list(fp.runs):
        r._element.getparent().remove(r._element)
    fmt(fp)
    fp.paragraph_format.tab_stops.add_tab_stop(Pt(TEXT_W), WD_TAB_ALIGNMENT.RIGHT)
    set_font(fp.add_run(inst), HEAD_FONT, 7.5, False, GREY)
    set_font(fp.add_run("\t"), SANS, 7.5)
    set_font(fp.add_run(f"{club} \u2022 MONTHLY ACTIVITY REPORT"), SANS, 7.5, False, GREY)
    par_border(fp, "top", 6, "E5E7EB", 6)


def configure_image_section(sec):
    sec.page_width, sec.page_height = Pt(PAGE_W), Pt(PAGE_H)
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = Pt(0)
    sec.header_distance = sec.footer_distance = Pt(0)
    for part in (sec.header, sec.footer):
        part.is_linked_to_previous = False
        par = part.paragraphs[0]
        for r in list(par.runs):
            r._element.getparent().remove(r._element)
        fmt(par, line=1)


# -------------------------------------------------------------- page parts
def heading(doc, title, size=24):
    table = make_table(doc, 1, [TEXT_W - 36, 36], left_indent=0)
    row_height(table.rows[0], 40, exact=True)
    left, right = table.rows[0].cells
    par = clear_cell(left)
    add_text(left, title, HEAD_FONT, size, False, INK, par=par, before=8 if size == 24 else 6)
    cell_borders(right, top=(12, BLUE_HEX), right=(12, BLUE_HEX))
    bar = doc.add_paragraph()
    fmt(bar, before=2, after=14, line=4, right=TEXT_W - 52)
    par_border(bar, "bottom", 34, BLUE_HEX, 0)
    set_font(bar.add_run(" "), SANS, 1)


def sub_heading(doc, text, size=13, color=INK, before=10, after=4):
    return add_text(doc, text, HEAD_FONT, size, False, color, before=before, after=after, left=0)


def cover_page(doc, ev, ctx):
    logos = ctx.get("logos", {})
    table = make_table(doc, 1, [118, 92, 92, 120], left_indent=(TEXT_W - 422) / 2)
    row_height(table.rows[0], 110, exact=True)
    boxes = {"university": (94, 108), "arvr_club": (68, 62), "csi": (58, 58), "iaeng": (88, 28)}
    for cell, slot in zip(table.rows[0].cells, ["university", "arvr_club", "csi", "iaeng"]):
        cell.vertical_alignment = 1
        par = clear_cell(cell)
        par.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if logos.get(slot):
            add_picture(par, logos[slot], *boxes[slot], keep_alpha=True, max_edge=900)
    C = WD_ALIGN_PARAGRAPH.CENTER
    add_text(doc, ctx["club"].upper(), SANS, 20, True, align=C, before=22)
    add_text(doc, "MONTHLY ACTIVITY REPORT", SANS, 27.9, True, align=C, before=8)
    add_text(doc, ev.get("title") or "Untitled Event", SANS, 17, True, align=C, before=8, after=8)
    banner = ev.get("banner") or (ev.get("posters") or [None])[0]
    if banner:
        picture_par(doc, banner["path"], 476, 262, after=10)
    rows = [("DATE", E.date_long(ev.get("event_date"), ev.get("end_date"))),
            ("TIME", ev.get("start_time")), ("VENUE", ev.get("venue"))]
    runs = E_part(ev)
    rows = [(k, v) for k, v in rows if (v or "").strip()]
    meta = make_table(doc, len(rows) + (1 if runs else 0), [105, 380], left_indent=40)
    i = 0
    for label, value in rows:
        add_text(meta.rows[i].cells[0], label, SANS, 12, True, par=clear_cell(meta.rows[i].cells[0]), after=5)
        add_text(meta.rows[i].cells[1], value.strip(), SANS, 11.1, par=clear_cell(meta.rows[i].cells[1]), after=5)
        i += 1
    if runs:
        add_text(meta.rows[i].cells[0], "PARTICIPATION", SANS, 12, True, par=clear_cell(meta.rows[i].cells[0]), after=5)
        par = clear_cell(meta.rows[i].cells[1])
        fmt(par, after=5)
        for kind, text in runs:
            set_font(par.add_run(text), SANS, 12 if kind == "b" else 11.1, kind == "b")
    for n, (label, value) in enumerate((("Organized By:", ev.get("organized_by") or ctx["club_title"]),
                                        ("Academic Year:", ev.get("academic_year") or ctx.get("academic_year")))):
        if not (value or "").strip():
            continue
        par = doc.add_paragraph()
        fmt(par, before=22 if n == 0 else 0, after=8, left=6)
        add_runs(par, [(label + " ", SANS, 11.1, True, None), (value.strip(), SANS, 11.1, False, None)])


def E_part(ev):
    return E.participation_markup(ev)


def circular_page(doc, ev, ctx):
    new_page_par(doc)
    heading(doc, "OFFICIAL")
    top = make_table(doc, 1, [100, 300, 116], left_indent=0)
    row_height(top.rows[0], 100, exact=True)
    a, b, c = top.rows[0].cells
    logo = ctx.get("logos", {}).get("university")
    if logo:
        add_picture(clear_cell(a), logo, 84, 100, keep_alpha=True, max_edge=900)
    b.vertical_alignment = 1
    add_text(b, ctx["institution"].upper(), SERIF, 20, True, align=WD_ALIGN_PARAGRAPH.CENTER, par=clear_cell(b))
    c.vertical_alignment = 3
    circ_date = ev.get("circular_date") or E.circular_default_date(ev.get("event_date"))
    if circ_date:
        add_text(c, f"Date: {E.date_dash(circ_date)}", SERIF, 8.1, align=WD_ALIGN_PARAGRAPH.RIGHT, par=clear_cell(c))
    add_text(doc, "CIRCULAR", SERIF, 14.1, True, align=WD_ALIGN_PARAGRAPH.CENTER, before=6, after=6, underline=True)
    par = doc.add_paragraph()
    fmt(par, after=8, left=30, right=30)
    inst = ctx["institution"].title()
    custom = (ev.get("circular_text") or "").strip()
    if custom:
        set_font(par.add_run(custom), SERIF, 9)
    else:
        club = ctx["club"].replace("/", "-")
        a_d, b_d = E.parse_date(ev.get("event_date")), E.parse_date(ev.get("end_date"))
        if a_d and b_d and b_d != a_d:
            when = f' from {a_d.day}{E.ordinal(a_d.day)} of {E.MONTHS[a_d.month - 1]} to {b_d.day}{E.ordinal(b_d.day)} of {E.MONTHS[b_d.month - 1]}'
        elif a_d:
            when = f' on {a_d.day}{E.ordinal(a_d.day)} of {E.MONTHS[a_d.month - 1]}'
        else:
            when = ""
        add_runs(par, [(f"It is hereby informed to all the students of {inst} that \u201c{club}\u201d is organising an event ", SERIF, 9, False, None),
                       (f"\u201c{ev.get('title', '')}\u201d", SERIF, 9, True, None),
                       (f"{when}. All the club members are informed to participate in this event.", SERIF, 9, False, None)])
    date_txt = E.date_slash(ev.get("event_date"))
    if ev.get("end_date") and E.parse_date(ev["end_date"]) != E.parse_date(ev.get("event_date")):
        date_txt += f' to {E.date_slash(ev["end_date"])}'
    for label, value in (("ACTIVITY:", ev.get("title")), ("DATE:", date_txt), ("TIME:", E.time_upper(ev.get("start_time")))):
        if (value or "").strip():
            add_runs(fmt(doc.add_paragraph(), after=4, left=31), [(label + "  ", SERIF, 9, True, None), (value, SERIF, 9, False, None)])
    p = add_text(doc, "For Further Details Contact:-", SERIF, 9.9, True, before=12, after=4, left=31, underline=True)
    leadership = [x for x in ev.get("leadership", []) if any(x.get(k) for k in ("name", "phone", "designation"))]
    if leadership:
        t = make_table(doc, len(leadership), [100, 100, 100, 100], left_indent=31)
        for row, person in zip(t.rows, leadership):
            row_height(row, 16.6, exact=True)
            for j, (cell, key) in enumerate(zip(row.cells, ["role", "name", "phone", "designation"])):
                cell_borders(cell, top=(4, "000000"), bottom=(4, "000000"), left=(4, "000000"), right=(4, "000000"))
                add_text(cell, person.get(key, ""), SERIF, 9.9, j == 0, align=WD_ALIGN_PARAGRAPH.CENTER, par=clear_cell(cell), before=1)
    coords = [x for x in ev.get("coordinators", []) if (x.get("name") or "").strip()]
    if coords:
        add_text(doc, "Student Coordinators:", SERIF, 9.9, True, before=14, after=4, left=30, underline=True)
        half = (len(coords) + 1) // 2
        dense = half > 9  # mirrors the PDF engine's tighter pitch for long lists
        t = make_table(doc, half, [100, 22, 80, 100, 22, 80], left_indent=34)
        for i in range(half):
            for off, col in ((0, coords[:half]), (3, coords[half:])):
                if i < len(col):
                    person = col[i]
                    for k, text in enumerate((person["name"], "-" if person.get("roll") else "", person.get("roll", ""))):
                        cell = t.rows[i].cells[off + k]
                        add_text(cell, text, SERIF, 9.9, par=clear_cell(cell), after=0 if dense else 3)
    copy_to = [c for c in ev.get("copy_to", []) if c.strip()]
    if copy_to:
        dense_copy = bool(coords) and ((len(coords) + 1) // 2) > 9
        add_text(doc, "Copy to:", SERIF, 9.9, True, before=8 if dense_copy else 14, after=4 if dense_copy else 6, left=30, underline=True)
        for n, item in enumerate(copy_to, 1):
            add_runs(fmt(doc.add_paragraph(), after=3 if dense_copy else 10, left=54), [(f"{n})    ", SERIF, 9, False, None), (item, SERIF, 9.9, False, None)])


def person_card(cell, person):
    cell_borders(cell, top=(6, "E5E7EB"), bottom=(12, "CBD2DC"), left=(6, "E5E7EB"), right=(12, "CBD2DC"))
    set_cell_margins(cell, 8, 10, 6, 6)
    par = clear_cell(cell)
    par.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if person.get("portrait_path"):
        add_picture(par, person["portrait_path"], 128, 135)
    fmt(add_text(cell, person.get("name", ""), HEAD_FONT, 9.5, False, INK, align=WD_ALIGN_PARAGRAPH.CENTER), before=8, after=6)
    lines = [person.get("roll_number"), (person.get("department") or "").upper(),
             E.section_label(person.get("section")), person.get("designation")]
    for ln in lines:
        if (ln or "").strip():
            add_text(cell, ln.strip(), SANS, 7.5, align=WD_ALIGN_PARAGRAPH.CENTER)


def people_rows(doc, persons):
    for i in range(0, len(persons), 2):
        row = persons[i:i + 2]
        t = make_table(doc, 1, [165, 30, 165] if len(row) == 2 else [165], left_indent=(TEXT_W - 360) / 2 if len(row) == 2 else (TEXT_W - 165) / 2)
        cells = t.rows[0].cells
        person_card(cells[0], row[0])
        if len(row) == 2:
            person_card(cells[2], row[1])
        add_text(doc, "", SANS, 4, after=10)


def poster_pages(doc, ev):
    posters, people = ev.get("posters", []), list(ev.get("resource_persons", []))
    if not posters and not people:
        return
    new_page_par(doc)
    first = posters[0] if posters else None
    heading(doc, "EVENT POSTER" if first else "RESOURCE PERSONS")
    pending = people[:]
    if first:
        landscape = E.is_landscape(first["path"])
        picture_par(doc, first["path"], 488 if landscape else 495, 274 if landscape else 600, after=6)
        if landscape and pending:
            sub_heading(doc, "RESOURCE PERSONS", before=18, after=10)
            people_rows(doc, pending[:2])
            pending = pending[2:]
    else:
        people_rows(doc, pending[:4])
        pending = pending[4:]
    for extra in posters[1:]:
        new_page_par(doc)
        heading(doc, "EVENT POSTER")
        picture_par(doc, extra["path"], 495, 600)
    while pending:
        new_page_par(doc)
        heading(doc, "RESOURCE PERSONS")
        people_rows(doc, pending[:4])
        pending = pending[4:]


def highlights_page(doc, ev):
    main, action = ev.get("main_photo"), ev.get("action_photos", [])
    text = (ev.get("highlights") or "").strip()
    if not (main or action or text):
        return
    new_page_par(doc)
    heading(doc, "EVENT HIGHLIGHTS", 20)
    add_text(doc, ev.get("tagline") or E.DEFAULT_TAGLINE, SANS, 9.9, color=GREY, after=6)
    if main:
        picture_par(doc, main["path"], 491, 245, after=8)
    shown = action[:2]
    if shown:
        sub_heading(doc, "EVENT IN ACTION", before=8, after=6)
        t = make_table(doc, 1, [248, 20, 248] if len(shown) == 2 else [516], left_indent=0)
        for idx, a in enumerate(shown):
            cell = t.rows[0].cells[idx * 2]
            par = clear_cell(cell)
            par.alignment = WD_ALIGN_PARAGRAPH.CENTER
            add_picture(par, a["path"], 236, 172 if len(shown) == 2 else 215)
    if text:
        sub_heading(doc, "HIGHLIGHTS", before=14, after=6)
        add_text(doc, text, SANS, 9.9, line=12.5)


def gallery_pages(doc, ev):
    items = E.gallery_items(ev)
    for start in range(0, len(items), 6):
        chunk = items[start:start + 6]
        new_page_par(doc)
        heading(doc, "EVENT GALLERY", 20)
        add_text(doc, ev.get("tagline") or E.DEFAULT_TAGLINE, SANS, 9.9, color=GREY, after=6)
        rows = (len(chunk) + 1) // 2
        t = make_table(doc, rows, [248, 20, 248], left_indent=0)
        for i, item in enumerate(chunk):
            r, c = divmod(i, 2)
            cell = t.rows[r].cells[c * 2]
            row_height(t.rows[r], 192, exact=True)
            cell.vertical_alignment = 1
            par = clear_cell(cell)
            par.alignment = WD_ALIGN_PARAGRAPH.CENTER
            add_picture(par, item["path"], 246, 176)
            cap = "" if E.is_auto_caption(item) else item["caption"].strip()
            if cap:
                add_text(cell, cap[:90], SANS, 7.5, color=GREY, align=WD_ALIGN_PARAGRAPH.CENTER)


def details_pages(doc, ev):
    sections = [s for s in ev.get("extra_sections", []) if (s.get("heading") or s.get("text") or "").strip()]
    if not sections:
        return
    new_page_par(doc)
    heading(doc, "EVENT DETAILS", 20)
    for s in sections:
        if (s.get("heading") or "").strip():
            add_text(doc, s["heading"].upper(), HEAD_FONT, 11.1, False, BLUE, before=10, after=4)
        if (s.get("text") or "").strip():
            add_text(doc, s["text"].strip(), SERIF, 9.9, line=12.5, after=4)


def document_pages(doc, ev):
    """Landscape documents share a page (two, stacked); portrait ones get their own - same rule as the PDF."""
    slot = 0
    for d in ev.get("documents", []):
        size = E.image_size(d["path"])
        landscape = bool(size) and size[0] / size[1] >= 1.15
        cap = "" if E.is_auto_caption(d) else d["caption"].strip()
        if landscape and slot == 1:
            picture_par(doc, d["path"], 495, 300, before=10)
            if cap:
                add_text(doc, cap, SANS, 7.5, color=GREY, align=WD_ALIGN_PARAGRAPH.CENTER, before=2)
            slot = 0
            continue
        new_page_par(doc)
        heading(doc, "SUPPORTING DOCUMENTS", 20)
        picture_par(doc, d["path"], 495, 300 if landscape else 600)
        if cap:
            add_text(doc, cap, SANS, 7.5, color=GREY, align=WD_ALIGN_PARAGRAPH.CENTER, before=4)
        slot = 1 if landscape else 0


def snapshots_page(doc, ev):
    new_page_par(doc)
    heading(doc, "EVENT SNAPSHOTS", 20)
    add_text(doc, "EVENT NAME", HEAD_FONT, 13, False, INK, after=2)
    add_text(doc, ev.get("title") or "", HEAD_FONT, 9.9, False, color=INK, after=12)
    key_lines = E.non_empty_lines(ev.get("key_highlights"))
    if key_lines:
        add_text(doc, "KEY HIGHLIGHTS", HEAD_FONT, 13, False, INK, after=6)
        for i, ln in enumerate(key_lines, 1):
            title, body = E.split_title_text(ln)
            par = fmt(doc.add_paragraph(), after=4, left=30)
            par.paragraph_format.first_line_indent = Pt(-26)
            par_border(par, "left", 24, BLUE_HEX, 4)
            parts = [(f"[{i:02d}]  ", HEAD_FONT, 9.9, False, INK)]
            if title:
                parts.append((f"{title} \u2013 ", SERIF, 9.9, True, None))
            parts.append((body, SERIF, 9.9, False, None))
            add_runs(par, parts)
    blocks = [("EVENT OVERVIEW", ev.get("description")), ("OBJECTIVE", ev.get("objective")),
              ("ACTIVITIES & INTERACTION", ev.get("activities")), ("OUTCOME", ev.get("outcomes"))]
    blocks = [(t, v.strip()) for t, v in blocks if (v or "").strip()]
    if blocks:
        add_text(doc, "CONTENT COVERED", HEAD_FONT, 16, False, INK2, before=16, after=4)
        for t, body in blocks:
            add_text(doc, t, HEAD_FONT, 11.1, False, RGBColor(0x25, 0x66, 0xFF), before=6, after=2)
            add_text(doc, body, SERIF, 9.9, line=12.5, after=2)
    signature_block(doc, ev)


def signature_block(doc, ev):
    top = make_table(doc, 1, [300, 216], left_indent=0)
    top.rows[0].cells[0].paragraphs[0].paragraph_format.space_before = Pt(26)
    add_text(top.rows[0].cells[0], "APPROVAL & SIGNATURES", SANS, 11.1, True, color=INK2, par=top.rows[0].cells[0].paragraphs[0], before=26)
    add_text(top.rows[0].cells[1], "Approved as the official monthly activity report.", SANS, 8.1,
             color=RGBColor(0x69, 0x70, 0x7E), align=WD_ALIGN_PARAGRAPH.RIGHT, par=top.rows[0].cells[1].paragraphs[0], before=30)
    sigs = ev.get("signatories", [])[:3]
    if not sigs:
        return
    widths = [148, 26, 148, 26, 148]
    t = make_table(doc, 3, widths, left_indent=0)
    row_height(t.rows[1], 40, exact=True)
    for k, sig in enumerate(sigs):
        col = k * 2
        add_text(t.rows[0].cells[col], (sig.get("title") or "").upper(), SANS, 8.1, True, INK2, par=clear_cell(t.rows[0].cells[col]), before=8)
        cell_borders(t.rows[1].cells[col], bottom=(8, "6B7280"))
        cell = t.rows[2].cells[col]
        lines = [(sig.get("name") or "").strip()] + E.non_empty_lines(sig.get("details"))
        first = True
        for ln in lines[:4]:
            add_text(cell, ln, SANS, 9, align=WD_ALIGN_PARAGRAPH.CENTER, par=clear_cell(cell) if first else None, before=6 if first else 0, after=1)
            first = False


def index_pages(doc, layout, ctx, first_section_page=True):
    rows = layout["rows"]
    chunks = E.index_pages(rows)
    for pi, chunk in enumerate(chunks):
        if pi:
            new_page_par(doc)
        if pi == 0:
            heading(doc, "INDEX", 24)
            sub = f"Monthly Activity Record \u2013 Academic Year {ctx.get('academic_year', '')}".rstrip(" \u2013")
            add_text(doc, sub, SERIF, 9.9, after=6, left=0)
        else:
            heading(doc, "INDEX (contd.)", 20)
        widths = [E.IDX_X[i + 1] - E.IDX_X[i] for i in range(6)]
        t = make_table(doc, len(chunk) + 1, widths, left_indent=-(E.MARGIN_L - E.IDX_X[0]) if False else 0)
        heads = [("S.", "No."), ("Activity / Event Name",), ("Date",), ("Venue /", "Platform"), ("No. of", "Participants"), ("P. No.",)]
        row_height(t.rows[0], E.IDX_HEADER_H, exact=True)
        for cell, head in zip(t.rows[0].cells, heads):
            cell.vertical_alignment = 1
            for k, line in enumerate(head):
                add_text(cell, line, HEAD_FONT, 10, False, align=WD_ALIGN_PARAGRAPH.CENTER, par=clear_cell(cell) if k == 0 else None)
        for ri, (row, h) in enumerate(chunk, 1):
            row_height(t.rows[ri], h, exact=True)
            values = [row["sno"], row["title"], "\n".join(row["date_lines"]), row["venue"], row["participants"], row["prange"]]
            for ci, (cell, value) in enumerate(zip(t.rows[ri].cells, values)):
                cell.vertical_alignment = 1
                for k, line in enumerate(value.split("\n")):
                    add_text(cell, line, HEAD_FONT if ci == 0 else SANS, 10, False, align=WD_ALIGN_PARAGRAPH.CENTER,
                             par=clear_cell(cell) if k == 0 else None)
        for row in t.rows:
            for cell in row.cells:
                cell_borders(cell, top=(4, "000000"), bottom=(4, "000000"), left=(4, "000000"), right=(4, "000000"))
    if any(e["kind"] == "historical" for e in layout["entries"]):
        add_text(doc, "Note: pages that reproduce the original master report are embedded as page images; "
                      "they match the original design but are not editable text.", SANS, 7.5, italic=True,
                 color=GREY, before=10)


# --------------------------------------------------------------- the build
def build_docx(layout: dict, ctx: dict, combined_pdf, out_path):
    doc = Document()
    doc.core_properties.title = f'{ctx["club"]} \u2013 Monthly Activity Report'
    doc.core_properties.author = f'{ctx["institution"]} \u2014 {ctx["club"]}'
    normal = doc.styles["Normal"]
    normal.font.name = SANS
    normal.font.size = Pt(10)
    total = layout["total"]

    images = {}
    if combined_pdf:
        wanted = [p for e in layout["entries"] if e["kind"] == "historical" for p in range(e["start"], e["end"] + 1)]
        images = assembly.render_page_jpeg(Path(combined_pdf), wanted, dpi=100, quality=78)

    mode = None
    first_block = True

    def switch(to):
        nonlocal mode, first_block
        if mode == to:
            return False
        if first_block:
            sec = doc.sections[0]
        else:
            sec = doc.add_section(WD_SECTION.NEW_PAGE)
        first_block = False
        (configure_content_section(sec, ctx, total) if to == "content" else configure_image_section(sec))
        mode = to
        return True

    started = False
    if layout.get("index_pages"):
        switch("content")
        index_pages(doc, layout, ctx)
        started = True

    for entry in layout["entries"]:
        if entry["kind"] == "historical":
            switch("image")
            for pno in range(entry["start"], entry["end"] + 1):
                par = doc.add_paragraph()
                fmt(par, WD_ALIGN_PARAGRAPH.CENTER, 0, 0, line=None)
                if started or pno != entry["start"]:
                    par.paragraph_format.page_break_before = (mode == "image" and not _first_in_section(doc, par))
                par.add_run().add_picture(io.BytesIO(images[pno]), width=Pt(PAGE_W * 0.995), height=Pt(PAGE_H * 0.992))
            started = True
            continue
        changed = switch("content")
        ev = entry["event"]
        if started and not changed:
            new_page_par(doc)  # a section break already starts a fresh page when `changed`
        cover_page(doc, ev, ctx)
        circular_page(doc, ev, ctx)
        poster_pages(doc, ev)
        highlights_page(doc, ev)
        gallery_pages(doc, ev)
        details_pages(doc, ev)
        document_pages(doc, ev)
        snapshots_page(doc, ev)
        started = True

    doc.save(str(out_path))
    return total


def _first_in_section(doc, par):
    """True when `par` is the first paragraph after a section break (section start already breaks the page)."""
    prev = par._element.getprevious()
    if prev is None:
        return True
    ppr = prev.find(qn("w:pPr"))
    return ppr is not None and ppr.find(qn("w:sectPr")) is not None
