---
name: workmummy
description: 把本机变成离线可用的本地大模型服务并接入 WorkBuddy，同时提供模型的全生命周期管理——随时下载官方库最新版本、检测并更新到新版本、卸载模型、一键体检并自动配置个人电脑（检测硬件、修复模型目录、选型、部署、写入 WorkBuddy 配置）、WorkBuddy 内置的模型下载管理界面（MCP：选择配置模型与存储位置、开始/暂停/取消下载、查看进度速度状态错误、已下载列表）、🐱 桌面悬浮助手（始终置顶、点击切换主模型/停止当前模型/加载其他模型/备用池联合多模型）、本地网页管理面板、以及 Workmummy 自身的版本更新与卸载。当用户提出"部署本地大模型""本地跑模型""接入 Ollama""根据电脑配置推荐模型""离线/隐私运行模型""零成本用模型""下载最新模型""更新模型""卸载模型""管理本地模型""打开模型下载管理器""管理模型下载""查看下载进度""配置模型存储位置""打开模型面板""切换模型""停止模型""猫咪悬浮窗""打开悬浮助手""管理模型池""安装 Ollama""自动安装 Ollama""更新 Workmummy""卸载 Workmummy"等需求时使用本技能。
agent_created: true
version: 1.4.0
license: MIT
---

# Workmummy — WorkBuddy 本地大模型插件

## 概述

把一台普通电脑变成可离线运行、零 Token 费用的本地大模型服务，并接入 WorkBuddy 作为自定义模型底座。除首次部署外，本技能还负责模型的全生命周期：**下载官方库最新版本 → 检测并更新到新版本 → 卸载清理**，以及**一键体检并自动配置个人电脑**，并提供**本地网页管理面板**与**技能自身的更新与卸载**。

核心链路为：体检 → 硬件检测 → 模型选型 → Ollama 部署 → WorkBuddy 接入 → 真实任务验证 → 日常版本管理。

本技能只推荐**免费、可本地运行**的开源/开放权重模型。模型许可证并非统一为 MIT：脚本与本技能代码采用 MIT，模型自身许可证逐项标注于 `references/model_catalog.md`，部署前须向用户如实说明。

## 适用边界

- WorkBuddy 官方支持通过 Ollama 本地部署接入自定义模型，Ollama 默认监听 `11434` 端口并提供兼容 OpenAI 协议的接口。此为官方文档所述事实。
- 数据不出本机、内网合规、离线可用、零 API 费用是官方列出的适用场景。
- 若用户追求最强能力且本机硬件不足，应如实告知本地模型的规模上限，不夸大效果。
- "最新版本"的判定基于 Ollama 官方模型库页面公布的发布时间与本地 manifest 摘要比对（见步骤 7），属工程判定而非官方版本号承诺；自定义模型不在官方库中，只能标记为"无法比对"。

## 四种使用入口

| 入口 | 场景 | 触发方式 |
|---|---|---|
| 对话 | 一次性部署、排错、问答 | 在 WorkBuddy 对话里说"根据我的电脑配置部署本地大模型"等自然语言 |
| 桌面应用 | 日常查看、布置、配置与下载模型 | 双击桌面图标「workmummy」，或点悬浮猫菜单的「🗂 打开 workmummy」 |
| 命令行 | 批处理、自动化、脚本编排 | `workmummy <子命令>`（安装器生成入口，见 `bin/`） |
| 本地面板 | 日常管理、图形化下载与卸载 | `workmummy panel`，浏览器访问 `http://127.0.0.1:8777/` |

四者共用同一套脚本，能力等价。面板只监听 `127.0.0.1`，不对外提供服务。

## 工作流

### 步骤 0：体检（所有操作的统一入口）

```bash
python scripts/auto_setup.py --check-only
```

一次性给出：Python 版本、Ollama 是否安装与服务可达性、模型目录与 manifest 是否一致、WorkBuddy 已有模型配置数量、硬件概览。每项都给出"是/否 + 结论 + 修复动作"。

**先体检再动手。** 任何写操作前必须先跑这一步，并如实转述结论；不要在未体检的情况下直接假设环境正常。

### 步骤 1：检测硬件

```bash
python scripts/detect_hardware.py
```

