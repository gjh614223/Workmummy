#!/usr/bin/env python3
"""Workmummy 技能自身的版本检查、更新与卸载。

子命令:
    version      显示本地与远端版本
    check        只检查（退出码 10 表示有���版本）
    update       更新到最新版（覆盖前自动备份到 .backup/）
    uninstall    卸载技能本身（默认保留已下载的模型权重）

远端来源:
    版本号  https://raw.githubusercontent.com/<repo>/<ref>/VERSION
    代码包  https://github.com/<repo>/archive/refs/heads/<ref>.zip

约束:
    * 仅使用 Python 标准库。
    * 自动尊重 HTTPS_PROXY / HTTP_PROXY 环境变量，也可用 --proxy 覆盖。
    * 更新前逐文件备份到 <skill_root>/.backup/<时间戳>/。
    * 不触碰 ~/.workbuddy/models.json，不删除用户下载的模型权重。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

DEFAULT_REPO = "gjh614223/Workmummy"
DEFAULT_REF = "main"
DEFAULT_SKILL_NAME = "workmummy"
SKILL_ROOT_DEFAULT = Path(__file__).resolve().parent.parent


def _plugin_version() -> str:
    version_file = SKILL_ROOT_DEFAULT / "VERSION"
    try:
        if version_file.exists():
            return version_file.read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        pass
    return "0.0.0"


USER_AGENT = (f"Workmummy-SelfUpdate/{_plugin_version()} "
              "(+https://github.com/gjh614223/Workmummy)")


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def _wininet_proxy() -> str | None:
    """读取 Windows 系统代理设置，作为环境变量代理失效时的后备候选。

    这里刻意不 import manage_models：自更新是「技能出问题时唯一的自救手段」，
    保持它对同目录其它模块零依赖。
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
    if "=" in server:
        parts = dict(p.split("=", 1) for p in server.split(";") if "=" in p)
        host = (parts.get("https") or parts.get("http") or "").strip()
    else:
        host = server
    if not host:
        return None
    if not host.startswith(("http://", "https://")):
        host = "http://" + host
    return host


def _proxy_candidates(explicit: str | None) -> list[str | None]:
    candidates: list[str | None] = []
    if explicit:
        candidates.append(explicit)
    for var in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        value = os.environ.get(var, "").strip()
        if value and value not in candidates:
            candidates.append(value)
    system = _wininet_proxy()
    if system and system not in candidates:
        candidates.append(system)
    candidates.append(None)
    return candidates


def _opener(proxy: str | None) -> urllib.request.OpenerDirector:
    if proxy:
        handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    else:
        handler = urllib.request.ProxyHandler()  # 读取环境变量
    return urllib.request.build_opener(handler)


