# -*- coding: utf-8 -*-
"""
WTO 文书处理管线 v2（自包含）

面向"用户上传完整文书"的场景：
  extract_text(filename, data)   PDF / DOCX / TXT / JSONL → 纯文本
  build_report_inputs(text)      整篇 → {title, measure, findings[], trace}
"""
import io
import re
import zipfile

# ---------------- 清洗 ----------------
PAGE_HDR = re.compile(r"WT/DS\d+/\w+\s*Page[:\s]*\d+(/\d+)?", re.I)
DOTLEAD = re.compile(r"\.(\s*\.){3,}")
RUNNING = re.compile(r"(?m)^\s*WT/DS\d+/\w+\s*$")
PAGENO = re.compile(r"(?m)^\s*-?\s*\d{1,3}\s*-?\s*$")
HEAD_ROMAN = re.compile(r"(?m)^[ \t]*([IVX]{1,6})\.\s+([A-Z][A-Z0-9 ,/&()'’\-\.]{2,90})[ \t]*$")
HEAD_ARAB = re.compile(r"(?m)^[ \t]*(\d{1,2})\s+([A-Z][A-Z0-9 ,/&()'’\-\.]{2,90})[ \t]*$")
PART_MARK = re.compile(r"(?m)^\[\s*(PANEL / COMPLIANCE REPORT|APPELLATE BODY REPORT)\s*\]\s*$")
SUB = re.compile(r"(?m)^[ \t]*([A-Z])\.\s+([A-Z][A-Za-z0-9 ,/&()'’\-\.:]{3,90})[ \t]*$")
TRAIL_NUM = re.compile(r"\s+\d{1,3}$")
ABBREV = re.compile(r"\b(Art|Arts|No|Nos|para|paras|Section|Sec|Ch|Chapter|Vol|e\.g|i\.e)\.", re.I)
INITIAL = re.compile(r"\b([A-Z])\.(?=\s)")

HOLDV = re.compile(r"\b(we (?:therefore )?(?:find|conclude|hold|consider|are of the view)|"
                   r"the panel (?:therefore )?(?:finds|concludes|considers)|"
                   r"having (?:found|examined)|for (?:these|the foregoing) reasons|"
                   r"accordingly,? (?:we|the panel)|in (?:our|the panel's) view|"
                   r"we (?:therefore )?(?:uphold|reverse|reject))\b", re.I)

# 章节标题有效性：这些是"非裁定"章节
SKIP_HEAD = re.compile(r"INTRODUC|PROCEDUR|ARGUMENT|THIRD PART|INTERIM REVIEW|"
                       r"ORGANIZATION|TABLE OF|CONTENT|ABBREVIATION|BACKGROUND$", re.I)
# 这些更像是"逐条裁决"章节（优先）
GOOD_HEAD = re.compile(r"ARTICLE|ART\.|ART |CLAIM|MEASURE|WHETHER|CONSISTEN|VIOLAT|"
                       r"FINDING|DETERMINATION|ASSESSMENT|ANALYSIS", re.I)
# 目录密度去 TOC 的判定参数（见 parse_sections）
TOC_WIN = 1200          # 邻域半宽（字符）
TOC_MIN_OTHERS = 4      # 邻域内其他候选 >= 该值则判为目录

AGREE = (r"(Agreement on Subsidies and Countervailing Measures|Agreement on Agriculture|"
         r"Anti-?Dumping Agreement|Agreement on Technical Barriers to Trade|"
         r"Agreement on the Application of Sanitary and Phytosanitary Measures|"
         r"General Agreement on Trade in Services|"
         r"Agreement on Trade-Related Aspects of Intellectual Property Rights|"
         r"General Agreement on Tariffs and Trade|Agreement on Safeguards|"
         r"GATT|GATS|TRIPS|SPS|TBT|ADA|ASCM|SCM|AA|DSU|TRIMs?|SA|SG)")
