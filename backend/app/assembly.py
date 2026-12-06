"""
Combined-report assembly.

* New events are rendered by report_engine with their *final* page numbers.
* Historical pages are copied unchanged from the uploaded master PDF, and only
  the small "NN / 49" label in the page header is replaced so that every page
  of the final document agrees on numbering ("NN / TOTAL").
* The index page ranges are computed from the real page counts.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import pymupdf

from . import report_engine as E

LABEL_RE = re.compile(r"^\s*\d{1,3}\s*/\s*\d{1,3}\s*$")
BLACK_FONT = E.FONT_DIR / "ArchivoBlack-Regular.ttf"
_black = None


def _font():
    global _black
    if _black is None:
        _black = pymupdf.Font(fontfile=str(BLACK_FONT))
    return _black


def restamp_page_number(page: "pymupdf.Page", new_no: int, new_total: int) -> bool:
    """Replace the header 'NN / 49' label with the page's final 'NN / TOTAL'."""
    top_band = pymupdf.Rect(0, 0, page.rect.width, 72)
    target = None
    for block in page.get_text("dict", clip=top_band).get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                if LABEL_RE.match(span["text"]):
                    target = span
    if target is None:
        return False
    bbox = pymupdf.Rect(target["bbox"])
    page.add_redact_annot(bbox + (-1.5, -1.0, 2.0, 1.0), fill=(1, 1, 1))
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    text = f"{new_no:02d} / {new_total:02d}"
    size = 8.1
    width = _font().text_length(text, fontsize=size)
    page.insert_text(
        (555.1 - width, target["origin"][1]), text, fontsize=size,
        fontname="archivoblack", fontfile=str(BLACK_FONT), color=(0.42, 0.447, 0.498),
    )
    return True


def entry_sort_key(entry):
    ev = entry["event"]
    d = E.parse_date(ev.get("event_date"))
    import datetime as dt
    return (d or dt.date.min, 1 if entry["kind"] == "new" else 0, ev.get("id") or 0)


def build_combined(entries: list, master_path: Optional[Path], ctx: dict, out_path: Path) -> dict:
    """
    entries: [{"kind": "new"|"historical", "event": payload,
               "src_start": int, "src_end": int}]  (historical only)
    Returns a layout dict describing the final document.
    """
    entries = sorted(entries, key=entry_sort_key, reverse=True)

    # 1) page counts
    for e in entries:
        if e["kind"] == "new":
            e["pages"] = E.count_event_pages(e["event"], ctx)
        else:
            e["pages"] = e["src_end"] - e["src_start"] + 1

    rows = [E.format_index_row(i, e["event"]) for i, e in enumerate(entries, 1)]
    index_pages = E.index_page_count(rows)
    total = index_pages + sum(e["pages"] for e in entries)

    # 2) ranges (1-based, final numbering)
    cursor = index_pages + 1
    for row, e in zip(rows, entries):
        e["start"], e["end"] = cursor, cursor + e["pages"] - 1
        row["prange"] = E.page_range_text(e["start"], e["end"])
        cursor = e["end"] + 1

    # 3) render + merge
    out = pymupdf.open()
    index_bytes, n_index = E.render_index(rows, ctx, total, 1)
    assert n_index == index_pages, "index page count changed between passes"
    out.insert_pdf(pymupdf.open("pdf", index_bytes))

    master = pymupdf.open(str(master_path)) if master_path and any(
        e["kind"] == "historical" for e in entries) else None
    old_total = len(master) if master else 0
    toc = [[1, "Index", 1]]
    for e in entries:
        first_out_page = out.page_count
        if e["kind"] == "new":
            data, n = E.render_event(e["event"], ctx, e["start"], total)
            assert n == e["pages"], "event page count changed between passes"
            out.insert_pdf(pymupdf.open("pdf", data))
        else:
            out.insert_pdf(master, from_page=e["src_start"] - 1, to_page=e["src_end"] - 1)
            for k in range(e["pages"]):
                restamp_page_number(out[first_out_page + k], e["start"] + k, total)
        toc.append([1, e["event"].get("title") or "Event", e["start"]])

    out.set_toc(toc)
    out.set_metadata({
        "title": f'{ctx["club"]} \u2013 Monthly Activity Report',
        "author": f'{ctx["institution"]} \u2014 {ctx["club"]}',
        "producer": "CHRONICLE",
    })
    out.save(str(out_path), garbage=3, deflate=True)
    out.close()
    if master:
        master.close()

    assert pymupdf.open(str(out_path)).page_count == total

    return {
        "total": total,
        "index_pages": index_pages,
        "entries": [{
            "kind": e["kind"], "title": e["event"].get("title"), "start": e["start"],
            "end": e["end"], "pages": e["pages"], "event": e["event"],
        } for e in entries],
        "rows": rows,
    }


def render_page_jpeg(pdf_path: Path, page_numbers: list, dpi=100, quality=78) -> dict:
    """Return {page_number(1-based): jpeg bytes} for the requested pages."""
    doc = pymupdf.open(str(pdf_path))
    result = {}
    for n in page_numbers:
        pix = doc[n - 1].get_pixmap(dpi=dpi, alpha=False)
        result[n] = pix.tobytes("jpeg", jpg_quality=quality)
    doc.close()
    return result
