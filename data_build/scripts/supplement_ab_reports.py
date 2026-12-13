# -*- coding: utf-8 -*-
"""修法一：为配对样本补齐上诉机构（AB）报告，生成全原文覆盖版。

规则：
- 仅当官方摘要时间线含 "Circulation of AB Report <date>" 时补齐；
- Original 阶段 -> WT/DSx/AB/R；Article 21.5 阶段 -> WT/DSx/AB/RW*；
- 按 AB 发布日期精确匹配，单日多份不同文件则全部保留并拼接；
- 无 AB 的样本 full_text 仍为原 panel 文本。
输出：dataset/reports_ab/、dataset/text/*_ab.txt、*_full.txt、
更新 JSONL 索引与 CSV，并写 dataset/ab_supplement_report.json。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_wto_dataset as B

AB_DIR = B.DATASET_DIR / "reports_ab"
AB_DIR.mkdir(parents=True, exist_ok=True)
AB_DATE_RE = re.compile(
    rf"Circulation of AB Reports?\s+(?:[a-z]\s+)?(\d{{1,2}}\s+(?:{B.MONTHS})\s+\d{{4}})", re.I
)


def find_ab_date(rec: dict) -> str | None:
    text = Path(rec["summary_text_file"]).read_text(encoding="utf-8")
    m = AB_DATE_RE.search(text)
    return m.group(1) if m else None


def ab_candidates(rec: dict, docs_cache: dict) -> list:
    stage = rec["report_stage"]
    if stage == "Article 25":
        return []
    docs: dict[str, object] = {}
    for ds in rec["dispute_numbers"]:
        for doc in docs_cache.setdefault(ds, B.query_ds_docs(ds)):
            docs[doc.filename] = doc
    out = []
    for doc in docs.values():
        s = doc.symbol.upper().replace(" ", "")
        if "/AB/" not in s:
            continue
        if "report" not in doc.doc_type.lower():
            continue
        if doc.restriction == "R":
            continue
        if any(t in s for t in ("CORR", "ADD.", "SUPPL")):
            continue
        if stage == "Article 21.5":
            if "/AB/RW" in s:
                out.append(doc)
        else:
            if "/AB/R" in s and "/AB/RW" not in s:
                out.append(doc)
    return out


def select_ab(rec: dict, docs_cache: dict) -> list:
    cands = ab_candidates(rec, docs_cache)
    if not cands:
        return []
    target = B.parse_summary_date(find_ab_date(rec))
    exact = [d for d in cands if target and d.date and d.date == target]
    if exact:
        selected = exact
    elif len(cands) == 1:
        selected = cands
    elif target:
        cands.sort(key=lambda d: abs((d.date - target).days) if d.date else 10**9)
        best = cands[0]
        selected = [best] if best.date and abs((best.date - target).days) <= 45 else []
    else:
        selected = []
    # 同一文件只保留一次
    uniq: dict[str, object] = {d.filename: d for d in selected}
    return sorted(uniq.values(), key=lambda d: d.symbol)


def process_record(rec: dict, docs_cache: dict) -> dict:
    base = Path(rec["report_text_file"]).stem[: -len("_report")]
    if not find_ab_date(rec):
        rec.update(ab_status="not_applicable", full_text_file=rec["report_text_file"],
                   full_chars=rec["report_chars"])
        return rec
    selected = select_ab(rec, docs_cache)
    if not selected:
        rec.update(ab_status="not_found", full_text_file=rec["report_text_file"],
                   full_chars=rec["report_chars"])
        return rec
    order = rec["order"]
    ab_texts, ab_files, ab_symbols, ab_urls, statuses = [], [], [], [], []
    for doc in selected:
        dest = AB_DIR / f"{order:04d}_{B.safe_name(doc.symbol)}.pdf"
        ok, status = B.download_report(doc, dest)
        statuses.append(status)
        if not ok:
            continue
        text = B.extract_pdf_text(dest)
        ab_files.append(str(dest))
        ab_symbols.append(doc.symbol)
        ab_urls.append(B.filename_to_direct_url(doc.filename))
        if text and not text.startswith("[TEXT_EXTRACTION_FAILED]"):
            ab_texts.append(text)
    if not ab_files:
        rec.update(ab_status="download_failed", full_text_file=rec["report_text_file"],
                   full_chars=rec["report_chars"])
        return rec
    if not ab_texts:
        rec.update(ab_status="empty_text", ab_report_file=ab_files,
                   ab_report_symbol=ab_symbols, ab_report_url=ab_urls,
                   full_text_file=rec["report_text_file"], full_chars=rec["report_chars"])
        return rec
    ab_text = "\n\n".join(ab_texts)
    ab_path = B.TEXT_DIR / f"{base}_ab.txt"
    ab_path.write_text(ab_text, encoding="utf-8")
    panel_text = Path(rec["report_text_file"]).read_text(encoding="utf-8")
    full_text = (
        "[PANEL / COMPLIANCE REPORT]\n\n" + panel_text
        + "\n\n[APPELLATE BODY REPORT]\n\n" + ab_text
    )
    full_path = B.TEXT_DIR / f"{base}_full.txt"
    full_path.write_text(full_text, encoding="utf-8")
    summary_text = Path(rec["summary_text_file"]).read_text(encoding="utf-8")
    Path(rec["combined_text_file"]).write_text(
        "[OFFICIAL SUMMARY]\n\n" + summary_text + "\n\n[REPORT FULL TEXT]\n\n" + full_text,
        encoding="utf-8",
    )
    rec.update(
        ab_status="ok" if len(ab_text) >= 1000 else "short_text",
        ab_report_symbol=ab_symbols,
        ab_report_url=ab_urls,
        ab_report_file=ab_files,
        ab_text_file=str(ab_path),
        ab_report_chars=len(ab_text),
        full_text_file=str(full_path),
        full_chars=len(full_text),
    )
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", type=str, default="", help="只处理指定 sample_id，逗号分隔")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    jsonl = B.DATASET_DIR / "wto_report_summary_pairs.jsonl"
    records = [json.loads(l) for l in jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
    only = set(args.only.split(",")) if args.only else None
    docs_cache: dict = {}
    done = 0
    for rec in records:
        if only and rec["sample_id"] not in only:
            continue
        if args.limit and done >= args.limit:
            break
        process_record(rec, docs_cache)
        done += 1
        print(f"{rec['sample_id']} stage={rec['report_stage']} ab={rec['ab_status']} "
              f"full_chars={rec.get('full_chars')}", flush=True)
        time.sleep(0.1)
    jsonl.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
                     encoding="utf-8")
    # 同步去重索引
    dedup_path = B.DATASET_DIR / "wto_report_summary_pairs_dedup.jsonl"
    by_id = {r["sample_id"]: r for r in records}
    dedup = [json.loads(l) for l in dedup_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    for r in dedup:
        src = by_id.get(r["sample_id"])
        if src:
            r.update({k: v for k, v in src.items() if k.startswith("ab_") or k.startswith("full_")})
    dedup_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in dedup) + "\n",
                          encoding="utf-8")
    # 汇总
    import collections
    stats = collections.Counter(r.get("ab_status") for r in records if r.get("ab_status"))
    report = {"processed": done, "ab_status_counts": dict(stats)}
    (B.DATASET_DIR / "ab_supplement_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("SUMMARY", json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
