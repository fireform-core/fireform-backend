"""The fillable fields of a PDF, for typing answers in by hand.

    fields = list_fields("ics_213.pdf")

Each field is listed once, in reading order, under the widget name write_pdf()
fills. `boxes` says where it is drawn (a field repeated on several pages has
several), so the UI can point at it without the user clicking the PDF.
"""

from pypdf import PdfReader

from app.core.pdf_utils import _humanize

from .geometry import CHECKBOX, COMBOBOX, LISTBOX, RADIOBUTTON, TEXT, _inherited, on_state, page_widgets
from .template import clean_tooltip

# /Ff bits (PDF 32000-1, tables 221 and 228)
FF_REQUIRED = 1 << 1
FF_MULTILINE = 1 << 12

# Signatures and push buttons are not answers, so they are left out
KINDS = {TEXT: "text", CHECKBOX: "checkbox", RADIOBUTTON: "radio", COMBOBOX: "choice", LISTBOX: "choice"}


def list_fields(pdf_path):
    fields = {}
    for number, page in enumerate(PdfReader(pdf_path).pages):
        for widget in page_widgets(page):
            if widget.field_type not in KINDS:
                continue
            field = fields.setdefault(widget.field_name, _new_field(widget))
            field["boxes"].append(_box(widget.rect, page, number))
            if widget.field_type == RADIOBUTTON:
                option = on_state(widget)[1:]
                if option not in field["options"]:
                    field["options"].append(option)

    def first_box(field):
        box = min(field["boxes"], key=lambda b: (b["page"], b["y"], b["x"]))
        # Boxes on one printed line can differ by a point or two in height
        return box["page"], round(box["y"], 2), box["x"]

    return sorted(fields.values(), key=first_box)


def _new_field(widget):
    flags = int(_inherited(widget.annotation, "/Ff") or 0)
    tooltip = clean_tooltip(str(widget.annotation.get("/TU", "")), widget.field_name)
    return {
        "name": widget.field_name,
        "label": tooltip or _humanize(widget.field_name),
        "type": KINDS[widget.field_type],
        # An unticked box is an answer, so a checkbox is never "missing"
        "required": bool(flags & FF_REQUIRED) and widget.field_type != CHECKBOX,
        "multiline": widget.field_type == TEXT and bool(flags & FF_MULTILINE),
        "options": _choice_options(widget),
        "boxes": [],
    }


def _choice_options(widget):
    """Values a dropdown or list accepts. An option is either its text or an
    [export value, shown text] pair; the export value is what gets written."""
    if widget.field_type not in (COMBOBOX, LISTBOX):
        return []
    options = _inherited(widget.annotation, "/Opt") or []
    return [str(option[0] if isinstance(option, list) else option) for option in options]


def _box(rect, page, number):
    """A widget rectangle as fractions of the page the way it is displayed:
    top-left origin, after the page's /Rotate."""
    crop = page.cropbox
    width, height = float(crop.width), float(crop.height)
    x0, x1 = sorted((rect[0], rect[2]))
    y0, y1 = sorted((rect[1], rect[3]))
    x, y = (x0 - float(crop.left)) / width, (float(crop.top) - y1) / height
    w, h = (x1 - x0) / width, (y1 - y0) / height
    for _ in range((page.rotation // 90) % 4):  # one clockwise quarter turn each
        x, y, w, h = 1 - y - h, x, h, w
    return {"page": number, "x": round(x, 4), "y": round(y, 4), "w": round(w, 4), "h": round(h, 4)}
