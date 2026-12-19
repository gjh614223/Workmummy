#!/usr/bin/env python3
"""Workmummy 模型仓库管理：列出、发现最新 tag、下载、检查更新、更新、卸载。

子命令:
    list                        列出本机已安装的模型
    discover                    列出 Ollama 官方模型库中可下载的模型家族
    tags <model>                列出某个模型在官方库的全部可用 tag（含体积、发布时间）
    latest <model>              选出该模型"最新"的 tag（按发布时间，���按体积过滤）
    check [model[:tag]]         比对本地 manifest 与官方 registry 摘要，判断是否有新版本
    pull <model[:tag]>          下载模型（不指定 tag 时取 latest）
    update [model[:tag]]        对有更新的模型重新拉取
    remove <model[:tag]>        卸载模型

设计约束:
    * 仅使用 Python 标准库，无第三方依赖。
    * 不臆造数据：无法访问 registry 的本地自定义模型标记为 local-only，而不是猜测版本。
    * 破坏性操作（remove / update 覆盖）需要显式 --yes 确认。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from win_subprocess import run_hidden  # noqa: E402

REGISTRY = "https://registry.ollama.ai"
LIBRARY = "https://ollama.com"
MANIFEST_ACCEPT = "application/vnd.docker.distribution.manifest.v2+json"


def plugin_version() -> str:
    """读取技能版本号（VERSION 文件），用于 User-Agent 等标识。"""
    version_file = Path(__file__).resolve().parent.parent / "VERSION"
    try:
        if version_file.exists():
            return version_file.read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        pass
    return "0.0.0"


USER_AGENT = f"Workmummy/{plugin_version()} (+https://github.com/gjh614223/Workmummy)"

# 量化 / 衍生变体：这些 tag 与主 tag 是同一模型的不同构建，不是"新版本"
EXCLUDE_TOKENS = {
    "fp16", "bf16", "f16", "f32", "q2", "q3", "q4", "q4_0", "q4_1", "q4_k_m",
    "q4_k_s", "q5", "q5_0", "q5_k_m", "q5_k_s", "q6", "q6_k", "q8", "q8_0",
    "int4", "int8", "mxfp4", "nf4", "ud-q4_k_xl", "instruct", "thinking",
    "chat", "preview", "base", "it", "coder", "vl", "embed", "rerank",
}

AGE_UNITS = {
    "minute": 1 / 1440, "hour": 1 / 24, "day": 1.0,
    "week": 7.0, "month": 30.0, "year": 365.0,
}


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def wininet_proxy() -> str | None:
    """读取 Windows 系统代理设置（Internet 选项 → 连接 → 局域网设置）。

    返回形如 http://127.0.0.1:7890 的地址；未启用或读取失败时返回 None。
    注意 ProxyEnable 为 0（系统代理未打开）时仍可能留着有效的 ProxyServer，
    因此这里两个值都读：只要 ProxyServer 存在就作为候选交给调用方试探。
    """
    if os.name != "nt":
        return None
    try:
        import winreg
    except ImportError:
        return None
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0,
                            winreg.KEY_QUERY_VALUE) as key:
            try:
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
            except FileNotFoundError:
                return None
    except OSError:
        return None
    server = str(server or "").strip()
    if not server:
        return None
    if "=" in server:  # 形如 "http=127.0.0.1:7890;https=127.0.0.1:7890"
        parts = dict(p.split("=", 1) for p in server.split(";") if "=" in p)
        host = (parts.get("https") or parts.get("http") or "").strip()
    else:
        host = server
    if not host:
        return None
    if not host.startswith(("http://", "https://")):
        host = "http://" + host
    return host


def proxy_candidates(explicit: str | None = None) -> list[str | None]:
    """按优先级给出候选代理；最后一项是 None 表示直连。

    实际环境中「环境变量里的代理已失效，但系统代理设置里的端口还活着」
    很常见（很多代理工具会轮换端口），因此按 显式参数 → 环境变量 →
    系统代理 → 直连 的顺序逐个尝试，失败自动切换到下一个。
    """
    candidates: list[str | None] = []
    if explicit:
        candidates.append(explicit)
    for var in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        value = os.environ.get(var, "").strip()
        if value and value not in candidates:
            candidates.append(value)
    system = wininet_proxy()
    if system and system not in candidates:
        candidates.append(system)
    candidates.append(None)
    return candidates


def _opener(proxy: str | None) -> urllib.request.OpenerDirector:
    if proxy:
        handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    else:
        # 不传参数时 ProxyHandler 读取 HTTPS_PROXY / HTTP_PROXY 环境变量
        handler = urllib.request.ProxyHandler()
    return urllib.request.build_opener(handler)


# 已探测成功的代理（跨请求复用，避免每次都从失效代理开始试）
_ACTIVE_PROXY: list = [False]  # [False] = 尚未确定


def http_get(url: str, timeout: int = 30, proxy: str | None = None,
             accept: str | None = None) -> tuple[int, bytes]:
    headers = {"User-Agent": USER_AGENT}
    if accept:
        headers["Accept"] = accept
    # 每个代理候选都要新建 Request：urllib 在首次尝试时会把 host /
    # _tunnel_host 改写成该代理的状态，复用同一个 Request 会让后续候选
    # 走错协议（表现为 CONNECT 隧道失败或 SSL EOF）。
    if _ACTIVE_PROXY[0] is not False:
        req = urllib.request.Request(url, headers=dict(headers))
        try:
            with _opener(_ACTIVE_PROXY[0]).open(req, timeout=timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError):
            _ACTIVE_PROXY[0] = False  # 缓存的代理失效，重新探测

    last_error: Exception | None = None
    for candidate in proxy_candidates(proxy):
        req = urllib.request.Request(url, headers=dict(headers))
        try:
            with _opener(candidate).open(req, timeout=timeout) as resp:
                _ACTIVE_PROXY[0] = candidate
                return resp.status, resp.read()
        except urllib.error.HTTPError:
            # 服务端已响应（4xx/5xx），说明这条链路是通的，不必换代理
            _ACTIVE_PROXY[0] = candidate
            raise
        except (urllib.error.URLError, OSError) as exc:
            last_error = exc
            continue
    raise last_error if last_error else urllib.error.URLError("所有代理候选均失败")


# --------------------------------------------------------------------------
# Ollama 本地状态
# --------------------------------------------------------------------------
def _sqlite_models_path() -> str | None:
    """Windows 桌面版把模型目录存在 %LOCALAPPDATA%\\Ollama\\db.sqlite 的 settings.models。

    该列优先于 OLLAMA_MODELS 环境变量。表是单行结构，因此按列名取值。
    """
    if os.name != "nt":
        return None
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    db = Path(local) / "Ollama" / "db.sqlite"
    if not db.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT models FROM settings LIMIT 1").fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    value = row[0] if row else None
    return value or None


def effective_models_dir(explicit: str | None = None) -> Path:
    """返回 Ollama 当前实际使用的模型目录。

    优先级: 显式参数 > OLLAMA_MODELS 环境变量 > Windows 桌面版 db.sqlite > ~/.ollama/models
    """
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get("OLLAMA_MODELS")
    if env:
        return Path(env).expanduser()
    stored = _sqlite_models_path()
    if stored:
        return Path(stored).expanduser()
    return Path.home() / ".ollama" / "models"


def set_sqlite_models_path(path: str | os.PathLike[str]) -> tuple[bool, str]:
    """把 Ollama 桌面版 settings.models 写为 path，写前备份数据库。

    供「盘符变化时按卷标识纠正」复用：卷标识未变、盘符改变时，需要同步
    Ollama 自己的数据库，否则桌面版仍按旧盘符找模型。失败如实返回，
    不伪装成功。
    """
    if os.name != "nt":
        return False, "非 Windows 平台无 Ollama 桌面版数据库"
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return False, "未找到 LOCALAPPDATA"
    db = Path(local) / "Ollama" / "db.sqlite"
    if not db.exists():
        return False, f"未找到 Ollama 数据库：{db}"
    target = os.fspath(path).replace("\\", "/")
    backup = None
    try:
        import shutil
        import time

        backup = db.with_name(f"db.sqlite.bak.{int(time.time())}")
        shutil.copy2(db, backup)
        con = sqlite3.connect(str(db))
        try:
            con.execute("UPDATE settings SET models = ?", (target,))
            con.commit()
        finally:
            con.close()
        return True, f"已更新 Ollama 数据库 models={target}（备份：{backup}）"
    except (OSError, sqlite3.Error) as exc:
        return False, f"更新 Ollama 数据库失败：{exc}（备份：{backup or '未生成'}）"


def split_ref(ref: str) -> tuple[str, str]:
    """把 'qwen3:8b' 拆成 ('qwen3', '8b')；没有冒号时 tag 为 latest。"""
    if ":" in ref:
        name, tag = ref.split(":", 1)
        return name, tag
    return ref, "latest"


def manifest_path(models_dir: Path, name: str, tag: str) -> Path:
    """定位本地 manifest 文件。

    Ollama 0.40.x 使用 manifests-v2/ollama.com/<ns>/<name>/<tag>，
    旧版本使用 manifests/registry.ollama.ai/<ns>/<name>/<tag>。
    两种布局都可能存在，返回先命中的那个。
    """
    if "/" in name:
        ns, base = name.split("/", 1)
        candidates = [
            models_dir / "manifests-v2" / "ollama.com" / ns / base / tag,
            models_dir / "manifests" / "registry.ollama.ai" / ns / base / tag,
        ]
    else:
        candidates = [
            models_dir / "manifests-v2" / "ollama.com" / "library" / name / tag,
            models_dir / "manifests" / "registry.ollama.ai" / "library" / name / tag,
        ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def file_digest(path: Path) -> str | None:
    if not path.exists() or not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def registry_digest(name: str, tag: str, timeout: int = 30,
                    proxy: str | None = None) -> tuple[str | None, str]:
    """取官方 registry 的 manifest 摘要。

    返回 (digest, 状态)。digest 为 manifest 响应体的 sha256；registry 未提供
    docker-content-digest 响应头，因此由响应体自行计算。
    """
    if "/" in name:
        return None, "local-only"
    url = f"{REGISTRY}/v2/library/{name}/manifests/{tag}"
    try:
        status, body = http_get(url, timeout=timeout, proxy=proxy, accept=MANIFEST_ACCEPT)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None, "not-in-registry"
        return None, f"http-{exc.code}"
    except (urllib.error.URLError, OSError) as exc:
        return None, f"unreachable: {exc}"
    if status != 200:
        return None, f"http-{status}"
    return hashlib.sha256(body).hexdigest(), "ok"


def find_ollama_exe() -> str | None:
    """定位 ollama 可执行文件。

    先查 PATH；PATH 里没有时再查常见安装位置，因为「装了 Ollama 但没加进
    PATH」在实际机器上非常常见（Windows 桌面版、Linux 官方安装脚本都如此）：
      * Windows 桌面版  %LOCALAPPDATA%\\Programs\\Ollama\\ollama.exe
      * Windows          %ProgramFiles%\\Ollama\\ollama.exe
      * Linux/macOS      ~/.ollama/bin/ollama
      * macOS Homebrew   /opt/homebrew/bin/ollama
      * Linux 系统包     /usr/local/bin/ollama、/usr/bin/ollama
    找不到时返回 None，由调用方给出可操作的提示。
    """
    exe = shutil.which("ollama")
    if exe:
        return exe

    candidates: list[Path] = []
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            candidates.append(Path(local) / "Programs" / "Ollama" / "ollama.exe")
        program_files = os.environ.get("ProgramFiles", "")
        if program_files:
            candidates.append(Path(program_files) / "Ollama" / "ollama.exe")
        candidates.append(Path("C:/Program Files/Ollama/ollama.exe"))
    else:
        candidates.append(Path.home() / ".ollama" / "bin" / "ollama")
        candidates.append(Path("/opt/homebrew/bin/ollama"))
        candidates.append(Path("/usr/local/bin/ollama"))
        candidates.append(Path("/usr/bin/ollama"))

    for candidate in candidates:
        try:
            if candidate.is_file() and os.access(str(candidate), os.X_OK):
                return str(candidate)
        except OSError:
            continue
    return None


def ollama_cli(args: list[str], capture: bool = True) -> tuple[int, str]:
    """调用 ollama CLI。返回 (返回码, 输出文本)。"""
    exe = find_ollama_exe()
    if not exe:
        return 127, ("ollama 未安装或不在 PATH 中；"
                     "若已安装请确认可执行文件位置（Windows 桌面版默认在 "
                     "%LOCALAPPDATA%\\Programs\\Ollama\\ollama.exe）")
    try:
        proc = run_hidden([exe, *args])
    except OSError as exc:
        return 126, f"调用 ollama 失败: {exc}"
    out = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, out.strip()


def parse_ollama_list() -> list[dict[str, Any]]:
    """解析 `ollama list` 输出为结构化记录。

    输出形如: NAME  ID  SIZE  MODIFIED，其中 SIZE 可能含空格（"522 MB"）。
    """
    code, out = ollama_cli(["list"])
    if code != 0:
        return []
    rows: list[dict[str, Any]] = []
    for line in out.splitlines():
        parts = line.split()
        if not parts or parts[0].lower() == "name":
            continue
        if len(parts) < 4:
            continue
        size = parts[2]
        rest = parts[3:]
        if rest and rest[0].upper() in ("B", "KB", "MB", "GB", "TB"):
            size = f"{size} {rest[0]}"
            rest = rest[1:]
        rows.append({
            "name": parts[0],
            "id": parts[1],
            "size": size,
            "modified": " ".join(rest),
        })
    return rows


# --------------------------------------------------------------------------
# 官方模型库：tag 发现
# --------------------------------------------------------------------------
def parse_size_gb(text: str) -> float | None:
    m = re.match(r"^\s*([\d.]+)\s*(B|KB|MB|GB|TB)\s*$", text, re.IGNORECASE)
    if not m:
        return None
    value, unit = float(m.group(1)), m.group(2).upper()
    factor = {"B": 1 / (1024 ** 3), "KB": 1 / (1024 ** 2), "MB": 1 / 1024,
              "GB": 1.0, "TB": 1024.0}[unit]
    return round(value * factor, 3)


def parse_age_days(text: str) -> float | None:
    """把 '1 year ago' / '3 months ago' 换算成天数。"""
    m = re.match(r"(\d+)\s+([a-z]+)\s+ago", text.strip(), re.IGNORECASE)
    if not m:
        return None
    count, unit = int(m.group(1)), m.group(2).lower().rstrip("s")
    factor = AGE_UNITS.get(unit)
    if factor is None:
        return None
    return count * factor


def fetch_model_tags(model: str, timeout: int = 30,
                     proxy: str | None = None) -> list[dict[str, Any]]:
    """抓取 https://ollama.com/library/<model>/tags 并结构化。"""
    url = f"{LIBRARY}/library/{model}/tags"
    status, body = http_get(url, timeout=timeout, proxy=proxy)
    if status != 200:
        raise RuntimeError(f"HTTP {status} 请求 {url} 失败")
    html = body.decode("utf-8", errors="replace")

    tags: list[dict[str, Any]] = []
    for block in re.split(r'<div class="group px-4 py-3">', html)[1:]:
        name_m = re.search(r'<span class="group-hover:underline">([^<]+)</span>', block)
        if not name_m:
            continue
        name = name_m.group(1).strip()
        sizes = re.findall(r'>([\d.]+)\s*(GB|MB|TB)\b', block)
        size_gb = None
        if sizes:
            size_gb = round(float(sizes[0][0]) * {"GB": 1.0, "MB": 1 / 1024,
                                                  "TB": 1024.0}[sizes[0][1]], 3)
        age_m = re.search(r'·\s*(?:&nbsp;)?\s*([\d]+\s*[a-z]+ ago)', block)
        age_text = age_m.group(1) if age_m else None
        digest_m = re.search(r'<span class="font-mono text-\[11px\]">([0-9a-f]+)</span>', block)
        tags.append({
            "tag": name,
            "size_gb": size_gb,
            "published": age_text,
            "age_days": parse_age_days(age_text) if age_text else None,
            "is_latest_badge": ">latest<" in block,
            "digest_prefix": digest_m.group(1) if digest_m else None,
        })
    return tags