- 脚本检测：操作系统、架构、CPU、内存总量、GPU 名称与显存、磁盘可用空间、是否已安装 Ollama。
- Windows 上优先用 PowerShell/CIM，macOS 用 `sysctl`，Linux 读 `/proc` 并尝试 `nvidia-smi`；任一探测失败时降级为"未知"，不得臆造数值。
- 将输出保存为 `hardware.json` 供步骤 2 使用：`python scripts/detect_hardware.py --json hardware.json`。

### 步骤 2：按配置推荐模型

```bash
python scripts/recommend_model.py --hardware hardware.json
```

- 推荐逻辑基于显存/统一内存双预算（全显存快档 / 显存+内存混合档），并参考 `references/model_catalog.md` 的硬件对照表。
- 输出：首选模型、备选模型、Ollama 拉取命令、预期可运行的量化级别、许可证标注、风险提示。
- 询问用户用途偏好（中文对话 / 代码 / 数学推理 / 多模态识图 / 极致轻量），据此在同等硬件档位内调整推荐。
- **必须**把每个候选模型的许可证如实告知用户，并说明"开放权重 ≠ 开源"，Apache 2.0 / MIT 与其他社区条款的区别。

### 步骤 3：确认并部署

1. 向用户展示推荐结果、下载体积、许可证，取得明确同意后再下载（模型可达数十 GB，属不可逆的带宽/磁盘占用）。
2. 按用户操作系统安装 Ollama，具体命令见 `references/installation.md`：
   - Windows：图形安装向导在检测到未安装时会提供"自动安装 Ollama"按钮，
     后台调用官方脚本 `irm https://ollama.com/install.ps1 | iex`（下载、验签、
     静默安装，约 200MB，需联网）；也可命令行直接运行 `python scripts/ollama_setup.py`
     完成检测与安装，`ollama_setup.install()` 支持 `proxy` 参数覆盖代理。
   - macOS：官方 pkg 或 Homebrew。
   - Linux：官方 install.sh。
3. 拉取所选模型：`ollama pull <模型名>`（例如 `ollama pull qwen3:8b`）。
4. 如需多模型并发、显存吃紧或上下文长度调整，按 `references/installation.md` 的环境变量说明设置。

### 步骤 4：验证本地服务

```bash
python scripts/verify_ollama.py --model <模型名>
```

- 检查 `http://127.0.0.1:11434/v1/models` 是否返回模型列表（OpenAI 兼容端点）。
- 发起一次最小 chat 请求确认推理可用。
- 脚本已处理 Ollama 的隐式 `:latest` 标签（`my-model` 与 `my-model:latest` 等价），并区分四类故障：`model_quality`、`load_timeout`、`service_unreachable`、`http_error`。
- 输出 `ollama ps` 判读方式：`100% GPU` 为全显存，`100% CPU` 为纯内存，混合为部分卸载。

### 步骤 5：接入 WorkBuddy

可一键完成：

```bash
python scripts/auto_setup.py --connect --yes
```

- 该命令**只为已安装（或刚下载完成的）模型**写入配置。目标模型不存在时会跳过并说明原因，不会在模型列表里留下不可用的条目。
- `--connect` 只写配置，不下载模型；要一并下载加 `--deploy`。

或按 `references/workbuddy_setup.md` 手动配置。要点（官方事实）：

- 入口：设置 → 模型 → 自定义模型 → 添加模型；或在对话模型选择器点"配置自定义模型"。
- 供应商选 **Ollama**；接口地址填 `http://127.0.0.1:11434/v1`（须以 `/v1` 结尾）。
- 模型名必须与 `ollama list` 输出的 tag **完全一致**。
- 本地 Ollama 不需要 API Key，不被"未配置 API Key"限制影响。
- Agent 能力依赖工具调用：**必须开启 Tool Calling（工具调用）开关**，否则退化为纯聊天。
- 按模型上下文设置输入/输出上限；先点"测试连接"，成功后再保存；保存后重启客户端并在模型选择器切换。
- 配置保存在本地 `workbuddy/models.json`（历史路径 `~/.codebuddy/models.json` 仍兼容），不上传云端。

### 步骤 6：真实任务验证

- 不用"你好"这类短提示验收。用一次需要读取本地文件或调用工具的任务，观察工具调用循环是否跑通。
- 若出现无输出、400/404、上下文截断，按 `references/workbuddy_setup.md` 的排错清单逐项检查。

