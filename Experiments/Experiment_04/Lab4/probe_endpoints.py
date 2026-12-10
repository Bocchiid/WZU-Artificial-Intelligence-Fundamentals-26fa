"""Probe which OpenAI-compatible endpoints are reachable.

Reads Lab4/.env, sends a minimal chat request to each configured provider.
Never prints API keys. Run before the full matrix; keep only ok=true models.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def load_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip()
    return env


def chat(base: str, key: str, model: str, prompt: str = "只回复 OK", timeout: int = 60,
         temperature: float | None = 0) -> dict:
    url = base.rstrip("/") + "/chat/completions"
    body: dict = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 256,
    }
    if temperature is not None:
        body["temperature"] = temperature
    req = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        dt = time.perf_counter() - t0
        text = payload["choices"][0]["message"].get("content", "")
        usage = payload.get("usage", {})
        return {"ok": True, "latency_s": round(dt, 2), "reply": text[:60], "usage": usage}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        return {"ok": False, "status": e.code, "error": detail}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def main() -> int:
    env = load_env(HERE / ".env")
    ark_base = env.get("ARK_BASE", "")
    ark_key = env.get("ARK_API_KEY", "")
    targets = [
        ("DeepSeek-V4-Pro", env.get("DEEPSEEK_BASE", ""), env.get("DEEPSEEK_API_KEY", ""), "deepseek-v4-pro", 0),
        ("DeepSeek-Flash", env.get("DEEPSEEK_BASE", ""), env.get("DEEPSEEK_API_KEY", ""), "deepseek-flash", 0),
        ("GLM-5.4", ark_base, ark_key, env.get("ARK_MODEL_GLM", ""), 0),
        ("Kimi-K3.1-Pro", ark_base, ark_key, env.get("ARK_MODEL_KIMI", ""), None),
        ("Doubao-Seed-2.0-lite", ark_base, ark_key, env.get("ARK_MODEL_DOUBAO", ""), 0),
    ]

    results = {}
    print("PCB defect-detection lab: endpoint probe")
    print("-" * 58)
    for label, base, key, model, temperature in targets:
        if not (base and key and model):
            results[label] = {"ok": False, "error": "missing config"}
            print(f"{label:32s} SKIP (missing config)")
            continue
        r = chat(base, key, model, temperature=temperature)
        results[label] = r
        if r["ok"]:
            print(f"{label:30s} OK   {r['latency_s']:5.2f}s  reasoning_tokens="
                  f"{(r['usage'].get('completion_tokens_details') or {}).get('reasoning_tokens', 0)}")
        else:
            print(f"{label:32s} FAIL {r.get('status', '')} {r.get('error', '')[:150]}")
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "endpoint_probe.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    ok = sum(1 for r in results.values() if r.get("ok"))
    print("-" * 58)
    print(f"probe summary: {ok}/{len(results)} endpoints reachable")
    return 0


if __name__ == "__main__":
    sys.exit(main())