def fetch_library_models(timeout: int = 30, proxy: str | None = None) -> list[str]:
    """列出官方模型库中的模型家族名。"""
    status, body = http_get(f"{LIBRARY}/library", timeout=timeout, proxy=proxy)
    if status != 200:
        raise RuntimeError(f"HTTP {status} 请求官方模型库失败")
    html = body.decode("utf-8", errors="replace")
    names = set(re.findall(r'href="/library/([a-z0-9][a-z0-9._\-]*)"', html))
    return sorted(names)


def _is_plain_variant(tag: str) -> bool:
    """判断是否为"主"tag。

    主 tag 指不带量化标记、不带 instruct/thinking 衍生后缀、也不带日期快照
    （如 -2507）的版本。排除它们，剩下的才是同一模型的候选版本序列。
    """
    suffix = tag.rsplit(":", 1)[-1].lower()
    if "-" not in suffix:
        return True
    for token in suffix.split("-"):
        if token in EXCLUDE_TOKENS:
            return False
        if re.fullmatch(r"\d{4}", token):  # 日期快照后缀，如 2507
            return False
    return True


def _param_billions(tag: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)b", tag.rsplit(":", 1)[-1].lower())
    return float(m.group(1)) if m else None


def pick_latest(tags: list[dict[str, Any]], fit_gb: float | None = None,
                allow_quant: bool = False) -> dict[str, Any] | None:
    """从 tag 列表中选"最新"的一个。

    选择顺序:
      1. 排除量化与衍生变体（-q4_K_M / -fp16 / -instruct / -2507 等）；
      2. 优先取官方标注 latest 的 tag —— 该标记即官方对该模型家族的推荐版本；
      3. 否则取发布时间最近的一组；若该组只有发布时间的粗粒度（官方库对同一
         家族常统一显示 "1 year ago"），取其中参数最大者，并标记 ambiguous；
      4. 完全没有发布时间信息时，按参数最大者处理并标记 ambiguous。

    fit_gb 给定时，先滤掉体积超预算的候选。
    """
    pool = [t for t in tags if not t["tag"].endswith(":latest")]
    if not allow_quant:
        pool = [t for t in pool if _is_plain_variant(t["tag"])]
    if fit_gb:
        pool = [t for t in pool if t["size_gb"] is None or t["size_gb"] <= fit_gb]
    if not pool:
        return None

    badge = [t for t in pool if t["is_latest_badge"]]
    if badge:
        chosen = dict(badge[0])
        chosen["reason"] = "官方 latest 标记"
        chosen["ambiguous"] = False
        return chosen

    known = [t for t in pool if t["age_days"] is not None]
    if known:
        min_age = min(t["age_days"] for t in known)
        newest = [t for t in known if t["age_days"] == min_age]
        ambiguous = len(newest) > 1
        chosen = dict(max(newest, key=lambda t: _param_billions(t["tag"]) or 0.0))
        chosen["reason"] = f"发布时间最近（{chosen['published']}）"
        chosen["ambiguous"] = ambiguous
        if ambiguous:
            chosen["candidates"] = [t["tag"] for t in newest]
        return chosen

    chosen = dict(max(pool, key=lambda t: _param_billions(t["tag"]) or 0.0))
    chosen["reason"] = "官方未提供发布时间，按参数规模取最大"
    chosen["ambiguous"] = True
    chosen["candidates"] = [t["tag"] for t in pool]
    return chosen


