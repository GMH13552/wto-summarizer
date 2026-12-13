# -*- coding: utf-8 -*-
"""为两份官方扫描版 PDF 补入 WorldTradeLaw 可搜索副本文本。

仅修改 dataset/text/ 下的 *_report.txt / *_pair.txt 以及 JSONL 中的
文本来源标注；dataset/reports/ 中的官方 WTO 扫描 PDF 保持不动。
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FALLBACK = ROOT / "source" / "worldtradelaw_fallback"
JSONL = ROOT / "dataset" / "wto_report_summary_pairs.jsonl"

PATCHES = {
    "WTO-0002": {
        "text_file": FALLBACK / "ds8_10_11_panel.txt",
        "source_url": "https://worldtradelaw.net/document.php?id=reports/wtopanelsfull/japan-alcohol(panel)(full).pdf&mode=download",
        "note": "Official WTO PDF is image-only (scanned); extracted text uses searchable copy from WorldTradeLaw. Official WTO PDF is kept in dataset/reports/.",
    },
    "WTO-0026": {
        "text_file": FALLBACK / "ds58_panel.txt",
        "source_url": "https://www.worldtradelaw.net/document.php?id=reports/wtopanelsfull/us-shrimp(panel)(full).pdf&mode=download",
        "note": "Official WTO PDF is image-only (scanned); extracted text uses searchable copy from WorldTradeLaw. Official WTO PDF is kept in dataset/reports/.",
    },
}


def clean_text(raw: str) -> str:
    import re
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def main() -> None:
    records = [json.loads(line) for line in JSONL.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_id = {r["sample_id"]: r for r in records}
    for sample_id, patch in PATCHES.items():
        rec = by_id.get(sample_id)
        if rec is None:
            raise SystemExit(f"record not found: {sample_id}")
        raw = patch["text_file"].read_text(encoding="utf-8", errors="replace")
        report_text = clean_text(raw)
        if len(report_text) < 1000:
            raise SystemExit(f"fallback text too short for {sample_id}")
        report_path = Path(rec["report_text_file"])
        report_path.write_text(report_text, encoding="utf-8")
        summary_text = Path(rec["summary_text_file"]).read_text(encoding="utf-8")
        pair_path = Path(rec["combined_text_file"])
        pair_path.write_text(
            f"[OFFICIAL SUMMARY]\n\n{summary_text}\n\n[REPORT FULL TEXT]\n\n{report_text}",
            encoding="utf-8",
        )
        rec["report_text_source_url"] = patch["source_url"]
        rec["report_text_note"] = patch["note"]
        rec["report_text_chars"] = len(report_text)
        rec["text_status"] = "ok"
        print(f"patched {sample_id}: report_chars={len(report_text)}")
    JSONL.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
    print("JSONL updated:", JSONL)


if __name__ == "__main__":
    main()
