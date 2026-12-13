from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable
from urllib.parse import quote

import requests
from pypdf import PdfReader, PdfWriter

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "source"
SUMMARY_PDF = SOURCE_DIR / "dispu_settl_1995_2025_e.pdf"
DATASET_DIR = ROOT / "dataset"
REPORT_DIR = DATASET_DIR / "reports"
SUMMARY_DIR = DATASET_DIR / "summaries"
TEXT_DIR = DATASET_DIR / "text"
CACHE_DIR = ROOT / "cache" / "wto_docs"
for p in (SOURCE_DIR, DATASET_DIR, REPORT_DIR, SUMMARY_DIR, TEXT_DIR, CACHE_DIR):
    p.mkdir(parents=True, exist_ok=True)

MONTHS = (
    "January|February|March|April|May|June|July|August|September|October|November|December"
)
DATE_RE = re.compile(rf"(\d{{1,2}}\s+(?:{MONTHS})\s+\d{{4}})")
PANEL_DATE_RE = re.compile(
    rf"Circulation of Panel Reports?\s+(\d{{1,2}}\s+(?:{MONTHS})\s+\d{{4}})", re.I
)
ARBITRATION_DATE_RE = re.compile(
    rf"Arbitration\s+award\s+circulated\s+(\d{{1,2}}\s+(?:{MONTHS})\s+\d{{4}})", re.I
)
DS_GROUP_RE = re.compile(r"\(DS\s*([^)]*)\)", re.I)
DS_NUM_RE = re.compile(r"\b(\d{1,3})\b")
WTO_API = "https://docs.wto.org/dol2fe/Pages/SS/GetXMLResults.aspx"
WTO_DIRECT = "https://docs.wto.org/dol2fe/Pages/SS/directdoc2.aspx"
OFFICIAL_SUMMARY_PAGE = "https://www.wto.org/english/res_e/publications_e/dispu_settlement_e.htm"
OFFICIAL_SUMMARY_PDF_URL = "https://www.wto.org/english/res_e/booksp_e/dispu_settl_1995_2025_e.pdf"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA})


@dataclass
class SummaryPage:
    page: int
    title: str
    dispute_numbers: list[int]
    panel_date: str | None
    raw_text: str
    clean_text: str


@dataclass
class WtoDoc:
    symbol: str
    title: str
    doc_type: str
    issue_date: str
    date: datetime | None
    filename: str
    restriction: str
    metadata: dict = field(default_factory=dict)


def clean_pdf_text(text: str) -> str:
    text = text.replace("\r", "\n")
    # Remove recurring running headers/footers while retaining legal text.
    lines = []
    for line in text.splitlines():
        s = re.sub(r"\s+", " ", line).strip()
        if not s:
            continue
        if re.fullmatch(r"\d+2026 EDITION", s):
            continue
        if s.startswith("WTO Dispute Settlement: One-Page Case Summaries"):
            continue
        # Printed page number without legal content.
        if re.fullmatch(r"\d{1,3}", s):
            continue
        lines.append(s)
    return "\n".join(lines).strip()


def flatten_outline(reader: PdfReader) -> list[tuple[int, str]]:
    result: list[tuple[int, str]] = []

    def walk(items):
        for item in items:
            if isinstance(item, list):
                walk(item)
            else:
                title = str(getattr(item, "title", item)).strip()
                title = re.sub(r"\s+", " ", title)
                try:
                    page = int(reader.get_destination_page_number(item)) + 1
                except Exception:
                    continue
                result.append((page, title))

    walk(reader.outline)
    return result


def load_summary_pages() -> list[SummaryPage]:
    reader = PdfReader(str(SUMMARY_PDF))
    outline = flatten_outline(reader)
    titles_by_page: dict[int, list[str]] = {}
    for page, title in outline:
        if 11 <= page <= 279 and not title.lower().startswith("panel reports subject"):
            titles_by_page.setdefault(page, []).append(title)

    pages: list[SummaryPage] = []
    for page in range(11, 280):
        raw = reader.pages[page - 1].extract_text() or ""
        clean = clean_pdf_text(raw)
        if len(clean) < 500 or "TIMELINE OF THE DISPUTE" not in clean:
            continue
        titles = titles_by_page.get(page, [])
        title = " / ".join(dict.fromkeys(titles)) if titles else clean.splitlines()[0]
        group = DS_GROUP_RE.search(clean)
        if not group:
            print(f"WARN: no DS group on summary page {page}", file=sys.stderr)
            continue
        nums = [int(x) for x in DS_NUM_RE.findall(group.group(1))]
        if not nums:
            print(f"WARN: no DS number on summary page {page}", file=sys.stderr)
            continue
        m = PANEL_DATE_RE.search(clean)
        date_type = "panel_report"
        if not m:
            m = ARBITRATION_DATE_RE.search(clean)
            date_type = "arbitration_award" if m else "unknown"
        panel_date = m.group(1) if m else None
        if not panel_date:
            print(f"WARN: no report circulation date on summary page {page}", file=sys.stderr)
        pages.append(
            SummaryPage(
                page=page,
                title=title,
                dispute_numbers=nums,
                panel_date=panel_date,
                raw_text=raw,
                clean_text=clean,
            )
        )
    return pages


