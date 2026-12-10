"""Blind, pointwise LLM judging of the generated proposals.

Each output is shown alone, without model or prompt labels. Two judges from
different vendors score six dimensions on a 0-5 rubric.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def load_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
    return env


ENV = load_env(HERE / ".env")

JUDGES = {
    "judge-deepseek": {
        "label": "DeepSeek-V4-Pro",
        "base": ENV.get("DEEPSEEK_BASE", ""),
        "key": ENV.get("DEEPSEEK_API_KEY", ""),
        "model": "deepseek-v4-pro",
    },
    "judge-glm": {
        "label": "GLM-5.4",
        "base": ENV.get("ARK_BASE", ""),
        "key": ENV.get("ARK_API_KEY", ""),
        "model": ENV.get("ARK_MODEL_GLM", ""),
    },
}

RUBRIC = """你是工业视觉项目的评审专家。下面是一份关于 PCB 表面缺陷检测系统的技术方案。
请只根据方案文本评分，不要猜测它由哪个模型或提示词生成，也不要因为文风、自称身份而加减分。

项目背景：6 层通孔 PCB，尺寸 200 mm × 150 mm，六类缺陷（短路、开路、毛刺、缺件、偏移、污渍），
最小缺陷约 0.3 mm；双相机工位，单板节拍不超过 8 s，日产能约 270 m²；召回率不低于 99.5%，
过检率不高于 3%；已有 2 万张历史缺陷图，2 台 24 GB GPU 服务器，图像不允许上传公有云。

评分维度（每项 0—5 分，整数）：
1. coverage 需求覆盖：是否覆盖缺陷类型、成像与数据、模型与训练、部署集成、评估验收、风险。
2. depth 技术深度：是否给出具体模型、参数、指标和路线对比，而非泛泛而谈。
3. actionability 可执行性：步骤、工具、数据量、验收标准是否足以让工程师直接开工。
4. constraints 工程约束：是否回应节拍不超过 8 s、召回率不低于 99.5%、过检率不高于 3%、数据不出厂。
5. correctness 事实与风险：技术判断是否合理，是否指出局限、失败模式和不确定假设。
6. clarity 结构与表达：分节是否清晰，表格/列表是否有效，术语是否准确，是否冗长。

评分锚点：0=缺失或错误；2=提及但空泛；4=具体且基本可执行；5=具体、有量化依据且考虑权衡。
只输出一个 JSON 对象，不要输出 Markdown 代码块：
{"coverage":n,"depth":n,"actionability":n,"constraints":n,"correctness":n,"clarity":n,"reason":"不超过80字"}

方案文本：
"""

KEEP = ["coverage", "depth", "actionability", "constraints", "correctness", "clarity"]


def load_outputs(path: Path) -> list[dict]:
    rows = []
    by_id: dict[str, dict] = {}
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("ok") and len(str(r.get("content", "")).strip()) >= 100:
            by_id[str(r.get("run_id"))] = r
    return list(by_id.values())


def parse_json(text: str) -> dict | None:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    candidates = [text]
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        candidates.append(m.group(0))
    for cand in candidates:
        try:
            data = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and all(k in data for k in KEEP):
            try:
                vals = {k: int(data[k]) for k in KEEP}
            except (TypeError, ValueError):
                continue
            if all(0 <= v <= 5 for v in vals.values()):
                vals["total"] = sum(vals.values())
                vals["reason"] = str(data.get("reason", ""))[:200]
                return vals
    return None


def call_judge(cfg: dict, content: str, timeout: int = 900) -> dict:
    body = {
        "model": cfg["model"],
        "messages": [{"role": "user", "content": RUBRIC + content}],
        "max_tokens": 32768,
        "temperature": 0,
    }
    req = urllib.request.Request(
        cfg["base"].rstrip("/") + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {cfg['key']}"},
        method="POST",
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    latency = time.perf_counter() - t0
    text = payload["choices"][0]["message"].get("content") or ""
    return {"text": text, "latency_s": round(latency, 2), "usage": payload.get("usage", {})}


def judge_one(judge_id: str, cfg: dict, row: dict, attempt: int = 0) -> dict:
    result = {
        "judge_id": judge_id,
        "judge_label": cfg["label"],
        "run_id": row["run_id"],
        "model_id": row.get("model_id"),
        "prompt_id": row.get("prompt_id"),
        "rep": row.get("rep"),
        "attempt": attempt + 1,
    }
    try:
        out = call_judge(cfg, row["content"])
        result.update({"latency_s": out["latency_s"], "usage": out["usage"], "raw": out["text"][:2000]})
        parsed = parse_json(out["text"])
        if parsed:
            result.update(parsed)
            result["ok"] = True
        elif attempt < 1:
            print("    parse failed, retrying once", flush=True)
            time.sleep(2)
            return judge_one(judge_id, cfg, row, attempt + 1)
        else:
            result.update({"ok": False, "error": "unparseable judge output"})
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        result.update({"ok": False, "error": f"HTTP {exc.code}: {detail}"})
    except Exception as exc:  # noqa: BLE001
        result.update({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return result


def read_done(path: Path) -> set[tuple[str, str]]:
    done: set[tuple[str, str]] = set()
    if not path.exists():
        return done
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("ok"):
            done.add((str(r.get("judge_id")), str(r.get("run_id"))))
    return done


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--outputs", default="results/outputs.jsonl")
    ap.add_argument("--out", default="results/scores.jsonl")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    rows = load_outputs(HERE / args.outputs)
    if not rows:
        print("no usable outputs", file=sys.stderr)
        return 2

    order = list(range(len(rows)))
    random.Random(args.seed).shuffle(order)
    ordered = [rows[i] for i in order]
    print(f"judging {len(ordered)} outputs x {len(JUDGES)} judges", flush=True)

    out_path = HERE / args.out
    done = set() if args.force else read_done(out_path)
    ok = fail = 0
    for idx, row in enumerate(ordered, 1):
        for judge_id, cfg in JUDGES.items():
            if (judge_id, row["run_id"]) in done:
                ok += 1
                continue
            print(f"[{idx}/{len(ordered)}] {judge_id} {row['run_id']} ...", end=" ", flush=True)
            rec = judge_one(judge_id, cfg, row)
            with out_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if rec.get("ok"):
                ok += 1
                print(f"total={rec['total']} {rec.get('latency_s')}s", flush=True)
            else:
                fail += 1
                print(f"FAIL {rec.get('error', '')[:160]}", flush=True)

    print(f"done ok={ok} fail={fail} expected={len(ordered) * len(JUDGES)}", flush=True)
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
