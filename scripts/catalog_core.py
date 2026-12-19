#!/usr/bin/env python3
"""官方热门模型目录、分页筛选、下载与「导入到第三方应用」的实现。

数据源规则（只用官方公开渠道，缺字段就写「官方未公开」，绝不推断）：
  1. https://ollama.com/library                       —— 家族列表、描述、能力/
     参数标签、Pulls、Tags、更新时间（含 title 里的精确 UTC 时间）。
  2. https://ollama.com/library/<family>              —— 每个 tag 的官方体积、
     context window、输入模态（Text/Vision/...）；这是唯一公开 context 的地方。
  3. https://ollama.com/api/tags                      —— 官方公开 JSON，
     capabilities[] / size / details.family / parameter_size / quantization_level。
  4. 本地 ollama list / api/show                      —— 已安装状态与已加载 context。

「视频剪辑能力」：Ollama 官方标签体系没有该字段。本模块不会推断或编造，
统一显示「官方未公开」；若官方标签为 vision，仅说明「视觉理解」，并明确
标注它不是视频剪辑能力。

「综合能力评分」：官方不发布打分。本模块只展示可核验的客观指标
（Pulls、更新时间、参数规模、官方能力标签），不合成任何评分。

导入目标事实边界：
  * WorkBuddy —— 本机确有 ~/.workbuddy/models.json（数组，字段：
    id/name/vendor/url/supportsToolCall/supportsImages/supportsReasoning/
    useCustomProtocol/maxInputTokens/maxOutputTokens），可安全追加，写前备份。
  * 豆包桌面端 —— 公开渠道未见「导入本地模型 / 自定义 OpenAI 端点」接口；
    本模块如实标注「官方未开放自动导入」，不写入任何文件、不伪造成功。
    用户可自行到豆包侧确认；如后续官方开放，可在 importers 中扩展。
"""
from __future__ import annotations

import json
import math
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import manage_models  # noqa: E402
import paths  # noqa: E402
import recommend_model  # noqa: E402

LIBRARY = "https://ollama.com/library"
OFFICIAL_TAGS_API = "https://ollama.com/api/tags"
UNPUBLISHED = "官方未公开"

MODEL_FILE = Path.home() / ".workbuddy" / "workmummy" / "catalog-models.json"
DETAIL_CACHE = MODEL_FILE.with_name("catalog-details.json")
IMPORT_FILE = MODEL_FILE.with_name("catalog-imports.json")
WORKBUDDY_MODELS = Path.home() / ".workbuddy" / "models.json"

TTL_LIST_S = 24 * 3600
TTL_DETAIL_S = 7 * 24 * 3600

# 官方 library 的能力/类型标签（逐字来自官方页面，不翻译、不扩展）。
KNOWN_TAGS = {
    "tools", "vision", "thinking", "embedding", "audio", "cloud", "decision",
    "completion",
}
PARAM_TAG_RE = re.compile(r"^(\d+(?:\.\d+)?)(b|m|t)$", re.IGNORECASE)

# 官方原始标签 → 展示语义（仍保留原文；这里只做mapping，不新增能力）。
CAPABILITY_LABELS = {
    "tools": "工具调用（官方标签 tools）",
    "vision": "视觉理解（官方标签 vision，非视频剪辑）",
    "thinking": "推理/思考（官方标签 thinking）",
    "embedding": "向量嵌入（官方标签 embedding）",
    "audio": "音频（官方标签 audio）",
    "cloud": "云端（官方标签 cloud）",
    "decision": "决策/分类（官方标签 decision）",
    "completion": "文本补全（官方标签 completion）",
}

SORTS = {
    "pulls": "官方 Pulls 数",
    "updated": "官方更新时间",
    "name": "模型名",
    "size": "官方版本体积",
    "context": "官方 context window",
    "params": "参数规模",
}

# 最低内存/显存是工程估算，不是 Ollama 官方发布的逐模型硬件门槛。
# 口径：Q4_K_M 量化、约 8k 上下文；优先取项目内已核对的 Q4 估算表，
# 表中没有的家族按参数规模分段折算。Ollama 官方只公开版本体积、context、
# 输入模态；实际占用受上下文、并发与卸载比例影响，以 `ollama ps` 为准。
ESTIMATE_NOTE = (
    "最低配置为 Q4_K_M、约 8K 上下文下的工程估算，非官方发布；"
    "显存不足时 Ollama 可卸载层到系统内存，实际占用以 ollama ps 为准。"
)

