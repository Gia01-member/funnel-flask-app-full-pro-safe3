from __future__ import annotations

import csv
import io
import json
import os
import traceback
from dataclasses import dataclass
from typing import Dict, List, Tuple

from flask import Flask, Response, render_template, request, send_file, make_response

from PIL import Image as PILImage

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4

app = Flask(__name__)

LAYERS = ["潜在層", "準顕在層", "顕在層", "コア層"]

FONT_NAME = "NotoSansJP"
FONT_PATH = os.path.join(os.path.dirname(__file__), "NotoSansJP-VariableFont_wght.ttf")

def ensure_font() -> str:
    try:
        if os.path.exists(FONT_PATH):
            pdfmetrics.registerFont(TTFont(FONT_NAME, FONT_PATH))
            return FONT_NAME
    except Exception:
        pass
    try:
        pdfmetrics.registerFont(UnicodeCIDFont("HeiseiKakuGo-W5"))
        return "HeiseiKakuGo-W5"
    except Exception:
        return "Helvetica"

def safe_div(a: float, b: float) -> float:
    if b is None or b == 0:
        return 0.0
    return a / b

def clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))

def load_presets() -> Dict:
    with open("presets.json", "r", encoding="utf-8") as f:
        return json.load(f)

@dataclass
class LayerInput:
    cpc: float
    ctr: float
    cvr: float

@dataclass
class LayerRow:
    layer: str
    alloc: float
    target_cv: float
    cpc: float
    ctr: float
    cvr: float
    cpa: float
    needed_clicks: float
    needed_imps: float
    est_budget: float

def calc_funnel(target_cv: float, alloc: Dict[str, float], inputs: Dict[str, LayerInput]):
    rows: List[LayerRow] = []
    totals = {"cv": 0.0, "clicks": 0.0, "imps": 0.0, "budget": 0.0}
    for layer in LAYERS:
        a = float(alloc.get(layer, 0.0))
        li = inputs[layer]
        layer_cv = target_cv * a
        clicks = safe_div(layer_cv, li.cvr)
        imps = safe_div(clicks, li.ctr)
        cpa = safe_div(li.cpc, li.cvr)
        budget = clicks * li.cpc
        rows.append(LayerRow(layer, a, layer_cv, li.cpc, li.ctr, li.cvr, cpa, clicks, imps, budget))
        totals["cv"] += layer_cv
        totals["clicks"] += clicks
        totals["imps"] += imps
        totals["budget"] += budget
    return rows, totals

def parse_float(form, key: str, default: float = 0.0) -> float:
    v = form.get(key, "").strip()
    if v == "":
        return default
    try:
        return float(v)
    except ValueError:
        return default

def parse_percent(form, key: str, default_percent: float = 0.0) -> float:
    p = parse_float(form, key, default_percent)
    return clamp01(p / 100.0)

def normalize_alloc(alloc: Dict[str, float]) -> Dict[str, float]:
    s = sum(float(alloc.get(k, 0.0)) for k in LAYERS)
    if s <= 0:
        return {k: 0.25 for k in LAYERS}
    return {k: float(alloc.get(k, 0.0)) / s for k in LAYERS}

def revenue_to_target_cv(revenue_goal: float, avg_order_value: float, close_rate: float = 1.0) -> float:
    if avg_order_value <= 0 or close_rate <= 0:
        return 0.0
    return (revenue_goal / avg_order_value) / close_rate

def _defaults() -> Dict[str, LayerInput]:
    return {
        "潜在層": LayerInput(cpc=100, ctr=1/100, cvr=0.5/100),
        "準顕在層": LayerInput(cpc=150, ctr=2/100, cvr=1.5/100),
        "顕在層": LayerInput(cpc=300, ctr=4/100, cvr=3/100),
        "コア層": LayerInput(cpc=200, ctr=8/100, cvr=8/100),
    }

def _inputs_from_form(form) -> Dict[str, LayerInput]:
    defaults = _defaults()
    inputs: Dict[str, LayerInput] = {}
    for layer in LAYERS:
        cpc = parse_float(form, f"cpc_{layer}", defaults[layer].cpc)
        ctr = parse_percent(form, f"ctr_{layer}", defaults[layer].ctr * 100)
        cvr = parse_percent(form, f"cvr_{layer}", defaults[layer].cvr * 100)
        inputs[layer] = LayerInput(cpc=cpc, ctr=ctr, cvr=cvr)
    return inputs