# --------------------------------------------------------------------------
# 业务动作
# --------------------------------------------------------------------------
def cmd_list(args: argparse.Namespace) -> dict[str, Any]:
    rows = parse_ollama_list()
    models_dir = effective_models_dir(args.models_dir)
    for row in rows:
        name, tag = split_ref(row["name"])
        row["manifest_present"] = manifest_path(models_dir, name, tag).exists()
    return {"models_dir": str(models_dir), "models": rows}


def cmd_discover(args: argparse.Namespace) -> dict[str, Any]:
    names = fetch_library_models(timeout=args.timeout, proxy=args.proxy)
    if args.filter:
        needle = args.filter.lower()
        names = [n for n in names if needle in n]
    return {"count": len(names), "models": names}


def cmd_tags(args: argparse.Namespace) -> dict[str, Any]:
    tags = fetch_model_tags(args.model, timeout=args.timeout, proxy=args.proxy)
    if not args.json:
        print(f"=== {args.model} 在官方库的可用 tag（{len(tags)} 个）===")
        for item in sorted(tags, key=lambda t: (t["age_days"] is None, t["age_days"] or 0)):
            size = f"{item['size_gb']} GB" if item["size_gb"] is not None else "未知"
            badge = " [latest]" if item["is_latest_badge"] else ""
            pub = item["published"] or "发布时间未知"
            print(f"  {item['tag']:<28} {size:>12}   {pub}{badge}")
    return {"model": args.model, "tags": tags}


