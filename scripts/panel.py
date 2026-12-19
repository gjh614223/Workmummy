#!/usr/bin/env python3
"""Workmummy 本地管理面板：浏览器里管理本地模型、下载最新版本、卸载、自更新。

只监听 127.0.0.1，不对外暴露。面板提供：
    * 硬件与 Ollama 状态总览
    * 本地模型列表（含"是否有新版本"判定）
    * 从官方库发现并下载模型（含"取最新 tag"）
    * 卸载模型
    * 一键体检 / 一键接入 WorkBuddy
    * Workmummy 技能自身版本检查

用法:
    python panel.py                 # 启动并自动打开浏览器
    python panel.py --port 9000
    python panel.py --no-browser
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import manage_models  # noqa: E402  同目录模块，需要先补 sys.path
from win_subprocess import (  # noqa: E402
    build_creationflags, hidden_startupinfo, run_hidden,
)

VERSION_FILE = SKILL_ROOT / "VERSION"
REPO = "gjh614223/Workmummy"
REF = "main"
DEFAULT_BASE = "http://127.0.0.1:11434"

TASKS: dict[str, dict[str, Any]] = {}
TASK_LOCK = threading.Lock()

# 轻量 TTL 缓存：体检要跑硬件探测、模型比对要访问 registry，
# 面板每 15 秒轮询一次，若不缓存会造成明显卡顿与无谓的外部请求。
CACHE: dict[str, tuple[float, Any]] = {}
CACHE_LOCK = threading.Lock()


def _cached(key: str, ttl: float, factory) -> Any:
    now = time.time()
    with CACHE_LOCK:
        hit = CACHE.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = factory()
    with CACHE_LOCK:
        CACHE[key] = (time.time(), value)
    return value


# --------------------------------------------------------------------------
# 任务执行
# --------------------------------------------------------------------------
def _new_task(name: str) -> str:
    task_id = f"t{int(time.time() * 1000)}"
    with TASK_LOCK:
        TASKS[task_id] = {"name": name, "state": "running", "log": [], "result": None}
    return task_id


def _append(task_id: str, line: str) -> None:
    with TASK_LOCK:
        TASKS[task_id]["log"].append(line.rstrip())


def _finish(task_id: str, state: str, result: Any = None) -> None:
    with TASK_LOCK:
        TASKS[task_id]["state"] = state
        TASKS[task_id]["result"] = result


def _run_ollama_task(task_id: str, args: list[str]) -> None:
    """在后台执行 ollama 命令并把输出实时写进任务日志。"""
    exe = manage_models.find_ollama_exe()
    if not exe:
        _append(task_id, "找不到 ollama 可执行文件。")
        _append(task_id, "请确认 Ollama 已安装；Windows 桌面版默认位于 "
                         "%LOCALAPPDATA%\\Programs\\Ollama\\ollama.exe。")
        _finish(task_id, "error")
        return
    _append(task_id, f"$ ollama {' '.join(args)}")
    try:
        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
            "text": True, "encoding": "utf-8", "errors": "replace", "bufsize": 1,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = build_creationflags(
                detached=False, new_group=False)
            popen_kwargs["startupinfo"] = hidden_startupinfo()
        proc = subprocess.Popen([exe, *args], **popen_kwargs)
    except OSError as exc:
        _append(task_id, f"启动失败: {exc}")
        _finish(task_id, "error")
        return
    assert proc.stdout is not None
    for line in proc.stdout:
        _append(task_id, line)
    code = proc.wait()
    _append(task_id, f"退出码 {code}")
    _finish(task_id, "done" if code == 0 else "error", {"exit_code": code})


def _run_script_task(task_id: str, script: Path, args: list[str]) -> None:
    _append(task_id, f"$ python {script.name} {' '.join(args)}")
    try:
        proc = run_hidden([sys.executable, str(script), *args], timeout=3600)
        for line in (proc.stdout or "").splitlines():
            _append(task_id, line)
        if proc.returncode != 0:
            for line in (proc.stderr or "").splitlines()[:10]:
                _append(task_id, line)
        _finish(task_id, "done" if proc.returncode == 0 else "error",
                {"exit_code": proc.returncode})
    except (OSError, subprocess.SubprocessError) as exc:
        _append(task_id, f"执行失败: {exc}")
        _finish(task_id, "error")


def _run_ollama_sequence(task_id: str, commands: list[list[str]],
                         critical_index: int = -1) -> None:
    """依次执行多条 ollama 命令（例如先 stop 再 rm）。

    必须顺序执行：并发跑会让 rm 先于 stop 落地，文件占用问题依旧。
    critical_index 之前的命令失败不算整体失败。
    """
    exe = manage_models.find_ollama_exe()
    if not exe:
        _append(task_id, "找不到 ollama 可执行文件。")
        _append(task_id, "请确认 Ollama 已安装；Windows 桌面版默认位于 "
                         "%LOCALAPPDATA%\\Programs\\Ollama\\ollama.exe。")
        _finish(task_id, "error")
        return
    failed = False
    for index, args in enumerate(commands):
        _append(task_id, f"$ ollama {' '.join(args)}")
        try:
            proc = run_hidden([exe, *args], timeout=900)
        except (OSError, subprocess.SubprocessError) as exc:
            _append(task_id, f"执行失败: {exc}")
            if index >= critical_index:
                failed = True
            continue
        out = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if out:
            _append(task_id, out)
        _append(task_id, f"退出码 {proc.returncode}")
        if proc.returncode != 0 and index >= critical_index:
            failed = True
    _finish(task_id, "error" if failed else "done")


# --------------------------------------------------------------------------
# 数据聚合
# --------------------------------------------------------------------------
def collect_status(base: str = DEFAULT_BASE) -> dict[str, Any]:
    import auto_setup
    report = _cached("status", 60.0, lambda: auto_setup.diagnose(base))
    return {
        "checks": report["checks"],
        "issues": report["issues"],
        "summary": report["summary"],
    }


def collect_models(base: str = DEFAULT_BASE) -> dict[str, Any]:
    rows = manage_models.parse_ollama_list()
    models_dir = manage_models.effective_models_dir()
    enriched = []
    for row in rows:
        name, tag = manage_models.split_ref(row["name"])
        local_path = manage_models.manifest_path(models_dir, name, tag)
        remote_digest, status = _cached(
            f"digest:{name}:{tag}", 300.0,
            lambda n=name, t=tag: manage_models.registry_digest(n, t, timeout=15))
        local_digest = manage_models.file_digest(local_path)
        if local_digest and remote_digest:
            verdict = "up-to-date" if local_digest == remote_digest else "outdated"
        elif not local_digest:
            verdict = "no-manifest"
        else:
            verdict = "not-in-registry"
        enriched.append({**row, "name": row["name"], "tag": tag,
                         "verdict": verdict, "registry_status": status,
                         "size_gb": manage_models.parse_size_gb(row["size"])})
    return {"models": enriched, "models_dir": str(models_dir)}


def skill_version() -> dict[str, Any]:
    def probe() -> dict[str, Any]:
        local = None
        if VERSION_FILE.exists():
            local = VERSION_FILE.read_text(encoding="utf-8").strip()
        remote = None
        try:
            status, body = manage_models.http_get(
                f"https://raw.githubusercontent.com/{REPO}/{REF}/VERSION", timeout=15)
            if status == 200:
                remote = body.decode("utf-8", "replace").strip()
        except Exception:
            remote = None
        if remote is None:
            state = "unknown"
        elif local and remote == local:
            state = "up-to-date"
        else:
            state = "outdated"
        return {"local": local, "remote": remote, "state": state,
                "up_to_date": state == "up-to-date"}
    return _cached("skill_version", 120.0, probe)


# --------------------------------------------------------------------------
# HTTP 处理
# --------------------------------------------------------------------------
PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Workmummy 管理面板</title>
<style>
:root{--fg:#1f2328;--muted:#656d76;--line:#d8dee4;--bg:#ffffff;--soft:#f6f8fa;--accent:#0969da;--warn:#9a6700;--bad:#cf222e;--good:#1a7f37}
*{box-sizing:border-box}
body{margin:0;font:14px/1.6 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;color:var(--fg);background:var(--bg)}
header{padding:16px 24px;border-bottom:1px solid var(--line);display:flex;align-items:baseline;gap:14px;flex-wrap:wrap}
h1{font-size:16px;margin:0;font-weight:600}
.sub{color:var(--muted);font-size:13px}
main{max-width:1080px;margin:0 auto;padding:20px 24px 60px}
section{border:1px solid var(--line);border-radius:6px;margin-bottom:18px;overflow:hidden}
h2{font-size:13px;margin:0;padding:9px 14px;background:var(--soft);border-bottom:1px solid var(--line);font-weight:600;letter-spacing:.02em}
.body{padding:14px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600;white-space:nowrap}
tr:last-child td{border-bottom:none}
code,.mono{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px}
button{font:inherit;font-size:13px;padding:4px 11px;border:1px solid var(--line);border-radius:5px;background:var(--bg);color:var(--fg);cursor:pointer}
button:hover{background:var(--soft)}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
button:disabled{opacity:.5;cursor:not-allowed}
input,select{font:inherit;font-size:13px;padding:5px 8px;border:1px solid var(--line);border-radius:5px;background:var(--bg);color:var(--fg)}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.kv{display:grid;grid-template-columns:180px 1fr;gap:4px 14px;font-size:13px}
.kv dt{color:var(--muted)}
.kv dd{margin:0}
.ok{color:var(--good)} .bad{color:var(--bad)} .warn{color:var(--warn)} .muted{color:var(--muted)}
pre{background:var(--soft);border:1px solid var(--line);border-radius:5px;padding:10px;font-family:ui-monospace,Consolas,monospace;font-size:12px;max-height:280px;overflow:auto;margin:8px 0 0}
#log{white-space:pre-wrap}
.toast{position:fixed;right:18px;bottom:18px;background:var(--fg);color:#fff;padding:9px 14px;border-radius:6px;font-size:13px;opacity:0;transition:opacity .25s;pointer-events:none;max-width:420px}
.toast.on{opacity:.94}
.pill{display:inline-block;font-size:11px;padding:1px 7px;border-radius:10px;border:1px solid var(--line);color:var(--muted)}
.pill.new{border-color:var(--warn);color:var(--warn)}
.hint{color:var(--muted);font-size:12px;margin:6px 0 0}
</style></head><body>
<header>
  <h1>Workmummy 管理面板</h1>
  <span class="sub" id="hdr">加载中…</span>
  <span style="flex:1"></span>
  <button onclick="refreshAll()">刷新</button>
  <button onclick="runDoctor()">一键体检</button>
  <button class="primary" onclick="runSetup()">修复并接入</button>
</header>
<main>
  <section><h2>环境状态</h2><div class="body"><div id="status">加载中…</div></div></section>

  <section><h2>本地模型</h2><div class="body">
    <div class="row" style="margin-bottom:10px">
      <input id="newmodel" placeholder="模型名，如 qwen3 或 qwen3:8b" style="width:230px">
      <button onclick="showTags()">查看可用版本</button>
      <button onclick="pullLatest()" class="primary">下载最新版本</button>
      <button onclick="checkAll()">检查更新</button>
      <span class="hint" id="modelhint"></span>
    </div>
    <div id="tags"></div>
    <table id="models"><thead><tr>
      <th>模型</th><th>大小</th><th>状态</th><th>操作</th>
    </tr></thead><tbody></tbody></table>
  </div></section>

  <section><h2>任务输出</h2><div class="body"><pre id="log">（暂无任务）</pre></div></section>

  <section><h2>关于本工具</h2><div class="body">
    <dl class="kv">
      <dt>技能版本</dt><dd id="ver">—</dd>
      <dt>模型目录</dt><dd id="mdir">—</dd>
      <dt>接入方式</dt><dd>设置 → 模型 → 自定义模型；Base URL 须以 <code>/v1</code> 结尾，并开启 Tool Calling</dd>
    </dl>
    <p class="hint">面板仅监听本机 127.0.0.1，不对外提供服务。卸载模型会删除本地权重文件。</p>
  </div></section>
</main>
<div class="toast" id="toast"></div>
<script>
const $ = s => document.querySelector(s);
function toast(t){const e=$('#toast');e.textContent=t;e.classList.add('on');clearTimeout(window._tt);window._tt=setTimeout(()=>e.classList.remove('on'),3200);}
async function api(path, opt){
  const r = await fetch(path, opt);
  if(!r.ok) throw new Error('HTTP '+r.status);
  return r.json();
}
async function refreshStatus(){
  const s = await api('/api/status');
  const c = s.checks.map(x=>`<div><span class="${x.ok?'ok':'bad'}">${x.ok?'✓':'✗'}</span> <b>${x.name}</b>：${x.detail}${x.fix?`<div class="hint">→ ${x.fix}</div>`:''}</div>`).join('');
  $('#status').innerHTML = c || '（无检测结果）';
  $('#hdr').textContent = s.summary.service_online ? 'Ollama 在线' : 'Ollama 未连接';
}
async function refreshModels(){
  const d = await api('/api/models');
  $('#mdir').textContent = d.models_dir;
  const tb = $('#models tbody'); tb.innerHTML='';
  const vd = { 'up-to-date':['已是最新','muted'], 'outdated':['有新版本','new'], 'no-manifest':['无 manifest','warn'], 'not-in-registry':['非官方库模型','muted'] };
  for(const m of d.models){
    const [label,cls] = vd[m.verdict]||['—',''];
    const tr=document.createElement('tr');
    tr.innerHTML = `<td class="mono">${m.name}</td><td>${m.size}</td>`+
      `<td><span class="pill ${cls}">${label}</span></td>`+
      `<td><button onclick="updateOne('${m.name}')" ${m.verdict==='outdated'?'':'disabled'}>更新</button> `+
      `<button onclick="removeModel('${m.name}')">卸载</button></td>`;
    tb.appendChild(tr);
  }
}
async function refreshVersion(){
  const v = await api('/api/skill-version');
  let state;
  if(v.state==='up-to-date') state='<span class="ok">已是最新</span>';
  else if(v.state==='unknown') state='<span class="muted">远端版本未知（网络不可达）</span>';
  else state='<span class="warn">可更新（workmummy update）</span>';
  $('#ver').innerHTML = `本地 <code>${v.local||'未知'}</code> · 远端 <code>${v.remote||'未知'}</code> ${state}`;
}
async function refreshAll(){ try{ await refreshStatus(); await refreshModels(); await refreshVersion(); }catch(e){ toast('刷新失败：'+e.message);} }

async function showTags(){
  const m = $('#newmodel').value.trim(); if(!m){toast('请先填写模型名');return;}
  $('#modelhint').textContent='查询中…';
  try{
    const base = m.split(':')[0];
    const d = await api('/api/tags?model='+encodeURIComponent(base));
    $('#tags').innerHTML = `<table><thead><tr><th>tag</th><th>体积</th><th>发布时间</th><th></th></tr></thead><tbody>`+
      d.tags.slice(0,40).map(t=>`<tr><td class="mono">${t.tag}</td><td>${t.size_gb!=null?t.size_gb+' GB':'未知'}</td><td>${t.published||'未知'}</td><td><button onclick="pullExact('${t.tag}')">下载</button></td></tr>`).join('')+
      `</tbody></table>`;
    $('#modelhint').textContent = `共 ${d.tags.length} 个版本`;
  }catch(e){ $('#modelhint').textContent='查询失败'; toast('查询失败：'+e.message); }
}
async function pullLatest(){
  const m = $('#newmodel').value.trim(); if(!m){toast('请先填写模型名');return;}
  $('#modelhint').textContent='查询中…';
  let info;
  try{ info = await api('/api/latest?model='+encodeURIComponent(m.split(':')[0])); }
  catch(e){ $('#modelhint').textContent='查询失败'; toast('查询失败：'+e.message); return; }
  const size = info.size_gb!=null ? (info.size_gb+' GB') : '体积未知';
  const msg = `将下载 ${info.tag}（${size}）\n判定依据：${info.reason||'未说明'}`+
    (info.fit_gb!=null?`\n本机预算约 ${info.fit_gb} GB`:'')+
    (info.ambiguous?'\n注意：官方未区分同批版本发布时间，请先在下方列表核对':'')+
    `\n\n确认下载？`;
  if(!confirm(msg)){ $('#modelhint').textContent='已取消'; return; }
  $('#modelhint').textContent='下载中…';
  const t = await post('/api/pull',{model:info.tag});
  watch(t);
}
async function pullExact(tag){
  const t = await post('/api/pull',{model:tag});
  watch(t);
}
async function updateOne(name){
  const t = await post('/api/update',{model:name});
  watch(t);
}
async function removeModel(name){
  if(!confirm(`确认卸载 ${name}？本地权重文件会被删除。`)) return;
  const t = await post('/api/remove',{model:name});
  watch(t);
}
async function checkAll(){
  const t = await post('/api/check',{});
  watch(t);
}
async function runSetup(){
  const t = await post('/api/setup',{});
  watch(t);
}
async function runDoctor(){
  const t = await post('/api/doctor',{});
  watch(t);
}
async function post(path, body){
  const r = await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  return r.json();
}
function watch(taskId){
  $('#log').textContent='（任务进行中…）';
  const tick = async () => {
    const t = await api('/api/task?id='+encodeURIComponent(taskId));
    $('#log').textContent = (t.log||[]).join('\n');
    if(t.state==='running'){ setTimeout(tick,900); return; }
    toast(t.state==='done'?'任务完成':'任务失败');
    refreshAll();
  };
  tick();
}
refreshAll();
setInterval(refreshStatus, 15000);
</script>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "WorkmummyPanel/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # 静默默认访问日志
        pass

    # -- 响应辅助 --
    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: Any, code: int = 200) -> None:
        self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8", "replace"))
        except ValueError:
            return {}

    # -- 路由 --
    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        path = parsed.path
        try:
            if path in ("/", "/index.html"):
                self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            elif path == "/api/status":
                self._json(collect_status())
            elif path == "/api/models":
                self._json(collect_models())
            elif path == "/api/tags":
                model = (query.get("model") or [""])[0]
                if not model:
                    self._json({"error": "缺少 model 参数"}, 400)
                    return
                tags = manage_models.fetch_model_tags(model, timeout=25)
                self._json({"model": model, "tags": tags})
            elif path == "/api/latest":
                model = (query.get("model") or [""])[0]
                if not model:
                    self._json({"error": "缺少 model 参数"}, 400)
                    return
                base = model.split(":")[0]
                tags = manage_models.fetch_model_tags(base, timeout=25)
                budget = manage_models._hardware_budget()
                chosen = manage_models.pick_latest(tags, fit_gb=budget) or \
                    manage_models.pick_latest(tags)
                if not chosen:
                    self._json({"error": "官方库中未找到可用版本"}, 400)
                    return
                self._json({"model": base, "tag": chosen["tag"],
                            "size_gb": chosen.get("size_gb"),
                            "published": chosen.get("published"),
                            "reason": chosen.get("reason"),
                            "ambiguous": chosen.get("ambiguous"),
                            "fit_gb": budget})
            elif path == "/api/skill-version":
                self._json(skill_version())
            elif path == "/api/task":
                task_id = (query.get("id") or [""])[0]
                with TASK_LOCK:
                    task = TASKS.get(task_id)
                if not task:
                    self._json({"error": "任务不存在"}, 404)
                    return
                self._json(task)
            else:
                self._json({"error": "not found"}, 404)
        except Exception as exc:  # 面板不应因单个接口异常而崩溃
            self._json({"error": str(exc)}, 500)

    def do_POST(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        payload = self._read_json()
        model = str(payload.get("model") or "").strip()
        try:
            if path == "/api/pull":
                if not model:
                    self._json({"error": "缺少 model"}, 400)
                    return
                task_id = _new_task(f"下载 {model}")
                threading.Thread(target=_run_ollama_task,
                                 args=(task_id, ["pull", model]), daemon=True).start()
                self._json({"task": task_id})
            elif path == "/api/pull-latest":
                if not model:
                    self._json({"error": "缺少 model"}, 400)
                    return
                base = model.split(":")[0]
                tags = manage_models.fetch_model_tags(base, timeout=25)
                # 按本机硬件预算过滤，避免直接推荐装不下的版本
                budget = manage_models._hardware_budget()
                chosen = manage_models.pick_latest(tags, fit_gb=budget)
                if not chosen:
                    chosen = manage_models.pick_latest(tags)
                if not chosen:
                    self._json({"error": "官方库中未找到可用版本"}, 400)
                    return
                task_id = _new_task(f"下载 {chosen['tag']}")
                threading.Thread(target=_run_ollama_task,
                                 args=(task_id, ["pull", chosen["tag"]]), daemon=True).start()
                self._json({"task": task_id, "tag": chosen["tag"],
                            "size_gb": chosen.get("size_gb"),
                            "reason": chosen.get("reason"),
                            "fit_gb": budget})
            elif path == "/api/remove":
                if not model:
                    self._json({"error": "缺少 model"}, 400)
                    return
                task_id = _new_task(f"卸载 {model}")
                # 先 stop 再 rm：Ollama 持有权重文件句柄时不先卸载，
                # Windows 上 rm 会因文件占用而失败。stop 失败不算整体失败。
                threading.Thread(target=_run_ollama_sequence,
                                 args=(task_id, [["stop", model], ["rm", model]]),
                                 kwargs={"critical_index": 1}, daemon=True).start()
                self._json({"task": task_id})
            elif path == "/api/update":
                if not model:
                    self._json({"error": "缺少 model"}, 400)
                    return
                task_id = _new_task(f"更新 {model}")
                threading.Thread(target=_run_ollama_task,
                                 args=(task_id, ["pull", model]), daemon=True).start()
                self._json({"task": task_id})
            elif path == "/api/check":
                task_id = _new_task("检查全部模型更新")
                threading.Thread(target=_run_script_task,
                                 args=(task_id, HERE / "manage_models.py",
                                       ["check", "--all", "--json"]), daemon=True).start()
                self._json({"task": task_id})
            elif path == "/api/doctor":
                task_id = _new_task("环境体检")
                threading.Thread(target=_run_script_task,
                                 args=(task_id, HERE / "auto_setup.py",
                                       ["--check-only", "--json"]), daemon=True).start()
                self._json({"task": task_id})
            elif path == "/api/setup":
                # 只做修复与接入，不自动下载模型：下载属于不可逆的带宽/磁盘占用，
                # 必须由用户在下载框里明确指定模型名后再触发。
                task_id = _new_task("修复环境并接入 WorkBuddy")
                threading.Thread(target=_run_script_task,
                                 args=(task_id, HERE / "auto_setup.py",
                                       ["--repair", "--connect", "--yes", "--json"]),
                                 daemon=True).start()
                self._json({"task": task_id})
            else:
                self._json({"error": "not found"}, 404)
        except Exception as exc:
            self._json({"error": str(exc)}, 500)


def main() -> int:
    parser = argparse.ArgumentParser(description="Workmummy 本地管理面板。")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8777)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    try:
        server = ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as exc:
        print(f"[失败] 无法监听 {args.host}:{args.port} — {exc}", file=sys.stderr)
        print("       请用 --port 指定其他端口", file=sys.stderr)
        return 1

    url = f"http://{args.host}:{args.port}/"
    print("=== Workmummy 管理面板 ===")
    print(f"  地址：{url}")
    print("  仅监听本机，按 Ctrl+C 退出")
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
