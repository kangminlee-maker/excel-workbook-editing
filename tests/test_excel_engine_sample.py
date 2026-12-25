from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openpyxl import Workbook

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import excel_engine_sample as engine  # noqa: E402
from formula_error_scan import scan_formula_errors  # noqa: E402

ERROR_FORMULAS = {
    "B1": ("=1/0", "#DIV/0!"),
    "B2": ('=VLOOKUP("zz",A1:A2,1,FALSE)', "#N/A"),
    "B3": ("=NOSUCHFUNCTION(1)", "#NAME?"),
    "B4": ("=SQRT(-1)", "#NUM!"),
    "B5": ('="a"+1', "#VALUE!"),
    "B6": ('=INDIRECT("nope!A1")', "#REF!"),
    "B7": ("=A1:A2 C1:C2", "#NULL!"),
}


class ExcelEngineSampleTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.source = self.dir / "source.xlsx"
        self.copy = self.dir / "recalculated.xlsx"
        wb = Workbook()
        ws = wb.active
        ws.title = "Kim's 매출 Calc"
        ws["A1"], ws["A2"] = 1, 2
        for ref, (formula, _) in ERROR_FORMULAS.items():
            ws[ref] = formula
        ws["D1"], ws["D2"] = "=SUM(A1:A2)", '=""'
        wb.save(self.source)

    def _sample_with_engine(self, fake_engine):
        with (
            mock.patch.object(engine, "_ensure_platform_helper"),
            mock.patch.object(engine, "_excel_sandbox_root", return_value=self.dir),
            mock.patch.object(engine, "_run_excel_engine", side_effect=fake_engine),
        ):
            return engine.sample_workbook_cells(
                self.source, 1, ["D1"], recalculated_copy=self.copy
            )

    def test_recalculated_copy_holds_engine_output_and_source_is_unchanged(self) -> None:
        original = self.source.read_bytes()

        def save(path, *_args, save):
            self.assertTrue(save)
            path.write_bytes(b"recalculated")
            return "D1=3.0"

        self.assertEqual(self._sample_with_engine(save), {"D1": "3.0"})
        self.assertEqual(self.copy.read_bytes(), b"recalculated")
        self.assertEqual(self.source.read_bytes(), original)

    def test_missing_engine_save_is_an_error_not_a_stale_copy(self) -> None:
        with self.assertRaises(engine.ExcelEngineError):
            self._sample_with_engine(lambda *_args, save: "D1=3.0")
        self.assertFalse(self.copy.exists())

    def test_read_only_source_gets_a_writable_working_copy(self) -> None:
        self.source.chmod(0o444)

        def save(path, *_args, save):
            path.write_bytes(b"recalculated")
            return "D1=3.0"

        self._sample_with_engine(save)
        self.assertEqual(self.copy.read_bytes(), b"recalculated")

    def test_hard_link_to_source_is_rejected(self) -> None:
        os.link(self.source, self.copy)
        with self.assertRaises(ValueError):
            self._sample_with_engine(lambda *_args, save: "D1=3.0")

    def test_source_cannot_be_the_recalculated_copy(self) -> None:
        with self.assertRaises(ValueError):
            engine.sample_workbook_cells(
                self.source, 1, ["D1"], recalculated_copy=self.source
            )

    @unittest.skipUnless(
        os.environ.get("EXCEL_ENGINE_LIVE_TEST") == "1",
        "set EXCEL_ENGINE_LIVE_TEST=1 to run Microsoft Excel",
    )
    def test_live_excel_names_errors_and_feeds_the_error_scan(self) -> None:
        values = engine.sample_workbook_cells(
            self.source,
            1,
            [*ERROR_FORMULAS, "D1", "D2"],
            recalculated_copy=self.copy,
        )
        for ref, (_, expected) in ERROR_FORMULAS.items():
            self.assertEqual(values[ref], expected, ref)
        self.assertEqual(float(values["D1"]), 3)
        self.assertEqual(values["D2"], "")

        self.assertEqual(
            scan_formula_errors(self.source)["summary"]["status"], "incomplete"
        )
        summary = scan_formula_errors(self.copy)["summary"]
        self.assertEqual(summary["status"], "fail")
        self.assertEqual(summary["formula_error_count"], len(ERROR_FORMULAS))
        self.assertEqual(summary["uncomputed_formula_count"], 0)


if __name__ == "__main__":
    unittest.main()