def cmd_latest(args: argparse.Namespace) -> dict[str, Any]:
    tags = fetch_model_tags(args.model, timeout=args.timeout, proxy=args.proxy)
    fit = args.fit_gb
    if fit is None and args.use_hardware:
        fit = _hardware_budget()
    chosen = pick_latest(tags, fit_gb=fit)
    if chosen is None:
        return {"model": args.model, "error": "没有符合条件的 tag"}
    return {"model": args.model, "fit_gb": fit, "latest": chosen}


def _hardware_budget() -> float | None:
    """调用同目录的 detect_hardware.py 估算可用内存预算（GB）。

    预算口径与 recommend_model.py 保持一致：显存 × 0.85（快档）+ 内存 × 0.6（层卸载）。
    """
    script = Path(__file__).with_name("detect_hardware.py")
    if not script.exists():
        return None
    try:
        proc = run_hidden([sys.executable, str(script), "--json"], timeout=90)
        data = json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    ram = float(data.get("ram_gb") or 0.0)
    vram = float(data.get("vram_gb") or data.get("max_reported_vram_gb") or 0.0)
    if ram <= 0 and vram <= 0:
        return None
    return round(vram * 0.85 + ram * 0.6, 1)


def cmd_check(args: argparse.Namespace) -> dict[str, Any]:
    models_dir = effective_models_dir(args.models_dir)
    results: list[dict[str, Any]] = []
    if args.all or not args.model:
        rows = parse_ollama_list()
        targets = [r["name"] for r in rows]
    else:
        targets = [args.model]
    for ref in targets:
        name, tag = split_ref(ref)
        local = manifest_path(models_dir, name, tag)
        local_digest = file_digest(local)
        remote_digest, status = registry_digest(name, tag, timeout=args.timeout, proxy=args.proxy)
        if local_digest is None and remote_digest is None:
            verdict = "无法比对"
        elif local_digest is None:
            verdict = "本地未安装"
        elif remote_digest is None:
            verdict = f"无法比对（{status}）"
        elif local_digest == remote_digest:
            verdict = "已是最新"
        else:
            verdict = "有新版本"
        results.append({
            "model": ref, "name": name, "tag": tag,
            "local_digest": local_digest, "remote_digest": remote_digest,
            "status": status, "verdict": verdict,
        })
    return {"results": results}