def http_get(url: str, timeout: int = 30, proxy: str | None = None) -> tuple[int, bytes]:
    # 每个代理候选都要新建 Request：urllib 在首次尝试时会把 host /
    # _tunnel_host 改写成该代理的状态，复用同一个 Request 会让后续候选
    # 走错协议（表现为 CONNECT 隧道失败或 SSL EOF）。
    headers = {"User-Agent": USER_AGENT}
    last_error: Exception | None = None
    for candidate in _proxy_candidates(proxy):
        req = urllib.request.Request(url, headers=dict(headers))
        try:
            with _opener(candidate).open(req, timeout=timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError:
            raise  # 服务端有响应，说明链路通，无需换代理
        except (urllib.error.URLError, OSError) as exc:
            last_error = exc
            continue
    raise last_error if last_error else urllib.error.URLError("所有代理候选均失败")


# --------------------------------------------------------------------------
# 版本
# --------------------------------------------------------------------------
def parse_version(text: str | None) -> tuple[int, int, int] | None:
    if not text:
        return None
    match = re.search(r"v?(\d+)\.(\d+)\.(\d+)", text.strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def compare_versions(a: str | None, b: str | None) -> int | None:
    """比较两个版本号。a 比 b 新返回 1，相等返回 0，旧返回 -1；无法比较返回 None。"""
    va, vb = parse_version(a), parse_version(b)
    if va is None or vb is None:
        return None
    return (va > vb) - (va < vb)


def read_local_version(skill_root: Path) -> str | None:
    version_file = skill_root / "VERSION"
    if not version_file.exists():
        return None
    text = version_file.read_text(encoding="utf-8").strip()
    return text or None


def fetch_remote_version(repo: str, ref: str, timeout: int = 30,
                         proxy: str | None = None) -> tuple[str | None, str]:
    """返回 (版本文本, 状态)。状态取值 ok / unreachable / http-xxx / missing。"""
    url = f"https://raw.githubusercontent.com/{repo}/{ref}/VERSION"
    try:
        status, body = http_get(url, timeout=timeout, proxy=proxy)
    except urllib.error.HTTPError as exc:
        return None, f"http-{exc.code}"
    except (urllib.error.URLError, OSError) as exc:
        return None, f"unreachable: {exc}"
    if status != 200:
        return None, f"http-{status}"
    text = body.decode("utf-8", "replace").strip()
    return (text or None), ("ok" if text else "missing")


# --------------------------------------------------------------------------
# 更新
# --------------------------------------------------------------------------
def download_repo_zip(repo: str, ref: str, dest: Path, timeout: int = 120,
                      proxy: str | None = None) -> Path:
    """下载仓库 zip 并解压，返回其中含 SKILL.md 的那一层目录。"""
    url = f"https://github.com/{repo}/archive/refs/heads/{ref}.zip"
    archive = dest / "repo.zip"
    try:
        status, body = http_get(url, timeout=timeout, proxy=proxy)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"下载仓库失败：HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise RuntimeError(f"下载仓库失败：{exc}") from exc
    if status != 200:
        raise RuntimeError(f"下载仓库失败：HTTP {status}")
    archive.write_bytes(body)

    extract_dir = dest / "extracted"
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        zf.extractall(extract_dir)

    for candidate in sorted(extract_dir.rglob("SKILL.md")):
        return candidate.parent
    raise RuntimeError("压缩包中没有找到 SKILL.md")


def apply_update(src: Path, skill_root: Path) -> list[str]:
    """把 src 下的文件覆盖到 skill_root，先备份被覆盖的文件。"""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_root = skill_root / ".backup" / stamp
    updated: list[str] = []

    for src_file in sorted(src.rglob("*")):
        if not src_file.is_file():
            continue
        rel = src_file.relative_to(src)
        if rel.parts and rel.parts[0] in (".git", ".backup", "__pycache__"):
            continue
        dest = skill_root / rel
        if dest.exists():
            backup_path = backup_root / rel
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(dest, backup_path)
            except OSError:
                pass
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dest)
        updated.append(str(rel).replace("\\", "/"))
    return updated


def do_update(args: argparse.Namespace) -> dict[str, Any]:
    skill_root = Path(args.skill_root).expanduser()
    local = read_local_version(skill_root)
    remote, status = fetch_remote_version(args.repo, args.ref, args.timeout, args.proxy)

    result: dict[str, Any] = {
        "local_version": local,
        "remote_version": remote,
        "remote_status": status,
        "skill_root": str(skill_root),
        "updated": False,
    }
    if remote is None:
        result["error"] = f"无法获取远端版本（{status}）"
        return result

    cmp = compare_versions(local, remote)
    if cmp is None:
        result["error"] = "版本号无法比较，请人工确认"
        return result
    if cmp >= 0:
        result["message"] = "已是最新版本"
        return result

    result["pending"] = True
    if args.dry_run:
        result["message"] = f"将更新到 {remote}（当前 {local}），dry-run 未实际执行"
        return result
    if not args.yes:
        result["confirm_required"] = True
        result["message"] = f"将更新到 {remote}，加 --yes 执行"
        return result

    with tempfile.TemporaryDirectory(prefix="workmummy-update-") as tmp:
        src = download_repo_zip(args.repo, args.ref, Path(tmp), args.timeout, args.proxy)
        files = apply_update(src, skill_root)
    result["updated"] = True
    result["updated_files"] = files
    result["backup_dir"] = str(skill_root / ".backup")
    result["message"] = f"已更新到 {remote}，共 {len(files)} 个文件"
    return result


def do_check(args: argparse.Namespace) -> dict[str, Any]:
    skill_root = Path(args.skill_root).expanduser()
    local = read_local_version(skill_root)
    remote, status = fetch_remote_version(args.repo, args.ref, args.timeout, args.proxy)
    cmp = compare_versions(local, remote)
    result = {
        "local_version": local,
        "remote_version": remote,
        "remote_status": status,
        "update_available": bool(cmp is not None and cmp < 0),
        "comparable": cmp is not None,
    }
    if remote is None:
        result["message"] = f"无法获取远端版本（{status}）"
    elif cmp is None:
        result["message"] = "版本号无法比较"
    elif cmp < 0:
        result["message"] = f"有新版本可用：{local} → {remote}"
    else:
        result["message"] = f"已是最新版本（{local}）"
    return result


# --------------------------------------------------------------------------
# 卸载
# --------------------------------------------------------------------------
def _install_record_path() -> Path:
    return Path.home() / ".workbuddy" / DEFAULT_SKILL_NAME / "install-record.json"


def _load_install_record() -> dict:
    path = _install_record_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def do_uninstall(args: argparse.Namespace) -> dict[str, Any]:
    skill_root = Path(args.skill_root).expanduser()

    # 卸载目标优先级：安装记录指向的「已安装副本」 > 传入的 skill_root。
    # 直接在源码检出目录里执行 uninstall 时，必须删的是装到 WorkBuddy 里的那份，
    # 而不是把源码仓库删掉。
    record = _load_install_record()
    recorded_dir = record.get("skill_dir")
    if recorded_dir and (Path(recorded_dir) / "SKILL.md").exists():
        target = Path(recorded_dir)
    else:
        target = skill_root

    # 安全阀：源码检出目录（带 .git）不是已安装副本，除非 --force 否则拒绝删除
    if (target / ".git").exists() and not args.force:
        return {
            "ok": False,
            "error": (f"{target} 是源码检出目录（含 .git），不是已安装副本，已拒绝删除。"
                      "如确需删除请加 --force。"),
            "skill_root": str(skill_root),
            "target": str(target),
            "notes": [],
        }

    notes = [
        f"将删除技能目录：{target}",
        "将删除命令行入口与 PATH 条目",
        "已下载的模型权重默认保留（模型归 Ollama 管理）",
        "不会修改 workbuddy/models.json",
    ]
    result: dict[str, Any] = {"skill_root": str(skill_root), "target": str(target),
                               "notes": notes}
    if not args.yes:
        result["confirm_required"] = True
        result["message"] = "加 --yes 执行卸载"
        return result

    # 卸载的完整动作（技能目录 + 命令行入口 + PATH + 注册表卸载项）由安装器
    # 统一执行，避免两处逻辑不一致导致残留。
    installer = Path(__file__).with_name("installer.py")
    if installer.exists():
        cmd = [sys.executable, str(installer), "uninstall", "--target", str(target), "--yes"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=180)
            payload: dict[str, Any] = {}
            try:
                payload = json.loads(proc.stdout or "{}")
            except ValueError:
                payload = {}
            result["removed"] = payload.get("removed", [])
            result["installer_notes"] = payload.get("notes", [])
            if not payload.get("ok", False):
                result["ok"] = False
                result["error"] = "; ".join(payload.get("errors", [])) or "卸载未完全成功"
                result["message"] = "卸载未完全成功"
                return result
            result["ok"] = True
            result["message"] = "已卸载技能"
            return result
        except (OSError, subprocess.SubprocessError) as exc:
            result["ok"] = False
            result["error"] = f"调用安装器失败：{exc}"
            return result

    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    result["ok"] = True
    result["removed"] = [str(target)]
    result["message"] = "已卸载技能目录"
    result["note_models_kept"] = True
    return result


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Workmummy 技能自身的版本管理与卸载。")
    parser.add_argument("--skill-root", default=str(SKILL_ROOT_DEFAULT),
                        help="技能根目录（默认是本脚本的上级目录）")
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--ref", default=DEFAULT_REF)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--proxy", default=None, help="代理地址，如 http://127.0.0.1:7890")
    parser.add_argument("--json", action="store_true")

    sub = parser.add_subparsers(dest="command", required=True)

    p_version = sub.add_parser("version", help="显示本地与远端版本")
    p_version.set_defaults(func=do_check)

    p_check = sub.add_parser("check", help="检查是否有新版本")
    p_check.set_defaults(func=do_check)

    p_update = sub.add_parser("update", help="更新到最新版")
    p_update.add_argument("--yes", action="store_true")
    p_update.add_argument("--dry-run", action="store_true")
    p_update.set_defaults(func=do_update)

    p_uninstall = sub.add_parser("uninstall", help="卸载技能本身")
    p_uninstall.add_argument("--yes", action="store_true")
    p_uninstall.add_argument("--force", action="store_true",
                             help="允许删除源码检出目录（默认拒绝）")
    p_uninstall.set_defaults(func=do_uninstall)

    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        result = args.func(args)
    except RuntimeError as exc:
        if args.json:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[失败] {exc}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError) as exc:
        if args.json:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[失败] {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        _render(args, result)

    if result.get("error"):
        return 1
    if result.get("confirm_required"):
        return 10
    if args.command in ("check", "version"):
        # 远端版本拿不到时不能声称"已是最新"，按失败处理
        if result.get("remote_version") is None:
            return 1
        if result.get("update_available"):
            return 10
    return 0


def _render(args: argparse.Namespace, result: dict[str, Any]) -> None:
    if args.command in ("version", "check"):
        print("=== Workmummy 技能版本检查 ===")
        print(f"本地版本：{result.get('local_version') or '未知'}")
        print(f"远端版本：{result.get('remote_version') or '未知（' + str(result.get('remote_status')) + '）'}")
        print(f"结论：{result.get('message', '')}")
    elif args.command == "update":
        print("=== Workmummy 技能更新 ===")
        print(f"本地版本：{result.get('local_version') or '未知'}")
        print(f"远端版本：{result.get('remote_version') or '未知'}")
        if result.get("error"):
            print(f"[失败] {result['error']}")
            return
        if result.get("confirm_required"):
            print(f"[待确认] {result['message']}")
            return
        print(f"[完成] {result.get('message')}")
        if result.get("updated_files"):
            print(f"  覆盖 {len(result['updated_files'])} 个文件，备份目录：{result.get('backup_dir')}")
    elif args.command == "uninstall":
        print("=== Workmummy 技能卸载 ===")
        if result.get("error"):
            print(f"[失败] {result['error']}")
            return
        if result.get("confirm_required"):
            for note in result.get("notes", []):
                print(f"  - {note}")
            print("[待确认] 加 --yes 执行卸载")
            return
        print(f"[完成] {result.get('message')}")
        for note in result.get("notes", []):
            print(f"  · {note}")


if __name__ == "__main__":
    raise SystemExit(main())
