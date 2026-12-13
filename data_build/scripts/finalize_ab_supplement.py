# -*- coding: utf-8 -*-
"""收尾：补丁激素案扫描版AB文本、修正N/A标记、重建CSV与统计。"""
import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DS = ROOT / "dataset"
FALLBACK_TXT = ROOT / "source" / "worldtradelaw_fallback" / "ds26_48_ab.txt"
AB_SRC = "https://worldtradelaw.net/document.php?id=reports/wtoab/ec-hormones(ab).pdf&mode=download"
AB_NOTE = ("Official WTO Appellate Body PDF is image-only (scanned); extracted text uses "
           "searchable copy from WorldTradeLaw. Official WTO PDF is kept in dataset/reports_ab/.")


def clean(raw: str) -> str:
    t = raw.replace("\r\n", "\n").replace("\r", "\n")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def main() -> None:
    ab_text = clean(FALLBACK_TXT.read_text(encoding="utf-8", errors="replace"))
    assert len(ab_text) > 1000
    records = [json.loads(l) for l in (DS / "wto_report_summary_pairs.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    for r in records:
        # 1) N/A 修正
        s = Path(r["summary_text_file"]).read_text(encoding="utf-8")
        m = re.search(r"Circulation of AB Reports?\s+([^\n|]*)", s)
        d = (m.group(1).strip() if m else "").upper().replace(" ", "")
        r["summary_covers_ab"] = bool(d and d not in ("NA", "N/A"))
        # 2) 激素案AB补丁
        if r["sample_id"] in ("WTO-0007", "WTO-0008"):
            base = Path(r["report_text_file"]).stem[: -len("_report")]
            ab_path = DS / "text" / f"{base}_ab.txt"
            ab_path.write_text(ab_text, encoding="utf-8")
            panel = Path(r["report_text_file"]).read_text(encoding="utf-8")
            full = ("[PANEL / COMPLIANCE REPORT]\n\n" + panel
                    + "\n\n[APPELLATE BODY REPORT]\n\n" + ab_text)
            full_path = DS / "text" / f"{base}_full.txt"
            full_path.write_text(full, encoding="utf-8")
            summary = Path(r["summary_text_file"]).read_text(encoding="utf-8")
            Path(r["combined_text_file"]).write_text(
                "[OFFICIAL SUMMARY]\n\n" + summary + "\n\n[REPORT FULL TEXT]\n\n" + full,
                encoding="utf-8")
            r.update(ab_status="ok", ab_text_file=str(ab_path), ab_report_chars=len(ab_text),
                     full_text_file=str(full_path), full_chars=len(full),
                     ab_text_source_url=AB_SRC, ab_text_note=AB_NOTE)
            print("patched", r["sample_id"], "full_chars=", len(full))
    (DS / "wto_report_summary_pairs.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")

    # 同步去重索引
    by_id = {r["sample_id"]: r for r in records}
    dedup_path = DS / "wto_report_summary_pairs_dedup.jsonl"
    dedup = [json.loads(l) for l in dedup_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    for r in dedup:
        src = by_id[r["sample_id"]]
        r.update({k: v for k, v in src.items()
                  if k.startswith("ab_") or k.startswith("full_") or k == "summary_covers_ab"})
    dedup_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in dedup) + "\n", encoding="utf-8")

    # 3) 重建CSV（含AB与full字段）
    cols = ["sample_id", "order", "case_title", "dispute_numbers", "report_stage",
            "panel_report_date", "report_symbol", "report_title", "summary_pdf_page",
            "report_url", "report_file", "summary_file", "report_text_file",
            "summary_text_file", "combined_text_file", "summary_chars", "report_chars",
            "shared_summary", "summary_covers_ab", "summary_mentions_art215",
            "ab_status", "ab_report_symbol", "ab_report_url", "ab_report_file",
            "ab_text_file", "ab_report_chars", "full_text_file", "full_chars"]
    with (DS / "wto_report_summary_pairs.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in records:
            row = dict(r)
            for k, v in row.items():
                if isinstance(v, list):
                    row[k] = "; ".join(map(str, v))
            w.writerow(row)

    # 4) 汇总统计
    import collections
    stats = collections.Counter(r.get("ab_status") for r in records)
    full_covered = sum(1 for r in records if r.get("ab_status") in ("ok", "not_applicable"))
    print("ab_status:", dict(stats))
    print("全文覆盖完整样本:", full_covered, "/", len(records))
    print("covers_ab=true:", sum(r["summary_covers_ab"] for r in records))
    (DS / "ab_supplement_report.json").write_text(json.dumps({
        "ab_status_counts": dict(stats),
        "records": len(records),
        "ab_ok": stats.get("ok", 0),
        "ab_not_applicable": stats.get("not_applicable", 0),
        "scanned_ab_patched": ["WTO-0007", "WTO-0008"],
    }, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
