"""Workbooks that are made to do harm are refused before openpyxl opens them."""

import io
import zipfile

import pytest
from openpyxl import Workbook

from assurancemesh import xlsx


def parts(**changed):
    out, wb = io.BytesIO(), Workbook()
    wb.active.append(["a"])
    wb.save(out)
    with zipfile.ZipFile(out) as z:
        found = {n: z.read(n) for n in z.namelist()}
    found.update(changed.get("extra", {}))
    made = io.BytesIO()
    with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in found.items():
            z.writestr(name, content)
    return made.getvalue()


def test_an_ordinary_workbook_is_read():
    book = xlsx.open_workbook(parts())
    assert list(xlsx.rows(book.worksheets[0])) == [("a",)]


@pytest.mark.parametrize("name, content, said", [
    ("xl/worksheets/sheet1.xml",
     b"<worksheet><sheetData>" + b"<row/>" * (xlsx.MAX_ROWS + 1) + b"</sheetData></worksheet>",
     "more than 100,000 rows"),
    ("xl/worksheets/sheet1.xml", b"<!DOCTYPE x [<!ENTITY a 'b'>]><worksheet/>", "document type"),
    ("xl/styles.xml", b"<styleSheet>" + b"<x/>" * (xlsx.MAX_OTHER_ELEMENTS + 1) + b"</styleSheet>", "too much"),
    ("xl/other.bin", b"0" * (xlsx.MAX_UNPACKED + 1), "too large"),
])
def test_a_workbook_made_to_do_harm_is_refused(name, content, said):
    with pytest.raises(ValueError, match=said):
        xlsx.open_workbook(parts(extra={name: content}))
