# -*- coding: utf-8 -*-
"""
WTO 摘要生成服务（FastAPI）

启动：
  uvicorn server:app --host 0.0.0.0 --port 8000

接口：
  GET  /                 前端页面
  GET  /api/health       健康检查 + 模型信息
  GET  /api/samples      默认样本（test 集，按模块均衡）
  POST /api/generate     {tag, items:[{id,text,target?}], beams, max_new}
  POST /api/summarize    {text}  整篇报告 → 自动抽证据 → 分块生成 → 拼装
"""
import os, sys, json, re, time, threading, glob

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HOME", os.path.expanduser("~/nlp/.hf"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import torch
from fastapi import FastAPI, UploadFile, File
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from transformers import AutoTokenizer, BartForConditionalGeneration
from peft import PeftModel
from rouge_score import rouge_scorer

import app_pipeline as P

NLP = os.path.expanduser("~/nlp")
# 打包后可移植：默认相对包根目录，可用环境变量覆盖
ROOT = os.environ.get("WTO_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CKPT = os.environ.get("WTO_CKPT", "facebook/bart-large-cnn")
ADAPTER = os.environ.get("WTO_ADAPTER", os.path.join(ROOT, "model", "lora_bart_wto"))
DATA = os.environ.get("WTO_DATA", os.path.join(ROOT, "data5"))
DEMO = os.environ.get("WTO_DEMO", os.path.join(ROOT, "demo"))
if not os.path.isdir(DATA):            # 兼容旧开发环境
    DATA = os.path.join(NLP, "data5")
if not os.path.isdir(ADAPTER):
    ADAPTER = os.path.join(NLP, "runs", "lora_bart_wto")
if not os.path.isdir(DEMO):
    DEMO = os.path.join(NLP, "demo")
DOCS = os.environ.get("WTO_DOCS", os.path.join(ROOT, "data6"))
if not os.path.isdir(DOCS):
    DOCS = os.path.join(NLP, "data6")
os.environ.setdefault("HF_HOME", os.path.join(ROOT, ".hf"))
MAX_IN = 1024
DEV = "cuda" if torch.cuda.is_available() else "cpu"

app = FastAPI(title="WTO Summarizer")
_LOCK = threading.Lock()
_tok = None
_model = None
_base = None
_scorer = rouge_scorer.RougeScorer(["rouge1", "rouge2", "rougeL"], use_stemmer=True)


def load_model():
    global _tok, _model
    if _model is not None:
        return
    t0 = time.time()
    _tok = AutoTokenizer.from_pretrained(CKPT)
    m = BartForConditionalGeneration.from_pretrained(
        CKPT, torch_dtype=torch.bfloat16 if DEV == "cuda" else torch.float32)
    if os.path.isdir(ADAPTER):
        m = PeftModel.from_pretrained(m, ADAPTER)
    _model = m.to(DEV).eval()
    print(f"[model] loaded in {time.time()-t0:.1f}s on {DEV}", flush=True)


def load_base():
    """零样本基线：同一个底座 facebook/bart-large-cnn，不加载 LoRA 适配器。"""
    global _base
    if _base is not None:
        return
    t0 = time.time()
    m = BartForConditionalGeneration.from_pretrained(
        CKPT, torch_dtype=torch.bfloat16 if DEV == "cuda" else torch.float32)
    _base = m.to(DEV).eval()
    print(f"[base] zero-shot baseline loaded in {time.time()-t0:.1f}s on {DEV}", flush=True)


def gen(texts, beams=4, max_new=256, bs=4, model=None):
    model = model or _model
    out = []
    for i in range(0, len(texts), bs):
        chunk = texts[i:i + bs]
        enc = _tok(chunk, return_tensors="pt", padding=True, truncation=True,
                   max_length=MAX_IN).to(DEV)
        with torch.no_grad(), torch.autocast("cuda", dtype=torch.bfloat16,
                                             enabled=(DEV == "cuda")):
            ids = model.generate(**enc, max_new_tokens=max_new, num_beams=beams,
                                 no_repeat_ngram_size=3, length_penalty=1.0,
                                 early_stopping=True)
        out.extend(_tok.batch_decode(ids, skip_special_tokens=True))
    return out


class Item(BaseModel):
    id: str | None = None
    text: str
    target: str | None = None


class GenReq(BaseModel):
    tag: str = "[FINDING] "
    items: list[Item]
    beams: int = 4
    max_new: int = 256
    compare_base: bool = False    # True 时额外跑零样本基线模型，用于对比实验


class SumReq(BaseModel):
    text: str
    beams: int = 4


class DocReq(BaseModel):
    id: str
    beams: int = 4


def _strip_bullet(s: str) -> str:
    """去掉模型输出开头自带的项目符号，避免拼装时出现「• •」"""
    s = re.sub(r"^\s*[•·]\s*", "", s.strip())
    return re.sub(r"\s*\n\s*[•·]\s*", "\n", s).strip()


@app.on_event("startup")
def _startup():
    load_model()


@app.get("/api/health")
def health():
    return {"ok": True, "device": DEV, "adapter": os.path.isdir(ADAPTER),
            "baseline_loaded": _base is not None,
            "gpu": torch.cuda.get_device_name(0) if DEV == "cuda" else None,
            "torch": torch.__version__}


@app.get("/api/testsamples")
def testsamples():
    """逐条评测用：test 集里带参考摘要的 (输入, 目标) 对"""
    p = os.path.join(DATA, "test.jsonl")
    if not os.path.exists(p):
        return []
    rows = [json.loads(l) for l in open(p, encoding="utf-8")]
    picks, seen = [], {"MEASURE": 0, "FINDING": 0}
    for r in rows:
        if seen[r["module"]] < 5:
            seen[r["module"]] += 1
            picks.append({"id": r["id"], "module": r["module"], "case": r["case"],
                          "article": r.get("article"), "heading": r.get("heading"),
                          "input": r["input"], "target": r["target"]})
    return picks


@app.get("/api/samples")
def samples():
    """默认样本 = 完整文书（不是裁剪后的证据段）"""
    p = os.path.join(DOCS, "docs.json")
    if not os.path.exists(p):
        return []
    meta = json.load(open(p, encoding="utf-8"))
    return [{k: v for k, v in m.items() if k != "gold"} for m in meta]


def _summarize_text(text, beams, gold=None):
    parts = P.build_report_inputs(text)
    measure_in = "[MEASURE] " + (parts["measure"] or text[:2000])
    find_items = parts["findings"][:6]
    if not find_items:
        return {"error": "未识别到可用的结论段落（缺 FINDINGS/CONCLUSIONS 章节，且兜底也失败）",
                "sections": parts.get("sections", []),
                "hint": "确认上传的是报告正文；扫描版 PDF 需先 OCR"}
    texts = [measure_in] + ["[FINDING] " + f["input"] for f in find_items]
    with _LOCK:
        preds = gen(texts, beams=max(1, min(6, beams)), max_new=256)
    blocks = [{"kind": "measure", "heading": "1. MEASURE AND PRODUCT AT ISSUE",
               "input": measure_in, "text": _strip_bullet(preds[0])}]
    for f, p in zip(find_items, preds[1:]):
        blocks.append({"kind": "finding", "heading": f["heading"],
                       "articles": f.get("articles", []),
                       "input": f.get("input", ""), "text": _strip_bullet(p)})
    summary = ["1. MEASURE AND PRODUCT AT ISSUE", _strip_bullet(preds[0]), "",
               "2. SUMMARY OF KEY PANEL/AB FINDINGS"]
    for p in preds[1:]:
        summary.append("• " + _strip_bullet(p))
    out = {"n_blocks": len(blocks), "title": parts["title"], "doc_chars": parts["doc_chars"],
           "parts": parts["parts"], "sections": parts["sections"], "trace": parts["trace"],
           "blocks": blocks, "summary": "\n".join(summary),
           "fallback": parts.get("fallback", ""),
           "section_sizes": parts.get("section_sizes", []),
           "spans": parts.get("spans", []), "text_clean": parts.get("text_clean", "")}
    if gold:
        s = _scorer.score(gold, out["summary"])
        out["gold"] = gold
        out["rouge"] = {"r1": s["rouge1"].fmeasure, "r2": s["rouge2"].fmeasure,
                        "rl": s["rougeL"].fmeasure}
    return out


@app.post("/api/generate")
def generate(req: GenReq):
    """逐条生成（评测用：输入是已抽取的证据段，可带参考目标算 ROUGE）
    compare_base=True 时同时跑零样本底座模型（不加载 LoRA），返回基线的 pred/rouge。"""
    load_model()
    items = [it for it in req.items if it.text.strip()][:64]
    if not items:
        return JSONResponse({"error": "没有有效输入"}, status_code=400)
    texts = [req.tag + it.text for it in items]
    t0 = time.time()
    with _LOCK:
        preds = gen(texts, beams=max(1, min(6, req.beams)), max_new=req.max_new)
        base_preds = None
        if req.compare_base:
            load_base()
            base_preds = gen(texts, beams=max(1, min(6, req.beams)),
                             max_new=req.max_new, model=_base)
    res = []
    for i, (it, p) in enumerate(zip(items, preds)):
        row = {"id": it.id, "prompt_tag": req.tag, "input": it.text, "pred": p}
        if base_preds is not None:
            row["pred_base"] = base_preds[i]
        if it.target:
            s = _scorer.score(it.target, p)
            row["target"] = it.target
            row["rouge"] = {"r1": s["rouge1"].fmeasure, "r2": s["rouge2"].fmeasure,
                            "rl": s["rougeL"].fmeasure}
            if base_preds is not None:
                sb = _scorer.score(it.target, base_preds[i])
                row["rouge_base"] = {"r1": sb["rouge1"].fmeasure, "r2": sb["rouge2"].fmeasure,
                                     "rl": sb["rougeL"].fmeasure}
        res.append(row)
    return {"elapsed": round(time.time() - t0, 2),
            "baseline": base_preds is not None, "items": res}


@app.post("/api/summarize_doc")
def summarize_doc(req: DocReq):
    """对默认样本的完整文书跑整条管线"""
    load_model()
    t0 = time.time()
    meta = json.load(open(os.path.join(DOCS, "docs.json"), encoding="utf-8"))
    m = next((x for x in meta if x["id"] == req.id), None)
    if not m:
        return JSONResponse({"error": "找不到该文书"}, status_code=404)
    text = open(os.path.join(DOCS, "docs", m["id"] + ".txt"), encoding="utf-8").read()
    res = _summarize_text(text, req.beams, gold=m.get("gold"))
    if res.get("error"):
        return JSONResponse(res, status_code=400)
    res["elapsed"] = round(time.time() - t0, 2)
    res["doc_id"] = m["id"]
    res["case"] = m["case"]
    return res


@app.post("/api/summarize")
def summarize(req: SumReq):
    load_model()
    t0 = time.time()
    if len(req.text) < 500:
        return JSONResponse({"error": "正文过短（<500 字符）。若是 PDF，可能是扫描版、没有文字层",
                             "hint": "扫描版请先 OCR，或改用 Word/文本版文书"}, status_code=400)
    res = _summarize_text(req.text, req.beams)
    if res.get("error"):
        return JSONResponse(res, status_code=400)
    res["elapsed"] = round(time.time() - t0, 2)
    return res


@app.post("/api/extract")
async def extract(file: UploadFile = File(...)):
    """上传 PDF / DOCX / TXT → 抽纯文本"""
    data = await file.read()
    if len(data) > 60 * 1024 * 1024:
        return JSONResponse({"error": "文件超过 60MB"}, status_code=400)
    try:
        text = P.extract_text(file.filename or "x.txt", data)
    except Exception as e:
        return JSONResponse({"error": f"解析失败：{type(e).__name__}: {e}"}, status_code=400)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return {"name": file.filename, "chars": len(text), "text": text}


@app.get("/casestudy", response_class=HTMLResponse)
def casestudy():
    """完整文书案例页（原文 → 抽取 → 生成 → 官方摘要对照）"""
    files = sorted(glob.glob(os.path.join(DEMO, "casestudy_*.html")))
    if not files:
        return HTMLResponse("<h1 style='font-family:sans-serif;padding:40px'>"
                            "还没有案例页面，先运行 make_casestudy.py</h1>")
    return HTMLResponse(open(files[-1], encoding="utf-8").read())


@app.get("/", response_class=HTMLResponse)
def index():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
    return HTMLResponse(open(p, encoding="utf-8").read())
