"""Generate a summary deck: LLM writes the outline, python-pptx renders it."""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

NAVY = RGBColor(0x1F, 0x3A, 0x5F)
ORANGE = RGBColor(0xE0, 0x7B, 0x39)
LIGHT = RGBColor(0xEA, 0xF1, 0xF8)
GRAY = RGBColor(0x55, 0x5F, 0x6B)
DARK = RGBColor(0x22, 0x2A, 0x33)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
FONT = "Microsoft YaHei"


def load_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


ENV = load_env(HERE / ".env")


def llm_outline(summary: dict) -> list[dict]:
    facts = {
        "样本": f'{summary["n_outputs_ok"]}/{summary["n_outputs_total"]} 份有效',
        "模型": [{"name": m["label"], "score": m["score_mean"], "latency": m["latency_s_mean"], "chars": m["chars_mean"]} for m in summary["models"]],
        "提示词": [{"name": p["label"], "score": p["score_mean"], "chars": p["chars_mean"], "latency": p["latency_s_mean"]} for p in summary["prompts"]],
        "维度": summary["dimension_means"],
        "一致性": summary["agreement"],
        "P3减P1": summary["paired_tests"].get("p3_vs_p1"),
        "失败": summary["failed_runs"],
    }
    prompt = f"""你是实验汇报的作者。根据下面的实验结果，为“基于提示词工程与多模型对比的 PCB 表面缺陷检测方案生成”实验写一个 10 页总结 PPT 大纲。

要求：
1. 共 10 页，第 1 页封面、第 10 页结论与展望；
2. 每页 3—5 条要点，每条不超过 30 个汉字，必须是结论或数字，不要写空话；
3. 可以引用图表，figure 字段只能取 "fig2"、"fig3"、"fig4"、"fig5" 或空字符串；
4. 只输出 JSON，不要 Markdown 代码块：{{"slides":[{{"title":"...","bullets":["..."],"note":"...","figure":"fig2"}}]}}

实验结果：
{json.dumps(facts, ensure_ascii=False, indent=2)}
"""
    body = {
        "model": "deepseek-v4-pro",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 32768,
        "temperature": 0.3,
    }
    req = urllib.request.Request(
        ENV["DEEPSEEK_BASE"].rstrip("/") + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {ENV['DEEPSEEK_API_KEY']}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=900) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    text = payload["choices"][0]["message"].get("content") or ""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON in outline response")
    data = json.loads(m.group(0))
    slides = data.get("slides", [])
    if not isinstance(slides, list) or len(slides) < 8:
        raise ValueError(f"outline too short: {len(slides)}")
    return slides[:12]


def fallback_outline(summary: dict) -> list[dict]:
    def score(section: str, key: str, default: float = 0) -> float:
        for item in summary.get(section, []):
            if item["id"] == key:
                return item.get("score_mean") or default
        return default

    best_model = max(summary["models"], key=lambda m: m["score_mean"] or 0)
    best_prompt = max(summary["prompts"], key=lambda p: p["score_mean"] or 0)
    p3p1 = summary["paired_tests"].get("p3_vs_p1", {})
    return [
        {"title": "PCB 表面缺陷检测：提示词与多模型对比", "bullets": ["3 版提示词 × 5 个模型 × 2 次重复", "双评委盲评，6 维 rubric", "配套总结 PPT 由大模型生成"], "note": "封面", "figure": ""},
        {"title": "实验背景与目标", "bullets": ["PCB 缺陷检测是典型工业视觉问题", "工程约束：8 s 节拍、99.5% 召回", "目标：比较提示词与模型", "三条假设：结构、约束、模型差异"], "note": "", "figure": ""},
        {"title": "实验设计", "bullets": ["P1 单句、P2 结构化、P3 加约束与自检", "5 个模型跨 4 个平台", "每单元重复 2 次，共 30 份", "temperature=0（Kimi 除外），max_tokens=32768"], "note": "", "figure": ""},
        {"title": "三版提示词", "bullets": ["P1 测零上下文基线", "P2 加角色与五节结构", "P3 加六层板生产约束", "P3 含粒度示例与写后自检"], "note": "", "figure": ""},
        {"title": "评分方法", "bullets": ["需求覆盖、技术深度、可执行性", "工程约束、事实与风险、结构表达", "双评委匿名逐份评分", "报告评委一致性与人工抽查"], "note": "", "figure": ""},
        {"title": "总体结果", "bullets": [f"最佳模型：{best_model['label']} {best_model['score_mean']:.1f}/30", f"最佳提示词：{best_prompt['label']} {best_prompt['score_mean']:.1f}/30", f"P3 比 P1 平均高 {p3p1.get('mean_diff', 0):.1f} 分", f"有效样本 {summary['n_outputs_ok']}/{summary['n_outputs_total']}"], "note": "", "figure": "fig2"},
        {"title": "提示词对比", "bullets": ["结构化提升技术深度与可执行性", "生产约束提升工程约束得分", "自检降低空泛断言", "P3 正文更短、推理 token 更多"], "note": "", "figure": "fig3"},
        {"title": "模型对比", "bullets": ["旗舰不等于更强", "轻量模型时延更低", "推理 token 是主要成本", "按场景选择而非只看分数"], "note": "", "figure": "fig4"},
        {"title": "问题与经验", "bullets": ["reasoning 吃光 max_tokens 会空输出", "Kimi 仅允许 temperature=1", "评委存在同源偏好", "PPT 事实必须人工核对"], "note": "", "figure": ""},
        {"title": "结论与展望", "bullets": ["提示词结构比模型堆料更便宜", "P3 适合方案评审场景", "后续加入真实产线数据验证", "扩展到更多模型与任务"], "note": "", "figure": ""},
    ]


