#!/usr/bin/env python3
"""Recommend free, locally runnable models based on detected hardware.

The model table is intentionally conservative: figures are approximate
Q4_K_M footprints at 8k context, cross-checked against public 2026 guides.
They are estimates, not guarantees. Always tell the user the figures are
estimates and verify with `ollama ps` after loading.

Usage:
    python recommend_model.py --hardware hardware.json
    python recommend_model.py --hardware hardware.json --use coding --json
    python recommend_model.py --ram-gb 16 --vram-gb 8 --use chinese
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

# (tag, params, min_effective_gb, license, strengths, note)
# min_effective_gb = conservative memory budget for Q4 at ~8k context.
MODELS: list[dict[str, Any]] = [
    {"tag": "qwen3:0.6b", "params": "0.6B", "min_gb": 1.0, "license": "Apache 2.0",
     "strengths": ["extreme-light", "chinese"], "note": "极轻量，速度优先，能力有限"},
    {"tag": "qwen3:1.7b", "params": "1.7B", "min_gb": 2.0, "license": "Apache 2.0",
     "strengths": ["extreme-light", "chinese"], "note": "低配机器可用"},
    {"tag": "gemma3:1b", "params": "1B", "min_gb": 1.5, "license": "Gemma Terms of Use",
     "strengths": ["extreme-light"], "note": "Gemma 1-3 为自定义条款，商用前须核对"},
    {"tag": "llama3.2:3b", "params": "3B", "min_gb": 3.5, "license": "Llama Community License",
     "strengths": ["general", "tool-calling"], "note": "非 OSI 标准许可，有规模与使用政策限制"},
    {"tag": "qwen3:4b", "params": "4B", "min_gb": 4.0, "license": "Apache 2.0",
     "strengths": ["chinese", "general", "tool-calling"], "note": "中文与工具调用均衡"},
    {"tag": "qwen3:8b", "params": "8B", "min_gb": 7.0, "license": "Apache 2.0",
     "strengths": ["chinese", "general", "reasoning", "tool-calling"],
     "note": "甜点区：中文/推理/工具调用均衡，社区常用"},
    {"tag": "llama3.1:8b", "params": "8B", "min_gb": 6.2, "license": "Llama Community License",
     "strengths": ["general", "code", "tool-calling"], "note": "英文与工具调用生态成熟"},
    {"tag": "deepseek-r1:8b", "params": "8B", "min_gb": 6.0, "license": "MIT",
     "strengths": ["reasoning", "code"], "note": "蒸馏版，推理见长"},
    {"tag": "gemma3:12b", "params": "12B", "min_gb": 10.0, "license": "Gemma Terms of Use",
     "strengths": ["vision", "general"], "note": "支持图像输入；自定义条款须核对"},
    {"tag": "qwen3:14b", "params": "14B", "min_gb": 11.0, "license": "Apache 2.0",
     "strengths": ["chinese", "reasoning", "code"], "note": "更强的中文与推理"},
    {"tag": "deepseek-r1:14b", "params": "14B", "min_gb": 11.0, "license": "MIT",
     "strengths": ["reasoning", "code"], "note": "推理与代码能力强"},
    {"tag": "qwen2.5-coder:14b", "params": "14B", "min_gb": 10.0, "license": "Apache 2.0",
     "strengths": ["code"], "note": "代码专用"},
    {"tag": "gpt-oss:20b", "params": "20B MoE", "min_gb": 12.0, "license": "Apache 2.0",
     "strengths": ["general", "reasoning", "tool-calling"], "note": "MoE 架构，激活参数较少"},
    {"tag": "gemma3:27b", "params": "27B", "min_gb": 19.0, "license": "Gemma Terms of Use",
     "strengths": ["vision", "general"], "note": "强指令跟随；自定义条款须核对"},
    {"tag": "qwen3:32b", "params": "32B", "min_gb": 22.0, "license": "Apache 2.0",
     "strengths": ["chinese", "reasoning", "code"], "note": "高端配置，接近云端中等模型体验"},
    {"tag": "llama3.3:70b", "params": "70B", "min_gb": 45.0, "license": "Llama Community License",
     "strengths": ["general", "reasoning"], "note": "需 48GB 级显存或多卡"},
    {"tag": "deepseek-r1:70b", "params": "70B", "min_gb": 45.0, "license": "MIT",
     "strengths": ["reasoning"], "note": "需 48GB 级显存或多卡"},
]

USE_ALIASES = {
    "general": "general", "通用": "general", "default": "general",
    "chinese": "chinese", "中文": "chinese",
    "code": "code", "coding": "code", "代码": "code",
    "reasoning": "reasoning", "推理": "reasoning", "math": "reasoning",
    "vision": "vision", "多模态": "vision", "识图": "vision", "image": "vision",
    "tool-calling": "tool-calling", "工具": "tool-calling", "agent": "tool-calling",
    "extreme-light": "extreme-light", "轻量": "extreme-light", "low": "extreme-light",
}


def budgets(data: dict[str, Any]) -> dict[str, Any]:
    """Return two budgets.

    fast_gb  : memory available entirely in VRAM (full GPU inference, fastest).
    total_gb : VRAM + system RAM available via layer offload (slower but usable).

    Ollama can offload model layers to system RAM when VRAM is insufficient.
    Ignore that and the recommendation is needlessly conservative on machines
    with small VRAM but ample RAM. Both figures are conservative estimates.
    """
    ram = data.get("ram_gb")
    vram = data.get("max_reported_vram_gb")
    apple = bool(data.get("apple_silicon_unified_memory"))

    if apple and ram:
        usable = round(ram * 0.65, 1)
        return {
            "fast_gb": usable,
            "total_gb": usable,
            "fast_basis": f"Apple 统一内存 {ram} GB × 0.65（估计）",
            "total_basis": "统一内存架构，GPU 与 CPU 共用同一内存池",
            "mode": "Apple 统一内存",
        }
    if vram and vram > 0:
        fast = round(vram * 0.85, 1)
        # Reserve part of system RAM for OS and runtime; only a fraction
        # realistically contributes to offloaded layers.
        usable_ram = round(ram * 0.6, 1) if ram else 0.0
        total = round(fast + usable_ram, 1) if usable_ram else fast
        return {
            "fast_gb": fast,
            "total_gb": total,
            "fast_basis": f"独显显存 {vram} GB × 0.85 余量（全 GPU，最快）",
            "total_basis": (
                f"显存 {vram} GB + 系统内存 {ram} GB × 0.6（层卸载到内存，速度较慢）"
                if ram else f"仅显存 {vram} GB，系统内存未知"
            ),
            "mode": "GPU + 系统内存混合" if usable_ram else "仅 GPU",
        }
    if ram:
        usable = round(ram * 0.5, 1)
        return {
            "fast_gb": 0.0,
            "total_gb": usable,
            "fast_basis": "无独显，无法全 GPU 推理",
            "total_basis": f"系统内存 {ram} GB × 0.5 用于 CPU 推理（慢）",
            "mode": "纯 CPU（慢）",
        }
    return {
        "fast_gb": None,
        "total_gb": None,
        "fast_basis": "内存/显存均未知",
        "total_basis": "内存/显存均未知",
        "mode": "未知",
    }


def score(model: dict[str, Any], use: str) -> int:
    points = 0
    if use in model["strengths"]:
        points += 10
    if use in ("general", "chinese") and "tool-calling" in model["strengths"]:
        points += 3  # WorkBuddy Agent needs tool calling
    if model["tag"] == "qwen3:8b":
        points += 2  # balanced default
    return points


def _pick_entry(m: dict[str, Any], fast_gb: float) -> dict[str, Any]:
    """Build a recommendation entry, annotating speed tier."""
    if fast_gb and m["min_gb"] <= fast_gb:
        tier = "全显存 / 最快"
    elif fast_gb and m["min_gb"] <= (fast_gb * 1.7):
        tier = "部分卸载到内存 / 速度中等"
    else:
        tier = "主要走系统内存 / 较慢"
    return {
        "tag": m["tag"],
        "params": m["params"],
        "estimated_min_gb": m["min_gb"],
        "license": m["license"],
        "strengths": m["strengths"],
        "note": m["note"],
        "speed_tier": tier,
        "pull_command": f"ollama pull {m['tag']}",
    }


def recommend(data: dict[str, Any], use: str = "general", top: int = 3) -> dict[str, Any]:
    b = budgets(data)
    total = b["total_gb"]
    if total is None:
        return {
            "error": "无法读取内存或显存",
            "basis": b["total_basis"],
            "advice": "请运行 detect_hardware.py --json 并检查探测结果，或手工提供 --ram-gb/--vram-gb。",
        }

    fits = [m for m in MODELS if m["min_gb"] <= total]
    if not fits:
        smallest = min(MODELS, key=lambda m: m["min_gb"])
        return {
            "error": "可用内存不足，无法运行表中的任何模型",
            "basis": b["total_basis"],
            "smallest_option": smallest,
            "advice": "考虑增加内存，或使用更小量化（如 q4_0 / q3）并接受质量下降。",
        }

    fits.sort(key=lambda m: (score(m, use), m["min_gb"]), reverse=True)
    picks = fits[:top]
    fast = b["fast_gb"] or 0.0
    fast_fits = [m for m in fits if m["min_gb"] <= fast] if fast else []
    return {
        "basis": b["total_basis"],
        "fast_basis": b["fast_basis"],
        "mode": b["mode"],
        "estimated_total_gb": total,
        "estimated_fast_gb": fast,
        "use_case": use,
        "picks": [_pick_entry(m, fast) for m in picks],
        "fast_options": [m["tag"] for m in sorted(fast_fits, key=lambda x: x["min_gb"], reverse=True)],
        "caveats": [
            "显存/内存需求为 Q4 量化、8k 上下文下的估计值，非精确保证；实际以 ollama ps 为准。",
            "显存不足时 Ollama 会把部分层卸载到系统内存，能跑更大模型但速度显著下降；请按速度档位权衡。",
            "上下文变长会显著增加显存占用；可设置 OLLAMA_CONTEXT_LENGTH 控制。",
            "模型许可证各不相同：Apache 2.0/MIT 为标准开源许可；Llama 社区许可与 Gemma 条款含额外限制。",
            "下载前请确认磁盘空间并征得用户同意。",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Recommend local models by hardware.")
    parser.add_argument("--hardware", help="path to hardware.json from detect_hardware.py")
    parser.add_argument("--ram-gb", type=float)
    parser.add_argument("--vram-gb", type=float)
    parser.add_argument("--apple-unified", action="store_true")
    parser.add_argument("--use", default="general", help="use case: general/chinese/code/reasoning/vision/轻量 etc.")
    parser.add_argument("--top", type=int, default=3)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    use = USE_ALIASES.get(args.use.lower(), args.use)
    if args.hardware:
        with open(args.hardware, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    else:
        data = {
            "ram_gb": args.ram_gb,
            "max_reported_vram_gb": args.vram_gb,
            "apple_silicon_unified_memory": args.apple_unified,
        }

    result = recommend(data, use, args.top)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if "error" in result:
        print(f"[无法推荐] {result['error']}")
        print(f"依据：{result['basis']}")
        print(f"建议：{result.get('advice', '')}")
        if "smallest_option" in result:
            m = result["smallest_option"]
            print(f"最小可试：{m['tag']}（约需 {m['min_gb']} GB，{m['license']}）")
        return 1

    print(f"=== 本地模型推荐（用途：{use}）===")
    print(f"总可用预算：约 {result['estimated_total_gb']} GB  [{result['mode']}]")
    print(f"  依据：{result['basis']}")
    if result.get("estimated_fast_gb"):
        print(f"纯显存预算：约 {result['estimated_fast_gb']} GB（全 GPU，最快）")
        print(f"  依据：{result['fast_basis']}")
        if result.get("fast_options"):
            print(f"  可全速运行：{', '.join(result['fast_options'])}")
    print()
    for i, pick in enumerate(result["picks"], 1):
        print(f"{i}. {pick['tag']}  ({pick['params']})")
        print(f"   许可证：{pick['license']}")
        print(f"   预计最低内存/显存：约 {pick['estimated_min_gb']} GB")
        print(f"   速度档位：{pick['speed_tier']}")
        print(f"   适用：{', '.join(pick['strengths'])}")
        print(f"   说明：{pick['note']}")
        print(f"   拉取：{pick['pull_command']}")
        print()
    print("注意：")
    for caveat in result["caveats"]:
        print(f"  - {caveat}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