### 步骤 7：模型版本管理（下载最新 / 更新 / 卸载）

```bash
python scripts/manage_models.py list                    # 本机已安装模型 + manifest 状态
python scripts/manage_models.py discover                # 官方库可下载的模型家族
python scripts/manage_models.py tags qwen3              # 某模型全部可用 tag（体积、发布时间）
python scripts/manage_models.py latest qwen3            # 选"最新"的一个 tag
python scripts/manage_models.py check --all             # 检查全部本地模型是否有新版本
python scripts/manage_models.py pull qwen3 --latest --yes
python scripts/manage_models.py update --all --yes      # 有更新的自动重下
python scripts/manage_models.py remove qwen3:8b --yes   # 卸载模型
```

- **最新版本判定**：从 `https://ollama.com/library/<model>/tags` 取全部 tag 的发布时间与体积；先排除量化与衍生变体（`-q4_K_M`/`-fp16`/`-instruct`/`-thinking`/日期快照如 `-2507`），再优先取官方标注 `latest` 的 tag（官方对该家族的推荐版本）；没有该标记时取发布时间最近的一组，同组内按参数量取最大并标记为"存在歧义"。官方库对同一家族的发布时间粒度很粗（常统一显示 "1 year ago"），因此不得声称"按发布时间精确排序"。
- **是否已更新判定**：取本地 manifest 文件的 SHA-256，与官方 registry `https://registry.ollama.ai/v2/library/<model>/manifests/<tag>` 返回的 manifest 字节 SHA-256 比对，两者一致即为"已是最新"。本地 manifest 缺失时在 Ollama 0.40.x 位于 `models/manifests-v2/ollama.com/library/<name>/<tag>`，旧版本位于 `models/manifests/registry.ollama.ai/library/<name>/<tag>`。
- 自定义模型（非官方库命名空间）无法比对，如实标记为"无法比对 / 非官方库模型"，不要猜测。
- 破坏性操作（`remove`、覆盖式 `update`、`pull`）必须带 `--yes`；脚本在缺少 `--yes` 时只输出待确认清单并以退出码 10 结束。

### 步骤 8：WorkBuddy 内置下载管理界面（MCP）

WorkBuddy 通过 `~/.workbuddy/mcp.json` 自动加载 `workmummy` MCP 服务器（`scripts/model_manager_mcp.py`）。该服务器是由 WorkBuddy 主进程拉起的 stdio 子进程：主程序启动时自动加载，运行期间持续可用，主程序退出时 stdin 关闭、服务器随即停止全部下载并退出。它不打开独立窗口，不阻塞 WorkBuddy 原有操作。

当用户要求"打开模型下载管理器""管理模型下载""查看下载进度""配置模型存储位置"等时，使用下列 MCP 工具（前缀 `mcp__workmummy__`），并在对话中用表格/进度条把结果可视化：

| 工具 | 用途 | 关键参数 |
|---|---|---|
| `models_list` | 已下载模型列表（名称、体积、manifest 状态、模型目录） | 无 |
| `models_catalog` | 官方库可下载模型家族 | `timeout` |
| `models_tags` | 某家族全部 tag（体积、发布时间） | `model` |
| `download_start` | 后台开始下载，返回任务 ID | `model`（精确 tag） |
| `download_status` | 查看进度%、速度、剩余时间、状态、错误信息 | `task_id`（可选） |
| `download_pause` | 暂停正在下载的任务 | `task_id` |
| `download_resume` | 恢复暂停/失败/已取消的任务 | `task_id` |
| `download_cancel` | 取消任务 | `task_id` |
| `storage_info` | 查看当前模型存储目录与 `OLLAMA_MODELS` | 无 |
| `storage_set` | 保存模型存储目录到配置（需重启 Ollama 生效） | `path` |

使用规范：