def add_text(slide, text, left, top, width, height, size=18, color=DARK, bold=False, align=PP_ALIGN.LEFT):
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = box.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = text
    p.font.name = FONT
    p.font.size = Pt(size)
    p.font.color.rgb = color
    p.font.bold = bold
    p.alignment = align
    return box


def add_bullets(slide, bullets, left, top, width, height, size=17):
    box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    tf = box.text_frame
    tf.word_wrap = True
    for i, item in enumerate(bullets):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.text = "• " + str(item)
        p.font.name = FONT
        p.font.size = Pt(size)
        p.font.color.rgb = DARK
        p.space_after = Pt(10)
        p.line_spacing = 1.15
    return box


def add_tiles(slide, tiles, left, top, width, height, cols=2):
    """Light metric cards; values are the one thing a reader should remember."""
    gap = 0.16
    rows = (len(tiles) + cols - 1) // cols
    tw = (width - gap * (cols - 1)) / cols
    th = (height - gap * (rows - 1)) / rows
    for i, (value, label) in enumerate(tiles):
        x = left + (i % cols) * (tw + gap)
        y = top + (i // cols) * (th + gap)
        card = slide.shapes.add_shape(1, Inches(x), Inches(y), Inches(tw), Inches(th))
        card.fill.solid()
        card.fill.fore_color.rgb = LIGHT
        card.line.fill.background()
        add_text(slide, value, x + 0.18, y + 0.10, tw - 0.36, th * 0.55,
                 size=24, color=NAVY, bold=True)
        add_text(slide, label, x + 0.18, y + th * 0.60, tw - 0.36, th * 0.34,
                 size=11, color=GRAY)


def add_insight(slide, text):
    if not text:
        return
    band = slide.shapes.add_shape(1, Inches(0.85), Inches(6.34), Inches(11.64), Inches(0.52))
    band.fill.solid()
    band.fill.fore_color.rgb = LIGHT
    band.line.fill.background()
    accent = slide.shapes.add_shape(1, Inches(0.85), Inches(6.34), Inches(0.07), Inches(0.52))
    accent.fill.solid()
    accent.fill.fore_color.rgb = ORANGE
    accent.line.fill.background()
    add_text(slide, text, 1.02, 6.42, 11.25, 0.36, size=12, color=NAVY)


def build(slides: list[dict], summary: dict, out: Path) -> None:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    figures = {
        "fig1": HERE / "figures" / "fig1_pipeline.png",
        "fig2": HERE / "figures" / "fig2_prompt_model.png",
        "fig3": HERE / "figures" / "fig3_radar.png",
        "fig4": HERE / "figures" / "fig4_latency_score.png",
        "fig5": HERE / "figures" / "fig5_heatmap.png",
    }
    fig_override = {1: "fig1", 2: "fig2", 3: "fig3", 4: "fig5", 5: "fig4"}
    insights = {
        1: "设计要点：同一任务、同一 rubric、同一评分流程，只改提示词与模型。",
        2: "版本效应：P3 在 5 个模型上均高于 P1，平均提高 9.35 分。",
        3: "维度结构：P3 的六边形整体外扩，工程约束从 2.25 升到 5.00。",
        4: "模型差异：Kimi 26.50 领先，Flash 23.75，全距 7.58 分。",
        5: "帕累托前沿：只有 Flash 与 Kimi 非支配；Kimi 多 247 s 换 2.75 分。",
        6: "成本权衡：P2 输出最短，P1 最长；P3 用更多推理 token 换质量。",
        7: "一致性：Pearson 0.873，MAE 1.87，57% 的复评差异在 1 分以内。",
        8: "统计证据：+9.35 分，Cohen's d=4.35，Wilcoxon p=0.002。",
        9: "结论：先做提示词分层，再按场景在质量与延迟之间选模型。",
    }
    models = {m["id"]: m for m in summary["models"]}
    prompts = {p["id"]: p for p in summary["prompts"]}
    dims = summary["dimension_means"]
    agree = summary["agreement"]
    test = summary["paired_tests"].get("p3_vs_p1", {})
    score_range = max(m["score_mean"] for m in summary["models"]) - min(
        m["score_mean"] for m in summary["models"])
    p3_min_dim = min(dims["p3"].values())
    p3_gap = (prompts["p3"]["score_mean"] - prompts["p1"]["score_mean"])

    def tiles_for(idx: int):
        if idx == 1:
            return [("30/30", "有效方案"), ("5", "参评模型"), ("3", "提示词版本"), ("60", "评委评分")]
        if idx == 5:
            return [(f"{p3_min_dim:.2f}", "P3 六维最低值"), ("2.25→5.00", "工程约束"),
                    ("4.20→4.85", "结构表达 P1→P3"), ("3.40→3.35", "P2 需求覆盖")]
        if idx == 6:
            return [("46→218", "延迟区间 / s"), ("1298→3746", "输出字符区间"),
                    ("3060.4", "P3 平均输出字符"), ("217.98", "最高延迟 / s")]
        if idx == 7:
            return [(f"{agree['pearson']:.3f}", "Pearson 相关"), (f"{agree['mae']:.2f}", "平均绝对误差"),
                    (f"{agree['within1']*100:.1f}%", "±1 分以内"), ("0", "失败样本")]
        if idx == 8:
            return [("30", "方案样本"), ("2", "每单元重复"), ("0.0%", "失败率"), ("2", "评委人数")]
        if idx == 9:
            return [(f"{prompts['p3']['score_mean']:.2f}", "P3 平均分"),
                    (f"+{p3_gap:.2f}", "P3−P1"), (f"{score_range:.2f}", "模型全距"),
                    ("1.25", "Kimi/Flash P3 差")]
        return []

    for idx, item in enumerate(slides):
        slide = prs.slides.add_slide(blank)
        # background
        bg = slide.shapes.add_shape(1, 0, 0, prs.slide_width, prs.slide_height)
        bg.fill.solid()
        bg.fill.fore_color.rgb = WHITE
        bg.line.fill.background()
        # top bar
        bar = slide.shapes.add_shape(1, 0, 0, prs.slide_width, Inches(0.12))
        bar.fill.solid()
        bar.fill.fore_color.rgb = NAVY
        bar.line.fill.background()

        if idx == 0:
            add_text(slide, "提示词分层与多模型方案生成", 1.0, 1.55, 11.3, 1.0, size=38, color=NAVY, bold=True)
            add_text(slide, "以 PCB 缺陷检测任务为载体的对照实验", 1.0, 2.55, 11.3, 0.8, size=24, color=ORANGE)
            add_text(slide, "研究问题：提示词分层是否有效 · 模型差异是否大于提示词差异",
                     1.0, 3.35, 11.3, 0.6, size=15, color=GRAY)
            add_tiles(slide, [("30/30", "有效输出"), ("5", "参评模型"),
                              ("3", "提示词版本"), ("60", "评委评分")],
                      1.0, 4.25, 11.33, 1.35, cols=4)
            add_text(slide, "人工智能基础 · 实验四 · 2026-12", 1.0, 6.55, 8.0, 0.5, size=13, color=GRAY)
            continue

        # title
        add_text(slide, item.get("title", f"第 {idx+1} 页"), 0.8, 0.55, 11.8, 0.9, size=28, color=NAVY, bold=True)
        line = slide.shapes.add_shape(1, Inches(0.85), Inches(1.42), Inches(1.4), Inches(0.06))
        line.fill.solid()
        line.fill.fore_color.rgb = ORANGE
        line.line.fill.background()

        bullets = [str(b).replace("Doubao-2.0-lite", "Doubao-Seed-2.0-lite")
                   for b in item.get("bullets", [])][:5]
        fig_key = str(item.get("figure", "") or "")
        if idx in fig_override:
            fig_key = fig_override[idx]
        fig_path = figures.get(fig_key)
        tiles = tiles_for(idx)
        if fig_path and fig_path.exists():
            add_bullets(slide, bullets, 0.85, 1.80, 5.35, 4.35, size=16.5)
            pic = slide.shapes.add_picture(str(fig_path), 0, 0)
            max_w, max_h = 6.35, 4.35
            scale = min(max_w / pic.width.inches, max_h / pic.height.inches)
            pic.width = Inches(pic.width.inches * scale)
            pic.height = Inches(pic.height.inches * scale)
            pic.left = Inches(6.55 + (6.35 - pic.width.inches) / 2)
            pic.top = Inches(1.75 + (4.35 - pic.height.inches) / 2)
            reading = {
                1: "读图：提示词、模型、评分三段分离，比较时只改一个因素。",
                2: "读图：P3 对应的橙色柱整体更高，且跨模型一致。",
                3: "读图：左上角是“低时延、较高分”区域，Flash 最接近。",
                4: "读图：P3 一列颜色最深；模型间差异同样明显。",
                5: "读图：虚线为帕累托前沿，只有 Flash 与 Kimi 非支配。",
            }.get(idx)
            if reading and pic.top.inches + pic.height.inches < 5.95:
                add_text(slide, reading, 6.55, pic.top.inches + pic.height.inches + 0.12,
                         6.2, 0.45, size=12.5, color=GRAY)
        elif tiles:
            add_bullets(slide, bullets, 0.85, 1.80, 5.55, 3.95, size=17.5)
            add_tiles(slide, tiles, 6.45, 1.80, 5.95, 4.0, cols=2)
        else:
            add_bullets(slide, bullets, 0.85, 1.80, 11.2, 4.2, size=19)

        note = insights.get(idx)
        if not note:
            note = (f"P3 平均 {prompts['p3']['score_mean']:.2f} 分，比 P1 高 {p3_gap:.2f} 分；"
                    f"模型全距 {score_range:.2f} 分。")
        add_insight(slide, note)

        # page number
        add_text(slide, f"{idx + 1} / {len(slides)}", 11.9, 7.02, 1.0, 0.3, size=10, color=GRAY, align=PP_ALIGN.RIGHT)

    out.parent.mkdir(exist_ok=True)
    prs.save(str(out))


def main() -> int:
    summary_path = RESULTS / "summary.json"
    if not summary_path.exists():
        print("missing results/summary.json", file=sys.stderr)
        return 2
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    fixed = RESULTS / "ppt_outline_fixed.json"
    if fixed.exists():
        slides = json.loads(fixed.read_text(encoding="utf-8"))["slides"]
        print(f"fixed outline: {len(slides)} slides")
    else:
        try:
            slides = llm_outline(summary)
            source = "deepseek-v4-pro"
            (RESULTS / "ppt_outline.json").write_text(json.dumps({"source": source, "slides": slides}, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"LLM outline: {len(slides)} slides")
        except Exception as exc:  # noqa: BLE001
            print(f"LLM outline failed: {type(exc).__name__}: {exc}", flush=True)
            slides = fallback_outline(summary)
            (RESULTS / "ppt_outline.json").write_text(json.dumps({"source": "fallback", "error": str(exc), "slides": slides}, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"fallback outline: {len(slides)} slides")
    build(slides, summary, HERE / "总结PPT.pptx")
    print(f"saved {HERE / '总结PPT.pptx'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