ART = r"Art(?:s|icle|icles)?\.?\s*([IVXLC]{1,5})?\s*:?\s*(\d+(?:\.\d+)*(?:\([a-z0-9]+\))?)"
PROV_WITH = re.compile(r"\b" + AGREE + r"\s*(?:Agreement\s*)?[,\s]*" + ART, re.I)

_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def _roman_to_int(s):
    tot, prev = 0, 0
    for ch in reversed(s.upper()):
        v = _ROMAN.get(ch, 0)
        tot += v if v >= prev else -v
        prev = max(prev, v)
    return tot


def _kill_spaced(t):
    t = re.sub(r"W\s*T\s*/\s*D\s*S\s*\d+\s*(?:/\s*[A-Z]+\s*)*", " ", t)
    return re.sub(r"\bP\s*a\s*g\s*e\s*\d+\b", " ", t)


def clean(t):
    t = _kill_spaced(t.replace("\r", "\n"))
    out = []
    for ln in t.split("\n"):
        if DOTLEAD.search(ln):
            continue
        if ln.count("WT/DS") >= 1 and len(ln) < 240:
            continue
        if PAGENO.match(ln) or RUNNING.match(ln):
            continue
        if HEAD_ROMAN.fullmatch(ln.strip()) or HEAD_ARAB.fullmatch(ln.strip()):
            out.append(ln)
            continue
        if re.match(r"^\s*\d{1,3}\s+[A-Z]", ln) and len(ln) < 320:
            continue
        out.append(PAGE_HDR.sub(" ", ln))
    return re.sub(r"[ \t]+", " ", "\n".join(out))


def rejoin(t):
    buf, out = "", []
    for ln in t.split("\n"):
        ln = ln.strip()
        if not ln:
            if buf:
                out.append(buf)
                buf = ""
            continue
        buf = (buf + " " + ln) if buf else ln
        if re.search(r"[.!?:;]\s*$", ln) and len(buf) > 60:
            out.append(buf)
            buf = ""
    if buf:
        out.append(buf)
    return "\n".join(out)


def split_sents(t):
    t2 = INITIAL.sub(r"\1:", ABBREV.sub(r"\1:", t))
    ss = [p.strip() for p in re.split(r"(?<=[.;!?])\s+(?=[A-Z(\"“0-9])", t2)]
    return [s for s in ss if len(s) >= 35]


def split_parts(text):
    marks = list(PART_MARK.finditer(text))
    if not marks:
        return {"PANEL": text}
    parts = {}
    for i, m in enumerate(marks):
        st = m.end()
        en = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        key = "AB" if "APPELLATE" in m.group(1).upper() else "PANEL"
        parts[key] = text[st:en]
    return parts


def parse_sections(text):
    cands = []
    for m in HEAD_ROMAN.finditer(text):
        name = TRAIL_NUM.sub("", m.group(2)).strip(" .")
        if len(name) >= 3:
            cands.append((m.start(), _roman_to_int(m.group(1)), name))
    for m in HEAD_ARAB.finditer(text):
        name = TRAIL_NUM.sub("", m.group(2)).strip(" .")
        if len(name) >= 3:
            cands.append((m.start(), int(m.group(1)), name))
    cands.sort()
    if not cands:
        return [("BODY", text)]
    import bisect
    pos = [c[0] for c in cands]
    keep = []
    for c in cands:
        # 目录密度去 TOC：邻域内如果挤着 >=4 个候选标题，判为目录行。
        # 邻域半宽不能太大：Article 21.5 / Article 25 这类新报告的 3–7 节都很短、
        # 挤在 4k 字符内，窗口过大会把正文短章节误判成目录、连 FINDINGS 一起删掉。
        lo = bisect.bisect_left(pos, c[0] - TOC_WIN)
        hi = bisect.bisect_right(pos, c[0] + TOC_WIN)
        if (hi - lo - 1) >= TOC_MIN_OTHERS:
            continue
        keep.append(c)
    start = next((i for i, c in enumerate(keep) if c[1] == 1), 0)
    seq, last = [], 0
    for c in keep[start:]:
        v = c[1]
        if v == last + 1 or (v > last and v - last <= 3):
            seq.append(c)
            last = v
    if not seq:
        return [("BODY", text)]
    out = []
    for i, (p, v, name) in enumerate(seq):
        en = seq[i + 1][0] if i + 1 < len(seq) else len(text)
        out.append((name, text[p:en]))
    return out