1. **开始下载前先确认**：`download_start` 会实际占用带宽和磁盘，须先向用户报出模型名与体积并取得同意。
2. **状态透明**：`download_status` 返回的 `state`（queued/running/paused/completed/failed/cancelled）、`progress`、`speed`、`eta`、`error` 必须如实展示，不得隐藏错误。
3. **暂停/取消的语义**：Ollama 的 `pull` 不支持真正的断点暂停；`download_pause` 终止底层进程并标记 paused，`download_resume` 会重新开始该 pull（Ollama 自身会复用已缓存的分层，不会从头下载全部字节）。须向用户说明这一实现边界。
4. **存储位置**：`storage_set` 只把路径写入 `~/.workbuddy/workmummy/config.json`，不修改 Ollama 数据库，也不伪造 `OLLAMA_MODELS` 已生效；须提示用户重启 Ollama 后才会生效。
5. **界面呈现**：用 `show_widget` 把 `download_status` 的任务列表渲染为进度条与状态徽标，把 `models_list` 渲染为表格；错误信息用醒目样式单独列出，不自动消失。
6. **生命周期**：不自行启动该 MCP 服务器进程，也不把它当作独立程序运行；它由 WorkBuddy 管理。若工具不可用，提示用户完全退出 WorkBuddy（含托盘）后重启，使 `mcp.json` 生效。

### 步骤 8b：本地管理面板（可选，独立浏览器）

```bash
python scripts/panel.py            # 启动并自动打开浏览器
```

面板功能：环境状态总览、本地模型列表（含"是否有新版本"标记）、按模型名查询可用版本并下载最新、卸载模型、检查全部模型更新、一键体检并接入、查看技能自身版本。仅监听 `127.0.0.1`，默认端口 8777（`--port` 可改）。面板中的下载与卸载操作会在后台执行，输出实时显示在"任务输出"区。此面板是独立程序，与上一节的 MCP 内置界面二选一使用。

### 步骤 8c：🐱 桌面悬浮助手（始终可见的模型池管理器）

**安装方式（推荐）**：解压 zip 后双击 `install.bat`，会打开图形安装向导——先弹窗提示强制退出 WorkBuddy（含托盘），点「我已退出，开始安装」后自动完成安装，弹窗显示 `OK: true`，并**立即拉起悬浮猫**（无需等重启）。若无带 tkinter 的 Python，向导自动降级为命令行安装并显示 `OK: true`。

安装时会自动注册开机自启，重启 WorkBuddy 后猫咪图标也会悬浮在桌面（置顶、可拖拽、右键退出）。点击猫咪弹出菜单：

- **🔄 切换主模型**：从备用池或已下载模型中选择新的主模型。
- **■ 停止当前模型**：列出 `ollama ps` 中运行的模型，选择停止。
- **▼ 加载 / 下载其他模型**：输入模型名后台 `ollama pull`，下载窗口显示实时百分比与速度，完成后写入备用池；已下载模型可直接设为主模型。
- **⭐ 备用池管理**：添加/移除模型，实现多模型联合待命、随时切换。
- **🗂 打开 workmummy**：打开桌面应用主窗口（见步骤 8d）。
- **🚀 多模型推理**：打开多模型推理结果面板。

菜单底部常驻**状态区**：每次操作的结果都写在这里（成功/失败原因、下载百分比），菜单刷新不会把状态冲掉。

配置存 `~/.workbuddy/workmummy/cat-companion.json`（`primary` 主模型 + `pool` 备用池，未知字段保留、写前备份）。手动启动：`python scripts/cat_companion.py`（需带 tkinter 的 Python；安装器会自动找一个）。**悬浮助手只管理 Ollama 模型与本地配置，不改动 WorkBuddy 自身配置。**

### 步骤 8d：🗂 workmummy（桌面应用，双击启动）

安装时会在**桌面**和**开始菜单**创建带图标的快捷方式「workmummy」，双击即可打开主窗口（不弹命令行黑窗）。重复双击不会开出第二个窗口，会把已有窗口置前。

```bash
python scripts/model_deck.py        # 手动启动主窗口
python scripts/desktop_shortcut.py --install     # 重建桌面图标
python scripts/desktop_shortcut.py --uninstall   # 移除桌面图标
```

主窗口六个页签：

