# Ollama 安装、配置与常见问题

## 1. 安装（按操作系统）

以下为官方提供的安装途径。`ollama` 启动后在本机 `11434` 端口提供兼容 OpenAI 协议的接口。

### Windows

- 官方安装包 `OllamaSetup.exe`，安装到当前用户目录，默认不需要管理员权限。系统要求：Windows 10 22H2 或更新版本（Home/Pro）。
- NVIDIA 卡需 551.61 或更新驱动；AMD 卡需支持 ROCm v7/HIP7 的驱动，或支持 Vulkan 的 Radeon 驱动（Vulkan 默认启用，为部分 RDNA2/RX 6000 显卡的推荐回退方案）。
- PowerShell 安装脚本（官方）：`irm https://ollama.com/install.ps1 | iex`
- 安装定位：
  - 程序目录可用 `OllamaSetup.exe /DIR="d:\some\location"` 指定。
  - 模型目录用用户环境变量 `OLLAMA_MODELS` 指定，改后需退出并重启 Ollama。
- 相关路径：`%LOCALAPPDATA%\Ollama`（日志）、`%LOCALAPPDATA%\Programs\Ollama`（程序）、`%HOMEPATH%\.ollama`（模型与配置）。

### macOS

- 官方 pkg 安装包，或 `brew install ollama`。
- Apple Silicon 采用统一内存；建议为系统保留足够内存，避免模型占用过大导致卡顿。

### Linux

- 官方安装脚本：`curl -fsSL https://ollama.com/install.sh | sh`
- 若以 systemd 服务运行，环境变量通过 `systemctl edit ollama.service` 在 `[Service]` 段添加 `Environment="..."`，随后 `systemctl daemon-reload && systemctl restart ollama`。

## 2. 常用命令

```bash
ollama pull qwen3:8b          # 拉取模型
ollama run qwen3:8b           # 交互式运行
ollama list                   # 已安装模型（WorkBuddy 填模型名的依据）
ollama ps                     # 当前加载模型与 CPU/GPU 占比
ollama stop qwen3:8b          # 停止模型
ollama rm qwen3:8b            # 删除模型
ollama show qwen3:8b          # 查看详情
```

## 3. 关键环境变量

| 变量 | 用途 | 示例 |
|---|---|---|
| `OLLAMA_CONTEXT_LENGTH` | 默认上下文长度，官方默认 4096 | `OLLAMA_CONTEXT_LENGTH=8192` |
| `OLLAMA_HOST` | 监听地址；设为 `0.0.0.0:11434` 可供局域网访问 | `OLLAMA_HOST=0.0.0.0:11434` |
| `OLLAMA_MODELS` | 模型存储路径 | `OLLAMA_MODELS=/data/models` |
| `OLLAMA_FLASH_ATTENTION` | 开启 Flash Attention 降低长上下文显存 | `OLLAMA_FLASH_ATTENTION=1` |
| `OLLAMA_KV_CACHE_TYPE` | KV 缓存量化，`q8_0` 约省一半显存 | `OLLAMA_KV_CACHE_TYPE=q8_0` |
| `OLLAMA_NUM_PARALLEL` | 每模型并发请求数，默认 1；会增加内存占用 | `OLLAMA_NUM_PARALLEL=2` |
| `OLLAMA_MAX_LOADED_MODELS` | 同时加载的模型数上限 | `OLLAMA_MAX_LOADED_MODELS=2` |
| `HTTPS_PROXY` | 代理拉取模型；官方提示不要用 HTTP_PROXY | `HTTPS_PROXY=http://proxy:port` |

**安全提示**：把 `OLLAMA_HOST` 设为 `0.0.0.0` 会将本地模型服务暴露到局域网，仅在可信网络内使用。

## 4. 常见问题

| 现象 | 可能原因 | 处理 |
|---|---|---|
| 拉取模型时的进度显示为方块 | 旧版终端字体不显示 Unicode | 更换终端字体，不影响功能 |
| 对话被截断/"卡住" | 上下文窗口不足 | 提高 `OLLAMA_CONTEXT_LENGTH`，或在 WorkBuddy 内调大上下文档位 |
| 速度很慢 | 模型在 CPU 上推理 | `ollama ps` 查看占比；换更小模型或降低量化 |
| 显存不足 | 模型超过显存容量 | 换 Q3/Q4 量化、缩短上下文、关闭并发，或接受部分卸载到内存 |
| Windows AMD 显卡异常 | ROCm 在部分 RX 6000 卡不稳定 | 使用 Vulkan 回退；必要时设 `GGML_VK_VISIBLE_DEVICES` 指定独显索引 |
| 代理环境拉取失败 | 代理证书未安装为系统证书 | 安装代理根证书，仅设置 `HTTPS_PROXY` |

## 5. 来源（MLA 格式）

"Windows." Ollama, docs.ollama.com/windows. Accessed 29 Nov. 2026.

"Local FAQ." Ollama, docs.ollama.com/faq. Accessed 29 Nov. 2026.

"模型配置 | WorkBuddy." WorkBuddy, www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model. Accessed 29 Nov. 2026.