def logo_flowable():
    """
    Return a reportlab Image flowable if logo.png is valid, else None.
    This prevents 'broken data stream' 500s.
    """
    logo_path = os.path.join(os.path.dirname(__file__), "static", "logo.png")
    if not os.path.exists(logo_path):
        return None
    try:
        with PILImage.open(logo_path) as im:
            im.verify()  # validate
        # reopen after verify
        with PILImage.open(logo_path) as im2:
            w, h = im2.size
        # scale to a reasonable width
        target_w = 140
        target_h = max(1, int(target_w * (h / w))) if w else 42
        return Image(logo_path, width=target_w, height=target_h)
    except Exception:
        return None

def build_pdf_bytes(preset_name: str, mode: str, target_cv: float, rows, totals, meta: dict) -> bytes:
    font = ensure_font()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, title="Funnel Report")
    styles = getSampleStyleSheet()
    styleN = styles["Normal"]; styleN.fontName = font
    styleH = styles["Heading2"]; styleH.fontName = font

    story = []
    lg = logo_flowable()
    if lg is not None:
        story.append(lg)
        story.append(Spacer(1, 8))

    story.append(Paragraph("ファネル逆算レポート", styleH))
    story.append(Spacer(1, 8))

    header_lines = [
        f"プリセット：{preset_name}",
        f"モード：{'売上目標→CV逆算' if mode=='revenue' else '目標CV→逆算'}",
        f"目標CV（合計）：{target_cv:.2f}",
        f"種別：{meta.get('kind','')} / 業界：{meta.get('industry','')}",
        f"目標ROAS：{meta.get('roas','')} / 想定LTV：{meta.get('ltv','')} / 参考CPA：{meta.get('cpa_ref','')}",
    ]
    for line in header_lines:
        story.append(Paragraph(line, styleN))
    story.append(Spacer(1, 10))

    data = [["層","配分","層別CV","CPC","CTR","CVR","CPA","必要Click","必要imp","広告費"]]
    for r in rows:
        data.append([
            r.layer,
            f"{r.alloc*100:.1f}%",
            f"{r.target_cv:.2f}",
            f"¥{int(round(r.cpc)):,}",
            f"{r.ctr*100:.2f}%",
            f"{r.cvr*100:.2f}%",
            f"¥{int(round(r.cpa)):,}",
            f"{int(round(r.needed_clicks)):,}",
            f"{int(round(r.needed_imps)):,}",
            f"¥{int(round(r.est_budget)):,}",
        ])

    data.append(["合計","", f"{totals['cv']:.2f}","","","","",
                 f"{int(round(totals['clicks'])):,}", f"{int(round(totals['imps'])):,}", f"¥{int(round(totals['budget'])):,}"])

    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("FONTSIZE", (0, 0), (-1, 0), 9),
        ("FONTSIZE", (0, 1), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F2F2F2")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#D9D9D9")),
        ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
        ("ALIGN", (0, 0), (0, -1), "LEFT"),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#FFF2CC")),
    ]))
    story.append(table)
    story.append(Spacer(1, 10))
    story.append(Paragraph("計算式：必要Click＝層別CV ÷ CVR ／ 必要imp＝必要Click ÷ CTR ／ CPA＝CPC ÷ CVR ／ 広告費＝必要Click×CPC", styleN))

    doc.build(story)
    return buf.getvalue()

@app.route("/healthz")
def healthz():
    return "ok"

