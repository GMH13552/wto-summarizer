# -*- coding: utf-8 -*-
"""
生成「完整文书案例研究」页面：原文 → 抽取 → 生成 → 官方摘要对照

用法：python make_casestudy.py [sample_id]
产出：~/nlp/demo/casestudy_<id>.html
"""
import os, re, json, sys, html as H

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HOME", os.path.expanduser("~/nlp/.hf"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import torch
from transformers import AutoTokenizer, BartForConditionalGeneration
from peft import PeftModel
from rouge_score import rouge_scorer

import app_pipeline as P

NLP = os.path.expanduser("~/nlp")
CKPT = "facebook/bart-large-cnn"
ADAPTER = os.path.join(NLP, "runs", "lora_bart_wto")
OUT = os.path.join(NLP, "demo")
os.makedirs(OUT, exist_ok=True)
DEV = "cuda" if torch.cuda.is_available() else "cpu"

_tok = _model = None


def load():
    global _tok, _model
    if _model is not None:
        return
    _tok = AutoTokenizer.from_pretrained(CKPT)
    m = BartForConditionalGeneration.from_pretrained(CKPT, torch_dtype=torch.bfloat16)
    m = PeftModel.from_pretrained(m, ADAPTER)
    _model = m.to(DEV).eval()


@torch.no_grad()
def gen(texts, beams=4, bs=3):
    out = []
    for i in range(0, len(texts), bs):
        enc = _tok(texts[i:i + bs], return_tensors="pt", padding=True, truncation=True,
                   max_length=1024).to(DEV)
        ids = _model.generate(**enc, max_new_tokens=256, num_beams=beams,
                              no_repeat_ngram_size=3, length_penalty=1.0, early_stopping=True)
        out.extend(_tok.batch_decode(ids, skip_special_tokens=True))
    return out


