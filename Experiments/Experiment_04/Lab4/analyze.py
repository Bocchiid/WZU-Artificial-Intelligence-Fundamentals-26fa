"""Aggregate outputs and judge scores; produce tables and five figures."""
from __future__ import annotations

import csv
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Patch

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
FIGDIR = HERE / "figures"
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei"]
plt.rcParams["axes.unicode_minus"] = False
plt.rcParams["figure.dpi"] = 200

MODEL_ORDER = [
    "deepseek-v4-pro",
    "deepseek-flash",
    "glm-5.4",
    "kimi-k3.1-pro",
    "doubao-seed-2.0-lite",
]
MODEL_LABELS = {
    "deepseek-v4-pro": "DeepSeek-V4-Pro",
    "deepseek-flash": "DeepSeek-Flash",
    "glm-5.4": "GLM-5.4",
    "kimi-k3.1-pro": "Kimi-K3.1-Pro",
    "doubao-seed-2.0-lite": "Doubao-2.0-lite",
}
PROMPT_ORDER = ["p1", "p2", "p3"]
PROMPT_LABELS = {"p1": "P1 基础版", "p2": "P2 结构化版", "p3": "P3 约束+自检版"}
DIMS = ["coverage", "depth", "actionability", "constraints", "correctness", "clarity"]
DIM_LABELS = {
    "coverage": "需求覆盖",
    "depth": "技术深度",
    "actionability": "可执行性",
    "constraints": "工程约束",
    "correctness": "事实与风险",
    "clarity": "结构与表达",
}
PROMPT_COLORS = {"p1": "#8FA3B8", "p2": "#4C78A8", "p3": "#E07B39"}


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def mean_sd(values: list[float]) -> tuple[float, float]:
    if not values:
        return float("nan"), 0.0
    if len(values) == 1:
        return float(values[0]), 0.0
    return float(np.mean(values)), float(np.std(values, ddof=1))


CONSTRAINT_PATTERNS = [
    ("节拍", re.compile(r"8\s*(?:s|秒)|节拍|CT\s*[≤<]")),
    ("召回", re.compile(r"99\.5|召回率|recall", re.I)),
    ("过检", re.compile(r"过检|误检率|false\s*positive", re.I)),
    ("数据不出厂", re.compile(r"不出厂|不上传|私有化|本地部署|边缘|离线|on[- ]?prem", re.I)),
]


def structure_metrics(content: str) -> dict:
    lines = content.splitlines()
    headings = sum(1 for ln in lines if re.match(r"^#{1,4}\s+\S", ln))
    tables = sum(1 for ln in lines if re.match(r"^\|?[\s:|-]+\|[\s:|-]*$", ln) and "-" in ln)
    bullets = sum(1 for ln in lines if re.match(r"^\s*(?:[-*+]|\d+[.)])\s+\S", ln))
    hits = sum(1 for _, pat in CONSTRAINT_PATTERNS if pat.search(content))
    return {"headings": headings, "tables": tables, "bullets": bullets, "constraint_hits": hits}


def build_scores(scores: list[dict]) -> dict[str, float]:
    """run_id -> mean total across judges."""
    by_run: dict[str, list[int]] = defaultdict(list)
    for s in scores:
        if s.get("ok") and "total" in s:
            by_run[str(s["run_id"])].append(int(s["total"]))
    return {k: float(np.mean(v)) for k, v in by_run.items() if v}


