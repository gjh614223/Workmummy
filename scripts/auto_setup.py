#!/usr/bin/env python3
"""Workmummy 一键自动配置：体检 → 修复 → 选型 → 部署 → 接入 WorkBuddy → 验证。

设计原则:
    * 先体检后动手。--check-only 只读不改，任何修复动作都需要显式确认。
    * 修改任何文件前先备份；写 WorkBuddy 配置前先备份 models.json。
    * 破坏性动作（拉取模型、覆盖配置）必须带 --yes。
    * 不臆造数据：探测失败显示"未知"，不填猜测值。

用法:
    python auto_setup.py --check-only              # 只体检
    python auto_setup.py --use general --yes       # 全自动配置
    python auto_setup.py --repair --yes            # 只修复检测到的环境问题
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from win_subprocess import run_hidden  # noqa: E402

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import storage_volume  # noqa: E402

SKILL_ROOT = HERE.parent
DEFAULT_BASE = "http://127.0.0.1:11434"
MODELS_JSON = Path.home() / ".workbuddy" / "models.json"

SCRIPT_DETECT = HERE / "detect_hardware.py"
SCRIPT_RECOMMEND = HERE / "recommend_model.py"
SCRIPT_VERIFY = HERE / "verify_ollama.py"
SCRIPT_MANAGE = HERE / "manage_models.py"


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------
def run_python(script: Path, args: list[str], timeout: int = 180) -> dict[str, Any]:
    """运行同目录下的 python 脚本并解析其 JSON 输出。"""
    if not script.exists():
        return {"ok": False, "error": f"脚本缺失: {script.name}"}
    try:
        proc = run_hidden([sys.executable, str(script), *args, "--json"],
                          timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"{script.name} 执行超时"}
    except OSError as exc:
        return {"ok": False, "error": f"{script.name} 无法执行: {exc}"}
    text = (proc.stdout or "").strip()
    try:
        data = json.loads(text)
    except ValueError:
        return {"ok": False, "error": f"{script.name} 输出无法解析",
                "raw": (proc.stderr or text)[:400]}
    if isinstance(data, dict):
        data.setdefault("ok", proc.returncode == 0)
    return data


# 本地 Ollama 服务必须直连：环境变量里的 HTTP_PROXY 若没有配套 NO_PROXY，
# 会把 127.0.0.1 的请求也代理出去，造成「服务在跑却报不可达」的误判。
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def ollama_service_ok(base: str = DEFAULT_BASE, timeout: int = 8) -> tuple[bool, str]:
    try:
        with _LOCAL_OPENER.open(f"{base}/v1/models", timeout=timeout) as resp:
            if resp.status == 200:
                names = [i.get("id") for i in json.loads(resp.read().decode("utf-8", "replace")).get("data", [])]
                return True, f"服务在线，已加载 {len(names)} 个模型"
    except urllib.error.HTTPError as exc:
        return False, f"服务返回 HTTP {exc.code}"
    except (urllib.error.URLError, OSError) as exc:
        return False, f"无法连接 {base}（{exc}）"
    return False, "未知状态"


def backup_file(path: Path, tag: str = "") -> Path | None:
    if not path.exists():
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = path.with_name(f"{path.name}.bak-{stamp}{tag}")
    try:
        shutil.copy2(path, dest)
        return dest
    except OSError:
        return None


# --------------------------------------------------------------------------
# 体检
# --------------------------------------------------------------------------
def diagnose(base: str = DEFAULT_BASE) -> dict[str, Any]:
    """只读体检，返回结构化结论。"""
    report: dict[str, Any] = {"checks": [], "issues": [], "summary": {}}

    def add(name: str, ok: bool, detail: str, fix: str | None = None) -> None:
        report["checks"].append({"name": name, "ok": ok, "detail": detail, "fix": fix})
        if not ok:
            report["issues"].append({"name": name, "detail": detail, "fix": fix})

    # 1. Python
    add("Python 运行时", sys.version_info >= (3, 8),
        f"Python {sys.version.split()[0]}",
        None if sys.version_info >= (3, 8) else "需要 Python 3.8 或更高版本")

    # 2. Ollama 可执行文件
    #    走 manage_models.find_ollama_exe()：PATH 里没有时也会去常见安装位置找，
    #    否则「装了 Ollama 但没加 PATH」会被误判成未安装。
    try:
        import manage_models  # 同目录模块
        ollama_exe = manage_models.find_ollama_exe()
    except Exception:
        ollama_exe = shutil.which("ollama")
    if ollama_exe:
        try:
            proc = run_hidden([ollama_exe, "--version"], timeout=15)
            version = (proc.stdout or "").strip() or "版本未知"
        except (OSError, subprocess.SubprocessError):
            version = "版本未知"
        add("Ollama 已安装", True, f"{ollama_exe}（{version}）")
    else:
        add("Ollama 已安装", False, "未找到 ollama 可执行文件",
            "按 references/installation.md 安装，或运行本脚本 --install-ollama")

    # 3. 服务可达性
    online, detail = ollama_service_ok(base)
    add("Ollama 服务可达", online, detail,
        None if online else "启动 Ollama（Windows 托盘 / macOS 菜单栏 / systemctl start ollama）")

    # 4. 模型目录一致性
    manifest_count = 0
    manifest_total = 0
    models_dir = None
    try:
        import manage_models  # 同目录模块
        models_dir = manage_models.effective_models_dir()
        rows = manage_models.parse_ollama_list()
        manifest_total = len(rows)
        for row in rows:
            name, tag = manage_models.split_ref(row["name"])
            if manage_models.manifest_path(models_dir, name, tag).exists():
                manifest_count += 1
    except Exception as exc:  # 探测失败降级
        add("模型目录可读", False, f"无法读取模型目录: {exc}", None)
        rows = []

    if manifest_total:
        if manifest_count == 0:
            add("模型目录一致", False,
                f"磁盘上有 {manifest_total} 个模型但 manifest 全部缺失，模型目录指向可能错误",
                f"把 Ollama 模型目录修正为 {models_dir}")
        elif manifest_count < manifest_total:
            add("模型目录一致", False,
                f"{manifest_total} 个模型中只有 {manifest_count} 个 manifest 存在",
                "部分模型可能被手动删除，确认 Ollama 状态")
        else:
            add("模型目录一致", True, f"{manifest_total} 个模型 manifest 全部就位（{models_dir}）")

    # 5. 服务返回的模型是否为空（本地有文件但服务看不到）
    if online:
        try:
            with _LOCAL_OPENER.open(f"{base}/v1/models", timeout=8) as resp:
                served = json.loads(resp.read().decode("utf-8", "replace")).get("data", [])
        except (urllib.error.URLError, OSError, ValueError):
            served = []
        if not served and manifest_total:
            add("服务与磁盘一致", False,
                "本地有模型文件，但服务返回空列表（模型路径错配的典型症状）",
                "修正 Ollama 模型目录后重启服务")

    # 6. WorkBuddy 配置
    if MODELS_JSON.exists():
        try:
            entries = json.loads(MODELS_JSON.read_text(encoding="utf-8"))
            ollama_entries = [
                e for e in entries
                if isinstance(e, dict) and str(e.get("vendor", "")).lower() == "ollama"
            ]
            add("WorkBuddy 模型配置", True,
                f"已配置 {len(ollama_entries)} 个 Ollama 模型（{MODELS_JSON}）")
        except (ValueError, OSError) as exc:
            add("WorkBuddy 模型配置", False, f"models.json 解析失败: {exc}",
                "手动检查该文件")
    else:
        add("WorkBuddy 模型配置", False, f"未找到 {MODELS_JSON}", "运行本脚本完成接入")

    # 7. 硬件
    hw = run_python(SCRIPT_DETECT, [], timeout=120)
    if hw.get("ok") and hw.get("ram_gb"):
        vram = hw.get("vram_gb")
        vram_text = f"{vram} GB" if vram else "未知（Windows 内置接口可能封顶 4 GiB）"
        add("硬件检测", True,
            f"{hw.get('os', '?')} · 内存 {hw['ram_gb']} GB · 显存 {vram_text}")
        report["summary"]["hardware"] = hw
    else:
        add("硬件检测", False, hw.get("error") or "探测失败", None)
        report["summary"]["hardware"] = hw

    report["summary"]["service_online"] = online
    report["summary"]["models_dir"] = str(models_dir) if models_dir else None
    report["summary"]["model_count"] = manifest_total
    return report


# --------------------------------------------------------------------------
# 修复
# --------------------------------------------------------------------------
def repair_models_path(target_dir: Path) -> dict[str, Any]:
    """把 Ollama 模型目录修正到 target_dir。

    Windows 桌面版把该路径存在 %LOCALAPPDATA%\\Ollama\\db.sqlite 的 settings.models 列，
    该列优先于 OLLAMA_MODELS 环境变量。修复前先备份数据库。
    """
    result: dict[str, Any] = {"applied": False, "notes": []}
    target = str(target_dir).replace("\\", "/")

    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        db = Path(local) / "Ollama" / "db.sqlite" if local else None
        if db and db.exists():
            backup = backup_file(db)
            if backup:
                result["notes"].append(f"已备份数据库: {backup}")
            try:
                con = sqlite3.connect(str(db))
                try:
                    con.execute("UPDATE settings SET models = ?", (target,))
                    con.commit()
                finally:
                    con.close()
                result["applied"] = True
                result["notes"].append(f"已把 db.sqlite 的 models 设为 {target}")
            except sqlite3.Error as exc:
                result["notes"].append(f"写入 db.sqlite 失败: {exc}")
        else:
            result["notes"].append("未找到 Ollama 桌面版数据库，仅设置环境变量")

    # 环境变量（对 CLI 版本生效，对桌面版优先级较低）
    result["env_applied"] = True
    result["notes"].append(
        f"如需命令行版本一致，请在系统环境变量中设置 OLLAMA_MODELS={target}")

    result["restart_required"] = True
    result["notes"].append("请完全退出 Ollama 后重新启动，使新路径生效")
    return result


# --------------------------------------------------------------------------
# 接入 WorkBuddy
# --------------------------------------------------------------------------
def write_workbuddy_model(tag: str, context: int = 4096,
                          output: int = 2048, supports_images: bool = False,
                          supports_reasoning: bool = False) -> dict[str, Any]:
    """把本地模型写入 ~/.workbuddy/models.json（先备份，已存在则更新）。"""
    entry = {
        "id": tag,
        "name": tag,
        "vendor": "Ollama",
        "url": "http://localhost:11434/v1/chat/completions",
        "supportsToolCall": True,
        "supportsImages": supports_images,
        "supportsReasoning": supports_reasoning,
        "useCustomProtocol": False,
        "maxInputTokens": context,
        "maxOutputTokens": output,
    }
    entries: list[Any] = []
    if MODELS_JSON.exists():
        backup = backup_file(MODELS_JSON)
        try:
            entries = json.loads(MODELS_JSON.read_text(encoding="utf-8"))
            if not isinstance(entries, list):
                entries = []
        except (ValueError, OSError):
            entries = []
    replaced = False
    for index, item in enumerate(entries):
        if isinstance(item, dict) and item.get("id") == tag:
            entries[index] = entry
            replaced = True
            break
    if not replaced:
        entries.append(entry)
    MODELS_JSON.parent.mkdir(parents=True, exist_ok=True)
    MODELS_JSON.write_text(json.dumps(entries, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    return {"written": True, "replaced": replaced, "entry": entry,
            "path": str(MODELS_JSON),
            "total_entries": len(entries),
            "restart_required": True}


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def run_setup(args: argparse.Namespace) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    report = diagnose(args.base)
    steps.append({"step": "体检", "ok": not report["issues"], "detail": report})

    if args.check_only:
        # 体检本身就是一次完整操作，成功时返回 0
        return {"steps": steps, "report": report, "done": True, "mode": "check"}

    # 只有「模型路径确实有问题」时才自动改写 Ollama 数据库。
    # 其余体检项（如服务未启动、WorkBuddy 未配置）不该触发对本机配置的写入。
    path_issue_names = {"模型目录一致", "服务与磁盘一致"}
    path_issues = [i for i in report["issues"] if i["name"] in path_issue_names]
    if args.repair or path_issues:
        # 盘符变化修复：优先按「卷标识」找回原目录，绝不在磁盘离线时静默回退到 C 盘。
        # 卷标识锚点来自 workmummy 配置（由 set_storage 记录）。
        target = Path(args.models_dir) if args.models_dir else None
        if target is None:
            try:
                import deck_core
                cfg = deck_core.load_config()
                configured = str(cfg.get("storage_dir") or "")
                volume_id = str(cfg.get("storage_volume_id") or "")
                if configured:
                    resolved = storage_volume.resolve_storage(configured, volume_id)
                    target = Path(resolved["path"])
                    if resolved["status"] == "offline":
                        steps.append({
                            "step": "修复模型目录", "ok": False,
                            "detail": {"applied": False, "status": "offline",
                                       "notes": [resolved["message"]]},
                        })
                        target = None
            except Exception:
                target = None
        if target is None:
            target = Path(report["summary"].get("models_dir") or
                          (Path.home() / ".ollama" / "models"))
        repair = repair_models_path(target)
        steps.append({"step": "修复模型目录", "ok": repair["applied"], "detail": repair})
    else:
        steps.append({"step": "修复模型目录", "ok": True,
                      "detail": "未发现模型目录问题，本次不改写 Ollama 配置（--repair 可强制执行）"})

    # 选型
    hw = report["summary"].get("hardware", {})
    recommendation: dict[str, Any] = {}
    if hw.get("ram_gb"):
        # 直接传内存/显存参数，避免中间 JSON 文件
        rec = run_python(SCRIPT_RECOMMEND,
                         ["--ram-gb", str(hw.get("ram_gb", 0)),
                          "--vram-gb", str(_hardware_vram_gb(hw)),
                          "--use", args.use], timeout=120)
        recommendation = rec
        steps.append({"step": "模型选型", "ok": bool(rec.get("ok")),
                      "detail": rec})

    # 已安装的模型：优先复用，避免无谓的重复下载
    installed = _installed_models()
    if args.model:
        chosen: str | None = args.model
        source = "指定"
    elif installed:
        chosen = installed[0]
        source = "已安装模型"
    else:
        chosen = _first_choice(recommendation)
        source = "选型推荐"
    if not chosen:
        steps.append({"step": "模型选型", "ok": False,
                      "detail": "未能确定目标模型，也没有已安装模型可直接接入"})
        return {"steps": steps, "done": False}
    steps.append({"step": "确定目标模型", "ok": True,
                  "detail": f"{chosen}（来源：{source}；已安装模型 {len(installed)} 个）"})

    # 部署
    downloaded = False
    if args.deploy and not _is_installed(chosen, installed):
        manage = run_python(SCRIPT_MANAGE, ["pull", chosen, "--yes"], timeout=3600)
        downloaded = bool(manage.get("ok", True))
        steps.append({"step": f"下载模型 {chosen}", "ok": downloaded, "detail": manage})
    elif args.deploy:
        steps.append({"step": f"下载模型 {chosen}", "ok": True,
                      "detail": "该模型已安装，跳过下载（删除模型后重跑才会重新下载）"})
    else:
        steps.append({"step": f"下载模型 {chosen}", "ok": True,
                      "detail": "未指定 --deploy，本次不下载任何模型"})

    # 接入：只有目标模型确实可用时才写 WorkBuddy 配置。
    # 否则会往模型列表里塞一个指向不存在模型的条目，用户还得手动清理。
    model_available = _is_installed(chosen, installed) or downloaded
    done = True
    if args.connect and model_available:
        write = write_workbuddy_model(chosen, context=args.context,
                                       output=args.output)
        steps.append({"step": "写入 WorkBuddy 模型配置", "ok": write["written"],
                      "detail": write})
    elif args.connect:
        done = False
        steps.append({"step": "写入 WorkBuddy 模型配置", "ok": False,
                      "detail": (f"{chosen} 尚未在本机安装，已跳过写入。"
                                 "请先下载该模型（--deploy），或用 --model 指定已安装的模型")})
    else:
        steps.append({"step": "写入 WorkBuddy 模型配置", "ok": True,
                      "detail": "按 --connect 指令执行，本次跳过"})

    # 验证
    if args.connect and model_available:
        verify = run_python(SCRIPT_VERIFY, ["--model", chosen, "--timeout", "180"],
                            timeout=300)
        steps.append({"step": "连通性验证", "ok": bool(verify.get("ok")),
                      "detail": verify})

    return {"steps": steps, "done": done, "chosen_model": chosen,
            "model_available": model_available, "report": report}


def _is_installed(tag: str, installed: list[str]) -> bool:
    """判断模型是否已在本机安装（兼容省略 tag 的写法）。"""
    if tag in installed:
        return True
    if ":" not in tag and f"{tag}:latest" in installed:
        return True
    return False


def _first_choice(recommendation: dict[str, Any]) -> str | None:
    """从推荐结果里取首选模型 tag。

    recommend_model.py 的 JSON 顶层键为 picks（另有 fast_options / caveats）。
    这里同时兼容几种可能的键名，避免因字段改名而失效。
    """
    for key in ("picks", "recommendations", "models"):
        items = recommendation.get(key)
        if isinstance(items, list) and items:
            first = items[0]
            if isinstance(first, dict):
                tag = first.get("tag") or first.get("model")
                if tag:
                    return tag
            if isinstance(first, str):
                return first
    for key in ("primary", "best", "recommended"):
        value = recommendation.get(key)
        if isinstance(value, str):
            return value
        if isinstance(value, dict):
            tag = value.get("tag") or value.get("model")
            if tag:
                return tag
    return None


def _installed_models() -> list[str]:
    """列出本机已安装的模型 tag（读取 ollama list，不触发任何下载）。"""
    try:
        import manage_models
        return [row["name"] for row in manage_models.parse_ollama_list()]
    except Exception:
        return []


def _hardware_vram_gb(hardware: dict[str, Any]) -> float:
    """从硬件检测结果里取显存（GB）。

    detect_hardware.py 的 JSON 提供 vram_gb；max_reported_vram_gb 与
    gpus[].vram_gb 作为兼容兜底。
    """
    for key in ("vram_gb", "max_reported_vram_gb"):
        value = hardware.get(key)
        if value:
            return float(value)
    gpus = hardware.get("gpus") or []
    values = [float(g["vram_gb"]) for g in gpus if isinstance(g, dict) and g.get("vram_gb")]
    return max(values) if values else 0.0


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Workmummy 一键自动配置本机。")
    parser.add_argument("--check-only", action="store_true", help="只体检，不做任何修改")
    parser.add_argument("--repair", action="store_true", help="修复检测到的环境问题")
    parser.add_argument("--deploy", action="store_true", help="下载选定模型")
    parser.add_argument("--connect", action="store_true", help="写入 WorkBuddy 模型配置")
    parser.add_argument("--yes", action="store_true", help="确认执行修改")
    parser.add_argument("--model", default=None, help="指定模型 tag，缺省用选型结果")
    parser.add_argument("--use", default="general",
                        help="用途偏好: general/chinese/code/reasoning/vision/extreme-light")
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--models-dir", default=None, help="指定 Ollama 模型目录")
    parser.add_argument("--context", type=int, default=4096)
    parser.add_argument("--output", type=int, default=2048)
    parser.add_argument("--json", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not args.check_only and not args.yes:
        if sys.stdin.isatty():
            print("该操作会修改本机配置：可能修复模型目录、拉取模型、写入 WorkBuddy 模型配置。")
            try:
                answer = input("确认执行？输入 y 继续：").strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = ""
            if answer not in ("y", "yes"):
                print("已取消，未做任何修改。")
                return 10
            args.yes = True
        else:
            print("[待确认] 该操作会修改本机配置，加 --yes 执行", file=sys.stderr)
            return 10

    result = run_setup(args)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("done") else 1

    _render(result)
    return 0 if result.get("done") else 1


def _render(result: dict[str, Any]) -> None:
    print("=== Workmummy 环境体检 ===" if result.get("mode") == "check"
          else "=== Workmummy 自动配置 ===")
    for step in result.get("steps", []):
        flag = "完成" if step.get("ok") else "注意"
        print(f"\n[{flag}] {step['step']}")
        detail = step.get("detail")
        if isinstance(detail, dict) and "checks" in detail:
            for check in detail["checks"]:
                mark = "✓" if check["ok"] else "✗"
                print(f"   {mark} {check['name']}：{check['detail']}")
                if not check["ok"] and check.get("fix"):
                    print(f"      → {check['fix']}")
        elif isinstance(detail, dict):
            for key in ("notes", "error", "message"):
                if detail.get(key):
                    print(f"   {detail[key] if isinstance(detail[key], str) else detail[key]}")
            if detail.get("recommendations"):
                for item in detail["recommendations"][:3]:
                    tag = item.get("tag") if isinstance(item, dict) else item
                    print(f"   · {tag}")
    if result.get("chosen_model"):
        print(f"\n目标模型：{result['chosen_model']}")
    if result.get("mode") == "check":
        print("\n体检完成，未做任何修改。发现问题请按上面的修复建议处理，"
              "或运行 setup --yes 执行自动修复与接入。")
    else:
        print("\n后续：完全退出 WorkBuddy（含托盘进程）后重启，"
              "在模型选择器的自定义分组中选用。")


if __name__ == "__main__":
    raise SystemExit(main())
