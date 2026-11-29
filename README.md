# WorkBuddy 本地大模型部署助手

一个 WorkBuddy Skill：自动检测本机硬件，按配置从主流免费开源模型中推荐可运行者，通过 Ollama 本地部署，并接入 WorkBuddy 作为自定义模型底座。数据不出本机、离线可用、零 API Token 费用。

> 本 Skill 代码采用 **MIT** 许可证。被推荐的模型权重许可证各不相同（Apache 2.0 / MIT / 社区许可 / 自定义条款），**MIT 不覆盖模型权重**。详见 [`references/model_catalog.md`](references/model_catalog.md)。

## 功能

- 跨平台硬件检测（Windows / macOS / Linux），探测失败明确标注"未知"，不臆造数值。
- 按显存/内存档位与用途（通用 / 中文 / 代码 / 推理 / 多模态 / 极轻量）推荐模型。
- Ollama 安装与配置指引、OpenAI 兼容接口连通性验证。
- WorkBuddy 图形界面接入全流程与排错清单（含工具调用开关、上下文设置、真实任务验收）。

## 安装途径（任选其一）

### 途径 1：Git clone（推荐）

```bash
# 用户级 Skill：对所有项目生效
git clone https://github.com/gjh614223/workmummy.git ~/.workbuddy/skills/workbuddy-local-llm-setup
```

Windows（Git Bash 或 PowerShell）：

```powershell
git clone https://github.com/gjh614223/workmummy.git "$env:USERPROFILE\.workbuddy\skills\workbuddy-local-llm-setup"
```

### 途径 2：下载 ZIP

1. 打开 <https://github.com/gjh614223/workmummy> → Code → Download ZIP。
2. 解压得到 `workbuddy-local-llm-setup` 目录。
3. 将该目录整体放入 `~/.workbuddy/skills/`（用户级）或 `<项目>/.workbuddy/skills/`（项目级）。

### 途径 3：一键安装脚本

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/gjh614223/workmummy/main/install.sh | bash
```

```powershell
# Windows PowerShell
irm https://raw.githubusercontent.com/gjh614223/workmummy/main/install.ps1 | iex
```

脚本会自动下载仓库到用户级 Skill 目录。脚本源码见仓库根目录，建议先阅读再执行。

### 途径 4：项目级共享

把整个目录放进某个项目的 `.workbuddy/skills/`，随仓库分发给协作者。

## 快速开始

安装后，在 WorkBuddy 中直接说：

- "帮我根据电脑配置部署一个本地大模型"
- "接入 Ollama 到本地模型"
- "我的电脑 16GB 内存，推荐能跑的免费模型"

Skill 会按顺序执行：硬件检测 → 模型选型 → 确认后部署 → 接入 WorkBuddy → 真实任务验证。**下载模型前会征求你的同意**，不会静默拉取几十 GB 的文件。

也可直接运行脚本：

```bash
python scripts/detect_hardware.py --json -o hardware.json
python scripts/recommend_model.py --hardware hardware.json --use chinese
python scripts/verify_ollama.py --model <你的模型名>   # 用 ollama list 输出的实际 tag 替换
```

模型名必须与 `ollama list` 输出的 tag **完全一致**（含冒号与版本后缀）。脚本仅依赖 Python 3 标准库，无需安装第三方包。

## 实测验证（2026-11-29，Windows 10）

以下为本机真实执行结果，非理论推演：

| 验证项 | 结果 | 证据 |
|---|---|---|
| 硬件检测 | 通过 | 识别 i7-9750H / 15.9 GB 内存 / AMD Radeon Pro 5300M 4 GB 显存 |
| 模型自下载 | 通过 | `ollama pull qwen3:0.6b`（522 MB）约 2 分钟完成，SHA256 校验通过 |
| 本地部署 | 通过 | 模型以 100% GPU 加载（926 MB / 4096 上下文） |
| OpenAI 兼容推理 | 通过 | `qwen3:4b-thinking-16k` 返回完整中文回答，`/v1/models` 正常 |
| 极小模型限制 | 已记录 | `qwen3:0.6b` 触发 `token repeat limit`（500），属模型质量问题，非部署故障；验证脚本已能自动区分 |

**结论**：下载与本地部署链路完全可用。极小模型（≤1B）仅作"能跑通"的最低门槛验证，实际使用建议 **4B 及以上**。

## 目录结构

```
workbuddy-local-llm-setup/
├── SKILL.md                      # Skill 入口与工作流
├── scripts/
│   ├── detect_hardware.py        # 跨平台硬件检测
│   ├── recommend_model.py        # 按硬件与用途推荐模型
│   └── verify_ollama.py          # OpenAI 兼容接口验证
├── references/
│   ├── model_catalog.md          # 模型目录、硬件档位、许可证、MLA 引用
│   ├── installation.md           # Ollama 安装与环境变量
│   └── workbuddy_setup.md        # WorkBuddy 接入与排错
├── install.sh                    # 一键安装（macOS/Linux）
├── install.ps1                   # 一键安装（Windows）
├── LICENSE                       # MIT
└── README.md
```

## 事实与免责声明

- WorkBuddy 本地部署能力依据其官方文档；Ollama 硬件与许可证依据公开资料，来源以 MLA 格式列于 `references/model_catalog.md`。
- 显存/内存数值为估计值，实际以 `ollama ps` 为准。模型名称与许可证可能变化，部署前请核对官方仓库。
- 「免费可下载」不等于「MIT 许可」。Llama 社区许可与 Gemma 1–3 条款含额外限制，商用前须自行评估。
- 本 Skill 不上传你的硬件信息、对话内容或任何 API Key。

## License

[MIT](LICENSE) © 2026 gjh614223