def main() -> int:
    FIGDIR.mkdir(exist_ok=True)
    outputs = load_jsonl(RESULTS / "outputs.jsonl")
    scores = load_jsonl(RESULTS / "scores.jsonl")
    if not outputs:
        print("missing results/outputs.jsonl", file=sys.stderr)
        return 2
    # A rerun can leave an earlier failed line for a run_id that later succeeded.
    # Keep one record per run_id, preferring a successful one.
    by_id: dict[str, dict] = {}
    for o in outputs:
        rid = str(o.get("run_id"))
        if rid not in by_id or o.get("ok"):
            by_id[rid] = o
    outputs = list(by_id.values())
    run_score = build_scores(scores)

    ok_outputs = [o for o in outputs if o.get("ok")]
    failed_outputs = [o for o in outputs if not o.get("ok")]

    cell: dict[tuple[str, str], list[float]] = defaultdict(list)
    for o in ok_outputs:
        rid = str(o["run_id"])
        if rid in run_score:
            cell[(str(o["model_id"]), str(o["prompt_id"]))].append(run_score[rid])

    cell_scores: dict[str, dict[str, dict]] = {}
    for m in MODEL_ORDER:
        cell_scores[m] = {}
        for p in PROMPT_ORDER:
            vals = cell.get((m, p), [])
            mu, sd = mean_sd(vals)
            cell_scores[m][p] = {"mean": None if math.isnan(mu) else round(mu, 2), "sd": round(sd, 2), "n": len(vals)}

    # objective metrics per model and per prompt
    def objective(rows: list[dict]) -> dict:
        chars = [len(str(r.get("content", ""))) for r in rows]
        usage = [r.get("usage", {}) or {} for r in rows]
        completion = [u.get("completion_tokens") or 0 for u in usage]
        reasoning = [(u.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0 for u in usage]
        latency = [float(r["latency_s"]) for r in rows if r.get("latency_s") is not None]
        structs = [structure_metrics(str(r.get("content", ""))) for r in rows]
        return {
            "n": len(rows),
            "chars_mean": round(float(np.mean(chars)), 1) if chars else None,
            "completion_tokens_mean": round(float(np.mean(completion)), 1) if completion else None,
            "reasoning_tokens_mean": round(float(np.mean(reasoning)), 1) if reasoning else None,
            "latency_s_mean": round(float(np.mean(latency)), 2) if latency else None,
            "headings_mean": round(float(np.mean([s["headings"] for s in structs])), 1) if structs else None,
            "tables_mean": round(float(np.mean([s["tables"] for s in structs])), 1) if structs else None,
            "bullets_mean": round(float(np.mean([s["bullets"] for s in structs])), 1) if structs else None,
            "constraint_hits_mean": round(float(np.mean([s["constraint_hits"] for s in structs])), 2) if structs else None,
            "length_truncated": sum(1 for r in rows if r.get("finish_reason") == "length"),
        }

    per_model = {}
    for m in MODEL_ORDER:
        rows = [o for o in ok_outputs if o["model_id"] == m]
        obj = objective(rows)
        total_vals = [v for p in PROMPT_ORDER for v in cell.get((m, p), [])]
        obj["score_mean"] = round(float(np.mean(total_vals)), 2) if total_vals else None
        obj["failures"] = sum(1 for o in failed_outputs if o.get("model_id") == m)
        obj["attempts"] = obj["n"] + obj["failures"]
        per_model[m] = obj

    per_prompt = {}
    for p in PROMPT_ORDER:
        rows = [o for o in ok_outputs if o["prompt_id"] == p]
        obj = objective(rows)
        total_vals = [v for m in MODEL_ORDER for v in cell.get((m, p), [])]
        obj["score_mean"] = round(float(np.mean(total_vals)), 2) if total_vals else None
        obj["failures"] = sum(1 for o in failed_outputs if o.get("prompt_id") == p)
        obj["attempts"] = obj["n"] + obj["failures"]
        per_prompt[p] = obj

    # dimension means per prompt (average over models/reps)
    dim_by_prompt: dict[str, dict[str, float]] = {}
    for p in PROMPT_ORDER:
        dim_by_prompt[p] = {}
        for d in DIMS:
            vals = [s[d] for s in scores if s.get("ok") and s.get("prompt_id") == p and d in s]
            dim_by_prompt[p][d] = round(float(np.mean(vals)), 2) if vals else None

    # judge agreement
    by_judge_run: dict[str, dict[str, int]] = defaultdict(dict)
    for s in scores:
        if s.get("ok") and "total" in s:
            by_judge_run[str(s["judge_id"])][str(s["run_id"])] = int(s["total"])
    judge_ids = sorted(by_judge_run)
    agreement = {"n": 0, "pearson": None, "mae": None, "within1": None}
    if len(judge_ids) >= 2:
        common = sorted(set(by_judge_run[judge_ids[0]]) & set(by_judge_run[judge_ids[1]]))
        if len(common) >= 2:
            x = np.array([by_judge_run[judge_ids[0]][r] for r in common], dtype=float)
            y = np.array([by_judge_run[judge_ids[1]][r] for r in common], dtype=float)
            agreement = {
                "n": len(common),
                "pearson": round(float(np.corrcoef(x, y)[0, 1]), 3),
                "mae": round(float(np.mean(np.abs(x - y))), 2),
                "within1": round(float(np.mean(np.abs(x - y) <= 1)), 3),
            }

    # paired P3 vs P1
    tests = {}
    pairs = []
    for m in MODEL_ORDER:
        for rep_idx in range(max((len(cell.get((m, p), [])) for p in PROMPT_ORDER), default=0)):
            a = cell.get((m, "p1"), [])
            b = cell.get((m, "p3"), [])
            if rep_idx < len(a) and rep_idx < len(b):
                pairs.append(b[rep_idx] - a[rep_idx])
    if pairs:
        diffs = np.array(pairs, dtype=float)
        d_effect = float(np.mean(diffs) / np.std(diffs, ddof=1)) if len(diffs) > 1 and np.std(diffs, ddof=1) > 0 else 0.0
        p_value = None
        try:
            from scipy.stats import wilcoxon

            if len(diffs) >= 5 and np.any(diffs != 0):
                p_value = round(float(wilcoxon(diffs).pvalue), 4)
        except Exception:  # noqa: BLE001
            p_value = None
        tests["p3_vs_p1"] = {
            "n_pairs": len(pairs),
            "mean_diff": round(float(np.mean(diffs)), 2),
            "cohen_d": round(d_effect, 2),
            "wilcoxon_p": p_value,
        }

    summary = {
        "n_outputs_total": len(outputs),
        "n_outputs_ok": len(ok_outputs),
        "n_failed": len(failed_outputs),
        "failure_rate": round(len(failed_outputs) / len(outputs), 3) if outputs else None,
        "n_judged_runs": len(run_score),
        "models": [
            {"id": m, "label": MODEL_LABELS[m], **per_model[m]} for m in MODEL_ORDER
        ],
        "prompts": [
            {"id": p, "label": PROMPT_LABELS[p], **per_prompt[p]} for p in PROMPT_ORDER
        ],
        "cell_scores": cell_scores,
        "dimension_means": dim_by_prompt,
        "agreement": agreement,
        "paired_tests": tests,
        "failed_runs": [
            {"run_id": o.get("run_id"), "model": o.get("model_id"), "prompt": o.get("prompt_id"), "error": str(o.get("error", ""))[:200]}
            for o in failed_outputs
        ],
    }
    (RESULTS / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # CSVs
    with (RESULTS / "score_matrix.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["模型"] + [PROMPT_LABELS[p] for p in PROMPT_ORDER] + ["平均"])
        for m in MODEL_ORDER:
            row = [MODEL_LABELS[m]]
            for p in PROMPT_ORDER:
                c = cell_scores[m][p]
                row.append("" if c["mean"] is None else f'{c["mean"]:.2f}±{c["sd"]:.2f}')
            row.append(f'{per_model[m]["score_mean"]:.2f}' if per_model[m]["score_mean"] is not None else "")
            w.writerow(row)
        w.writerow(["提示词平均"] + [f'{per_prompt[p]["score_mean"]:.2f}' if per_prompt[p]["score_mean"] is not None else "" for p in PROMPT_ORDER] + [""])

    with (RESULTS / "objective.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["模型", "成功数", "失败数", "平均字数", "平均章节数", "平均表格数", "平均约束命中/4", "平均completion tokens", "平均reasoning tokens", "平均时延/s", "截断数"])
        for m in MODEL_ORDER:
            o = per_model[m]
            w.writerow([MODEL_LABELS[m], o["n"], o["failures"], o["chars_mean"], o["headings_mean"], o["tables_mean"], o["constraint_hits_mean"], o["completion_tokens_mean"], o["reasoning_tokens_mean"], o["latency_s_mean"], o["length_truncated"]])

    # ---------------- figures ----------------
    def style_ax(ax):
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color("#999999")
        ax.spines["bottom"].set_color("#999999")
        ax.tick_params(colors="#333333", labelsize=9)
        ax.grid(axis="y", color="#DDDDDD", linewidth=0.6, alpha=0.8)
        ax.set_axisbelow(True)

    # fig1 pipeline
    fig, ax = plt.subplots(figsize=(7.2, 3.6))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 5.2)
    ax.axis("off")
    boxes = [
        (0.20, 3.4, "任务定义\nPCB 缺陷检测", "#EAF1F8"),
        (2.25, 3.4, "三版提示词\nP1 / P2 / P3", "#DCE8F5"),
        (4.30, 3.4, "五个模型\n30 份方案", "#DCE8F5"),
        (6.35, 3.4, "双评委盲评\n6 维 × 0—5", "#FBE3D2"),
        (8.40, 3.4, "统计与图表\n得分/时延", "#E7F1E4"),
        (4.30, 0.7, "原始输出 JSONL\n可复现", "#F2F2F2"),
        (6.35, 0.7, "评委一致性\nPearson / MAE", "#F2F2F2"),
        (8.40, 0.7, "总结 PPT\n10 页", "#E7F1E4"),
    ]
    for x, y, text, color in boxes:
        b = FancyBboxPatch((x, y), 1.45, 1.0, boxstyle="round,pad=0.06,rounding_size=0.12",
                           linewidth=1.1, edgecolor="#5A6B7B", facecolor=color)
        ax.add_patch(b)
        ax.text(x + 0.725, y + 0.5, text, ha="center", va="center", fontsize=8.5, color="#1F2A33")

    def arrow(x1, y1, x2, y2):
        ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>",
                                     mutation_scale=8.5, lw=1.8, color="#444444",
                                     shrinkA=0, shrinkB=0))

    # 主流程：上排横向，间隔 0.6 个坐标单位，保证插入报告后仍有杆身。
    arrow(1.65, 3.9, 2.25, 3.9)
    arrow(3.70, 3.9, 4.30, 3.9)
    arrow(5.75, 3.9, 6.35, 3.9)
    arrow(7.80, 3.9, 8.40, 3.9)
    # 每个阶段向下产出对应材料，箭头从框底到框顶，不再从框内穿出。
    arrow(5.025, 3.4, 5.025, 1.7)
    arrow(7.075, 3.4, 7.075, 1.7)
    arrow(9.125, 3.4, 9.125, 1.7)
    ax.text(5.14, 2.55, "落盘", fontsize=8, color="#555555", ha="left")
    ax.text(7.19, 2.55, "评分", fontsize=8, color="#555555", ha="left")
    ax.text(9.24, 2.55, "汇总", fontsize=8, color="#555555", ha="left")
    ax.set_title("实验流程：提示词设计 → 多模型生成 → 盲评 → 统计 → PPT", fontsize=10.5, color="#1F2A33", pad=6)
    fig.tight_layout()
    fig.savefig(FIGDIR / "fig1_pipeline.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)

    # fig2 3D grouped bars: model x prompt x score
    fig = plt.figure(figsize=(7.8, 3.7))
    ax = fig.add_subplot(111, projection="3d")
    for i, m in enumerate(MODEL_ORDER):
        for j, p in enumerate(PROMPT_ORDER):
            z = cell_scores[m][p]["mean"] or 0
            ax.bar3d(i - 0.33, j - 0.27, 0, 0.66, 0.54, z, color=PROMPT_COLORS[p],
                     alpha=0.95, edgecolor="white", linewidth=0.7, shade=True)
    ax.set_xticks(np.arange(len(MODEL_ORDER)))
    ax.set_xticklabels([MODEL_LABELS[m] for m in MODEL_ORDER], rotation=25, ha="right", fontsize=7.5)
    ax.set_yticks(np.arange(len(PROMPT_ORDER)))
    ax.set_yticklabels(["P1", "P2", "P3"], fontsize=8.5)
    ax.set_zlim(0, 32)
    ax.set_zticks([0, 10, 20, 30])
    ax.set_zticklabels(["0", "10", "20", "30"], fontsize=7.5)
    ax.set_zlabel("综合得分（满分 30）", fontsize=9, labelpad=7)
    ax.view_init(elev=22, azim=-60)
    ax.set_box_aspect((1.75, 0.82, 0.9))
    for axis in (ax.xaxis, ax.yaxis, ax.zaxis):
        axis.pane.set_facecolor((1, 1, 1, 0))
        axis.pane.set_edgecolor("#DDDDDD")
    ax.grid(color="#E5E5E5", linewidth=0.6)
    ax.legend(handles=[Patch(facecolor=PROMPT_COLORS[p], label=PROMPT_LABELS[p]) for p in PROMPT_ORDER],
              loc="upper left", bbox_to_anchor=(0.02, 0.98), frameon=False, fontsize=8)
    ax.set_title("三版提示词 × 五个模型的综合得分", fontsize=11, pad=2)
    fig.tight_layout(pad=0.2)
    fig.savefig(FIGDIR / "fig2_prompt_model.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)

    # fig3 radar
    fig = plt.figure(figsize=(5.4, 4.6))
    ax = fig.add_subplot(111, polar=True)
    angles = np.linspace(0, 2 * np.pi, len(DIMS), endpoint=False).tolist()
    angles += angles[:1]
    for p in PROMPT_ORDER:
        vals = [dim_by_prompt[p][d] or 0 for d in DIMS]
        vals += vals[:1]
        ax.plot(angles, vals, linewidth=1.8, label=PROMPT_LABELS[p], color=PROMPT_COLORS[p])
        ax.fill(angles, vals, alpha=0.12, color=PROMPT_COLORS[p])
    ax.set_xticks(angles[:-1])
    ax.set_xticklabels([DIM_LABELS[d] for d in DIMS], fontsize=9)
    ax.set_ylim(0, 5)
    ax.set_yticks([1, 2, 3, 4, 5])
    ax.set_yticklabels(["1", "2", "3", "4", "5"], fontsize=8, color="#777777")
    ax.grid(color="#CCCCCC", linewidth=0.6)
    ax.spines["polar"].set_color("#CCCCCC")
    ax.legend(frameon=False, fontsize=8.5, loc="upper right", bbox_to_anchor=(1.28, 1.12))
    ax.set_title("三版提示词的六维均值（跨模型平均）", fontsize=10.5, pad=18)
    fig.tight_layout()
    fig.savefig(FIGDIR / "fig3_radar.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)

    # fig4 latency vs score, with a Pareto frontier (faster is better, higher is better)
    fig, ax = plt.subplots(figsize=(6.4, 3.9))
    pts = []
    for m in MODEL_ORDER:
        o = per_model[m]
        if o["score_mean"] is None or o["latency_s_mean"] is None:
            continue
        pts.append({
            "m": m,
            "x": float(o["latency_s_mean"]),
            "y": float(o["score_mean"]),
            "chars": float(o["chars_mean"] or 0),
        })
    pts.sort(key=lambda p: p["x"])

    frontier = []
    best_score = -1.0
    for p in pts:
        if p["y"] > best_score + 1e-9:
            frontier.append(p)
            best_score = p["y"]
    frontier_ids = {p["m"] for p in frontier}

    for p in pts:
        size = 100 + max(0.0, p["chars"] - 2000) * 0.16
        is_front = p["m"] in frontier_ids
        ax.scatter(p["x"], p["y"], s=size,
                   color="#1F6F6B" if is_front else "#4C78A8",
                   alpha=0.82, edgecolor="white", linewidth=1.4, zorder=3)
        if is_front:
            ax.scatter(p["x"], p["y"], s=size + 26, facecolors="none",
                       edgecolors="#0F4C4A", linewidths=1.4, zorder=4)

    if len(frontier) >= 2:
        fx = [p["x"] for p in frontier]
        fy = [p["y"] for p in frontier]
        sx, sy = [fx[0]], [fy[0]]
        for i in range(1, len(frontier)):
            sx += [fx[i], fx[i]]
            sy += [fy[i - 1], fy[i]]
        ax.plot(sx, sy, color="#1F6F6B", lw=2.0, ls=(0, (4, 2)), zorder=2)

    label_offsets = {
        "deepseek-flash": (10, 8, "left", "bottom"),
        "glm-5.4": (-8, -12, "right", "top"),
        "deepseek-v4-pro": (8, -10, "left", "top"),
        "kimi-k3.1-pro": (-10, 10, "right", "bottom"),
        "doubao-seed-2.0-lite": (9, -10, "left", "top"),
    }
    for p in pts:
        dx, dy, ha, va = label_offsets.get(p["m"], (8, 6, "left", "bottom"))
        if p["m"] in frontier_ids:
            text = f"{MODEL_LABELS[p['m']]}\n{p['y']:.2f} 分 · {p['x']:.1f} s"
        else:
            text = MODEL_LABELS[p["m"]]
        ax.annotate(text, (p["x"], p["y"]), textcoords="offset points",
                    xytext=(dx, dy), ha=ha, va=va, fontsize=8.6,
                    color="#1F2A33", linespacing=1.15, zorder=5)

    if len(frontier) >= 2:
        start, end = frontier[0], frontier[-1]
        short = {"deepseek-flash": "Flash", "kimi-k3.1-pro": "Kimi"}
        ax.annotate(
            f"{short.get(end['m'], MODEL_LABELS[end['m']])} 相对 "
            f"{short.get(start['m'], MODEL_LABELS[start['m']])}\n"
            f"+{end['y'] - start['y']:.2f} 分 / +{end['x'] - start['x']:.0f} s",
            xy=(end["x"], (start["y"] + end["y"]) / 2),
            xytext=(-18, 0), textcoords="offset points",
            ha="right", va="center", fontsize=8.6, color="#1F6F6B",
            linespacing=1.2,
            bbox=dict(boxstyle="round,pad=0.28", fc="white",
                      ec="#B7D8D5", lw=0.8, alpha=0.95),
            zorder=6,
        )

    legend_handles = [
        Line2D([0], [0], color="#1F6F6B", lw=2.0, ls=(0, (4, 2)),
               label="帕累托前沿"),
        Line2D([0], [0], marker="o", linestyle="none", markerfacecolor="#1F6F6B",
               markeredgecolor="white", markersize=8, label="前沿模型"),
        Line2D([0], [0], marker="o", linestyle="none", markerfacecolor="#4C78A8",
               markeredgecolor="white", markersize=8, label="被支配模型"),
    ]
    ax.legend(handles=legend_handles, loc="lower right", frameon=False, fontsize=8.2,
              handletextpad=0.6, borderaxespad=0.8)
    ax.set_xlim(0, 305)
    ax.set_ylim(17.8, 28.4)
    ax.set_xticks([0, 50, 100, 150, 200, 250, 300])
    ax.set_yticks([18, 20, 22, 24, 26, 28])
    ax.set_xlabel("平均端到端时延 / s")
    ax.set_ylabel("平均综合得分（满分 30）")
    style_ax(ax)
    ax.grid(axis="x", color="#EEEEEE", linewidth=0.6)
    ax.set_title("模型时延—得分与帕累托前沿（气泡≈平均字数）",
                 fontsize=11.0, pad=8)
    fig.tight_layout()
    fig.savefig(FIGDIR / "fig4_latency_score.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)

    # fig5 heatmap
    fig, ax = plt.subplots(figsize=(5.2, 3.6))
    data = np.array([[cell_scores[m][p]["mean"] if cell_scores[m][p]["mean"] is not None else np.nan
                      for p in PROMPT_ORDER] for m in MODEL_ORDER], dtype=float)
    im = ax.imshow(data, cmap="YlGnBu", vmin=0, vmax=30, aspect="auto")
    ax.set_xticks(range(len(PROMPT_ORDER)))
    ax.set_xticklabels([PROMPT_LABELS[p] for p in PROMPT_ORDER], fontsize=9)
    ax.set_yticks(range(len(MODEL_ORDER)))
    ax.set_yticklabels([MODEL_LABELS[m] for m in MODEL_ORDER], fontsize=9)
    for i in range(data.shape[0]):
        for j in range(data.shape[1]):
            if not np.isnan(data[i, j]):
                ax.text(j, i, f"{data[i, j]:.1f}", ha="center", va="center", fontsize=9,
                        color="white" if data[i, j] > 18 else "#1F2A33")
    cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    cbar.set_label("综合得分", fontsize=8.5)
    cbar.ax.tick_params(labelsize=8)
    ax.set_title("模型 × 提示词得分热力图", fontsize=10.5, pad=8)
    fig.tight_layout()
    fig.savefig(FIGDIR / "fig5_heatmap.png", bbox_inches="tight", facecolor="white")
    plt.close(fig)

    print(json.dumps({
        "outputs": len(outputs), "ok": len(ok_outputs), "failed": len(failed_outputs),
        "judged": len(run_score), "agreement": agreement, "p3_vs_p1": tests.get("p3_vs_p1"),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
