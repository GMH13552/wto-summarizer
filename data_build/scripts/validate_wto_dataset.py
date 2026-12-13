from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "dataset"
JSONL = DATASET / "wto_report_summary_pairs.jsonl"


def main() -> int:
    rows = [json.loads(line) for line in JSONL.read_text(encoding="utf-8").splitlines() if line.strip()]
    errors: list[str] = []
    warnings: list[str] = []

    if not rows:
        errors.append("index is empty")
    pair_keys = [(r.get("report_symbol", ""), r.get("summary_pdf_page", -1)) for r in rows]
    for key, count in Counter(pair_keys).items():
        if count > 1:
            errors.append(f"duplicate report-summary pair: {key} x {count}")

    for r in rows:
        sid = r.get("sample_id", "<missing>")
        pdf = Path(r.get("report_file", ""))
        files = [
            pdf,
            Path(r.get("summary_file", "")),
            Path(r.get("report_text_file", "")),
            Path(r.get("summary_text_file", "")),
            Path(r.get("combined_text_file", "")),
        ]
        for p in files:
            if not p.exists():
                errors.append(f"{sid}: missing file {p}")
            elif p.stat().st_size < 100:
                warnings.append(f"{sid}: suspiciously small file {p.name} ({p.stat().st_size} bytes)")
        if pdf.exists():
            head = pdf.read_bytes()[:5]
            if head != b"%PDF-":
                errors.append(f"{sid}: report is not a PDF: {pdf}")
        report_text = Path(r.get("report_text_file", "")).read_text(encoding="utf-8", errors="replace") if Path(r.get("report_text_file", "")).exists() else ""
        summary_text = Path(r.get("summary_text_file", "")).read_text(encoding="utf-8", errors="replace") if Path(r.get("summary_text_file", "")).exists() else ""
        if len(report_text) < 1000:
            errors.append(f"{sid}: extracted report text too short ({len(report_text)} chars)")
        if len(summary_text) < 500:
            errors.append(f"{sid}: extracted summary text too short ({len(summary_text)} chars)")
        if r.get("report_symbol") not in report_text and "WORLD TRADE" not in report_text.upper():
            warnings.append(f"{sid}: report symbol/title marker not found in extracted text")
        if "MEASURE" not in summary_text or "FINDINGS" not in summary_text.upper():
            warnings.append(f"{sid}: summary headings not found")

    stage_counts = Counter(r.get("report_stage", "") for r in rows)
    summary_pages = {r.get("summary_pdf_page") for r in rows}
    report = {
        "records": len(rows),
        "unique_cases": len({tuple(r.get("dispute_numbers", [])) for r in rows}),
        "unique_summary_pages": len(summary_pages),
        "unique_report_files": len({r.get("report_file") for r in rows}),
        "stage_counts": dict(stage_counts),
        "total_report_pdf_bytes": sum(int(r.get("report_pdf_bytes", 0)) for r in rows),
        "total_report_chars": sum(int(r.get("report_chars", 0)) for r in rows),
        "total_summary_chars": sum(int(r.get("summary_chars", 0)) for r in rows),
        "errors": errors,
        "warnings": warnings,
        "status": "pass" if not errors else "fail",
    }
    out = DATASET / "validation_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
