from __future__ import annotations

import io
import sys
import tempfile
import time
import unittest
import warnings
from pathlib import Path
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.chart import BarChart, Reference
from openpyxl.comments import Comment
from openpyxl.worksheet.table import Table

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from inspect_workbook import inspect_workbook  # noqa: E402
from workbook_manifest import (  # noqa: E402
    OPENPYXL_SAVE_RISKS,
    build_workbook_manifest,
    openpyxl_save_risks,
)

SHEET = "xl/worksheets/sheet1.xml"
DRAWING = "xl/drawings/drawing1.xml"
COMMENTS = "xl/comments/comment1.xml"
SHAPE = (
    '<absoluteAnchor xmlns="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"'
    ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
    '<pos x="0" y="0"/><ext cx="900000" cy="900000"/>'
    '<sp macro="" textlink=""><nvSpPr><cNvPr id="9" name="TextBox 1"/>'
    '<cNvSpPr txBox="1"/></nvSpPr><spPr><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></spPr>'
    "<txBody><a:bodyPr/><a:p><a:r><a:t>REVIEW NOTE</a:t></a:r></a:p></txBody></sp>"
    "<clientData/></absoluteAnchor>"
)
SPARKLINES = (
    '<extLst><ext uri="{05C60535-1F16-4fd2-B633-F4F36F0B64E0}"'
    ' xmlns:x14="http://schemas.microsoft.com/office/spreadsheetml/2009/9/main">'
    "<x14:sparklineGroups/></ext></extLst>"
)

# kind -> parts to add, or (closing tag, xml inserted before it) for existing parts.
PLANTS = {
    "shapes": {DRAWING: ("</wsDr>", SHAPE)},
    "slicers": {"xl/slicers/slicer1.xml": "<slicers/>"},
    "vector_images": {"xl/media/image9.emf": "emf"},
    "threaded_comments": {"xl/threadedComments/threadedComment1.xml": "<x/>"},
    "formatted_comments": {
        COMMENTS: ("</text>", "<r><rPr><b/></rPr><t>bold</t></r>")
    },
    "macros": {"xl/vbaProject.bin": "vba"},
    "form_controls": {"xl/ctrlProps/ctrlProp1.xml": "<formControlPr/>"},
    "dynamic_arrays": {
        "xl/metadata.xml": '<metadata><metadataType name="XLDAPR"/></metadata>'
    },
    "data_connections": {"xl/connections.xml": "<connections/>"},
    "worksheet_extensions": {SHEET: ("</worksheet>", SPARKLINES)},
}


def _kinds(path: Path) -> list[str]:
    with ZipFile(path) as zf:
        return [risk["kind"] for risk in openpyxl_save_risks(zf)]


class OpenpyxlSaveRisksTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.plain = self.dir / "plain.xlsx"
        wb = Workbook()
        ws = wb.active
        for row in (("k", "v"), ("a", 1), ("b", 2)):
            ws.append(row)
        ws["D1"] = "=SUM(B2:B3)"
        ws["D2"].comment = Comment("plain note", "reviewer")
        ws.add_table(Table(displayName="T", ref="A1:B3"))
        chart = BarChart()
        chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=3))
        ws.add_chart(chart, "F1")
        wb.save(self.plain)

    def _plant(self, kind: str) -> Path:
        target = self.dir / f"{kind}.xlsx"
        plants = dict(PLANTS[kind])
        with ZipFile(self.plain) as zin, ZipFile(target, "w") as zout:
            for name in zin.namelist():
                data = zin.read(name).decode()
                if name in plants:
                    marker, xml = plants.pop(name)
                    self.assertIn(marker, data)
                    head, tail = data.rsplit(marker, 1)
                    data = head + xml + marker + tail
                zout.writestr(name, data)
            for name, content in plants.items():
                zout.writestr(name, content)
        return target

    def test_plain_workbook_reports_no_risk(self) -> None:
        self.assertEqual(_kinds(self.plain), [])

    def test_every_kind_is_detected_and_really_lost_on_save(self) -> None:
        self.assertEqual(
            set(PLANTS) | {"rich_text_cells"},
            {kind for kind, *_ in OPENPYXL_SAVE_RISKS},
        )
        for kind in PLANTS:
            with self.subTest(kind=kind):
                planted = self._plant(kind)
                self.assertEqual(_kinds(planted), [kind])
                saved = self.dir / f"{kind}_saved.xlsx"
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    load_workbook(planted).save(saved)
                self.assertEqual(_kinds(saved), [])

    def test_note_color_and_legacy_buttons_are_detected(self) -> None:
        cases = {
            "formatted_comments": (
                "xl/comments9.xml",
                '<comments><rPr><color rgb="FFFF0000"/></rPr></comments>',
            ),
            "form_controls": (
                "xl/drawings/vmlDrawing9.vml",
                '<x:ClientData ObjectType="Button"/>',
            ),
        }
        default_note = (
            '<comments><rPr><sz val="9"/><color indexed="81"/></rPr></comments>',
            '<x:ClientData ObjectType="Note"/>',
        )
        for (kind, (part, xml)), harmless in zip(cases.items(), default_note):
            for content, expected in ((xml, [kind]), (harmless, [])):
                buffer = io.BytesIO()
                with ZipFile(buffer, "w") as zf:
                    zf.writestr(part, content)
                with ZipFile(buffer) as zf:
                    found = [risk["kind"] for risk in openpyxl_save_risks(zf)]
                self.assertEqual(found, expected, content)

    def test_rich_text_is_lost_by_default_and_kept_when_requested(self) -> None:
        path = self.dir / "rich.xlsx"
        wb = Workbook()
        wb.active["A1"] = CellRichText("a ", TextBlock(InlineFont(b=True), "bold"))
        wb.save(path)
        self.assertEqual(_kinds(path), ["rich_text_cells"])
        saved = self.dir / "rich_saved.xlsx"
        load_workbook(path).save(saved)
        self.assertEqual(_kinds(saved), [])
        load_workbook(path, rich_text=True).save(saved)
        self.assertEqual(_kinds(saved), ["rich_text_cells"])

    def test_both_inspection_tools_surface_the_risk(self) -> None:
        planted = self._plant("shapes")
        report = inspect_workbook(planted)
        self.assertEqual(report["openpyxl_save_risks"][0]["parts"], [DRAWING])
        messages = [
            o["message"]
            for o in build_workbook_manifest(planted)["parser_observations"]
        ]
        self.assertTrue(any(DRAWING in message for message in messages))
        self.assertEqual(inspect_workbook(self.plain)["openpyxl_save_risks"], [])

    def test_malformed_note_markup_is_scanned_in_linear_time(self) -> None:
        buffer = io.BytesIO()
        with ZipFile(buffer, "w") as zf:
            zf.writestr("xl/comments1.xml", "<b " * (128 * 1024 // 3))
        with ZipFile(buffer) as zf:
            started = time.perf_counter()
            self.assertEqual(openpyxl_save_risks(zf), [])
            self.assertLess(time.perf_counter() - started, 1)

    def test_pattern_split_across_read_chunks_is_found(self) -> None:
        import workbook_manifest

        buffer = io.BytesIO()
        with ZipFile(buffer, "w") as zf:
            zf.writestr("part.xml", "x" * 60 + "<x14:sparklineGroups/>")
        with ZipFile(buffer) as zf:
            self.assertTrue(
                workbook_manifest._part_contains(
                    zf, "part.xml", rb"<x14:sparklineGroups\b", chunk_size=65
                )
            )


if __name__ == "__main__":
    unittest.main()
