"""Run the prompt x model experiment.

Calls OpenAI-compatible chat endpoints, stores every raw output as JSONL.
No third-party HTTP library; reads secrets from Lab4/.env.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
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


def model_catalog() -> dict[str, dict]:
    """Five real models across three platforms. Endpoint ids are read from .env."""
    return {
        "deepseek-v4-pro": {
            "label": "DeepSeek-V4-Pro",
            "vendor": "DeepSeek",
            "base": ENV.get("DEEPSEEK_BASE", ""),
            "key": ENV.get("DEEPSEEK_API_KEY", ""),
            "model": "deepseek-v4-pro",
            "temperature": 0,
        },
        "deepseek-flash": {
            "label": "DeepSeek-Flash",
            "vendor": "DeepSeek",
            "base": ENV.get("DEEPSEEK_BASE", ""),
            "key": ENV.get("DEEPSEEK_API_KEY", ""),
            "model": "deepseek-flash",
            "temperature": 0,
        },
        "glm-5.4": {
            "label": "GLM-5.4",
            "vendor": "智谱 / 火山方舟",
            "base": ENV.get("ARK_BASE", ""),
            "key": ENV.get("ARK_API_KEY", ""),
            "model": ENV.get("ARK_MODEL_GLM", ""),
            "temperature": 0,
        },
        "kimi-k3.1-pro": {
            "label": "Kimi-K3.1-Pro",
            "vendor": "月之暗面 / 火山方舟",
            "base": ENV.get("ARK_BASE", ""),
            "key": ENV.get("ARK_API_KEY", ""),
            "model": ENV.get("ARK_MODEL_KIMI", ""),
            "temperature": None,
        },
        "doubao-seed-2.0-lite": {
            "label": "Doubao-Seed-2.0-lite",
            "vendor": "字节跳动 / 火山方舟",
            "base": ENV.get("ARK_BASE", ""),
            "key": ENV.get("ARK_API_KEY", ""),
            "model": ENV.get("ARK_MODEL_DOUBAO", ""),
            "temperature": 0,
        },
    }


def load_prompt(pid: str) -> str:
    path = HERE / "prompts" / f"{pid}.txt"
    return path.read_text(encoding="utf-8").strip()


def call_chat(
    base: str,
    key: str,
    model: str,
    prompt: str,
    temperature: float | None,
    max_tokens: int,
    timeout: int = 900,
) -> dict:
    url = base.rstrip("/") + "/chat/completions"
    body: dict = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
    }
    if temperature is not None:
        body["temperature"] = temperature
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        method="POST",
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    latency = time.perf_counter() - t0
    choice = payload["choices"][0]
    message = choice.get("message", {})
    return {
        "content": message.get("content") or "",
        "reasoning_content": message.get("reasoning_content") or "",
        "finish_reason": choice.get("finish_reason"),
        "usage": payload.get("usage", {}),
        "latency_s": round(latency, 2),
        "response_id": payload.get("id", ""),
    }


def should_retry(status: int) -> bool:
    return status in {408, 409, 429, 500, 502, 503, 504}


def run_unit(
    unit_id: str,
    model_id: str,
    cfg: dict,
    prompt_id: str,
    prompt_text: str,
    rep: int,
    max_tokens: int,
    attempts: int = 3,
) -> dict:
    record = {
        "run_id": unit_id,
        "model_id": model_id,
        "model_label": cfg["label"],
        "vendor": cfg["vendor"],
        "prompt_id": prompt_id,
        "rep": rep,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "max_tokens": max_tokens,
        "temperature": cfg["temperature"],
    }
    last_error = ""
    request_attempts = 0
    for attempt in range(1, attempts + 1):
        request_attempts = attempt
        temperature = cfg["temperature"]
        try:
            out = call_chat(
                cfg["base"],
                cfg["key"],
                cfg["model"],
                prompt_text,
                temperature,
                max_tokens,
            )
            record.update(out)
            record["attempts"] = request_attempts
            record["ok"] = bool(out["content"].strip())
            if not record["ok"]:
                record["error"] = "empty content"
            return record
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            last_error = f"HTTP {exc.code}: {detail}"
            if exc.code == 400 and "temperature" in detail.lower() and temperature is not None:
                cfg = dict(cfg)
                cfg["temperature"] = None
                record["temperature"] = None
                record["note"] = "temperature not supported; retried without it"
                continue
            if not should_retry(exc.code):
                break
        except Exception as exc:  # noqa: BLE001
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(min(2 ** attempt + random.random(), 20))
    record.update(
        {
            "ok": False,
            "attempts": request_attempts,
            "error": last_error,
            "content": "",
            "finish_reason": None,
            "usage": {},
            "latency_s": None,
        }
    )
    return record


def read_done(path: Path) -> set[tuple[str, str, int]]:
    done: set[tuple[str, str, int]] = set()
    if not path.exists():
        return done
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        if r.get("ok"):
            done.add((str(r.get("model_id")), str(r.get("prompt_id")), int(r.get("rep", 0))))
    return done


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="")
    ap.add_argument("--prompts", default="p1,p2,p3")
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--max-tokens", type=int, default=32768)
    ap.add_argument("--out", default="results/outputs.jsonl")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    catalog = model_catalog()
    model_ids = [m.strip() for m in args.models.split(",") if m.strip()] or list(catalog)
    prompt_ids = [p.strip() for p in args.prompts.split(",") if p.strip()]

    units = []
    for mid in model_ids:
        if mid not in catalog:
            print(f"unknown model: {mid}", file=sys.stderr)
            return 2
        for pid in prompt_ids:
            for rep in range(1, args.reps + 1):
                units.append((mid, pid, rep))

    if args.dry_run:
        print(f"models={model_ids}")
        print(f"prompts={prompt_ids}")
        print(f"units={len(units)}")
        for u in units:
            print(f"  {u[0]:26s} {u[1]} rep{u[2]}")
        return 0

    missing = [m for m in model_ids if not (catalog[m]["base"] and catalog[m]["key"] and catalog[m]["model"])]
    if missing:
        print(f"missing config for: {missing}", file=sys.stderr)
        return 2

    RESULTS.mkdir(exist_ok=True)
    out_path = HERE / args.out if not Path(args.out).is_absolute() else Path(args.out)
    out_path.parent.mkdir(exist_ok=True)
    done = set() if args.force else read_done(out_path)
    print(f"units={len(units)} already_done={len(done)} out={out_path}", flush=True)

    ok_count = 0
    fail_count = 0
    for idx, (mid, pid, rep) in enumerate(units, 1):
        if (mid, pid, rep) in done:
            print(f"[{idx}/{len(units)}] skip {mid} {pid} rep{rep}", flush=True)
            ok_count += 1
            continue
        unit_id = f"{mid}__{pid}__r{rep}"
        prompt_text = load_prompt(pid)
        print(f"[{idx}/{len(units)}] {unit_id} ...", end=" ", flush=True)
        record = run_unit(unit_id, mid, catalog[mid], pid, prompt_text, rep, args.max_tokens)
        record["run_index"] = idx
        with out_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        if record["ok"]:
            ok_count += 1
            chars = len(record["content"])
            usage = record.get("usage", {})
            print(
                f"ok {record['latency_s']}s {chars} chars "
                f"completion={usage.get('completion_tokens')} finish={record['finish_reason']}",
                flush=True,
            )
        else:
            fail_count += 1
            print(f"FAIL {record.get('error', '')[:160]}", flush=True)

    print(f"done ok={ok_count} fail={fail_count} total={len(units)}", flush=True)
    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