def tok_n(s):
    return max(1, len(s) // 4)


def esc(s):
    return H.escape(s)


def build(sample_id="WTO-0001"):
    recs = [json.loads(l) for l in open(os.path.join(NLP, "dataset", "index_linux.jsonl"),
                                        encoding="utf-8") if l.strip()]
    rec = next(r for r in recs if r["sample_id"] == sample_id)
    full = open(os.path.join(NLP, rec["full_text_file"]), encoding="utf-8").read()
    gold = open(os.path.join(NLP, rec["summary_text_file"]), encoding="utf-8").read()

    load()
    parts = P.build_report_inputs(full)
    texts = ["[MEASURE] " + (parts["measure"] or full[:2000])]
    texts += ["[FINDING] " + f["input"] for f in parts["findings"]]
    preds = gen(texts)

    measure_gen = re.sub(r"^\s*[•·]\s*", "", preds[0]).strip()
    bullets = []
    for f, p in zip(parts["findings"], preds[1:]):
        bullets.append({"heading": f["heading"], "articles": f.get("articles", []),
                        "evidence": f["input"], "gen": re.sub(r"^\s*[•·]\s*", "", p).strip()})
    summary = "1. MEASURE AND PRODUCT AT ISSUE\n" + measure_gen + \
              "\n\n2. SUMMARY OF KEY PANEL/AB FINDINGS\n" + \
              "\n".join("• " + b["gen"] for b in bullets)

    sc = rouge_scorer.RougeScorer(["rouge1", "rouge2", "rougeL"], use_stemmer=True)
    r = sc.score(gold, summary)

    # 章节结构（带大小）
    ct = P.clean(full)
    secs = P.parse_sections(ct)
    sec_rows = [(n, len(t)) for n, t in secs]

    return {"rec": rec, "full": full, "gold": gold, "parts": parts, "measure_gen": measure_gen,
            "bullets": bullets, "summary": summary, "sections": sec_rows,
            "rouge": {"r1": r["rouge1"].fmeasure, "r2": r["rouge2"].fmeasure,
                      "rl": r["rougeL"].fmeasure}}


def page(d):
    rec, parts, r = d["rec"], d["parts"], d["rouge"]
    secs_html = "".join(
        f"<tr><td>{esc(n)}</td><td class='num'>{c:,}</td>"
        f"<td class='num'>{tok_n('x'*c):,}</td></tr>" for n, c in d["sections"])

    trace_html = "".join(
        f"<tr><td>{esc(t['heading'])}</td><td class='num'>{t['block_chars']:,}</td>"
        f"<td class='num'>{t['paras']}</td><td class='num'>{t['input_chars']:,}</td>"
        f"<td>{esc(', '.join(t['articles'])[:70])}</td></tr>" for t in parts["trace"])

    blocks_html = ""
    for b in d["bullets"]:
        blocks_html += f"""
        <div class="blk">
          <div class="blk-h">
            <span class="tag">CLAIM BLOCK</span>
            <span class="blk-t">{esc(b['heading'])}</span>
            <span class="arts">{esc(' · '.join(b['articles'][:3]))}</span>
          </div>
          <div class="blk-b">
            <div class="col ev">
              <div class="col-h">① 抽取出的证据（送进模型的 {tok_n(b['evidence']):,} token）</div>
              <pre>{esc(b['evidence'][:2600])}</pre>
            </div>
            <div class="col gn">
              <div class="col-h">② 模型生成的 bullet（{tok_n(b['gen']):,} token）</div>
              <div class="gen">{esc(b['gen'])}</div>
            </div>
          </div>
        </div>"""

    doc_excerpt = esc(d["full"][:6000])
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>案例研究 · {esc(rec['sample_id'])}</title>
<style>
:root{{--line:#e4e7ec;--sub:#6b7280;--accent:#0b5fff;--bg:#f6f7f9}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:#111827;
 font:14px/1.65 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}}
header{{background:#0c1a2b;color:#fff;padding:16px 26px}}
header h1{{margin:0;font-size:18px;font-weight:650}}
header p{{margin:4px 0 0;font-size:12.5px;color:#9db2c9}}
.wrap{{max-width:1180px;margin:0 auto;padding:20px 24px 60px}}
.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:18px}}
.st{{background:#fff;border:1px solid var(--line);border-radius:10px;padding:11px 14px}}
.st b{{display:block;font-size:17px;font-weight:650}}
.st span{{font-size:11.5px;color:var(--sub)}}
.card{{background:#fff;border:1px solid var(--line);border-radius:12px;margin-bottom:16px;overflow:hidden}}
.card-h{{padding:11px 16px;background:#fbfcfe;border-bottom:1px solid #eef1f5;
 font-weight:650;font-size:13.5px;display:flex;gap:10px;align-items:center}}
.card-h .hint{{font-weight:400;color:var(--sub);font-size:12px}}
.card-b{{padding:14px 18px}}
pre{{white-space:pre-wrap;word-break:break-word;font-family:ui-monospace,Consolas,monospace;
 font-size:11.5px;line-height:1.7;color:#374151;background:#fafbfd;border-radius:8px;
 padding:12px;max-height:340px;overflow:auto;margin:0}}
.gen{{font-family:Georgia,"Times New Roman",serif;font-size:14px;line-height:1.8;white-space:pre-wrap}}
table{{width:100%;border-collapse:collapse;font-size:12.5px}}
th,td{{text-align:left;padding:6px 9px;border-bottom:1px solid #eef1f5}}
th{{color:var(--sub);font-weight:600;white-space:nowrap}}
td.num{{font-family:ui-monospace,monospace;text-align:right;white-space:nowrap}}
.blk{{border:1px solid var(--line);border-radius:12px;background:#fff;margin-bottom:14px;overflow:hidden}}
.blk-h{{display:flex;align-items:center;gap:10px;padding:10px 14px;background:#f8fafc;
 border-bottom:1px solid #eef1f5}}
.blk-t{{font-weight:650;font-size:13px}}
.arts{{margin-left:auto;font:600 11px/1.6 ui-monospace,monospace;color:#3730a3;
 background:#eef2ff;padding:2px 8px;border-radius:5px}}
.tag{{font:600 10.5px/1.6 ui-monospace,monospace;padding:2px 7px;border-radius:5px;
 background:#e7f5ef;color:#0f7b5f}}
.blk-b{{display:grid;grid-template-columns:1fr 1fr;gap:0}}
.col{{padding:12px 14px}}
.col.ev{{border-right:1px solid #eef1f5;background:#fcfdff}}
.col-h{{font-size:11.5px;font-weight:650;color:var(--sub);margin-bottom:7px;
 text-transform:uppercase;letter-spacing:.3px}}
.two{{display:grid;grid-template-columns:1fr 1fr;gap:16px}}
.side h4{{margin:0 0 8px;font-size:12px;color:var(--sub);text-transform:uppercase;letter-spacing:.4px}}
.goldbox{{font-family:Georgia,serif;font-size:13px;line-height:1.75;white-space:pre-wrap;
 background:#fbfcfe;border-left:3px solid #dbe3ef;padding:11px 14px;border-radius:0 8px 8px 0}}
@media(max-width:900px){{.blk-b,.two{{grid-template-columns:1fr}}}}
</style></head><body>
<header>
  <h1>案例研究：{esc(rec['sample_id'])} · {esc(rec['case_title'])}</h1>
  <p>完整文书 → 自动切章 → 逐 claim 块生成 → 拼装摘要 ｜ 官方 PDF 原文 {rec['full_chars']:,} 字符</p>
</header>
<div class="wrap">

<div class="stats">
  <div class="st"><b>{rec['full_chars']:,}</b><span>原文字符数</span></div>
  <div class="st"><b>{tok_n(d['full']):,}</b><span>原文 token（估算）</span></div>
  <div class="st"><b>{len(d['sections'])}</b><span>识别章节数</span></div>
  <div class="st"><b>{len(d['bullets'])}</b><span>生成 bullet 数</span></div>
  <div class="st"><b>{r['r1']*100:.1f}</b><span>与官方摘要 ROUGE-1</span></div>
  <div class="st"><b>{r['rl']*100:.1f}</b><span>ROUGE-L</span></div>
</div>

<div class="card"><div class="card-h">① 系统从原文里识别到的章节
  <span class="hint">（罗马/阿拉伯双编号体系 + 目录密度法去 TOC）</span></div>
  <div class="card-b"><table><thead><tr><th>章节</th><th>字符数</th><th>≈token</th></tr></thead>
  <tbody>{secs_html}</tbody></table></div></div>

<div class="card"><div class="card-h">② 逐 claim 块抽取与生成
  <span class="hint">左：实际送进模型的证据（截断展示）｜ 右：模型输出</span></div>
  <div class="card-b">
    <table><thead><tr><th>claim 块</th><th>原文大小</th><th>段数</th><th>送入模型</th>
      <th>涉及条款</th></tr></thead><tbody>{trace_html}</tbody></table>
  </div>
</div>

{blocks_html}

<div class="two">
  <div class="card side"><div class="card-h">③ 最终拼装的摘要</div>
    <div class="card-b"><div class="gen">{esc(d['summary'])}</div></div></div>
  <div class="card side"><div class="card-h">④ 官方一页摘要（参考）
    <span class="hint">ROUGE-1 {r['r1']*100:.1f} / R2 {r['r2']*100:.1f} / RL {r['rl']*100:.1f}</span></div>
    <div class="card-b"><div class="goldbox">{esc(d['gold'])}</div></div></div>
</div>

<div class="card"><div class="card-h">⑤ 原始文书开头（PDF 抽取后的纯文本）
  <span class="hint">前 6000 字符，此处略去其余 {max(0, rec['full_chars']-6000):,} 字符</span></div>
  <div class="card-b"><pre>{doc_excerpt}</pre></div></div>

</div></body></html>"""


if __name__ == "__main__":
    sid = sys.argv[1] if len(sys.argv) > 1 else "WTO-0001"
    d = build(sid)
    p = os.path.join(OUT, f"casestudy_{sid}.html")
    open(p, "w", encoding="utf-8").write(page(d))
    print("wrote", p, os.path.getsize(p), "bytes")
    print(f"ROUGE vs 官方摘要: R1={d['rouge']['r1']:.4f} R2={d['rouge']['r2']:.4f} "
          f"RL={d['rouge']['rl']:.4f}")
    print(f"生成 {len(d['bullets'])} 条 bullet")
    print("\n--- 拼装摘要 ---")
    print(d["summary"][:1200])
