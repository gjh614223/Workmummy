---
name: workmummy
description: 在本机检测硬件配置（内存、显存、GPU、CPU、磁盘），依据硬件档位从主流免费开源模型中推荐可运行者，通过 Ollama 完成本地部署，并将其接入 WorkBuddy 自定义模型。当用户提出"部署本地大模型""本地跑模型""接入 Ollama""根据电脑配置推荐模型""离线/隐私运行模型""零成本用模型"或需要对本地模型做选型、安装、WorkBuddy 接入与连通性验证时使用本技能。Workmummy。
agent_created: true
version: 1.0.0
license: MIT
---

# Workmummy — WorkBuddy 本地大模型部署助手

## 概述

把一台普通电脑变成可离线运行、零 Token 费用的本地大模型服务，并接入 WorkBuddy 作为自定义模型底座。核心链路为：硬件检测 → 模型选型 → Ollama 部署 → WorkBuddy 接入 → 真实任务验证。

本技能只推荐**免费、可本地运行**的开源/开放权重模型。模型许可证并非统一为 MIT：脚本与本技能代码采用 MIT，模型自身许可证逐项标注于 `references/model_catalog.md`，部署前须向用户如实说明。

## 适用边界

- WorkBuddy 官方支持通过 Ollama 本地部署接入自定义模型，Ollama 默认监听 `11434` 端口并提供兼容 OpenAI 协议的接口。此为官方文档所述事实。
- 数据不出本机、内网合规、离线可用、零 API 费用是官方列出的适用场景。
- 若用户追求最强能力且本机硬件不足，应如实告知本地模型的规模上限，不夸大效果。

## 工作流

按顺序执行，每步完成后再进入下一步。每步的产物作为下一步输入。

### 步骤 1：检测硬件

运行硬件检测脚本，输出结构化 JSON 与人可读摘要：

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

- 推荐逻辑基于显存/统一内存档位，并参考 `references/model_catalog.md` 的硬件对照表。
- 输出：首选模型、备选模型、Ollama 拉取命令、预期可运行的量化级别、许可证标注、风险提示。
- 询问用户用途偏好（中文对话 / 代码 / 数学推理 / 多模态识图 / 极致轻量），据此在同等硬件档位内调整推荐。
- **必须**把每个候选模型的许可证如实告知用户，并说明"开放权重 ≠ 开源"，Apache 2.0 / MIT 与其他社区条款的区别。

### 步骤 3：确认并部署

1. 向用户展示推荐结果、下载体积、许可证，取得明确同意后再下载（模型可达数十 GB，属不可逆的带宽/磁盘占用）。
2. 按用户操作系统安装 Ollama，具体命令见 `references/installation.md`：
   - Windows：官方安装包，或 PowerShell 安装脚本。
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
- 输出 `ollama ps` 判读方式：`100% GPU` 为全显存，`100% CPU` 为纯内存，混合为部分卸载。

### 步骤 5：接入 WorkBuddy

按 `references/workbuddy_setup.md` 执行。要点（官方事实）：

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

## 资源

### scripts/

- `detect_hardware.py`：跨平台硬件检测，输出 JSON 与摘要。
- `recommend_model.py`：按硬件档位与用途推荐模型，输出命令与许可证。
- `verify_ollama.py`：验证 Ollama OpenAI 兼容接口与推理。

### references/

- `model_catalog.md`：免费开源模型目录、硬件档位对照、许可证表、来源引用（MLA）。
- `installation.md`：各平台 Ollama 安装、环境变量、常见硬件问题。
- `workbuddy_setup.md`：WorkBuddy 接入配置全流程与排错清单。

## 重要约束

- 下载模型前必须获得用户同意；不得静默拉取大模型。
- 不虚构模型名、显存数值或许可证；不确定时明确说"不确定，请核对官方仓库"。
- 不外传用户的硬件信息、对话内容或任何 API Key。
- 引用外部事实须标注来源；MLA 格式见 `references/model_catalog.md` 末尾。
