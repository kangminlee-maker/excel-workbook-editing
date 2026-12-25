from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from openpyxl import load_workbook

from workbook_manifest import MAIN_NS, worksheet_entries

EXCEL_ERROR_VALUES = {
    "#NULL!",
    "#DIV/0!",
    "#VALUE!",
    "#REF!",
    "#NAME?",
    "#NUM!",
    "#N/A",
    "#GETTING_DATA",
}


def scan_formula_errors(workbook_path: Path, *, sample_limit: int = 50) -> dict[str, Any]:
    workbook_path = workbook_path.expanduser().resolve()
    if not workbook_path.exists():
        raise FileNotFoundError(f"missing workbook: {workbook_path}")

    with ZipFile(workbook_path) as zf:
        empty_text_cells = {
            name: _empty_text_results(zf, entry)
            for name, entry in worksheet_entries(zf).items()
        }

    wb_formula = load_workbook(workbook_path, read_only=False, data_only=False)
    wb_values = load_workbook(workbook_path, read_only=False, data_only=True)
    try:
        sheets = []
        for ws_formula in wb_formula.worksheets:
            ws_values = wb_values[ws_formula.title]
            sheets.append(
                _scan_sheet(
                    ws_formula,
                    ws_values,
                    empty_text_cells=empty_text_cells.get(ws_formula.title, set()),
                    sample_limit=sample_limit,
                )
            )

        summary = {
            "formula_cell_count": sum(s["formula_cell_count"] for s in sheets),
            "literal_error_count": sum(s["literal_error_count"] for s in sheets),
            "formula_error_count": sum(s["formula_error_count"] for s in sheets),
            "uncomputed_formula_count": sum(
                s["uncomputed_formula_count"] for s in sheets
            ),
        }
        summary["error_count"] = (
            summary["literal_error_count"] + summary["formula_error_count"]
        )
        if summary["error_count"]:
            summary["status"] = "fail"
        elif summary["uncomputed_formula_count"]:
            summary["status"] = "incomplete"
        else:
            summary["status"] = "pass"

        return {
            "workbook": str(workbook_path),
            "summary": summary,
            "sheets": sheets,
            "notes": [
                "This scan reads stored results; it does not calculate formulas.",
                "status is incomplete when formulas hold no stored result. Scan the copy written by excel_engine_sample.py --save-recalculated.",
            ],
        }
    finally:
        wb_formula.close()
        wb_values.close()


def _empty_text_results(zf: ZipFile, entry: str) -> set[str]:
    """Return formula cells whose calculated result is stored as empty text.

    openpyxl reads these as None, the same as a formula with no stored result.
    """
    cells: set[str] = set()
    with zf.open(entry) as handle:
        for _, elem in ET.iterparse(handle):
            if elem.tag == f"{MAIN_NS}c":
                value = elem.find(f"{MAIN_NS}v")
                if elem.get("t") == "str" and value is not None and not value.text:
                    cells.add(elem.get("r", ""))
            elif elem.tag == f"{MAIN_NS}row":
                elem.clear()
    return cells


def _scan_sheet(
    ws_formula: Any,
    ws_values: Any,
    *,
    empty_text_cells: set[str],
    sample_limit: int,
) -> dict[str, Any]:
    formula_cell_count = 0
    literal_error_samples: list[dict[str, Any]] = []
    formula_error_samples: list[dict[str, Any]] = []
    uncomputed_formula_samples: list[dict[str, Any]] = []
    literal_error_count = 0
    formula_error_count = 0
    uncomputed_formula_count = 0

    for cell in ws_formula._cells.values():
        value = cell.value
        is_formula = cell.data_type == "f" or (
            isinstance(value, str) and value.startswith("=")
        )
        is_literal_error = cell.data_type == "e" or value in EXCEL_ERROR_VALUES

        if is_literal_error and not is_formula:
            literal_error_count += 1
            if len(literal_error_samples) < sample_limit:
                literal_error_samples.append(
                    {"cell": cell.coordinate, "value": value}
                )

        if not is_formula:
            continue

        formula_cell_count += 1
        cached_cell = ws_values[cell.coordinate]
        cached_value = cached_cell.value
        cached_is_error = (
            cached_cell.data_type == "e" or cached_value in EXCEL_ERROR_VALUES
        )

        if cached_is_error:
            formula_error_count += 1
            if len(formula_error_samples) < sample_limit:
                formula_error_samples.append(
                    {
                        "cell": cell.coordinate,
                        "formula": value,
                        "cached_value": cached_value,
                    }
                )
        elif cached_value is None and cell.coordinate not in empty_text_cells:
            uncomputed_formula_count += 1
            if len(uncomputed_formula_samples) < sample_limit:
                uncomputed_formula_samples.append(
                    {"cell": cell.coordinate, "formula": value}
                )

    return {
        "name": ws_formula.title,
        "formula_cell_count": formula_cell_count,
        "literal_error_count": literal_error_count,
        "formula_error_count": formula_error_count,
        "uncomputed_formula_count": uncomputed_formula_count,
        "literal_error_samples": literal_error_samples,
        "formula_error_samples": formula_error_samples,
        "uncomputed_formula_samples": uncomputed_formula_samples,
    }


def _to_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        f"# Formula Error Scan: {Path(report['workbook']).name}",
        "",
        "## Summary",
        "",
        f"- Status: {summary['status']}",
        f"- Formula cells: {summary['formula_cell_count']}",
        f"- Formula errors: {summary['formula_error_count']}",
        f"- Literal error cells: {summary['literal_error_count']}",
        f"- Uncomputed formulas: {summary['uncomputed_formula_count']}",
        "",
        "## Sheets",
        "",
        "| Sheet | Formulas | Formula errors | Literal errors | Uncomputed formulas |",
        "|---|---:|---:|---:|---:|",
    ]
    for sheet in report["sheets"]:
        lines.append(
            "| {name} | {formula_cell_count} | {formula_error_count} | "
            "{literal_error_count} | {uncomputed_formula_count} |".format(**sheet)
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Scan workbook formula and literal error cells."
    )
    parser.add_argument("workbook", type=Path)
    parser.add_argument("--sample-limit", type=int, default=50)
    parser.add_argument(
        "--format",
        choices=["json", "markdown"],
        default="json",
        help="Output format. Defaults to json for machine consumption.",
    )
    args = parser.parse_args()

    report = scan_formula_errors(args.workbook, sample_limit=args.sample_limit)
    if args.format == "markdown":
        print(_to_markdown(report))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