1. **硬件与匹配** —— 探测 CPU/内存/显存/磁盘，按预算口径（显存×0.85 全显存档、系统内存×0.6 卸载档）给出推荐模型、推荐**版本**（从官方库按体积筛选）、匹配度与匹配依据；匹配结果表同时给出**推理能力**（专精/支持/未标注）与**视频/视觉**（视觉理解/官方未公开）两列定性指标，来源于本机选型表 `strengths`/`note` 标注，非官方评分；Ollama 官方不发布能力打分，且无视频剪辑字段，`vision` 仅表示图像理解。打开即自动匹配一次。
2. **模型库与版本** —— 浏览官方库模型家族与各家族可用 tag（体积/发布时间/latest 标记），选中后写入顶部「当前选择」。
3. **下载任务** —— 实时进度、速度、剩余时间，支持暂停/继续/取消/重试；勾选「下载完成后安装到 WorkBuddy 并验证调用」后，任务完成即写入 `~/.workbuddy/models.json`，核对列表条目，并调用本地 OpenAI 兼容端点做一次最小 chat 验证；也可对已完成任务点「安装所选到 WorkBuddy」。结果显示在任务详情，状态栏会提示 WorkBuddy 界面需重启才会刷新模型选择器。
4. **官方热门模型** —— 官方公开目录的全量模型（当前 278 个），支持关键词、能力标签、仅看已安装筛选，多字段排序与分页；每行展示**最低内存/显存估算**，「全部匹配本机」按钮一次性把全部模型按本机预算分为推荐 / 可用 / 不足 / 无法估算；点选后展示官方公开详情、估算口径与来源链接，并可直接下载、导入到 WorkBuddy 模型库。详见下方「数据来源与导入规则」。
5. **已安装与布置** —— 分两栏显示本机模型：**左栏「已安装模型」= 已下载且已加入 WorkBuddy 模型清单（`~/.workbuddy/models.json`）**，**右栏「未安装」= 已下载但尚未加入清单**；下载好但未安装的模型只留在右栏，不会出现在左栏。已安装模型可设为主模型、加入/移出备用池、删除模型、打开模型目录；右键任一栏模型选择「导入到 WorkBuddy 模型清单 / 加入 WorkBuddy 模型清单」，可直接写入 `~/.workbuddy/models.json`（写前备份、按 id/name 去重），能力标记与 context 只取本机官方缓存，缓存缺失则保守默认，不臆造。导入成功后自动刷新，模型从右栏移入左栏。
6. **设置** —— 模型存储目录（写入用户环境变量 `OLLAMA_MODELS`，并提示环境变量与 Ollama Desktop 数据库不一致的情况）、推理超时、并发数、悬浮助手开机自启、重建桌面图标，以及**界面语言**。
   - 界面语言：下拉框列出 30 种语言（简体中文 / English / 日本語 / 한국어 / Français / Deutsch / Español / Português / Русский / Italiano / العربية / हिन्दी / Tiếng Việt / ไทย / Bahasa Indonesia / Nederlands / Polski / Türkçe / Українська / 繁體中文 / Svenska / Dansk / Suomi / Norsk / Čeština / Ελληνικά / עברית / فارسی / Bahasa Melayu / Română），点「应用语言」即时切换全界面文案并保存到 `~/.workbuddy/workmummy/ui-language.json`，下次启动自动加载。
   - 翻译覆盖：简体中文为源语言、英文为全量译文；其余 28 种语言提供主界面核心词条（页签名、常用按钮、设置项等），未覆盖文案按「英文 → 简体中文」顺序回退，设置页会明确显示覆盖率标注。技术数据（模型名、版本号、路径、环境变量）不翻译。
   - 实现：`scripts/i18n_core.py` 单一事实源（语言表 + 词库 + 回退 + 持久化 + `I18nStringVar`），`model_deck.py` 启动与切换时调用 `_apply_language()` 递归更新控件文案/表头/菜单/下拉值。

顶部「当前选择」状态条贯穿所有页签：任何页面选中模型后都会显示版本、体积与来源，并可直接「下载所选版本」或「设为主模型」。

列表交互（六个页签通用）：

- **双击下载**：在「硬件与匹配」的推荐行、「模型库与版本」的版本行、「官方热门模型」的模型行双击，直接下载对应版本。
- **右键菜单**：推荐行提供下载 / 查看官方版本 / 加入备用池；版本行提供下载 / 设为主模型 / 加入备用池；任务行提供暂停或继续 / 取消 / 删除任务 / 重新下载 / 安装到 WorkBuddy；热门模型行提供下载 / 导入到模型库；已安装栏模型行提供设为主模型 / 加入或移出备用池 / **导入到 WorkBuddy 模型清单** / 删除模型；未安装栏模型行提供 **加入 WorkBuddy 模型清单** / 删除模型。
- **快捷键**：`Ctrl+D` 下载当前页签所选模型（在任务页签等同于重新下载）、`Ctrl+P` 暂停或继续选中任务、`Ctrl+K` 取消选中任务、`Delete` 在任务页签删除任务记录、在已安装页签删除模型。焦点位于输入框或下拉框时快捷键不触发，保留原生文本编辑行为。
- 删除任务只移除任务记录，不删除已下载的模型文件；删除模型仍二次确认且不可撤销。

