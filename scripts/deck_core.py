#!/usr/bin/env python3
"""workmummy 后端：硬件匹配、官方版本、下载任务、模型布置、配置。

纯标准库；与 GUI 完全解耦，便于单测。复用同目录已有的：
  * detect_hardware.py  —— 本机硬件探测
  * recommend_model.py  —— 硬件 → 模型推荐表与预算口径
  * manage_models.py    —— 官方库/版本查询、ollama CLI、存储目录
  * win_subprocess.py   —— 后台无窗口子进程

对外主要接口：
  hardware_profile()            探测本机硬件（带缓存）
  match_models()                硬件匹配结果（含推荐版本与匹配理由）
  DeckDownloadManager           下载任务（进度/速度/剩余/暂停/继续/取消/重试）
  installed_models()            已安装模型
  set_primary()/add_to_pool()   模型布置（主模型 / 备用池）
  storage_info()/set_storage()  存储位置
  load_config()/save_config()   workmummy 配置
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import detect_hardware  # noqa: E402
import manage_models  # noqa: E402
import recommend_model  # noqa: E402
import storage_volume  # noqa: E402
from win_subprocess import build_creationflags  # noqa: E402

CONFIG_DIR = Path.home() / ".workbuddy" / "workmummy"
CONFIG_FILE = CONFIG_DIR / "deck-config.json"
TASK_FILE = CONFIG_DIR / "deck-downloads.json"

DEFAULT_TIMEOUT_S = 120
DEFAULT_MAX_WORKERS = 4

USE_CASES = (
    ("general", "通用对话"),
    ("chinese", "中文任务"),
    ("code", "代码开发"),
    ("reasoning", "深度推理"),
    ("vision", "图像理解"),
    ("extreme-light", "轻量低配"),
)

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

DEFAULT_CONFIG: dict[str, Any] = {
    "storage_dir": "",
    # 卷标识（\\?\Volume{GUID}\ / \\?\UNC\server\share\）：盘符变化时的稳定锚点。
    "storage_volume_id": "",
    "timeout_s": DEFAULT_TIMEOUT_S,
    "max_workers": DEFAULT_MAX_WORKERS,
    "use_case": "general",
    "last_selection": "",
    "autostart_companion": True,
}


def load_config() -> dict[str, Any]:
    """读取 workmummy 配置；缺失字段用默认值补齐。"""
    data: dict[str, Any] = {}
    try:
        if CONFIG_FILE.exists():
            loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
    except (OSError, ValueError):
        data = {}
    config = dict(DEFAULT_CONFIG)
    config.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})
    return config


def save_config(config: dict[str, Any]) -> tuple[bool, str]:
    """写回配置；写前备份，失败如实返回。"""
    merged = dict(DEFAULT_CONFIG)
    merged.update({k: v for k, v in config.items() if k in DEFAULT_CONFIG})
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if CONFIG_FILE.exists():
            shutil.copy2(CONFIG_FILE, CONFIG_FILE.with_suffix(".json.bak"))
        CONFIG_FILE.write_text(
            json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:
        return False, f"保存配置失败：{exc}"
    return True, f"已保存配置：{CONFIG_FILE}"


# ---------------------------------------------------------------------------
# 硬件与匹配
# ---------------------------------------------------------------------------

_PROFILE_CACHE: dict[str, Any] = {"at": 0.0, "data": None}
_PROFILE_TTL_S = 120.0


def hardware_profile(refresh: bool = False) -> dict[str, Any]:
    """探测本机硬件（默认缓存 120 秒，refresh=True 强制重探）。"""
    now = time.time()
    if (not refresh and _PROFILE_CACHE["data"] is not None
            and now - float(_PROFILE_CACHE["at"]) < _PROFILE_TTL_S):
        return dict(_PROFILE_CACHE["data"])  # type: ignore[arg-type]
    try:
        data = detect_hardware.detect()
    except Exception as exc:  # 探测失败要能继续用
        data = {"error": f"硬件探测失败：{exc}", "ram_gb": None,
                "max_reported_vram_gb": None, "gpus": [], "disk_free_gb": None}
    _PROFILE_CACHE["at"] = now
    _PROFILE_CACHE["data"] = data
    return dict(data)


def hardware_summary(profile: dict[str, Any]) -> list[tuple[str, str]]:
    """把硬件探测结果整理成 (项目, 数值) 列表，供界面直接展示。"""
    if profile.get("error"):
        return [("探测状态", str(profile["error"]))]
    rows: list[tuple[str, str]] = []
    rows.append(("操作系统", f"{profile.get('os', '?')} {profile.get('os_release', '')} "
                             f"({profile.get('arch', '?')})"))
    rows.append(("处理器", str(profile.get("cpu", "unknown"))))
    ram = profile.get("ram_gb")
    rows.append(("系统内存", f"{ram} GB" if ram else "未知"))
    gpus = profile.get("gpus") or []
    if gpus:
        for gpu in gpus:
            vram = gpu.get("vram_gb")
            rows.append(("显卡", f"{gpu.get('name', '?')} · 显存 "
                                 f"{vram if vram is not None else '未知'} GB"))
    else:
        rows.append(("显卡", "未探测到独立显卡"))
    disk = profile.get("disk_free_gb")
    rows.append(("可用磁盘", f"{disk} GB" if disk else "未知"))
    rows.append(("Ollama", "已安装" if profile.get("ollama_installed") else "未检测到"))
    return rows


def _match_level(min_gb: float, fast_gb: float, total_gb: float) -> str:
    if fast_gb and min_gb <= fast_gb:
        return "推荐"
    if total_gb and min_gb <= total_gb:
        return "可用"
    return "勉强"


# 推理/视频能力指标。数据来源只有两类，且都不是"官方评分"：
#   1) 本机选型表 recommend_model.MODELS 的 strengths / note（工程整理，SOURCES 见该文件）；
#   2) Ollama 官方能力标签体系（thinking=推理/思考，vision=视觉理解）。
# 事实边界：Ollama 官方不发布任何能力打分，标签体系中没有"视频剪辑"字段；
# vision 只代表图像理解，不代表视频剪辑。因此这里只做定性指标，绝不合成数字分数。
REASONING_STRONG_HINTS = ("推理见长", "推理与代码能力强", "推理能力强")


def capability_indicators(strengths: list[str] | None, note: str = "",
                          tag: str = "") -> dict[str, str]:
    """返回推理与视频能力的定性指标（非官方评分）。

    reasoning: 专精 / 支持 / 未标注，依据选型表 strengths 与 note；
    video:     视觉理解 / 官方未公开，依据选型表 vision 标注。
    同时返回可追溯的来源说明，供界面提示使用。
    """
    caps = set(strengths or [])
    text = note or ""
    family = tag.split(":", 1)[0].lower() if tag else ""
    if family.startswith("deepseek-r1") or any(k in text for k in REASONING_STRONG_HINTS):
        reasoning = "专精"
    elif "reasoning" in caps:
        reasoning = "支持"
    else:
        reasoning = "未标注"
    video = "视觉理解" if "vision" in caps else "官方未公开"
    return {
        "reasoning": reasoning,
        "video": video,
        "source": "本机选型表标注（非官方评分）",
        "video_note": "Ollama 官方无视频剪辑字段；vision 仅表示图像理解，非视频剪辑",
    }


def choose_version(family: str, pick_tag: str, tags: list[dict[str, Any]],
                   fit_gb: float | None) -> tuple[str | None, float | None, str]:
    """在官方版本列表里为一条推荐挑选最合适的版本。

    规则：与推荐规格完全一致时直接采用；否则在体积不超过该模型内存需求的
    候选里取官方推荐（latest 标记优先，其次发布时间最近）。
    """
    if not tags:
        return None, None, "官方库暂无可用版本"
    for item in tags:
        if item.get("tag") == pick_tag:
            size = item.get("size_gb")
            # 精确版本同样受体积预算约束：预算装不下的版本不能当推荐。
            if fit_gb and size is not None and size > fit_gb:
                break
            return item["tag"], size, "与推荐规格一致"
    chosen = manage_models.pick_latest(tags, fit_gb=fit_gb)
    if not chosen:
        return None, None, "官方库中没有体积合适的版本"
    reason = str(chosen.get("reason", ""))
    if chosen.get("ambiguous"):
        reason += "（发布时间粒度粗，存在同档候选）"
    return chosen["tag"], chosen.get("size_gb"), reason


def match_models(profile: dict[str, Any] | None = None,
                 use: str = "general",
                 top: int = 5,
                 installed: list[str] | None = None,
                 tag_lookup: Callable[[str], list[dict[str, Any]]] | None = None,
                 ) -> dict[str, Any]:
    """按硬件给出模型匹配结果。

    返回结构：
      ok/basis/mode/total_gb/fast_gb/use/matches[]/warnings[]
    matches[] 每项含 tag / family / params / min_gb / speed_tier / license /
    note / installed / recommended_tag / version_size_gb / version_reason /
    match_level / reason / reasoning / video / capability_source。
    其中 reasoning / video 为选型表标注的定性指标，不是官方评分。
    """
    profile = profile or hardware_profile()
    budget = recommend_model.budgets(profile)
    total_gb = budget.get("total_gb")
    fast_gb = budget.get("fast_gb") or 0.0
    recommendation = recommend_model.recommend(profile, use=use, top=top)

    if "error" in recommendation:
        return {
            "ok": False,
            "error": recommendation.get("error", "无法给出推荐"),
            "advice": recommendation.get("advice", ""),
            "basis": recommendation.get("basis", ""),
            "mode": budget.get("mode", ""),
            "total_gb": total_gb,
            "fast_gb": fast_gb,
            "use": use,
            "matches": [],
            "warnings": [],
        }

    installed_names = installed
    if installed_names is None:
        installed_names = [m["name"] for m in installed_models()]

    # 同一家族的多个推荐共用一次官方版本查询；不同家族并行查询，缩短等待。
    tag_cache: dict[str, list[dict[str, Any]]] = {}
    tag_errors: dict[str, str] = {}

    if tag_lookup is not None:
        families = sorted({pick["tag"].split(":")[0] for pick in recommendation.get("picks", [])})
        if families:
            from concurrent.futures import ThreadPoolExecutor

            def fetch(family: str) -> tuple[str, list[dict[str, Any]] | None, str]:
                try:
                    return family, tag_lookup(family), ""
                except Exception as exc:
                    return family, None, f"官方版本查询失败：{exc}"

            with ThreadPoolExecutor(max_workers=min(6, len(families))) as pool:
                for family, tags, error in pool.map(fetch, families):
                    if tags is None:
                        tag_errors[family] = error
                    else:
                        tag_cache[family] = tags

    matches: list[dict[str, Any]] = []
    for pick in recommendation.get("picks", []):
        family = pick["tag"].split(":")[0]
        min_gb = float(pick.get("estimated_min_gb") or 0.0)
        recommended_tag = None
        version_size = None
        version_reason = "未查询官方版本"
        if tag_lookup is not None:
            if family in tag_errors:
                version_reason = tag_errors[family]
                tags = []
            else:
                tags = tag_cache.get(family, [])
                if not tags:
                    version_reason = "官方库暂无可用版本"
            if tags:
                # 版本体积上限取该模型自身的内存需求，避免给 4B 推荐 8B 权重。
                fit = min(min_gb, total_gb) if total_gb else min_gb
                recommended_tag, version_size, version_reason = choose_version(
                    family, pick["tag"], tags, fit)
        level = _match_level(min_gb, fast_gb, total_gb or 0.0)
        reason = (
            f"估算占用 {min_gb} GB ≤ 可用预算 {total_gb} GB"
            f"（{budget.get('mode', '')}）；{pick.get('speed_tier', '')}"
        )
        if use in pick.get("strengths", []):
            reason += f"；匹配「{use}」场景"
        cap = capability_indicators(pick.get("strengths", []),
                                    pick.get("note", ""), pick["tag"])
        matches.append({
            "tag": pick["tag"],
            "family": family,
            "params": pick.get("params", ""),
            "min_gb": min_gb,
            "speed_tier": pick.get("speed_tier", ""),
            "license": pick.get("license", ""),
            "note": pick.get("note", ""),
            "strengths": pick.get("strengths", []),
            "installed": pick["tag"] in installed_names
                         or family in installed_names,
            "recommended_tag": recommended_tag or pick["tag"],
            "version_size_gb": version_size,
            "version_reason": version_reason,
            "match_level": level,
            "reason": reason,
            "reasoning": cap["reasoning"],
            "video": cap["video"],
            "capability_source": cap["source"],
            "video_note": cap["video_note"],
            "pull_command": pick.get("pull_command", f"ollama pull {pick['tag']}"),
        })

    warnings: list[str] = []
    disk = profile.get("disk_free_gb")
    if disk:
        for item in matches:
            need = item.get("version_size_gb")
            if need and need > disk:
                warnings.append(
                    f"{item['recommended_tag']} 体积约 {need} GB，超过当前可用磁盘 {disk} GB")
    if not matches:
        warnings.append("当前预算下没有可推荐的模型，请先扩充内存或选择更轻量的用途。")

    return {
        "ok": True,
        "basis": recommendation.get("basis", ""),
        "fast_basis": recommendation.get("fast_basis", ""),
        "mode": recommendation.get("mode", ""),
        "total_gb": total_gb,
        "fast_gb": fast_gb,
        "use": use,
        "use_label": dict(USE_CASES).get(use, use),
        "matches": matches,
        "warnings": warnings,
        "caveats": recommendation.get("caveats", []),
    }


# ---------------------------------------------------------------------------
# Ollama 相关
# ---------------------------------------------------------------------------

def ollama_service_status() -> tuple[bool, str]:
    """检查本机 Ollama 服务是否可用。"""
    try:
        code, out = manage_models.ollama_cli(["--version"])
    except Exception as exc:
        return False, f"Ollama 不可用：{exc}"
    if code != 0:
        return False, "未检测到 Ollama，请先安装后重试"
    return True, (out.splitlines() or ["Ollama 在线"])[0].strip()


def installed_models() -> list[dict[str, Any]]:
    """列出本机已安装模型。"""
    try:
        return manage_models.parse_ollama_list()
    except Exception:
        return []


def remove_model(name: str) -> tuple[bool, str]:
    """停止并删除一个已安装模型。"""
    try:
        manage_models.ollama_cli(["stop", name])
        code, out = manage_models.ollama_cli(["rm", name])
    except Exception as exc:
        return False, f"删除失败：{exc}"
    if code == 0:
        return True, f"已删除 {name}"
    return False, out or f"ollama rm 退出码 {code}"


CATALOG_CACHE = CONFIG_DIR / "catalog-cache.json"
TAGS_CACHE = CONFIG_DIR / "tags-cache.json"
CATALOG_TTL_S = 24 * 3600
TAGS_TTL_S = 6 * 3600


def _read_cache(path: Path, ttl_s: float) -> Any:
    """读磁盘缓存；过期或损坏返回 None。"""
    try:
        if not path.exists():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    at = payload.get("at")
    if not isinstance(at, (int, float)) or time.time() - at > ttl_s:
        return None
    return payload.get("data")


def _write_cache(path: Path, data: Any) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"at": time.time(), "data": data},
                                   ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def official_tags(family: str, timeout: int = 20, use_cache: bool = True) -> list[dict[str, Any]]:
    """查询某个模型家族在官方库的可用版本（本地缓存 6 小时）。"""
    if use_cache:
        cached = _read_cache(TAGS_CACHE, TAGS_TTL_S)
        if isinstance(cached, dict) and family in cached:
            entry = cached[family]
            if isinstance(entry, list):
                return entry
    tags = manage_models.fetch_model_tags(family, timeout=timeout)
    if use_cache:
        cached = _read_cache(TAGS_CACHE, TAGS_TTL_S)
        if not isinstance(cached, dict):
            cached = {}
        cached[family] = tags
        _write_cache(TAGS_CACHE, cached)
    return tags


def official_catalog(timeout: int = 20, use_cache: bool = True) -> list[str]:
    """列出官方库中的模型家族（本地缓存 24 小时）。"""
    if use_cache:
        cached = _read_cache(CATALOG_CACHE, CATALOG_TTL_S)
        if isinstance(cached, list):
            return [str(item) for item in cached]
    names = manage_models.fetch_library_models(timeout=timeout)
    if use_cache:
        _write_cache(CATALOG_CACHE, names)
    return names


def _write_models_env(path: str) -> tuple[bool, str]:
    """把 OLLAMA_MODELS 写入用户环境变量（注册表）并同步当前进程。"""
    if os.name == "nt":
        try:
            import winreg

            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                winreg.SetValueEx(key, "OLLAMA_MODELS", 0, winreg.REG_EXPAND_SZ, path)
        except (ImportError, OSError) as exc:
            return False, f"写入用户环境变量失败：{exc}"
    os.environ["OLLAMA_MODELS"] = path
    return True, "已写入用户环境变量 OLLAMA_MODELS"


def reconcile_storage() -> dict[str, Any]:
    """按卷标识纠正盘符变化，返回本次处理结果（不抛异常、不做 C 盘回退）。

    触发时机：每次读取存储信息（GUI 启动、面板刷新）都会调用。
      * 已配置路径仍在  → 首次补齐卷标识作为锚点；
      * 盘符变了但卷没变 → 重定位路径，并同步 配置/环境变量/Ollama 数据库；
      * 卷离线          → 保留原路径并告警，绝不回退到 C 盘。
    """
    report: dict[str, Any] = {
        "status": "unknown", "message": "", "changed": False,
        "old_path": "", "new_path": "", "volume_id": "",
    }
    config = load_config()
    stored_path = str(config.get("storage_dir") or "")
    stored_volume_id = str(config.get("storage_volume_id") or "")
    report["old_path"] = stored_path
    if not stored_path:
        report["status"] = "unconfigured"
        report["message"] = "尚未配置存储目录"
        return report

    resolved = storage_volume.resolve_storage(stored_path, stored_volume_id)
    report["status"] = resolved["status"]
    report["message"] = resolved["message"]
    report["new_path"] = resolved["path"]
    report["volume_id"] = resolved["volume_id"]

    # 路径可用且有锚点：治愈「进程环境变量漂移」。
    # WorkBuddy 是常驻进程，其 env 快照可能是拔盘前的旧盘符（如 M:\...），
    # 而 effective_models_dir() 以 env 优先，于是每次启动显示的盘符都不同。
    # 配置 + 卷标识是权威来源，此处把漂移的进程 env 与注册表拉回一致。
    if resolved["status"] == "ok" and resolved["volume_id"]:
        needs_anchor = not stored_volume_id
        env_drift = (os.environ.get("OLLAMA_MODELS", "") or "") != stored_path
        if needs_anchor:
            config["storage_volume_id"] = resolved["volume_id"]
            save_config(config)
            report["changed"] = True
            report["message"] += "；已记录卷标识作为盘符变化的锚点"
        if env_drift:
            env_ok, env_msg = _write_models_env(stored_path)
            report["changed"] = True
            report["env_written"] = env_ok
            report["message"] += (
                f"；已纠正环境变量漂移 {os.environ.get('OLLAMA_MODELS', '')} → {stored_path}"
                f"（{'OK' if env_ok else env_msg}）"
            )
        return report

    if resolved["status"] != "remapped":
        return report

    # 盘符变了：写回三处——配置、环境变量、Ollama 数据库。
    new_path = resolved["path"]
    config["storage_dir"] = new_path
    config["storage_volume_id"] = resolved["volume_id"]
    saved, save_msg = save_config(config)
    if not saved:
        report["status"] = "error"
        report["message"] = f"卷标识已识别，但写回配置失败：{save_msg}"
        return report

    env_ok, env_msg = _write_models_env(new_path)
    db_ok, db_msg = manage_models.set_sqlite_models_path(new_path)
    report["changed"] = True
    report["env_written"] = env_ok
    report["db_written"] = db_ok
    report["message"] = (
        f"盘符已变：{stored_path} → {new_path}；已同步配置"
        f"（{'OK' if saved else '失败'}）、环境变量（{'OK' if env_ok else env_msg}）、"
        f"Ollama 数据库（{'OK' if db_ok else db_msg}）。重启 Ollama 后生效。"
    )
    return report


def storage_info() -> dict[str, Any]:
    """当前生效的模型存储目录与配置状态。

    每次调用先按卷标识纠正盘符（见 reconcile_storage），再返回三个来源：
      env —— 进程/用户环境变量 OLLAMA_MODELS
      db  —— Ollama Desktop 自己记录的目录
      effective —— 两者按优先级取到的实际目录
    """
    reconcile = reconcile_storage()
    effective = manage_models.effective_models_dir()
    config = load_config()
    configured = str(config.get("storage_dir") or "")
    env = os.environ.get("OLLAMA_MODELS", "")
    db = manage_models._sqlite_models_path() or ""
    conflict = bool(env and db and str(env) != str(db))
    return {
        "effective": str(effective),
        "configured": configured,
        "env": env,
        "db": db,
        "conflict": conflict,
        "pending": bool(configured) and configured != str(effective),
        "reconcile": reconcile,
    }


def set_storage(path: str) -> tuple[bool, str]:
    """把模型存储目录写入配置（含卷标识）与用户环境变量（不自动重启 Ollama）。"""
    expanded = os.path.expanduser(os.path.expandvars(path.strip()))
    if not expanded:
        return False, "路径不能为空"
    target = Path(expanded)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"无法创建目录：{exc}"
    config = load_config()
    config["storage_dir"] = str(target)
    # 记录卷标识：盘符日后变化时据此自动跟随。
    volume_id = storage_volume.volume_id_of_path(target) or ""
    config["storage_volume_id"] = volume_id
    ok, message = save_config(config)
    if not ok:
        return False, message
    env_ok, env_msg = _write_models_env(str(target))
    anchor = f"；已记录卷标识 {volume_id}" if volume_id else "；未能识别卷标识，盘符变化时需手动重设"
    if not env_ok:
        return False, f"已保存配置，但写入环境变量失败：{env_msg}"
    return True, f"已保存并写入用户环境变量 OLLAMA_MODELS={target}{anchor}（重启 Ollama 后生效）"


# ---------------------------------------------------------------------------
# 模型布置（主模型 / 备用池）
# ---------------------------------------------------------------------------

def _cat_config_path() -> Path:
    return CONFIG_DIR / "cat-companion.json"


def load_companion_config() -> dict[str, Any]:
    """读取悬浮猫配置（primary + pool），未知字段原样保留。"""
    path = _cat_config_path()
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("primary", "")
                data.setdefault("pool", [])
                if not isinstance(data["pool"], list):
                    data["pool"] = []
                return data
    except (OSError, ValueError):
        pass
    return {"primary": "", "pool": []}


def save_companion_config(data: dict[str, Any]) -> tuple[bool, str]:
    """写回悬浮猫配置，写前备份。"""
    path = _cat_config_path()
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        if path.exists():
            shutil.copy2(path, path.with_suffix(".json.bak"))
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    except OSError as exc:
        return False, f"保存模型布置失败：{exc}"
    return True, "已保存模型布置"


def set_primary(name: str) -> tuple[bool, str]:
    """把某模型设为主模型，并确保它在备用池中。"""
    if not name:
        return False, "模型名不能为空"
    data = load_companion_config()
    data["primary"] = name
    pool = [str(item) for item in data.get("pool", [])]
    if name not in pool:
        pool.append(name)
    data["pool"] = pool
    ok, message = save_companion_config(data)
    return (True, f"主模型已设为 {name}") if ok else (False, message)


def add_to_pool(name: str) -> tuple[bool, str]:
    """把模型加入备用池。"""
    if not name:
        return False, "模型名不能为空"
    data = load_companion_config()
    pool = [str(item) for item in data.get("pool", [])]
    if name in pool:
        return True, f"{name} 已在备用池中"
    pool.append(name)
    data["pool"] = pool
    if not data.get("primary"):
        data["primary"] = name
    ok, message = save_companion_config(data)
    return (True, f"已把 {name} 加入备用池") if ok else (False, message)


def remove_from_pool(name: str) -> tuple[bool, str]:
    """把模型移出备用池。"""
    data = load_companion_config()
    data["pool"] = [m for m in data.get("pool", []) if m != name]
    if data.get("primary") == name:
        data["primary"] = data["pool"][0] if data["pool"] else ""
    ok, message = save_companion_config(data)
    return (True, f"已把 {name} 移出备用池") if ok else (False, message)


# ---------------------------------------------------------------------------
# 下载任务
# ---------------------------------------------------------------------------

STATE_LABELS = {
    "queued": "排队中",
    "running": "下载中",
    "paused": "已暂停",
    "completed": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
}

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_BAR_RE = re.compile(r"[\u2580-\u259f\u2800-\u28ff]")
_PROGRESS_RE = re.compile(r"(\d{1,3})%")
_SPEED_RE = re.compile(r"([0-9.]+)\s*(B|KB|MB|GB)/s", re.IGNORECASE)
_ETA_RE = re.compile(r"(\d+m\s*\d+s|\d+s|\d+m)", re.IGNORECASE)
_PHASE_RE = re.compile(
    r"(pulling manifest|pulling [0-9a-f]{4,}|verifying sha256 digest"
    r"|writing manifest|removing any unused layers|success)")


def parse_progress_line(line: str) -> dict[str, Any]:
    """把 ollama pull 的一行输出解析为进度字段（纯函数，便于单测）。"""
    text = _ANSI_RE.sub("", line)
    text = _CONTROL_RE.sub("", text)
    text = _BAR_RE.sub(" ", text)
    text = " ".join(text.split())
    updates: dict[str, Any] = {}
    match = _PROGRESS_RE.search(text)
    if match:
        updates["progress"] = min(100.0, float(match.group(1)))
    speed = _SPEED_RE.search(text)
    if speed:
        updates["speed"] = f"{speed.group(1)} {speed.group(2).upper()}/s"
    eta = _ETA_RE.search(text)
    if eta:
        updates["eta"] = eta.group(1)
    phases = _PHASE_RE.findall(text)
    if phases:
        updates["detail"] = phases[-1]
    elif text:
        updates["detail"] = text[-160:]
    return updates


class DeckTask:
    """一个下载任务。状态在内存中，并镜像到磁盘供外部读取。"""

    def __init__(self, model: str) -> None:
        self.id = uuid.uuid4().hex[:12]
        self.model = model
        self.state = "queued"
        self.progress = 0.0
        self.speed = ""
        self.eta = ""
        self.detail = ""
        self.error = ""
        self.started_at = time.time()
        self.updated_at = self.started_at
        self.process: subprocess.Popen[str] | None = None
        self.lock = threading.RLock()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "id": self.id,
                "model": self.model,
                "state": self.state,
                "state_label": STATE_LABELS.get(self.state, self.state),
                "progress": round(self.progress, 1),
                "speed": self.speed,
                "eta": self.eta,
                "detail": self.detail,
                "error": self.error,
                "started_at": self.started_at,
                "updated_at": self.updated_at,
            }

    def update(self, **fields: Any) -> None:
        with self.lock:
            for key, value in fields.items():
                setattr(self, key, value)
            self.updated_at = time.time()

    def update_progress(self, **fields: Any) -> None:
        """后台读到的进度不覆盖终态，避免把「已暂停」写成「下载中」。"""
        with self.lock:
            if self.state in ("paused", "cancelled", "completed", "failed"):
                self.updated_at = time.time()
                return
            for key, value in fields.items():
                setattr(self, key, value)
            self.updated_at = time.time()


class DeckDownloadManager:
    """管理后台 `ollama pull` 进程，向界面提供快照。"""

    ACTIVE_STATES = ("queued", "running", "paused")

    def __init__(self) -> None:
        self.tasks: dict[str, DeckTask] = {}
        self.lock = threading.RLock()

    # -- 持久化 -----------------------------------------------------------
    def persist(self) -> None:
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            with self.lock:
                data = {tid: task.snapshot() for tid, task in self.tasks.items()}
            TASK_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
        except OSError:
            pass

    # -- 进程 -------------------------------------------------------------
    @staticmethod
    def _terminate(task: DeckTask) -> None:
        process = task.process
        if process is None or process.poll() is not None:
            return
        try:
            if os.name == "nt":
                process.terminate()
            else:
                os.killpg(process.pid, 15)
        except (OSError, ProcessLookupError):
            pass

    def _run_pull(self, task: DeckTask) -> None:
        exe = manage_models.find_ollama_exe()
        if not exe:
            task.update(state="failed", error="找不到 ollama.exe，请先安装 Ollama")
            self.persist()
            return
        task.update(state="running", detail=f"ollama pull {task.model}", error="")
        self.persist()
        try:
            flags = build_creationflags(detached=False, new_group=True)
            process = subprocess.Popen(
                [exe, "pull", task.model],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=flags,
            )
        except OSError as exc:
            task.update(state="failed", error=str(exc))
            self.persist()
            return
        task.update(process=process)
        assert process.stdout is not None
        try:
            for line in process.stdout:
                with task.lock:
                    current = task.state
                if current in ("paused", "cancelled"):
                    break
                updates = parse_progress_line(line)
                if updates:
                    task.update_progress(**updates)
                    self.persist()
        except (OSError, ValueError):
            pass
        code = process.wait()
        with task.lock:
            current = task.state
            same = task.process is process
        if current in ("paused", "cancelled") or not same:
            return
        if code == 0:
            task.update(state="completed", progress=100.0,
                        detail="下载完成", error="")
        else:
            task.update(state="failed", error=f"ollama pull 退出码 {code}")
        self.persist()

    # -- 对外操作 ---------------------------------------------------------
    def start(self, model: str) -> dict[str, Any]:
        model = model.strip()
        if not model:
            return {"error": "请填写模型名称，例如 qwen3:8b"}
        with self.lock:
            for task in self.tasks.values():
                snap = task.snapshot()
                if snap["model"] == model and snap["state"] in self.ACTIVE_STATES:
                    return {"error": f"{model} 已有进行中的任务", "task": snap}
            task = DeckTask(model)
            self.tasks[task.id] = task
        threading.Thread(target=self._run_pull, args=(task,), daemon=True,
                         name=f"deck-pull-{task.id}").start()
        self.persist()
        return {"task": task.snapshot(), "message": "已开始下载"}

    def status(self, task_id: str | None = None) -> dict[str, Any]:
        with self.lock:
            if task_id:
                task = self.tasks.get(task_id)
                return {"task": task.snapshot()} if task else {"error": "任务不存在"}
            return {"tasks": [task.snapshot() for task in self.tasks.values()]}

    def pause(self, task_id: str) -> dict[str, Any]:
        with self.lock:
            task = self.tasks.get(task_id)
        if not task:
            return {"error": "任务不存在"}
        self._terminate(task)
        task.update(state="paused", detail="已由用户暂停")
        self.persist()
        return {"task": task.snapshot()}

    def cancel(self, task_id: str) -> dict[str, Any]:
        with self.lock:
            task = self.tasks.get(task_id)
        if not task:
            return {"error": "任务不存在"}
        self._terminate(task)
        task.update(state="cancelled", detail="已由用户取消")
        self.persist()
        return {"task": task.snapshot()}

    def remove(self, task_id: str) -> dict[str, Any]:
        """Delete a task record. Active pulls are terminated first.

        This only removes the task from the manager list; Ollama model files
        already written to disk are left untouched.
        """
        with self.lock:
            task = self.tasks.get(task_id)
            if not task:
                return {"error": "任务不存在"}
            snap = task.snapshot()
        if snap["state"] in ("queued", "running"):
            self._terminate(task)
        with self.lock:
            self.tasks.pop(task_id, None)
        self.persist()
        return {"task": snap, "message": "已删除任务记录"}

    def retry(self, task_id: str) -> dict[str, Any]:
        with self.lock:
            old = self.tasks.get(task_id)
            if not old:
                return {"error": "任务不存在"}
            model = old.model
            self.tasks.pop(task_id, None)
        return self.start(model)

    def shutdown(self) -> None:
        with self.lock:
            tasks = list(self.tasks.values())
        for task in tasks:
            if task.snapshot()["state"] in ("queued", "running"):
                self._terminate(task)
                task.update(state="paused", detail="应用关闭，任务已暂停")
        self.persist()


__all__ = [
    "CONFIG_FILE", "DEFAULT_CONFIG", "TASK_FILE", "USE_CASES",
    "DeckDownloadManager", "DeckTask", "add_to_pool", "hardware_profile",
    "hardware_summary", "installed_models", "load_companion_config",
    "load_config", "match_models", "official_catalog", "official_tags",
    "parse_progress_line", "reconcile_storage", "remove_from_pool", "remove_model",
    "save_companion_config", "save_config", "set_primary", "set_storage",
    "storage_info",
]
