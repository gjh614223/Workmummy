# 将 Ollama 本地模型接入 WorkBuddy

> 依据 WorkBuddy 官方文档"模型配置"页与官方支持说明整理。界面菜单名称可能随客户端版本变化，以实际界面为准。

## 1. 前置条件

- Ollama 已安装并正在运行，本地模型已拉取（`ollama list` 可见）。
- Ollama 在本地 `11434` 端口提供兼容 OpenAI 协议的接口；WorkBuddy 官方文档明确支持该本地部署方式。

## 2. 配置步骤（图形界面，官方推荐）

1. 打开设置 → 模型 → 自定义模型 → 添加模型。也可在对话输入框上方的模型选择器中点击"配置自定义模型"，两处为同一面板。
2. 供应商选择 **Ollama**（若版本提供该预设）；若无该选项则选"自定义 / Custom"。
3. 填写三个关键参数：

| 参数 | 填写值 | 说明 |
|---|---|---|
| 接口地址 / Base URL | `http://127.0.0.1:11434/v1` | 须以 `/v1` 结尾；漏掉会导致 404 或无输出 |
| API Key | 任意占位字符串，如 `ollama` | 本地 Ollama 不校验密钥；指向本机的模型不需要 API Key，不受"未配置 API Key 置灰"限制 |
| 模型名称 | 与 `ollama list` 输出完全一致，如 `qwen3:8b` | 含冒号与版本标签，必须为完整 tag |

4. 能力标记：**开启"工具调用 / Tool Calling"**。这是 WorkBuddy Agent 读取本地文件、执行任务的前提；不开启会退化为普通聊天。若模型支持图片输入，同时开启"图片输入"。
5. 上下文与输出上限：按模型实际上下文设置（如输入 32768、输出 8192）；显存紧张时下调。
6. 若为自建网关或非标准 URL 路径，在高级配置中开启"自定义协议"开关：开启后 WorkBuddy 直接按所填 URL 请求，跳过路径校验与自动补全；关闭（默认）时使用标准 `/chat/completions` 路径。
7. 点击"测试连接"，看到成功后点击"保存"。
8. 完全退出客户端（含托盘进程）再重启，在对话模型选择器的"自定义模型"分组中选中该模型。

## 3. 配置文件说明

- 配置（含 API Key）仅保存在本地 `workbuddy/models.json`，不上传云端。
- 旧路径 `~/.codebuddy/models.json` 在界面升级后仍可使用，可通过 UI 查看、编辑或删除。
- 不要将含密钥的配置文件上传公开仓库。
- 已添加的本地自定义模型不会被模型下线自动切换替换。

## 4. 验收方法（重要）

不要用"你好"这类短提示验收——短提示在小上下文下也能通过，掩盖真实问题。正确顺序：

1. `ollama ps` 确认 `CONTEXT` 数值符合预期、`PROCESSOR` 显示 GPU 占比合理。
2. 在 WorkBuddy 中选中本地模型，执行一个**需要读取本地文件或调用工具**的真实任务，例如分析某文件夹代码结构或提取文档要点。
3. 观察工具调用循环是否完整跑通：读取文件 → 处理 → 给出结果。通过后才算配置成功。

## 5. 排错清单

| 现象 | 检查项 |
|---|---|
| 无输出 / HTTP 404 | Base URL 是否为 `/v1` 结尾；接口是否可达（先跑 `verify_ollama.py`） |
| 模型不存在 400/404 | 模型名是否与 `ollama list` 的 tag 完全一致，含冒号与版本 |
| 配置保存了但选不了、显示异常图标 | 接口地址或 API Key 为空；本地 Ollama 理论上不受此限制，若出现请确认指向本机 |
| 工具不执行、像普通聊天 | 未开启"工具调用"开关 |
| 输出被截断 | 上下文不足：提高 `OLLAMA_CONTEXT_LENGTH` 并在 WorkBuddy 调大上下文 |
| 测试成功但对话无反应 | 多为模型实际推理问题；检查显存是否够、模型是否加载 |
| 改完配置不生效 | 客户端/托盘进程未完全重启 |
| `/v1/models` 返回空数组、`ollama list` 无模型，但磁盘上有模型文件 | 检查 `OLLAMA_MODELS` 是否指向了错误目录。用 Ollama 服务日志的 `server config` 行确认实际生效值；该值优先于当前 shell 的环境变量。修正为真实模型目录后重启 Ollama 服务。 |
| 局域网设备无法连接 | Ollama 需设置 `OLLAMA_HOST=0.0.0.0:11434`，且仅在可信网络使用 |

**实测案例（2026-11-30）**：Ollama 服务日志显示 `OLLAMA_MODELS:D:\Downloads`，而 13 个模型清单实际位于 `C:\Users\cingo\.ollama\models\manifests-v2\ollama.com\library\`，`D:\Downloads` 下清单数为 0，导致 `/v1/models` 返回空、WorkBuddy 中已配置的 4 个本地模型均报 404。此类问题的判断依据是服务日志的 `server config` 行，而非当前终端的环境变量（两者可能不同）。

## 6. 来源（MLA 格式）

"模型配置 | WorkBuddy - AI Agent 办公新范式." WorkBuddy, www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model. Accessed 29 Nov. 2026.

"模型别乱选：快速、均衡、极致三档怎么挑，省积分又不翻车." 腾讯云开发者社区, cloud.tencent.com/developer/article/2791729. Accessed 29 Nov. 2026.