def find_sec(secs, pattern):
    pat = re.compile(pattern, re.I)
    return "\n".join(t for n, t in secs if pat.search(n))


def claim_blocks(find_text):
    subs = list(SUB.finditer(find_text))
    if len(subs) < 2:
        return [("FINDINGS", find_text)]
    out = []
    for i, m in enumerate(subs):
        st = m.start()
        en = subs[i + 1].start() if i + 1 < len(subs) else len(find_text)
        if en - st > 600:
            out.append((m.group(1) + ". " + re.sub(r"\s+", " ", m.group(2)).strip(),
                        find_text[st:en]))
    return out


def paragraphs(text, min_len=120):
    t = rejoin(clean(text))
    # 段落号有两种写法：老报告 "6.5 The Panel..."，2023 年后的报告 "7.1. The Panel..."
    # 数字末尾的点可有可无，否则新式报告整篇切不开、退化成 1–2 个巨型段落。
    ps = re.split(r"(?<=[.;!?])\s+(?=\d{1,3}\.\d{1,3}\.?\s)", t)
    return [p.strip() for p in ps if len(p.strip()) >= min_len]


def center_window(para, budget=800):
    ss = split_sents(para)
    if not ss:
        return para[: budget * 4]
    anchor = next((i for i, s in enumerate(ss) if HOLDV.search(s)), len(ss) - 1)
    picked, used = [ss[anchor]], max(1, len(ss[anchor]) // 4)
    step = 1
    while used < budget and step <= len(ss):
        for j in (anchor + step, anchor - step):
            if 0 <= j < len(ss):
                tk = max(1, len(ss[j]) // 4)
                if used + tk <= budget:
                    picked.append(ss[j])
                    used += tk
        step += 1
    order = {s: i for i, s in enumerate(ss)}
    picked.sort(key=lambda s: order.get(s, 0))
    return " ".join(picked)


def _guess_title(text):
    """封面形如：
    RESTRICTED WORLD TRADE WT/DS2/R 29 January 1996 ORGANIZATION (96-0326)
    United States - Standards for Reformulated and Conventional Gasoline Report of the Panel
    取 "Report of the Panel" 之前的片段，按 ' - ' 切开，左半只保留最后几个词。
    """
    head = re.sub(r"\s+", " ", text[:3000])
    m = re.search(r"(Report of the (?:Panel|Appellate Body)|Award of the Arbitrator)", head, re.I)
    pre = head[:m.start()].strip() if m else head[:400]
    pre = re.sub(r"\(?\d{2}-\d+\)?", " ", pre)                      # 去掉 (96-0326)
    pre = re.sub(r"\bWT/DS\S+", " ", pre)
    pre = re.sub(r"\b\d{1,2}\s+\w+\s+\d{4}\b", " ", pre)
    pre = re.sub(r"\bPage:\s*\d+\s*(?:/\s*\d+)?", " ", pre, flags=re.I)   # 去掉 Page: 1/39
    pre = re.sub(r"\bRECOURSE\b.*$", " ", pre, flags=re.I)                # 去掉 RECOURSE TO ARTICLE 21.5 ...
    pre = re.sub(r"\b(?:ARBITRATION|ARBITRAL)\b.*$", " ", pre, flags=re.I)  # 去掉 ARBITRATION UNDER ...
    pre = re.sub(r"\b(RESTRICTED|WORLD TRADE|ORGANIZATION|Original: English)\b", " ", pre, flags=re.I)
    pre = re.sub(r"\s+", " ", pre).strip(" ,.")
    if " - " in pre or " – " in pre:
        sep = " – " if " – " in pre else " - "
        left, right = pre.rsplit(sep, 1)
        left = " ".join(left.split()[-3:])                          # 只保留 "United States"
        return (left + " – " + right.strip())[:120]
    return pre[:120] or "未识别标题"


AGREE_PATTERNS = {
    # 注意：WTO 报告常把 GATT 定义为 "the General Agreement"，必须先于 GATS 匹配
    "GATT": r"\bGATT(?: 1994)?\b|\bGeneral Agreement on Tariffs and Trade\b|"
            r"\bthe General Agreement\b(?! on Trade in Services)",
    "GATS": r"\bGATS\b|General Agreement on Trade in Services",
    "SPS": r"\bSPS\b|Sanitary and Phytosanitary",
    "TBT": r"\bTBT\b|Technical Barriers to Trade",
    "ADA": r"Anti-?Dumping",
    "SCM": r"\bASCM\b|\bSCM\b|Subsidies and Countervailing",
    "TRIPS": r"\bTRIPS\b|Trade-Related Aspects of Intellectual Property",
    "AA": r"Agreement on Agriculture",
    "DSU": r"\bDSU\b|Dispute Settlement Understanding|"
           r"Understanding on Rules and Procedures",
    "SA": r"Agreement on Safeguards|the Safeguards Agreement",
}


def _agree_counts(text):
    return {name: len(re.findall(pat, text, re.I)) for name, pat in AGREE_PATTERNS.items()}


def _article_hints(text, default_ag="", limit=4):
    """对每个 'Article X' 引用，取邻近句子中最近的协定名。
    报告里通常写作 'Article III of the GATT 1994' / 'Article 2 of the TBT Agreement'。"""
    sents = split_sents(text)
    out, seen = [], set()
    for i, s in enumerate(sents):
        for m in re.finditer(r"Articles?\s+([IVXLC]{1,5})?\s*:?\s*(\d+(?:\.\d+)*)", s):
            roman, num = m.group(1), m.group(2)
            key = f"{roman}:{num}" if roman else num
            window = (sents[i - 1] + " " if i else "") + s
            pos = len(window) - len(s) + m.start()
            best, bestd = "", 10 ** 9
            for name, pat in AGREE_PATTERNS.items():
                for mm in re.finditer(pat, window, re.I):
                    d = abs(mm.start() - pos)
                    if d < bestd:
                        bestd, best = d, name
            ag = best if bestd <= 320 else default_ag
            k = (ag, key)
            if k not in seen:
                seen.add(k)
                out.append(f"{ag + ' Art. ' if ag else 'Art. '}{key}")
    return out[:limit]


def _pick_measure_sec(secs):
    """挑"措施/事实"章节；排除"为简化程序采取的措施"这类程序性同名章节"""
    bad = re.compile(r"STREAMLINE|PROCEDURAL|WORKING PROCEDURE|MANDATE|ARBITRATOR'?S", re.I)
    cands = [(n, t) for n, t in secs
             if re.search(r"MEASURE|FACTUAL ASPECT", n, re.I) and not bad.search(n)]
    if not cands:
        return ""
    # 优先 "AT ISSUE" / "FACTUAL ASPECTS"
    for pat in (r"AT ISSUE", r"FACTUAL ASPECT"):
        for n, t in cands:
            if re.search(pat, n, re.I):
                return t
    return cands[0][1]


def _locate(ct, s, n_words=10):
    """在 ct 中定位段落起始位置：用前若干词 + 容忍空白差异（段落经过二次清洗）"""
    words = s.split()[:n_words]
    if not words:
        return -1
    pat = r"\s+".join(re.escape(w) for w in words)
    m = re.search(pat, ct)
    return m.start() if m else -1


def build_report_inputs(raw_text, max_blocks=6):
    ct = clean(raw_text)
    parts = split_parts(ct)
    panel = parts.get("PANEL") or ct
    ab = parts.get("AB", "")

    secs_all = parse_sections(ct)
    sec_names = [n for n, _ in secs_all]

    meas = _pick_measure_sec(secs_all)
    measure_in = " ".join(split_sents(rejoin(clean(meas)))[:3]) if meas.strip() else ""

    p_find = find_sec(parse_sections(panel), r"FINDING|CONCLUSION|ANALYSIS")
    fallback = ""
    if not p_find.strip():                       # 兜底 1：全文找结论类章节
        p_find = find_sec(secs_all, r"FINDING|CONCLUSION|ANALYSIS|DISCUSSION|DETERMINATION")
        if p_find.strip():
            fallback = "用全文中的结论/分析章节"
    if not p_find.strip():                       # 兜底 2：取全文后 45%
        p_find = ct[int(len(ct) * 0.55):]
        fallback = "未找到章节标题，退化为全文后 45%"
    blocks = claim_blocks(p_find)
    # 优先"裁决型"标题，过滤程序性章节
    good = [b for b in blocks if not SKIP_HEAD.search(b[0])]
    ranked = ([b for b in good if GOOD_HEAD.search(b[0])] or good or blocks)

    # 兜底：整段 FINDINGS 无子标题（仲裁裁决常见），按段落分组切块
    if len(ranked) == 1 and len(ranked[0][1]) > 20000:
        ps = paragraphs(ranked[0][1])
        step = max(4, len(ps) // max_blocks)
        ranked = [(f"FINDINGS (part {i // step + 1})", "\n".join(ps[i:i + step]))
                  for i in range(0, len(ps), step)]
    a_paras = paragraphs(ab) if ab.strip() else []

    _ac = _agree_counts(ct)
    doc_ag = max(_ac.items(), key=lambda kv: kv[1])[0] if _ac else ""

    findings, trace, spans = [], [], []
    # 措施段的定位（供前端高亮）
    if measure_in:
        mps = paragraphs(meas)
        mp = mps[0] if mps else ""
        mpos = _locate(ct, mp) if mp else -1
        if mpos >= 0:
            spans.append({"kind": "measure", "start": mpos,
                          "end": min(len(ct), mpos + len(mp)),
                          "label": "措施 / 事实"})

    for head, btxt in ranked[:max_blocks]:
        ps = paragraphs(btxt)
        hp = [p for p in ps if HOLDV.search(p)] or ps
        if not hp:
            continue
        para = hp[-1]
        body = center_window(para, 620)
        if a_paras:
            body = body + "\n" + center_window(a_paras[-1], 260)
        ctx = " ".join(split_sents(btxt)[:2])
        arts = _article_hints(btxt, default_ag=doc_ag)
        hint = "; ".join(arts[:3])
        # 条款提示行：告诉模型这条 claim 属于哪个协定的哪一条（否则它会自己猜，常猜错协定）
        inp = ((hint + "\n") if hint else "") + \
              (head + "\n" + measure_in + "\n" + ctx + "\n" + body).strip()
        findings.append({"heading": head, "input": inp[:4600], "articles": arts})
        # 定位被选中的裁定段（用于原文高亮）
        pos = _locate(ct, para)
        if pos >= 0:
            spans.append({"kind": "finding", "start": pos,
                          "end": min(len(ct), pos + len(para)), "label": head})
        trace.append({"heading": head, "block_chars": len(btxt), "paras": len(ps),
                      "input_chars": len(inp), "articles": arts})

    return {"title": _guess_title(raw_text), "measure": measure_in,
            "findings": findings, "trace": trace, "spans": spans,
            "text_clean": ct, "fallback": fallback,
            "doc_chars": len(raw_text), "parts": list(parts.keys()),
            "sections": sec_names[:20],
            "section_sizes": [{"name": n, "chars": len(t)} for n, t in secs_all[:20]]}


# ---------------- 文件解析 ----------------
def extract_text(filename, data: bytes) -> str:
    low = filename.lower()
    if low.endswith(".pdf"):
        from pypdf import PdfReader
        r = PdfReader(io.BytesIO(data))
        return "\n".join((p.extract_text() or "") for p in r.pages)
    if low.endswith(".docx"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        xml = xml.replace("</w:p>", "\n")
        return re.sub(r"<[^>]+>", "", xml)
    return data.decode("utf-8", "ignore")
