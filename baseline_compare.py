# -*- coding: utf-8 -*-
"""
基线对比评测：零样本 BART  vs  BART + LoRA 微调

- 基线  : facebook/bart-large-cnn，不加载 LoRA 适配器（zero-shot）
- 改进  : 同一个底座 + model/lora_bart_wto 适配器（项目默认方案）
- 数据  : data5/test.jsonl（230 条，41 个案件，MEASURE/FINDING 两个模块）
- 指标  : ROUGE-1 / ROUGE-2 / ROUGE-L（use_stemmer=True，与网页端一致），
          以及"改进优于基线"的逐条胜率

用法：
  .venv\\Scripts\\python.exe baseline_compare.py                  # 全量 230 条
  .venv\\Scripts\\python.exe baseline_compare.py --limit 40       # 快速试跑
  .venv\\Scripts\\python.exe baseline_compare.py --json-out my.json

输出：
  终端打印 Markdown 对比表，默认写入 baseline_vs_lora.json
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HOME", os.path.join(ROOT, ".hf"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import torch
from transformers import AutoTokenizer, BartForConditionalGeneration
from peft import PeftModel
from rouge_score import rouge_scorer

BASE_CKPT = "facebook/bart-large-cnn"
ADAPTER = os.path.join(ROOT, "model", "lora_bart_wto")
DATA = os.path.join(ROOT, "data5", "test.jsonl")
MAX_IN = 1024
DEV = "cuda" if torch.cuda.is_available() else "cpu"
SCORER = rouge_scorer.RougeScorer(["rouge1", "rouge2", "rougeL"], use_stemmer=True)


def log(*a):
    print(*a, flush=True)


def load_models():
    t0 = time.time()
    tok = AutoTokenizer.from_pretrained(BASE_CKPT)
    dtype = torch.bfloat16 if DEV == "cuda" else torch.float32
    log("加载零样本基线 ...")
    base = BartForConditionalGeneration.from_pretrained(BASE_CKPT, torch_dtype=dtype)
    base = base.to(DEV).eval()
    log("加载 LoRA 微调模型 ...")
    lora = BartForConditionalGeneration.from_pretrained(BASE_CKPT, torch_dtype=dtype)
    lora = PeftModel.from_pretrained(lora, ADAPTER).to(DEV).eval()
    log("模型加载完成：%.1fs（device=%s）" % (time.time() - t0, DEV))
    return tok, base, lora


@torch.no_grad()
def generate(model, tok, texts, beams=4, max_new=256, bs=4):
    out = []
    for i in range(0, len(texts), bs):
        chunk = texts[i:i + bs]
        enc = tok(chunk, return_tensors="pt", padding=True, truncation=True,
                  max_length=MAX_IN).to(DEV)
        with torch.autocast("cuda", dtype=torch.bfloat16, enabled=(DEV == "cuda")):
            ids = model.generate(**enc, max_new_tokens=max_new, num_beams=beams,
                                 no_repeat_ngram_size=3, length_penalty=1.0,
                                 early_stopping=True)
        out.extend(tok.batch_decode(ids, skip_special_tokens=True))
    return out


def rouge(target, pred):
    s = SCORER.score(target, pred)
    return {"r1": s["rouge1"].fmeasure, "r2": s["rouge2"].fmeasure,
            "rl": s["rougeL"].fmeasure}


def mean(rows, key):
    vals = [r[key] for r in rows if r.get(key) is not None]
    return sum(vals) / len(vals) if vals else 0.0


def summarize_group(rows, name):
    return {
        "group": name, "n": len(rows),
        "lora": {k: mean([r["rouge"] for r in rows], k) for k in ("r1", "r2", "rl")},
        "base": {k: mean([r["rouge_base"] for r in rows], k) for k in ("r1", "r2", "rl")},
        "lora_avg_len": mean([{"v": len(r["pred"].split())} for r in rows], "v"),
        "base_avg_len": mean([{"v": len(r["pred_base"].split())} for r in rows], "v"),
    }


def fmt_pct(x):
    return "%.1f" % (x * 100)


def print_table(agg):
    log("")
    log("| 模型 | 样本数 | ROUGE-1 | ROUGE-2 | ROUGE-L | 平均生成长度(词) |")
    log("|---|---|---|---|---|---|")
    for name, key in (("基线：零样本 BART", "base"), ("改进：BART + LoRA", "lora")):
        row = agg["overall"]
        log("| %s | %d | %s | %s | %s | %.0f |" % (
            name, row["n"], fmt_pct(row[key]["r1"]), fmt_pct(row[key]["r2"]),
            fmt_pct(row[key]["rl"]), row[key + "_avg_len"]))
    log("")
    log("| 模块 | 样本数 | 基线 R1 / R2 / RL | LoRA R1 / R2 / RL | R1 提升 |")
    log("|---|---|---|---|---|")
    for g in agg["per_module"]:
        log("| %s | %d | %s / %s / %s | %s / %s / %s | +%s |" % (
            g["group"], g["n"],
            fmt_pct(g["base"]["r1"]), fmt_pct(g["base"]["r2"]), fmt_pct(g["base"]["rl"]),
            fmt_pct(g["lora"]["r1"]), fmt_pct(g["lora"]["r2"]), fmt_pct(g["lora"]["rl"]),
            fmt_pct(g["lora"]["r1"] - g["base"]["r1"])))
    w = agg["wins"]
    log("")
    log("逐条 ROUGE-1 对比：LoRA 胜 %d 条 / 基线胜 %d 条 / 持平 %d 条（共 %d 条）" % (
        w["lora_win"], w["base_win"], w["tie"], w["total"]))
    log("总体 ROUGE-1 相对提升：+%s 个点" % fmt_pct(
        agg["overall"]["lora"]["r1"] - agg["overall"]["base"]["r1"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--limit", type=int, default=0, help="只用前 N 条（0=全量）")
    ap.add_argument("--beams", type=int, default=4)
    ap.add_argument("--max-new", type=int, default=256)
    ap.add_argument("--bs", type=int, default=4)
    ap.add_argument("--json-out", default=os.path.join(ROOT, "baseline_vs_lora.json"))
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(args.data, encoding="utf-8")]
    if args.limit:
        rows = rows[:args.limit]
    n_cases = len({r.get("case_key") or r.get("case") for r in rows})
    log("评测样本：%d 条（%d 个案件 / %d 条 case 记录）" % (
        len(rows), n_cases, len({r.get("case") for r in rows})))
    texts = [r["prompt"] + r["input"] for r in rows]
    targets = [r["target"] for r in rows]

    tok, base, lora = load_models()

    t0 = time.time()
    log("生成基线（零样本 BART）...")
    preds_base = generate(base, tok, texts, beams=args.beams, max_new=args.max_new, bs=args.bs)
    t_base = time.time() - t0
    log("基线生成完成：%.1fs（%.2fs/条）" % (t_base, t_base / len(rows)))

    t0 = time.time()
    log("生成改进模型（BART + LoRA）...")
    preds_lora = generate(lora, tok, texts, beams=args.beams, max_new=args.max_new, bs=args.bs)
    t_lora = time.time() - t0
    log("改进模型生成完成：%.1fs（%.2fs/条）" % (t_lora, t_lora / len(rows)))

    items = []
    for r, tb, tl in zip(rows, preds_base, preds_lora):
        items.append({
            "id": r["id"], "case": r.get("case"), "module": r["module"],
            "stage": r.get("stage"), "target": r["target"],
            "pred_base": tb, "pred": tl,
            "rouge_base": rouge(r["target"], tb),
            "rouge": rouge(r["target"], tl),
        })

    overall = summarize_group(items, "ALL")
    per_module = [summarize_group([x for x in items if x["module"] == m], m)
                  for m in ("MEASURE", "FINDING")]
    w = {"lora_win": 0, "base_win": 0, "tie": 0, "total": len(items)}
    for x in items:
        d = x["rouge"]["r1"] - x["rouge_base"]["r1"]
        if d > 1e-9:
            w["lora_win"] += 1
        elif d < -1e-9:
            w["base_win"] += 1
        else:
            w["tie"] += 1
    agg = {"overall": overall, "per_module": per_module, "wins": w}

    log("\n===== 结果 =====")
    print_table(agg)

    out = {
        "meta": {
            "base_model": BASE_CKPT, "adapter": "model/lora_bart_wto",
            "data": os.path.relpath(args.data, ROOT), "n": len(items),
            "beams": args.beams, "max_new": args.max_new, "device": DEV,
            "torch": torch.__version__, "datetime": time.strftime("%Y-%m-%d %H:%M:%S"),
            "gen_seconds": {"base": round(t_base, 1), "lora": round(t_lora, 1)},
        },
        "aggregate": agg,
        "items": items,
    }
    with open(args.json_out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    log("\n逐条结果已写入：%s" % args.json_out)


if __name__ == "__main__":
    main()