def cmd_pull(args: argparse.Namespace) -> dict[str, Any]:
    ref = args.model
    if args.latest or (":" not in ref):
        name = ref.split(":", 1)[0]
        tags = fetch_model_tags(name, timeout=args.timeout, proxy=args.proxy)
        fit = args.fit_gb if args.fit_gb is not None else (_hardware_budget() if args.use_hardware else None)
        chosen = pick_latest(tags, fit_gb=fit)
        if chosen is None:
            return {"model": ref, "error": "官方库中未找到可用 tag"}
        ref = chosen["tag"]
    if not args.yes:
        return {"model": ref, "confirm_required": True,
                "hint": "加 --yes 执行实际下载"}
    code, out = ollama_cli(["pull", ref], capture=False)
    # capture=False 时 ollama 的进度直接写控制台（保留实时反馈），
    # JSON 里拿不到文本，这里如实标注而不是留一个空字符串。
    return {"model": ref, "pulled": code == 0, "exit_code": code,
            "output": out or "(live progress written to the console)"}


def cmd_update(args: argparse.Namespace) -> dict[str, Any]:
    check = cmd_check(args)
    outdated = [r for r in check["results"] if r["verdict"] == "有新版本"]
    if not outdated:
        return {"checked": len(check["results"]), "updated": [], "message": "所有模型均为最新"}
    if not args.yes:
        return {"checked": len(check["results"]), "updated": [],
                "confirm_required": True,
                "outdated": [r["model"] for r in outdated],
                "hint": "加 --yes 执行重新下载"}
    updated = []
    for item in outdated:
        code, _ = ollama_cli(["pull", item["model"]], capture=False)
        if code == 0:
            updated.append(item["model"])
    return {"checked": len(check["results"]), "updated": updated,
            "failed": [r["model"] for r in outdated if r["model"] not in updated]}