按钮触发的子进程（硬件探测、Ollama CLI、悬浮助手、下载、安装向导、Web 面板任务）统一采用无窗口启动策略：优先走 `scripts/win_subprocess.py`，Windows 下使用 `CREATE_NO_WINDOW` 与 `STARTUPINFO(SW_HIDE)`，不会弹出 PowerShell / cmd 控制台；GUI 与悬浮助手均用 pythonw 后台启动。

#### 官方热门模型：数据来源与字段规则

只用官方公开渠道，**缺字段就显示「官方未公开」，不推断、不编造**：

| 字段 | 来源 | 说明 |
|---|---|---|
| 家族名 / 描述 / 能力标签 / 参数标签 / Pulls / Tags 数 / 更新时间 | `https://ollama.com/library` | 官方 library 列表页原始 HTML 解析，含 UTC 精确时间（title 属性） |
| 每个 tag 的体积 / context window / 输入模态 | `https://ollama.com/library/<family>` | 官方详情页 tag 表，是 context 的唯一公开来源；点选模型后按需抓取并缓存 7 天 |
| capabilities[] / size / details | `https://ollama.com/api/tags` | 官方公开 JSON，不要求密钥 |
| 本机是否已安装 | 本地 `ollama list` | 仅标注状态，不改写 |
| 最低内存/显存（估算） | 项目内 `scripts/recommend_model.py` 的 Q4 估算表 + 官方参数标签 | **非官方发布**；表中已有的家族直接取表值，其余按参数规模分段折算，显式标注「估算」 |
| 本机匹配度 | 本机硬件探测 + `recommend_model.budgets()` | 用显存×0.85 全显存档与内存×0.5/0.6 卸载档预算，取能装下的最大参数版本；不承诺一定可跑 |

明确不提供（因为官方不发布）：

- **视频剪辑能力**：Ollama 官方标签体系没有该字段，统一显示「官方未公开」。`vision` 仅表示**视觉理解**，不代表视频剪辑。
- **综合能力评分**：官方不发布打分，本工具不合成任何评分，只展示 Pulls、更新时间、参数规模等可核验指标。
- **逐模型最低硬件门槛**：Ollama library 详情页只发布版本体积、context 与输入模态，FAQ 只说明 `ollama ps` 的 CPU/GPU 加载判读，不发布每个模型的 CPU / RAM / VRAM 最低要求；本工具的「最低配置」列因此明确标注为工程估算，不冒充官方数值。

缓存：目录 24 小时（`~/.workbuddy/workmummy/catalog-models.json`）、详情 7 天（`catalog-details.json`）；「刷新官方数据」强制重抓。官方站点不可用时降级到缓存并提示。

交互：关键词 / 能力标签（tools、thinking、vision、embedding、audio、cloud）/ 仅看已安装筛选；按 Pulls、更新时间、名称、体积、context、参数规模排序（升/降序）；每页 20 条分页。「全部匹配本机」读取当前硬件画像（120 秒缓存，可用顶部刷新强制重探），遍历全部家族写入匹配列，不逐模型联网查询；参数规模缺失时显示「官方未公开 / 无法估算」。

#### 下载完成后导入到第三方模型库

| 目标 | 支持情况 | 落盘位置与行为 |
|---|---|---|
| WorkBuddy | 支持 | `~/.workbuddy/models.json`（数组，字段 id/name/vendor/url/supportsToolCall/supportsImages/supportsReasoning/useCustomProtocol/maxInputTokens/maxOutputTokens）；写前生成 `.json.bak`，按 id/name 去重，保留未知字段；导入后需**完全重启 WorkBuddy**（含托盘）生效 |
| 豆包（桌面端） | **不支持自动导入** | 公开渠道未见自定义模型端点/本地模型导入接口；本工具如实标注「官方未开放」，不写任何文件、不伪造成功 |