_PARAM_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([btm])", re.IGNORECASE)

# 分段系数来自 scripts/recommend_model.py 的保守 Q4 内存表：
# 0.6B→1GB、4B→4GB、8B→7GB、14B→11GB、32B→22GB、70B→45GB。
PARAM_FACTORS = ((1.0, 1.5), (4.0, 1.1), (8.0, 0.85), (16.0, 0.78))

IMPORT_TARGETS = {
    "workbuddy": {
        "name": "WorkBuddy",
        "supported": True,
        "detail": f"写入本机模型库 {WORKBUDDY_MODELS}（写前备份、按 id 去重）",
    },
    "doubao": {
        "name": "豆包（桌面端）",
        "supported": False,
        "detail": "官方公开渠道未提供本地模型导入/自定义 OpenAI 端点接口；"
                  "不自动写入，标记为「官方未开放」，不伪造导入成功",
    },
}


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

def _read_json(path: Path, fallback: Any) -> Any:
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        pass
    return fallback


def _write_json(path: Path, value: Any) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return True
    except OSError:
        return False


def _fresh(path: Path, ttl: int) -> bool:
    try:
        return path.exists() and (time.time() - path.stat().st_mtime) < ttl
    except OSError:
        return False


def _html_text(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    text = (text.replace("&nbsp;", " ").replace("&amp;", "&")
                .replace("&lt;", "<").replace("&gt;", ">"))
    return re.sub(r"\s+", " ", text).strip()


def _parse_pulls(value: str) -> int | None:
    match = re.fullmatch(r"([\d.]+)\s*([KMB]?)", value.strip(), re.IGNORECASE)
    if not match:
        return None
    factor = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[match.group(2).upper()]
    return int(float(match.group(1)) * factor)


def _parse_context(value: str) -> int | None:
    """解析官方详情页的 context 文本（如 40K / 256K / 1M）。"""
    match = re.search(r"([\d.]+)\s*([KMB])", value.strip(), re.IGNORECASE)
    if not match:
        return None
    factor = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[match.group(2).upper()]
    return int(float(match.group(1)) * factor)


def _size_gb(text: str) -> float | None:
    match = re.search(r"([\d.]+)\s*(GB|MB|TB)", text, re.IGNORECASE)
    if not match:
        return None
    factor = {"GB": 1.0, "MB": 1 / 1024, "TB": 1024.0}[match.group(2).upper()]
    return round(float(match.group(1)) * factor, 3)


def _http_json(url: str, timeout: int = 25) -> tuple[bool, Any, str]:
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "Workmummy-Catalog/1.0",
                          "Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return True, json.loads(response.read().decode("utf-8", "replace")), ""
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return False, None, str(exc)


def _http_html(url: str, timeout: int = 25) -> tuple[bool, str, str]:
    try:
        status, body = manage_models.http_get(url, timeout=timeout)
        if status != 200:
            return False, "", f"HTTP {status}"
        return True, body.decode("utf-8", "replace"), ""
    except (OSError, ValueError) as exc:
        return False, "", str(exc)


# ---------------------------------------------------------------------------
# 一、官方目录抓取与字段结构
# ---------------------------------------------------------------------------

def parse_library_html(html: str) -> list[dict[str, Any]]:
    """从官方 library 页解析每个模型家族的公开字段。纯函数、可单测。"""
    items: list[dict[str, Any]] = []
    marker = '<li  class="flex items-baseline border-b border-neutral-200 py-6">'
    for block in html.split(marker)[1:]:
        href = re.search(r'<a href="/library/([a-z0-9][a-z0-9._\-]*)"', block)
        if not href:
            continue
        family = href.group(1)
        name_m = re.search(r'<span class="group-hover:underline truncate">([^<]+)</span>', block)
        desc_m = re.search(r'<p class="max-w-lg break-words text-neutral-800 text-md">(.*?)</p>',
                           block, re.DOTALL)
        tags = re.findall(
            r'<span\s+class="inline-flex items-center rounded-md [^"]*">(.*?)</span>',
            block, re.DOTALL)
        clean_tags = [_html_text(t) for t in tags]
        clean_tags = [t for t in clean_tags if t]
        pulls_m = re.search(r'<span\s*>([\d.]+[KMB]?)</span>\s*'
                            r'<span class="hidden sm:flex">&nbsp;Pulls</span>', block)
        tags_count_m = re.search(r'<span\s*>(\d+)</span>\s*'
                                 r'<span class="hidden sm:flex">&nbsp;Tags</span>', block)
        updated_rel = re.search(
            r'<span class="hidden sm:flex">Updated&nbsp;</span>\s*'
            r'<span\s*>(.*?)</span>', block, re.DOTALL)
        updated_abs = re.search(
            r'<span class="flex items-center" title="([^"]+ UTC)">', block)
        capabilities = [t for t in clean_tags if t.lower() in KNOWN_TAGS]
        params = [t for t in clean_tags if PARAM_TAG_RE.fullmatch(t)]
        items.append({
            "family": family,
            "name": name_m.group(1).strip() if name_m else family,
            "description": _html_text(desc_m.group(1)) if desc_m else UNPUBLISHED,
            "official_tags": clean_tags,
            "capabilities": capabilities,
            "capability_labels": [CAPABILITY_LABELS.get(c, c) for c in capabilities],
            "parameter_tags": params,
            "pulls_text": pulls_m.group(1) if pulls_m else UNPUBLISHED,
            "pulls": _parse_pulls(pulls_m.group(1)) if pulls_m else None,
            "tags_count": int(tags_count_m.group(1)) if tags_count_m else None,
            "updated_text": _html_text(updated_rel.group(1)) if updated_rel else UNPUBLISHED,
            "updated_utc": updated_abs.group(1) if updated_abs else UNPUBLISHED,
            "video_editing": UNPUBLISHED,  # 官方无此字段，禁止推断
            "composite_score": UNPUBLISHED,  # 官方不发布评分，禁止合成
            "source_url": f"{LIBRARY}/{family}",
            "source_list_url": LIBRARY,
        })
    return items


def load_catalog(refresh: bool = False, timeout: int = 30) -> dict[str, Any]:
    """返回官方热门模型目录（24h 本地缓存，失败时降级到缓存）。"""
    cached = _read_json(MODEL_FILE, {})
    if not refresh and _fresh(MODEL_FILE, TTL_LIST_S) and cached.get("items"):
        return {**cached, "from_cache": True}
    ok, html, error = _http_html(LIBRARY, timeout=timeout)
    if not ok:
        if cached.get("items"):
            return {**cached, "from_cache": True,
                    "notice": f"官方站点暂不可用，显示缓存：{error}"}
        return {"items": [], "error": error, "from_cache": False}
    items = parse_library_html(html)
    if not items:
        if cached.get("items"):
            return {**cached, "from_cache": True, "notice": "官方页结构变化，显示缓存"}
        return {"items": [], "error": "官方页未解析出模型", "from_cache": False}

    # 官方公开 JSON：补 capabilities / size / details，仅用官方字段。
    api_ok, api_data, api_error = _http_json(OFFICIAL_TAGS_API, timeout=timeout)
    api_by_family: dict[str, dict[str, Any]] = {}
    if api_ok and isinstance(api_data, dict):
        for model in api_data.get("models", []):
            name = str(model.get("model") or model.get("name") or "")
            family = name.split(":", 1)[0]
            if family not in api_by_family:
                api_by_family[family] = model
    for item in items:
        extra = api_by_family.get(item["family"], {})
        details = extra.get("details") if isinstance(extra, dict) else {}
        item["official_api"] = {
            "capabilities": list(extra.get("capabilities") or []) if extra else [],
            "size_bytes": extra.get("size") if extra else None,
            "family": details.get("family") if isinstance(details, dict) else None,
            "parameter_size": details.get("parameter_size") if isinstance(details, dict) else None,
            "quantization": details.get("quantization_level") if isinstance(details, dict) else None,
            "modified_at": extra.get("modified_at") if extra else None,
            "source_url": OFFICIAL_TAGS_API,
        }
        if not item["capabilities"] and item["official_api"]["capabilities"]:
            item["capabilities"] = list(item["official_api"]["capabilities"])
            item["capability_labels"] = [
                CAPABILITY_LABELS.get(c, c) for c in item["capabilities"]]
    payload = {
        "items": items,
        "fetched_at": time.time(),
        "source_urls": [LIBRARY, OFFICIAL_TAGS_API],
        "from_cache": False,
    }
    if not api_ok:
        payload["notice"] = f"官方 tags API 暂不可用（{api_error}），能力标签仅来自 library 页"
    _write_json(MODEL_FILE, payload)
    return payload


def load_details(family: str, refresh: bool = False, timeout: int = 25) -> dict[str, Any]:
    """加载某家族详情：官方 tag 表里的体积、context、输入模态。"""
    all_details = _read_json(DETAIL_CACHE, {})
    entry = all_details.get(family)
    if not refresh and isinstance(entry, dict) and _fresh(DETAIL_CACHE, TTL_DETAIL_S):
        return entry
    url = f"{LIBRARY}/{family}"
    ok, html, error = _http_html(url, timeout=timeout)
    if not ok:
        return entry or {"family": family, "error": error, "versions": [],
                         "source_url": url}
    versions: list[dict[str, Any]] = []
    for block in re.split(r'<a href="/library/' + re.escape(family) + r':', html)[1:]:
        tag_m = re.match(r'([^"]+)"', block)
        if not tag_m:
            continue
        tag = tag_m.group(1)
        head = block[:1200]
        size_m = re.search(r'([\d.]+)\s*(GB|MB|TB)', head)
        context_m = re.search(r'([\d.]+)\s*([KMB])\s*context window', head)
        modal_m = re.search(r'·\s*(Text|Vision|Audio|Image)[^<]*', head)
        versions.append({
            "tag": tag,
            "size_gb": _size_gb(size_m.group(0)) if size_m else None,
            "context": _parse_context(context_m.group(1) + context_m.group(2))
                       if context_m else None,
            "context_text": f"{context_m.group(1)}{context_m.group(2)}" if context_m else UNPUBLISHED,
            "input_modality": modal_m.group(1) if modal_m else UNPUBLISHED,
            "source_url": f"{url}:{tag}",
        })
    # 官方页同一 tag 常在两处出现（列表行 + 详情链接），合并保留含公开字段者。
    merged: dict[str, dict[str, Any]] = {}
    for version in versions:
        old = merged.get(version["tag"])
        if old is None or (old.get("context") is None and version.get("context") is not None):
            merged[version["tag"]] = version
    entry = {"family": family, "versions": list(merged.values()), "source_url": url,
             "fetched_at": time.time(),
             "note": "context / 体积 / 输入模态均取自官方详情页 tag 表；未出现的版本记为「官方未公开」"}
    all_details[family] = entry
    _write_json(DETAIL_CACHE, all_details)
    return entry


# ---------------------------------------------------------------------------
# 二、分页 / 多条件排序 / 筛选（纯函数）
# ---------------------------------------------------------------------------

def query_catalog(items: list[dict[str, Any]], *, keyword: str = "",
                  capabilities: list[str] | None = None,
                  min_pulls: int | None = None,
                  installed: set[str] | None = None,
                  only_installed: bool = False,
                  sort_by: str = "pulls", descending: bool = True,
                  page: int = 1, page_size: int = 20,
                  details: dict[str, dict[str, Any]] | None = None
                  ) -> dict[str, Any]:
    """按条件筛选排序并分页。纯函数，便于单测。"""
    selected = set(capabilities or [])
    rows: list[dict[str, Any]] = []
    for item in items:
        if keyword and keyword.lower() not in (
                str(item.get("name", "")) + " " + str(item.get("description", ""))).lower():
            continue
        caps = set(item.get("capabilities") or [])
        if selected and not selected.issubset(caps):
            continue
        pulls = item.get("pulls")
        if min_pulls is not None and (pulls is None or pulls < min_pulls):
            continue
        is_installed = bool(installed and item.get("family") in installed)
        if only_installed and not is_installed:
            continue
        versions = (details or {}).get(item.get("family", ""), {}).get("versions") or []
        contexts = [v.get("context") for v in versions if v.get("context")]
        sizes = [v.get("size_gb") for v in versions if v.get("size_gb")]
        rows.append({
            "family": item.get("family"),
            "name": item.get("name"),
            "description": item.get("description"),
            "capabilities": item.get("capabilities") or [],
            "capability_labels": item.get("capability_labels") or [],
            "parameter_tags": item.get("parameter_tags") or [],
            "parameter_size_api": (item.get("official_api") or {}).get("parameter_size"),
            "pulls": pulls,
            "pulls_text": item.get("pulls_text", UNPUBLISHED),
            "updated_text": item.get("updated_text", UNPUBLISHED),
            "updated_utc": item.get("updated_utc", UNPUBLISHED),
            "video_editing": item.get("video_editing", UNPUBLISHED),
            "composite_score": item.get("composite_score", UNPUBLISHED),
            "installed": is_installed,
            "context": max(contexts) if contexts else None,
            "size_gb": max(sizes) if sizes else None,
            "version_count": item.get("tags_count"),
            "source_url": item.get("source_url"),
        })

    def key(row: dict[str, Any]) -> tuple[int, Any]:
        value = row.get(sort_by)
        if value is None:
            return (0, "")
        if isinstance(value, (int, float)):
            return (1, value)
        return (1, str(value).lower())

    rows.sort(key=key, reverse=descending)
    total = len(rows)
    try:
        page = max(1, int(page))
        page_size = max(1, min(200, int(page_size)))
    except (TypeError, ValueError):
        page, page_size = 1, 20
    start = (page - 1) * page_size
    return {"rows": rows[start:start + page_size], "total": total,
            "page": page, "page_size": page_size,
            "pages": max(1, (total + page_size - 1) // page_size)}


# ---------------------------------------------------------------------------
# 二b、最低配置估算与全量本机匹配（纯函数，不联网、不探测硬件）
# ---------------------------------------------------------------------------

def _param_b(text: Any) -> float | None:
    """把官方参数标签（8b / 1.5B / 700m / 30b-a3b）换算成十亿参数。"""
    match = _PARAM_SIZE_RE.search(str(text or ""))
    if not match:
        return None
    value = float(match.group(1))
    unit = match.group(2).lower()
    if unit == "m":
        return round(value / 1000, 6)
    if unit == "t":
        return value * 1000
    return value


def _known_minimums() -> dict[tuple[str, float], float]:
    table: dict[tuple[str, float], float] = {}
    for model in recommend_model.MODELS:
        family, _sep, tag = str(model.get("tag", "")).partition(":")
        size_b = _param_b(tag)
        if family and size_b is not None and model.get("min_gb") is not None:
            table.setdefault((family, size_b), float(model["min_gb"]))
    return table


_KNOWN_MINIMUMS = _known_minimums()


def estimate_memory_gb(family: str, param_tag: str) -> tuple[float | None, str]:
    """估算单个参数版本的 Q4 内存需求；返回 (GB, 口径来源)。"""
    size_b = _param_b(param_tag)
    if size_b is None or size_b <= 0:
        return None, UNPUBLISHED
    known = _KNOWN_MINIMUMS.get((str(family), size_b))
    if known is not None:
        return known, "项目 Q4 估算表"
    factor = 0.68  # >16B
    for ceiling, value in PARAM_FACTORS:
        if size_b <= ceiling:
            factor = value
            break
    return math.ceil(size_b * factor * 2) / 2, "按参数规模推算"


def estimate_model_requirement(row: dict[str, Any]) -> dict[str, Any]:
    """按官方参数标签给出某家族的最低/最高估算配置。"""
    family = str(row.get("family") or "")
    tags = list(row.get("parameter_tags") or [])
    if not tags:
        api_size = row.get("parameter_size_api") or \
            (row.get("official_api") or {}).get("parameter_size")
        if api_size:
            tags = [str(api_size)]
    entries: list[dict[str, Any]] = []
    seen: set[float] = set()
    for tag in tags:
        size_b = _param_b(tag)
        if size_b is None or size_b in seen:
            continue
        seen.add(size_b)
        gb, source = estimate_memory_gb(family, str(tag))
        if gb is not None:
            entries.append({"tag": str(tag), "params_b": size_b,
                            "min_gb": gb, "source": source})
    entries.sort(key=lambda item: item["params_b"])
    if not entries:
        return {"family": family, "ok": False, "entries": [],
                "min_gb": None, "max_gb": None, "smallest": None,
                "largest": None, "basis": ESTIMATE_NOTE}
    return {
        "family": family, "ok": True, "entries": entries,
        "min_gb": entries[0]["min_gb"], "max_gb": entries[-1]["min_gb"],
        "smallest": entries[0], "largest": entries[-1],
        "basis": ESTIMATE_NOTE,
    }


def format_requirement(req: dict[str, Any]) -> str:
    """给表格用的紧凑展示文本。"""
    if not req.get("ok"):
        return UNPUBLISHED
    small, large = req["smallest"], req["largest"]
    if small["tag"].lower() == large["tag"].lower():
        return f"≈{small['min_gb']:g} GB（{small['tag']}）"
    return (f"≈{small['min_gb']:g}–{large['min_gb']:g} GB"
            f"（{small['tag']}–{large['tag']}）")


def match_requirement(req: dict[str, Any], budget: dict[str, Any]) -> dict[str, Any]:
    """按本机预算判断该家族可运行的最大版本；等级与现有匹配表一致。"""
    if not req.get("ok"):
        return {"level": "无法估算", "fit_tag": "", "fit_gb": None,
                "reason": "官方未公开参数规模，无法估算最低配置"}
    total = budget.get("total_gb")
    if not total:
        return {"level": "无法估算", "fit_tag": "", "fit_gb": None,
                "reason": "本机内存与显存预算未知，无法匹配"}
    fits = [entry for entry in req["entries"] if entry["min_gb"] <= total]
    if not fits:
        return {"level": "不足", "fit_tag": "", "fit_gb": None,
                "reason": (f"最小版本估算需 {req['min_gb']:g} GB，"
                           f"超过可用预算 {total} GB")}
    best = fits[-1]
    fast = budget.get("fast_gb") or 0.0
    level = "推荐" if fast and best["min_gb"] <= fast else "可用"
    speed = "全显存" if level == "推荐" else "部分卸载到内存 / CPU 推理"
    reason = (f"可跑至 {best['tag']}（估算需 {best['min_gb']:g} GB）；"
              f"可用预算 {total} GB，{speed}")
    return {"level": level, "fit_tag": best["tag"], "fit_gb": best["min_gb"],
            "reason": reason}


def match_all_models(items: list[dict[str, Any]],
                     profile: dict[str, Any]) -> dict[str, Any]:
    """一次性匹配官方目录中的全部模型家族，返回按 family 索引的结果。"""
    budget = recommend_model.budgets(profile or {})
    fits: dict[str, dict[str, Any]] = {}
    for item in items or []:
        family = str(item.get("family") or "")
        if not family:
            continue
        req = estimate_model_requirement(item)
        fits[family] = {"requirement": req,
                        "match": match_requirement(req, budget)}
    return {"fits": fits, "count": len(fits), "budget": budget,
            "basis": ESTIMATE_NOTE}


# ---------------------------------------------------------------------------
# 三、导入状态流转与异常处理
# ---------------------------------------------------------------------------

STATE_NOT_DOWNLOADED = "not_downloaded"
STATE_READY = "ready_to_import"
STATE_IMPORTING = "importing"
STATE_IMPORTED = "imported"
STATE_DUPLICATE = "duplicate"
STATE_FAILED = "failed"
STATE_UNSUPPORTED = "unsupported"
STATE_NEEDS_RESTART = "needs_restart"

STATE_LABELS = {
    STATE_NOT_DOWNLOADED: "未下载",
    STATE_READY: "可导入",
    STATE_IMPORTING: "导入中",
    STATE_IMPORTED: "已导入（需重启生效）",
    STATE_DUPLICATE: "已存在，跳过",
    STATE_FAILED: "导入失败",
    STATE_UNSUPPORTED: "官方未开放自动导入",
    STATE_NEEDS_RESTART: "已导入，待重启生效",
}


def load_imports() -> list[dict[str, Any]]:
    value = _read_json(IMPORT_FILE, [])
    return value if isinstance(value, list) else []


def save_imports(records: list[dict[str, Any]]) -> None:
    _write_json(IMPORT_FILE, records)


def _workbuddy_entry(model: str, context: int | None,
                     capabilities: list[str]) -> dict[str, Any]:
    """按 WorkBuddy 现有格式生成条目；能力映射只来自官方标签。"""
    return {
        "id": model,
        "name": model,
        "vendor": "Ollama",
        "url": "http://localhost:11434/v1/chat/completions",
        "supportsToolCall": "tools" in capabilities,
        "supportsImages": "vision" in capabilities,
        "supportsReasoning": "thinking" in capabilities,
        "useCustomProtocol": False,
        # 官方未公开 context 时保守用 Ollama FAQ 的默认 4096，不臆造更大值。
        "maxInputTokens": context or 4096,
        "maxOutputTokens": 2048,
    }


def import_to_workbuddy(model: str, *, context: int | None = None,
                        capabilities: list[str] | None = None,
                        dry_run: bool = False) -> dict[str, Any]:
    """向 WorkBuddy 模型库导入一个本地模型；幂等、写前备份、保留未知字段。"""
    caps = list(capabilities or [])
    if not model or ":" not in model:
        return {"state": STATE_FAILED, "message": "模型名需带 tag（如 qwen3:8b）"}
    if not WORKBUDDY_MODELS.exists():
        return {"state": STATE_FAILED, "message": f"未找到 WorkBuddy 模型库：{WORKBUDDY_MODELS}"}
    try:
        data = json.loads(WORKBUDDY_MODELS.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"state": STATE_FAILED, "message": f"读取模型库失败：{exc}"}
    if not isinstance(data, list):
        return {"state": STATE_FAILED, "message": "模型库格式异常：顶层不是数组"}
    if any(str(entry.get("id")) == model or str(entry.get("name")) == model
           for entry in data if isinstance(entry, dict)):
        return {"state": STATE_DUPLICATE, "message": f"{model} 已存在，未做改动"}
    entry = _workbuddy_entry(model, context, caps)
    if dry_run:
        return {"state": STATE_READY, "message": "预演通过，未写入", "entry": entry}
    backup = WORKBUDDY_MODELS.with_suffix(".json.bak")
    try:
        shutil.copy2(WORKBUDDY_MODELS, backup)
        data.append(entry)
        WORKBUDDY_MODELS.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        return {"state": STATE_FAILED, "message": f"写入失败：{exc}"}
    return {"state": STATE_IMPORTED, "message": f"已导入 {model}，重启 WorkBuddy 后生效",
            "backup": str(backup)}


def import_model(target: str, model: str, *, context: int | None = None,
                 capabilities: list[str] | None = None,
                 dry_run: bool = False) -> dict[str, Any]:
    """统一导入入口。未知目标一律失败，不静默成功。"""
    if target not in IMPORT_TARGETS:
        result = {"state": STATE_FAILED, "message": f"未知导入目标：{target}"}
    elif not IMPORT_TARGETS[target]["supported"]:
        # 「官方未开放」也必须落盘，界面才能如实标注导入状态。
        result = {"state": STATE_UNSUPPORTED,
                  "message": IMPORT_TARGETS[target]["detail"]}
    else:
        result = import_to_workbuddy(model, context=context,
                                     capabilities=capabilities, dry_run=dry_run)
    records = load_imports()
    record = {
        "target": target, "model": model, "state": result["state"],
        "message": result["message"], "updated_at": time.time(),
        "context": context,
    }
    existing = next((r for r in records
                     if r.get("target") == target and r.get("model") == model), None)
    if existing:
        existing.update(record)
    else:
        records.append(record)
    save_imports(records)
    return result


def import_status(model: str | None = None) -> list[dict[str, Any]]:
    records = load_imports()
    if model:
        return [r for r in records if r.get("model") == model]
    return records


def official_hints_for_model(model: str) -> tuple[list[str], int | None]:
    """从本地官方目录缓存读取能力标签与 context；不联网、不推断。"""
    family = str(model or "").split(":", 1)[0]
    if not family:
        return [], None
    cached = _read_json(MODEL_FILE, {}) or {}
    item = next((entry for entry in (cached.get("items") or [])
                 if isinstance(entry, dict) and entry.get("family") == family), {})
    capabilities = list(item.get("capabilities") or [])
    details = (_read_json(DETAIL_CACHE, {}) or {}).get(family, {}) or {}
    contexts = [v.get("context") for v in (details.get("versions") or [])
                if isinstance(v, dict) and v.get("context")]
    return capabilities, max(contexts) if contexts else None


def workbuddy_has_model(model: str) -> bool:
    """确认模型 id/name 已实际写入本机 WorkBuddy 模型库。"""
    data = _read_json(WORKBUDDY_MODELS, [])
    if not isinstance(data, list):
        return False
    return any(str(entry.get("id")) == model or str(entry.get("name")) == model
               for entry in data if isinstance(entry, dict))


__all__ = [
    "CAPABILITY_LABELS", "ESTIMATE_NOTE", "IMPORT_TARGETS", "KNOWN_TAGS",
    "SORTS", "STATE_LABELS", "UNPUBLISHED", "estimate_memory_gb",
    "estimate_model_requirement", "format_requirement", "import_model",
    "import_status", "import_to_workbuddy", "load_catalog", "load_details",
    "match_all_models", "match_requirement", "official_hints_for_model",
    "parse_library_html", "query_catalog", "save_imports", "workbuddy_has_model",
]