def cmd_remove(args: argparse.Namespace) -> dict[str, Any]:
    ref = args.model
    if not args.yes:
        return {"model": ref, "confirm_required": True,
                "hint": "加 --yes 真正卸载该模型（会删除本地权重文件）"}
    # 先把模型从内存里卸下来：Ollama 进程会持有权重文件的句柄，
    # Windows 上不先 stop 的话 ollama rm 会因 "Access is denied" 失败，
    # 结果是模型条目已删、blob 权重却残留成孤儿文件。
    stop_code, stop_out = ollama_cli(["stop", ref], capture=True)
    code, out = ollama_cli(["rm", ref], capture=True)
    result: dict[str, Any] = {"model": ref, "removed": code == 0,
                               "exit_code": code, "output": out}
    if stop_code == 0:
        result["stopped_first"] = True
    if code != 0:
        lowered = out.lower()
        if ("access is denied" in lowered or "being used" in lowered
                or "permission" in lowered or "resource busy" in lowered):
            result["hint"] = (
                "权重文件仍被占用。请完全退出 Ollama（Windows 托盘 / macOS 菜单栏）"
                "后重试；若模型条目已消失但磁盘没释放，需要手动删除残留的 "
                "sha256-* blob 文件。")
    return result


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def _add_common(target: argparse.ArgumentParser) -> None:
    """把全局选项挂到解析器上。

    使用 SUPPRESS 作为默认值，这样同一个选项既可以写在子命令之前，也可以
    写在子命令之后，而不会互相覆盖（子解析器解析到独立命名空间后再回填，
    未提供的项不会覆盖主解析器已解析出的值）。
    """
    target.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help="以 JSON 输出结果")
    target.add_argument("--timeout", type=int, default=argparse.SUPPRESS,
                        help="网络请求超时（秒）")
    target.add_argument("--proxy", default=argparse.SUPPRESS,
                        help="代理地址，如 http://127.0.0.1:7890")
    target.add_argument("--models-dir", default=argparse.SUPPRESS,
                        help="覆盖 Ollama 模型目录")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Workmummy 模型仓库管理（下载 / 更新 / 卸载 / 发现最新版本）。")
    _add_common(parser)
    parser.set_defaults(json=False, timeout=30, proxy=None, models_dir=None)

    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="列出本机已安装的模型")
    _add_common(p_list)
    p_list.set_defaults(func=cmd_list)

    p_dis = sub.add_parser("discover", help="列出官方模型库可下载的模型家族")
    p_dis.add_argument("--filter", default="", help="按名称过滤")
    _add_common(p_dis)
    p_dis.set_defaults(func=cmd_discover)

    p_tags = sub.add_parser("tags", help="列出某模型的全部可用 tag")
    p_tags.add_argument("model")
    _add_common(p_tags)
    p_tags.set_defaults(func=cmd_tags)

    p_latest = sub.add_parser("latest", help="选出该模型最新的 tag")
    p_latest.add_argument("model")
    p_latest.add_argument("--fit-gb", type=float, default=None, help="按内存预算过滤（GB）")
    p_latest.add_argument("--use-hardware", action="store_true", help="按本机硬件预算过滤")
    _add_common(p_latest)
    p_latest.set_defaults(func=cmd_latest)

    p_check = sub.add_parser("check", help="检查是否有新版本")
    p_check.add_argument("model", nargs="?", default=None)
    p_check.add_argument("--all", action="store_true", help="检查全部本地模型")
    _add_common(p_check)
    p_check.set_defaults(func=cmd_check)

    p_pull = sub.add_parser("pull", help="下载模型")
    p_pull.add_argument("model", help="模型名，可带 :tag")
    p_pull.add_argument("--latest", action="store_true", help="取官方库最新 tag 再下载")
    p_pull.add_argument("--fit-gb", type=float, default=None)
    p_pull.add_argument("--use-hardware", action="store_true")
    p_pull.add_argument("--yes", action="store_true", help="确认执行下载")
    _add_common(p_pull)
    p_pull.set_defaults(func=cmd_pull)

    p_upd = sub.add_parser("update", help="更新有新版本的模型")
    p_upd.add_argument("model", nargs="?", default=None)
    p_upd.add_argument("--all", action="store_true")
    p_upd.add_argument("--yes", action="store_true")
    _add_common(p_upd)
    p_upd.set_defaults(func=cmd_update)

    p_rm = sub.add_parser("remove", help="卸载模型")
    p_rm.add_argument("model")
    p_rm.add_argument("--yes", action="store_true", help="确认执行卸载")
    _add_common(p_rm)
    p_rm.set_defaults(func=cmd_remove)

    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        result = args.func(args)
    except RuntimeError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError) as exc:
        print(f"[失败] 网络访问出错：{exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    _render(args, result)
    if result.get("error"):
        return 1
    if result.get("confirm_required"):
        return 10
    if result.get("pulled") is False or result.get("removed") is False:
        return 1
    return 0


def _render(args: argparse.Namespace, result: dict[str, Any]) -> None:
    cmd = args.command
    if cmd == "list":
        print(f"=== 本机已安装模型（模型目录：{result['models_dir']}）===")
        if not result["models"]:
            print("  （没有模型，或 ollama 未运行）")
        for row in result["models"]:
            mark = "manifest✓" if row["manifest_present"] else "manifest✗"
            print(f"  {row['name']:<28} {row['size']:>10}   {row['modified']:<22} {mark}")
    elif cmd == "discover":
        print(f"=== 官方模型库可下载家族（{result['count']} 个）===")
        print("  " + ", ".join(result["models"]))
    elif cmd == "tags":
        pass  # 已在 cmd_tags 内打印
    elif cmd == "latest":
        if result.get("error"):
            print(f"[失败] {result['error']}")
            return
        item = result["latest"]
        size = f"{item['size_gb']} GB" if item["size_gb"] is not None else "体积未知"
        print("=== 最新可用 tag ===")
        print(f"  tag      ：{item['tag']}")
        print(f"  体积     ：{size}")
        print(f"  发布时间 ：{item['published'] or '未知'}")
        print(f"  判定依据 ：{item.get('reason', '未说明')}")
        if item.get("ambiguous"):
            print("  注意     ：官方库未区分同一家族内各版本的发布时间，"
                  "该结果只是其中之一，请用 tags 子命令核对")
            if item.get("candidates"):
                print(f"             同批候选：{', '.join(item['candidates'][:8])}")
        print(f"  下载命令 ：ollama pull {item['tag']}")
    elif cmd == "check":
        print("=== 模型版本检查 ===")
        for row in result["results"]:
            print(f"  {row['model']:<28} {row['verdict']}"
                  + (f"  （{row['status']}）" if row["status"] not in ("ok",) else ""))
    elif cmd == "pull":
        if result.get("confirm_required"):
            print(f"[待确认] 将下载 {result['model']}，加 --yes 执行")
            return
        print(f"[{'成功' if result.get('pulled') else '失败'}] 下载 {result['model']}")
    elif cmd == "update":
        if result.get("confirm_required"):
            print(f"[待确认] 以下模型有新版本：{', '.join(result['outdated'])}，加 --yes 执行")
            return
        if result.get("message"):
            print(f"[完成] {result['message']}（检查 {result.get('checked', 0)} 个）")
        if result.get("updated"):
            print(f"[成功] 已更新：{', '.join(result['updated'])}")
        if result.get("failed"):
            print(f"[失败] 未完成：{', '.join(result['failed'])}")
    elif cmd == "remove":
        if result.get("confirm_required"):
            print(f"[待确认] 将卸载 {result['model']}，加 --yes 执行")
            return
        print(f"[{'成功' if result.get('removed') else '失败'}] 卸载 {result['model']}")


if __name__ == "__main__":
    raise SystemExit(main())