def parse_wto_date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip().split()[0]
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            pass
    return None


def parse_summary_date(value: str | None) -> datetime | None:
    if not value:
        return None
    for fmt in ("%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            pass
    return None


def query_ds_docs(ds: int, use_cache: bool = True) -> list[WtoDoc]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"ds{ds}.xml"
    if use_cache and cache_file.exists() and cache_file.stat().st_size > 100:
        content = cache_file.read_bytes()
    else:
        params = {
            "DataSource": "Cat",
            "query": f"(@Symbol=wt/ds{ds}/*)",
            "Language": "ENGLISH",
            "XMLMaxHitsPerPage": 1000,
        }
        response = SESSION.get(WTO_API, params=params, timeout=60)
        response.raise_for_status()
        content = response.content
        cache_file.write_bytes(content)
        time.sleep(0.15)
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        return []
    ns = {"a": "http://schemas.autonomy.com/aci/"}
    docs: list[WtoDoc] = []
    for hit in root.findall(".//a:hit", ns):
        metadata = {
            child.tag: (child.text or "").strip()
            for child in hit.findall(".//a:content/DOCUMENT/*", ns)
        }
        symbol = metadata.get("SYMBOL", "")
        filename = metadata.get("FILENAMESA", "")
        if not symbol or not filename:
            continue
        issue_date = metadata.get("ISSUINGDATE", "")
        docs.append(
            WtoDoc(
                symbol=symbol,
                title=metadata.get("CATTITLE") or hit.findtext("a:title", "", ns),
                doc_type=metadata.get("TYPES", ""),
                issue_date=issue_date,
                date=parse_wto_date(issue_date),
                filename=filename,
                restriction=metadata.get("RESTRICTIONTYPENAME", ""),
                metadata=metadata,
            )
        )
    return docs


def report_stage(summary: SummaryPage) -> str:
    title = summary.title.upper()
    # Inspect only the timeline block. The analysis may later mention a later
    # Article 25 appeal even when this one-page summary covers an original panel report.
    timeline = summary.clean_text.split("1. MEASURE", 1)[0].upper()
    if "ARTICLE 21.5" in title:
        return "Article 21.5"
    if "ARBITRATION AWARD" in timeline or ARBITRATION_DATE_RE.search(summary.clean_text.split("1. MEASURE", 1)[0]):
        return "Article 25"
    return "Original"


def is_candidate_report(doc: WtoDoc, stage: str) -> bool:
    s = doc.symbol.upper().replace(" ", "")
    if "report" not in doc.doc_type.lower():
        return False
    if doc.restriction == "R":
        return False
    # Keep the principal decision only: exclude corrigenda, addenda, annexes and supplements.
    if any(token in s for token in ("CORR", "ADD.", "SUPPL", "/AB/", "ABR", "ART22")):
        return False
    if stage == "Article 21.5":
        return "/RW" in s
    if stage == "Article 25":
        return "ARB" in s
    return "/R" in s and "/RW" not in s and "ARB" not in s


def candidate_reports(summary: SummaryPage, docs_cache: dict[int, list[WtoDoc]]) -> list[WtoDoc]:
    docs: dict[str, WtoDoc] = {}
    for ds in summary.dispute_numbers:
        for doc in docs_cache.setdefault(ds, query_ds_docs(ds)):
            docs[doc.filename] = doc
    stage = report_stage(summary)
    target_date = parse_summary_date(summary.panel_date)
    candidates = [doc for doc in docs.values() if is_candidate_report(doc, stage)]
    exact = [
        doc
        for doc in candidates
        if target_date and doc.date and doc.date == target_date
    ]
    if exact:
        selected = exact
    elif len(candidates) == 1:
        selected = candidates
    elif candidates and target_date:
        # A few one-page summaries carry a typo in the circulation date. Use the closest
        # principal report of the requested stage, but reject implausibly distant matches.
        candidates.sort(
            key=lambda d: abs((d.date - target_date).days) if d.date else 10**9
        )
        if candidates[0].date is None or abs((candidates[0].date - target_date).days) <= 45:
            selected = [candidates[0]]
        else:
            selected = []
    else:
        selected = []
    selected.sort(key=lambda d: d.symbol)
    return selected


def filename_to_direct_url(filename: str) -> str:
    # Documents Online exposes the public PDF named in FILENAMESA through directdoc2.
    return f"{WTO_DIRECT}?filename={quote(filename, safe='')}&"


def safe_name(symbol: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", symbol).strip("_")
    return s or "unknown"


def split_filenames(filename: str) -> list[str]:
    # WTO stores many older reports as several PDF volumes separated by '#'.
    return [part.strip() for part in filename.split("#") if part.strip()]


def fetch_pdf_part(filename: str, destination: Path) -> bool:
    if destination.exists() and destination.stat().st_size > 1000:
        return True
    url = filename_to_direct_url(filename)
    try:
        response = SESSION.get(url, timeout=180)
    except requests.RequestException:
        return False
    if response.status_code == 200 and response.content.startswith(b"%PDF"):
        destination.write_bytes(response.content)
        return True
    return False


def merge_pdfs(parts: list[Path], destination: Path) -> bool:
    writer = PdfWriter()
    try:
        for part in parts:
            reader = PdfReader(str(part))
            for page in reader.pages:
                writer.add_page(page)
        with destination.open("wb") as f:
            writer.write(f)
        return destination.exists() and destination.stat().st_size > 1000
    except Exception as exc:
        print(f"WARN: PDF merge failed for {destination.name}: {exc}", file=sys.stderr)
        return False


def download_report(doc: WtoDoc, destination: Path) -> tuple[bool, str]:
    if destination.exists() and destination.stat().st_size > 1000:
        return True, "cached"
    filenames = split_filenames(doc.filename)
    if not filenames:
        return False, "download_failed"
    if len(filenames) == 1:
        return (True, "downloaded") if fetch_pdf_part(filenames[0], destination) else (False, "download_failed")

    part_dir = ROOT / "cache" / "report_parts" / destination.stem
    part_dir.mkdir(parents=True, exist_ok=True)
    parts: list[Path] = []
    for idx, filename in enumerate(filenames):
        part_path = part_dir / f"{idx:03d}_{Path(filename).name.lower()}"
        if not fetch_pdf_part(filename, part_path):
            return False, "download_failed"
        parts.append(part_path)
    return (True, "downloaded") if merge_pdfs(parts, destination) else (False, "merge_failed")


def extract_pdf_text(path: Path) -> str:
    try:
        reader = PdfReader(str(path))
        parts = []
        for page in reader.pages:
            try:
                parts.append(page.extract_text() or "")
            except Exception:
                parts.append("")
        text = "\n".join(parts)
    except Exception as exc:
        return f"[TEXT_EXTRACTION_FAILED] {exc}"
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def build_manifest(max_samples: int = 300) -> list[dict]:
    pages = load_summary_pages()
    docs_cache: dict[int, list[WtoDoc]] = {}
    records: list[dict] = []
    seen_pairs: set[tuple[str, int]] = set()
    for order, summary in enumerate(pages, 1):
        docs = candidate_reports(summary, docs_cache)
        if not docs:
            print(
                f"WARN: no report matched page {summary.page}, title={summary.title!r}, "
                f"DS={summary.dispute_numbers}, date={summary.panel_date}",
                file=sys.stderr,
            )
            continue
        for doc in docs:
            key = (doc.symbol, summary.page)
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            sample_num = len(records) + 1
            base = f"{sample_num:04d}_{safe_name(doc.symbol)}"
            records.append(
                {
                    "sample_id": f"WTO-{sample_num:04d}",
                    "order": sample_num,
                    "summary_pdf_page": summary.page,
                    "case_title": summary.title,
                    "dispute_numbers": summary.dispute_numbers,
                    "report_stage": report_stage(summary),
                    "panel_report_date": summary.panel_date,
                    "report_symbol": doc.symbol,
                    "report_title": doc.title,
                    "report_issuing_date": doc.issue_date.split()[0] if doc.issue_date else "",
                    "report_file": str(REPORT_DIR / f"{base}.pdf"),
                    "summary_file": str(SUMMARY_DIR / f"{base}.txt"),
                    "report_text_file": str(TEXT_DIR / f"{base}_report.txt"),
                    "summary_text_file": str(TEXT_DIR / f"{base}_summary.txt"),
                    "combined_text_file": str(TEXT_DIR / f"{base}_pair.txt"),
                    "report_url": filename_to_direct_url(doc.filename),
                    "report_filename": doc.filename,
                    "official_summary_source": OFFICIAL_SUMMARY_PDF_URL,
                    "official_publication_page": OFFICIAL_SUMMARY_PAGE,
                    "summary_text": summary.clean_text,
                    "report_text": "",
                    "download_status": "pending",
                    "text_status": "pending",
                    "summary_chars": len(summary.clean_text),
                    "report_chars": 0,
                    "report_pdf_bytes": 0,
                }
            )
            if len(records) >= max_samples:
                return records
    return records


def public_record(rec: dict) -> dict:
    # Full source/report texts live in per-sample text files and PDFs; the machine-readable
    # index retains paths, metadata and character counts to avoid duplicating hundreds of MB.
    hidden = {"summary_text", "report_text"}
    return {k: v for k, v in rec.items() if k not in hidden}


def write_records(records: list[dict]) -> None:
    DATASET_DIR.mkdir(exist_ok=True)
    jsonl = DATASET_DIR / "wto_report_summary_pairs.jsonl"
    with jsonl.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(public_record(rec), ensure_ascii=False) + "\n")
    csv_path = DATASET_DIR / "wto_report_summary_pairs.csv"
    fields = [
        "sample_id",
        "case_title",
        "dispute_numbers",
        "report_stage",
        "panel_report_date",
        "report_symbol",
        "report_title",
        "report_url",
        "summary_pdf_page",
        "report_file",
        "summary_file",
        "download_status",
        "text_status",
        "summary_chars",
        "report_chars",
        "report_pdf_bytes",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for rec in records:
            row = {k: rec.get(k, "") for k in fields}
            row["dispute_numbers"] = ";".join(map(str, rec["dispute_numbers"]))
            writer.writerow(row)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-samples", type=int, default=300)
    parser.add_argument("--manifest-only", action="store_true")
    args = parser.parse_args()

    records = build_manifest(args.max_samples)
    write_records(records)
    print(f"manifest_records={len(records)}")
    if args.manifest_only:
        for rec in records[:10]:
            print(rec["sample_id"], rec["summary_pdf_page"], rec["case_title"], rec["report_symbol"])
        return

    for rec in records:
        report_path = Path(rec["report_file"])
        ok, status = download_report(
            WtoDoc(
                symbol=rec["report_symbol"],
                title=rec["report_title"],
                doc_type="Report",
                issue_date=rec["report_issuing_date"],
                date=None,
                filename=rec["report_filename"],
                restriction="U",
            ),
            report_path,
        )
        rec["download_status"] = status
        if ok:
            report_text = extract_pdf_text(report_path)
            rec["text_status"] = "ok" if report_text else "empty"
        else:
            report_text = ""
            rec["text_status"] = "failed"
        rec["report_chars"] = len(report_text)
        rec["report_pdf_bytes"] = report_path.stat().st_size if report_path.exists() else 0
        # Save the original and reference summary together in one plain-text file,
        # and also keep the two sides as separate files for standard summarization loaders.
        summary_text = rec["summary_text"]
        Path(rec["summary_file"]).write_text(summary_text + "\n", encoding="utf-8")
        Path(rec["summary_text_file"]).write_text(summary_text + "\n", encoding="utf-8")
        Path(rec["report_text_file"]).write_text(report_text + "\n", encoding="utf-8")
        combined = (
            f"sample_id: {rec['sample_id']}\n"
            f"case_title: {rec['case_title']}\n"
            f"report_symbol: {rec['report_symbol']}\n\n"
            f"[OFFICIAL SUMMARY]\n{summary_text}\n\n"
            f"[ORIGINAL REPORT]\n{report_text}\n"
        )
        Path(rec["combined_text_file"]).write_text(combined, encoding="utf-8")
        # Avoid retaining full report text in memory after its per-sample files are written.
        rec["report_text"] = ""
        print(
            f"{rec['sample_id']} page={rec['summary_pdf_page']} symbol={rec['report_symbol']} "
            f"download={status} text={rec['text_status']} chars={rec['report_chars']}",
            flush=True,
        )

    write_records(records)
    ok = sum(1 for r in records if r["download_status"] == "downloaded" or r["download_status"] == "cached")
    text_ok = sum(1 for r in records if r["text_status"] == "ok")
    print(f"completed_records={len(records)} downloaded={ok} text_ok={text_ok}")


if __name__ == "__main__":
    main()
