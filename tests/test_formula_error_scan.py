from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from openpyxl import Workbook

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from formula_error_scan import scan_formula_errors  # noqa: E402


class FormulaErrorScanTest(unittest.TestCase):
    def _scan(self, cached: dict[str, str]) -> dict:
        """Scan a workbook whose formula cells hold the given stored-result XML."""
        with tempfile.TemporaryDirectory() as tmpdir:
            source = Path(tmpdir) / "source.xlsx"
            target = Path(tmpdir) / "target.xlsx"
            wb = Workbook()
            for ref in cached:
                wb.active[ref] = "=1/0"
            wb.active["A1"] = 1
            wb.save(source)
            with ZipFile(source) as zin, ZipFile(target, "w") as zout:
                for name in zin.namelist():
                    data = zin.read(name)
                    if name == "xl/worksheets/sheet1.xml":
                        text = data.decode()
                        for ref, cell_xml in cached.items():
                            text, count = re.subn(
                                rf'<c r="{ref}">.*?</c>', cell_xml, text
                            )
                            self.assertEqual(count, 1)
                        data = text.encode()
                    zout.writestr(name, data)
            return scan_formula_errors(target)

    # Stored-result shapes below are the ones Microsoft Excel writes on save.
    COMPUTED = '<c r="B1"><f>SUM(A1)</f><v>1</v></c>'
    EMPTY_TEXT = '<c r="B2" t="str"><f>""</f><v/></c>'
    ERROR = '<c r="B3" t="e"><f>1/0</f><v>#DIV/0!</v></c>'
    TEXT_WITHOUT_RESULT = '<c r="B5" t="str"><f>"text"</f></c>'
    UNCOMPUTED = '<c r="B4"><f>1/0</f><v></v></c>'

    def test_openpyxl_written_formulas_are_incomplete_not_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "written.xlsx"
            wb = Workbook()
            wb.active["A1"] = "=1/0"
            wb.active["A2"] = '=""'
            wb.save(path)
            summary = scan_formula_errors(path)["summary"]
        self.assertEqual(summary["formula_cell_count"], 2)
        self.assertEqual(summary["uncomputed_formula_count"], 2)
        self.assertEqual(summary["status"], "incomplete")

    def test_computed_results_pass_including_empty_text(self) -> None:
        summary = self._scan({"B1": self.COMPUTED, "B2": self.EMPTY_TEXT})["summary"]
        self.assertEqual(summary["formula_cell_count"], 2)
        self.assertEqual(summary["uncomputed_formula_count"], 0)
        self.assertEqual(summary["status"], "pass")

    def test_one_uncomputed_formula_blocks_pass(self) -> None:
        report = self._scan({"B1": self.COMPUTED, "B4": self.UNCOMPUTED})
        self.assertEqual(report["summary"]["status"], "incomplete")
        self.assertEqual(
            [s["cell"] for s in report["sheets"][0]["uncomputed_formula_samples"]],
            ["B4"],
        )

    def test_text_typed_formula_without_result_is_uncomputed(self) -> None:
        summary = self._scan(
            {"B2": self.EMPTY_TEXT, "B5": self.TEXT_WITHOUT_RESULT}
        )["summary"]
        self.assertEqual(summary["uncomputed_formula_count"], 1)
        self.assertEqual(summary["status"], "incomplete")

    def test_known_error_outranks_uncomputed(self) -> None:
        summary = self._scan({"B3": self.ERROR, "B4": self.UNCOMPUTED})["summary"]
        self.assertEqual(summary["formula_error_count"], 1)
        self.assertEqual(summary["uncomputed_formula_count"], 1)
        self.assertEqual(summary["status"], "fail")


if __name__ == "__main__":
    unittest.main()