能力映射只来自官方标签：`tools`→supportsToolCall，`vision`→supportsImages，`thinking`→supportsReasoning；官方 context 缺失时保守用 4096（Ollama 官方 FAQ 默认值），不臆造更大值。

状态流转：`未下载 → 可导入 → 导入中 → 已导入（需重启）/ 已存在跳过 / 导入失败 / 官方未开放`。状态记录落盘 `~/.workbuddy/workmummy/catalog-imports.json`，在详情面板与「查看导入状态」中显示。

异常：重复添加→跳过且不改动原条目；下载失败→错误原文记录并可重试；兼容异常→字段校验不通过时失败并提示，绝不静默成功。

### 步骤 9：技能自身更新与卸载

```bash
python scripts/self_update.py version        # 本地与远端版本
python scripts/self_update.py check          # 只检查，退出码 10 表示有新版本
python scripts/self_update.py update --yes   # 更新到最新版（覆盖前自动备份到 .backup/）
python scripts/self_update.py uninstall --yes # 卸载技能本身
python scripts/installer.py status            # 安装状态
```

- 自更新从 GitHub 仓库 `gjh614223/Workmummy` 的 `main` 分支拉取，替换前把被覆盖文件备份到技能目录的 `.backup/<时间戳>/`。
- 卸载默认**保留**已下载的模型权重（模型归 Ollama 管理），只删除技能目录、命令行入口、PATH 条目与卸载项。
- Windows 下安装器会注册「应用和功能」中的卸载项，可在系统设置里直接卸载。
- 卸载目标以安装记录为准：在 Git 源码目录里执行 `self_update.py uninstall` 删除的是**已安装的那份**，源码检出目录（含 `.git`）默认拒绝删除，除非显式加 `--force`。
- `installer.py install/uninstall --target {其它目录}` 属侧载操作，只动该目录本身，不会碰命令行入口、PATH 条目、注册表卸载项与安装记录。

## 资源

### scripts/

- `auto_setup.py`：体检 + 修复模型目录 + 选型 + 部署 + 写入 WorkBuddy 配置 + 验证，`--check-only` 只读。
- `detect_hardware.py`：跨平台硬件检测，输出 JSON 与摘要。
- `recommend_model.py`：按硬件档位与用途推荐模型，输出命令与许可证。
- `model_deck.py`：workmummy 主窗口（Tk），桌面图标指向它。
- `deck_core.py`：工作台后端——硬件匹配、官方版本、下载任务、模型布置、配置读写。
- `catalog_core.py`：官方热门模型后端——官方公开数据解析与缓存、分页/排序/筛选、最低配置估算与全量本机匹配、导入到 WorkBuddy 与状态流转；不编造未公开字段。
- `desktop_shortcut.py`：纯标准库生成 .ico 与 .lnk 快捷方式（PowerShell 优先，失败回退 COM）。
- `verify_ollama.py`：验证 Ollama OpenAI 兼容接口与推理，区分四类故障。
- `manage_models.py`：模型仓库管理——列表、发现最新版本、检查更新、下载、卸载。
- `model_manager_mcp.py`：WorkBuddy 内置下载管理界面的 MCP stdio 服务器，随主程序加载/停止，提供下载控制与状态查询工具。
- `panel.py`：本地网页管理面板（仅监听 127.0.0.1）。
- `self_update.py`：技能自身的版本检查、更新与卸载。
- `installer.py`：安装 / 卸载 / 状态查询，跨平台。

### bin/

- `workmummy`、`workmummy.cmd`：命令行入口，把子命令转发到上述脚本。

### references/

- `model_catalog.md`：免费开源模型目录、硬件档位对照、许可证表、来源引用（MLA）。
- `installation.md`：各平台 Ollama 安装、环境变量、常见硬件问题。
- `workbuddy_setup.md`：WorkBuddy 接入配置全流程与排错清单。

## 重要约束

- 下载模型前必须获得用户同意；不得静默拉取大模型。
- 卸载模型会删除本地权重文件，执行前必须明确告知并取得确认。
- 不虚构模型名、显存数值、版本号或许可证；不确定时明确说"不确定，请核对官方仓库"。
- 修改任何文件（模型目录、models.json、技能自身文件）前先备份，并如实告知备份位置。
- 不外传用户的硬件信息、对话内容或任何 API Key。
- 引用外部事实须标注来源；MLA 格式见 `references/model_catalog.md` 末尾。