@app.route("/", methods=["GET","POST"])
def index():
    presets = load_presets()
    preset_names = list(presets.keys())
    default_preset = preset_names[0] if preset_names else ""

    preset_name = default_preset
    target_cv = 20.0
    revenue_goal = 0.0
    aov = 0.0
    close_rate = 100.0
    mode = "cv"

    inputs = _defaults()

    if request.method == "POST":
        preset_name = request.form.get("preset", default_preset)
        mode = request.form.get("mode", "cv")
        target_cv = parse_float(request.form, "target_cv", 20.0)
        revenue_goal = parse_float(request.form, "revenue_goal", 0.0)
        aov = parse_float(request.form, "aov", 0.0)
        close_rate = parse_float(request.form, "close_rate", 100.0)
        inputs = _inputs_from_form(request.form)

    if mode == "revenue":
        target_cv = revenue_to_target_cv(revenue_goal, aov, clamp01(close_rate/100.0))

    preset = presets.get(preset_name, presets.get(default_preset, {}))
    alloc = normalize_alloc(preset.get("alloc", {}))
    rows, totals = calc_funnel(target_cv, alloc, inputs)

    meta = {
        "roas": preset.get("roas", ""),
        "ltv": preset.get("ltv", ""),
        "cpa_ref": preset.get("cpa_ref", ""),
        "kind": preset.get("kind", ""),
        "industry": preset.get("industry", ""),
    }

    return render_template(
        "index.html",
        presets=presets,
        preset_name=preset_name,
        mode=mode,
        target_cv=target_cv,
        revenue_goal=revenue_goal,
        aov=aov,
        close_rate=close_rate,
        inputs=inputs,
        rows=rows,
        totals=totals,
        meta=meta
    )

@app.route("/export.csv", methods=["POST"])
def export_csv():
    presets = load_presets()
    preset_name = request.form.get("preset", list(presets.keys())[0])
    preset = presets[preset_name]
    alloc = normalize_alloc(preset.get("alloc", {}))

    mode = request.form.get("mode", "cv")
    target_cv = parse_float(request.form, "target_cv", 20.0)
    revenue_goal = parse_float(request.form, "revenue_goal", 0.0)
    aov = parse_float(request.form, "aov", 0.0)
    close_rate = parse_float(request.form, "close_rate", 100.0)
    if mode == "revenue":
        target_cv = revenue_to_target_cv(revenue_goal, aov, clamp01(close_rate/100.0))

    inputs = _inputs_from_form(request.form)
    rows, totals = calc_funnel(target_cv, alloc, inputs)

    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["preset", preset_name])
    w.writerow(["mode", mode])
    w.writerow(["target_cv_total", f"{target_cv:.4f}"])
    w.writerow([])
    w.writerow(["layer","alloc","target_cv","cpc","ctr","cvr","cpa","needed_clicks","needed_imps","est_budget"])
    for r in rows:
        w.writerow([r.layer, f"{r.alloc:.4f}", f"{r.target_cv:.4f}", f"{r.cpc:.2f}", f"{r.ctr:.6f}", f"{r.cvr:.6f}", f"{r.cpa:.2f}",
                    f"{r.needed_clicks:.4f}", f"{r.needed_imps:.4f}", f"{r.est_budget:.2f}"])

    csv_bytes = out.getvalue().encode("utf-8-sig")
    return Response(csv_bytes, mimetype="text/csv", headers={"Content-Disposition":"attachment; filename=funnel_result.csv"})

@app.route("/report.pdf", methods=["POST"])
def report_pdf():
    try:
        presets = load_presets()
        preset_name = request.form.get("preset", list(presets.keys())[0])
        preset = presets[preset_name]
        alloc = normalize_alloc(preset.get("alloc", {}))

        mode = request.form.get("mode", "cv")
        target_cv = parse_float(request.form, "target_cv", 20.0)
        revenue_goal = parse_float(request.form, "revenue_goal", 0.0)
        aov = parse_float(request.form, "aov", 0.0)
        close_rate = parse_float(request.form, "close_rate", 100.0)
        if mode == "revenue":
            target_cv = revenue_to_target_cv(revenue_goal, aov, clamp01(close_rate/100.0))

        inputs = _inputs_from_form(request.form)
        rows, totals = calc_funnel(target_cv, alloc, inputs)
        meta = {
            "roas": preset.get("roas", ""),
            "ltv": preset.get("ltv", ""),
            "cpa_ref": preset.get("cpa_ref", ""),
            "kind": preset.get("kind", ""),
            "industry": preset.get("industry", ""),
        }

        pdf_bytes = build_pdf_bytes(preset_name, mode, target_cv, rows, totals, meta)
        mem = io.BytesIO(pdf_bytes); mem.seek(0)
        return send_file(mem, as_attachment=True, download_name="funnel_report.pdf", mimetype="application/pdf")

    except Exception:
        err = traceback.format_exc()
        resp = make_response("PDF生成でエラーが発生しました。\n\n" + err, 500)
        resp.mimetype = "text/plain"
        return resp

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
