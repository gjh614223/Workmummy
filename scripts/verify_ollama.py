#!/usr/bin/env python3
"""Verify Ollama's OpenAI-compatible endpoint and a minimal inference.

Usage:
    python verify_ollama.py --model qwen3:8b
    python verify_ollama.py --model qwen3:8b --base http://127.0.0.1:11434 --json
"""

from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from typing import Any

DEFAULT_BASE = "http://127.0.0.1:11434"

# 本地 Ollama 服务必须直连。
# 环境变量里的 HTTP_PROXY / HTTPS_PROXY 若没有配套的 NO_PROXY，会把
# 127.0.0.1 的请求也代理出去，结果是「服务明明在跑却报不可达」。
# 这里显式使用空 ProxyHandler，强制不走任何代理。
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _open(req, timeout: int):
    return _LOCAL_OPENER.open(req, timeout=timeout)


def _get(url: str, timeout: int) -> tuple[int, str]:
    try:
        with _open(url, timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError) as exc:
        return 0, str(exc)


def _chat_completion(base: str, model: str, timeout: int) -> tuple[int, str]:
    payload = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": "Reply with the single word: OK"}],
        "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/v1/chat/completions",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with _open(req, timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, OSError) as exc:
        text = str(exc)
        # A large model that is not resident yet needs time to load into memory.
        # That is a load delay, not an unreachable service.
        if isinstance(exc, TimeoutError) or "timed out" in text.lower():
            return 0, "timed out while waiting for the model to load"
        return 0, text


def verify(base: str, model: str, timeout: int = 60) -> dict[str, Any]:
    result: dict[str, Any] = {"base": base, "model": model, "checks": []}

    status, body = _get(f"{base}/v1/models", 10)
    if status == 200:
        try:
            names = [item.get("id") for item in json.loads(body).get("data", [])]
        except (ValueError, AttributeError):
            names = []
        result["checks"].append({
            "name": "OpenAI-compatible /v1/models",
            "ok": True,
            "detail": f"models: {names}",
        })
        result["model_listed"] = model in names if names else None
        if names and model not in names:
            # Ollama resolves an implicit ':latest' tag, so 'my-model' and
            # 'my-model:latest' address the same model. Compare base names
            # before reporting a mismatch.
            model_base = model.split(":")[0]
            implicit = [n for n in names if n.split(":")[0] == model_base]
            if implicit:
                result["model_listed"] = True
                result["checks"].append({
                    "name": "model name match",
                    "ok": True,
                    "detail": (f"'{model}' resolves to '{implicit[0]}' via the implicit "
                               f"':latest' tag"),
                })
            else:
                result["checks"].append({
                    "name": "model name match",
                    "ok": False,
                    "detail": (f"'{model}' not in list; model names must match the "
                               f"'ollama list' tag exactly"),
                })
    else:
        result["checks"].append({
            "name": "OpenAI-compatible /v1/models",
            "ok": False,
            "detail": f"HTTP {status}: {body[:300]}",
        })

    status, body = _chat_completion(base, model, timeout)
    if status == 200:
        try:
            content = json.loads(body)["choices"][0]["message"]["content"]
            detail = f"reply: {content[:120]!r}"
        except (ValueError, KeyError, IndexError, TypeError):
            detail = body[:200]
        result["checks"].append({"name": "chat completion", "ok": True, "detail": detail})
    else:
        detail = f"HTTP {status}: {body[:300]}"
        # Distinguish a dead service from a model-quality failure.
        if "token repeat limit" in body.lower():
            detail += (" | DIAGNOSIS: model推理触发重复限制，多为极小模型(<=1B)的"
                       "质量问题，非部署故障。请改用更大模型(如 4B+)或换提示词重试。")
            result["failure_type"] = "model_quality"
        elif status == 0:
            if "timed out" in body.lower():
                detail += (" | DIAGNOSIS: 等待模型加载超时。模型首次装载大显存权重时"
                           "会耗时较久，并非服务不可达。请增大 --timeout（如 180），"
                           "或先运行 ollama run <模型> 预热后再验证。")
                result["failure_type"] = "load_timeout"
            else:
                detail += " | DIAGNOSIS: 无法连接服务，检查 Ollama 是否运行。"
                result["failure_type"] = "service_unreachable"
        else:
            result["failure_type"] = "http_error"
        result["checks"].append({
            "name": "chat completion",
            "ok": False,
            "detail": detail,
        })

    result["all_ok"] = all(check["ok"] for check in result["checks"])
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Ollama OpenAI-compatible API.")
    parser.add_argument("--model", required=True, help="model tag, e.g. qwen3:8b")
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    result = verify(args.base, args.model, args.timeout)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"=== Ollama 连通性验证：{args.base} / {args.model} ===")
        for check in result["checks"]:
            flag = "通过" if check["ok"] else "失败"
            print(f"[{flag}] {check['name']}：{check['detail']}")
        print()
        print("显存占用判读：运行 ollama ps")
        print("  100% GPU  = 全部装入显存，速度最快")
        print("  100% CPU  = 全部在系统内存，速度慢一个量级")
        print("  混合比例  = 部分层卸载到内存")
    return 0 if result["all_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
