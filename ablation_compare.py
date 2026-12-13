# -*- coding: utf-8 -*-
"""
消融实验（ablation）：检验项目自身两个设计点的贡献

条件（均在 test 集前 N 条子集上，LoRA 模型，beam=4）：
  主实验       完整输入 = 任务标签 "[MEASURE]/[FINDING] " + 证据段（与 baseline_compare.py 一致）
  消融 1       去掉任务标签：只给证据段，不给 [MEASURE]/[FINDING] 提示
  消融 2       证据截断：保留任务标签，但证据段只保留前 512 token
  参考         同一子集上的零样本基线（从 baseline_vs_lora.json 读取）

主实验与参考的数字直接复用 baseline_vs_lora.json（同一数据、同一解码参数），
本脚本只额外生成消融 1 / 消融 2。

用法：
  python ablation_compare.py                 # 默认前 100 条
  python ablation_compare.py --limit 50
  python ablation_compare.py --main-json baseline_vs_lora.json --out ablation_results.json
"""
import argparse
import json
import os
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


def rouge(target, pred):
    s = SCORER.score(target, pred)
    return {"r1": s["rouge1"].fmeasure, "r2": s["rouge2"].fmeasure,
            "rl": s["rougeL"].fmeasure}


def mean(rows, key):
    return sum(r[key] for r in rows) / len(rows) if rows else 0.0


class Generator:
    def __init__(self):
        t0 = time.time()
        self.tok = AutoTokenizer.from_pretrained(BASE_CKPT)
        dtype = torch.bfloat16 if DEV == "cuda" else torch.float32
        m = BartForConditionalGeneration.from_pretrained(BASE_CKPT, torch_dtype=dtype)
        m = PeftModel.from_pretrained(m, ADAPTER).to(DEV).eval()
        self.model = m
        log("LoRA 模型加载完成：%.1fs（device=%s）" % (time.time() - t0, DEV))

    @torch.no_grad()
    def gen(self, texts, beams=4, max_new=256, bs=4, max_in=MAX_IN):
        out = []
        for i in range(0, len(texts), bs):
            chunk = texts[i:i + bs]
            enc = self.tok(chunk, return_tensors="pt", padding=True, truncation=True,
                           max_length=max_in).to(DEV)
            with torch.autocast("cuda", dtype=torch.bfloat16, enabled=(DEV == "cuda")):
                ids = self.model.generate(**enc, max_new_tokens=max_new, num_beams=beams,
                                          no_repeat_ngram_size=3, length_penalty=1.0,
                                          early_stopping=True)
            out.extend(self.tok.batch_decode(ids, skip_special_tokens=True))
        return out


def fmt(x):
    return "%.1f" % (x * 100)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=100)
    ap.add_argument("--beams", type=int, default=4)
    ap.add_argument("--main-json", default=os.path.join(ROOT, "baseline_vs_lora.json"))
    ap.add_argument("--out", default=os.path.join(ROOT, "ablation_results.json"))
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(DATA, encoding="utf-8")][:args.limit]
    targets = [r["target"] for r in rows]
    log("消融子集：%d 条（MEASURE %d / FINDING %d，%d 个案件）" % (
        len(rows), sum(1 for r in rows if r["module"] == "MEASURE"),
        sum(1 for r in rows if r["module"] == "FINDING"),
        len({r.get("case_key") for r in rows})))

    # 主实验 / 基线：复用 baseline_vs_lora.json 的前 N 条（同顺序、同参数）
    main_rows, base_rows = [], []
    if os.path.exists(args.main_json):
        data = json.load(open(args.main_json, encoding="utf-8"))
        for item in data["items"][:len(rows)]:
            main_rows.append(item["rouge"])
            base_rows.append(item["rouge_base"])
        log("已从 %s 读取主实验/基线数字" % os.path.basename(args.main_json))
    else:
        log("警告：找不到 %s，主实验/基线两行将缺失" % args.main_json)

    gen = Generator()
    conditions = {}

    # 消融 1：去掉任务标签
    t0 = time.time()
    texts_notag = [r["input"] for r in rows]
    log("消融 1：去掉任务标签 ...")
    preds_notag = gen.gen(texts_notag, beams=args.beams)
    conditions["no_tag"] = [rouge(t, p) for t, p in zip(targets, preds_notag)]
    conditions["_preds_no_tag"] = preds_notag
    log("  完成 %.1fs" % (time.time() - t0))

    # 消融 2：证据截断到 512 token
    t0 = time.time()
    texts_full = [r["prompt"] + r["input"] for r in rows]
    log("消融 2：证据截断到前 512 token ...")
    preds_trunc = gen.gen(texts_full, beams=args.beams, max_in=512)
    conditions["trunc512"] = [rouge(t, p) for t, p in zip(targets, preds_trunc)]
    conditions["_preds_trunc512"] = preds_trunc
    log("  完成 %.1fs" % (time.time() - t0))

    def stats(rs):
        return {k: mean(rs, k) for k in ("r1", "r2", "rl")}

    table = {
        "main": stats(main_rows) if main_rows else None,
        "no_tag": stats(conditions["no_tag"]),
        "trunc512": stats(conditions["trunc512"]),
        "base": stats(base_rows) if base_rows else None,
    }
    lengths = {
        "main": None, "no_tag": mean([{"v": len(p.split())} for p in preds_notag], "v"),
        "trunc512": mean([{"v": len(p.split())} for p in preds_trunc], "v"),
    }

    log("\n===== 消融结果（子集 %d 条） =====" % len(rows))
    log("| 条件 | ROUGE-1 | ROUGE-2 | ROUGE-L | 平均长度(词) |")
    log("|---|---|---|---|---|")
    order = [("main", "主实验：完整输入 + 任务标签"),
             ("no_tag", "消融 1：去掉任务标签"),
             ("trunc512", "消融 2：证据截断到 512 token"),
             ("base", "参考：零样本基线（同子集）")]
    for key, name in order:
        if table[key] is None:
            continue
        L = lengths.get(key)
        log("| %s | %s | %s | %s | %s |" % (
            name, fmt(table[key]["r1"]), fmt(table[key]["r2"]), fmt(table[key]["rl"]),
            "%.0f" % L if L else "—"))
    if table["main"]:
        log("\n相对主实验的 ROUGE-1 变化：")
        for key, name in order:
            if key in ("main", "base") or table[key] is None:
                continue
            d = table[key]["r1"] - table["main"]["r1"]
            log("  %s: %s%.1f" % (name, "+" if d >= 0 else "", d * 100))

    out = {
        "meta": {"limit": len(rows), "beams": args.beams, "device": DEV,
                 "torch": torch.__version__,
                 "datetime": time.strftime("%Y-%m-%d %H:%M:%S")},
        "table": table,
        "avg_len": lengths,
        "items": [{"id": r["id"], "case": r.get("case"), "module": r["module"],
                   "target": t,
                   "pred_no_tag": p1, "rouge_no_tag": c1,
                   "pred_trunc512": p2, "rouge_trunc512": c2}
                  for r, t, p1, c1, p2, c2 in zip(
                      rows, targets, preds_notag, conditions["no_tag"],
                      preds_trunc, conditions["trunc512"])],
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    log("\n逐条结果已写入：%s" % args.out)


if __name__ == "__main__":
    main()
