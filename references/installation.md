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

## 3.1 模型存储路径由 Ollama 应用自身管理（重要）

Windows 桌面版 Ollama 的模型路径**不只来自环境变量**。实际生效的值记录在应用数据库中：

```
%LOCALAPPDATA%\Ollama\db.sqlite   →  表 settings，字段 models
```

**优先于环境变量**。若在 GUI 中改过模型目录，重启时会用数据库中的值覆盖 `OLLAMA_MODELS` 环境变量。因此排查"模型列表为空"时，**必须查服务日志中的 `server config` 行**，其中打印的是实际生效值，而不是当前终端的环境变量：

```bash
grep "server config" "%LOCALAPPDATA%\Ollama\server.log"
```

若显示的路径与实际模型目录不符，可用 Python 标准库修正（改前先备份 `db.sqlite`）：

```python
import sqlite3
db = r'%LOCALAPPDATA%\Ollama\db.sqlite'
con = sqlite3.connect(db, timeout=15)
con.execute('UPDATE settings SET models = ?',
            (r'C:\Users\<用户名>\.ollama\models',))
con.commit()
con.close()
```

修改后需重启 Ollama 服务（结束 `ollama.exe` 进程，GUI 会自动拉起）使新配置生效。

**实测案例（2026-11-30）**：`server config` 显示 `OLLAMA_MODELS:D:\Downloads`，而 13 个模型清单实际位于 `C:\Users\cingo\.ollama\models\manifests-v2\ollama.com\library\`，`D:\Downloads` 下清单数为 0，导致 `/v1/models` 返回空数组、WorkBuddy 中已配置的 4 个本地模型全部报 404。注册表的用户级与系统级环境变量均未设置该项，说明该值确实来自应用数据库。

## 3.2 隐式 :latest 标签

Ollama 会把不带标签的模型名解析为 `:latest`。因此 `my-model` 与 `my-model:latest` 指向同一模型，两者均可正常调用。WorkBuddy 自定义模型中的模型名可以只写主名，但**填错主名仍会失败**。

## 3.3 清单文件的两种存放位置（版本比对的前提）

同一个模型目录（`<models-dir>`）下，Ollama 的清单文件存在两种布局：

```
<models-dir>/manifests-v2/ollama.com/library/<name>/<tag>      ← 0.40.x 起使用
<models-dir>/manifests/registry.ollama.ai/library/<name>/<tag>  ← 旧版本使用
```

**实测（2026-11-30，本机 Ollama 0.40.19）**：13 个已安装模型中，12 个只有 `manifests-v2` 布局的清单，`qwen3:0.6b` 与 `qwen3.5:4b` 两个模型同时存在两种布局。检查模型是否"有清单"时**必须同时检查两个路径**，只看其中一个会漏判。

清单文件内容是 OCI manifest JSON，其字节的 SHA-256 即镜像摘要，可直接与官方 registry 返回的 manifest 字节摘要比对，用于判断"是否有新版本"：

```bash
# 本地摘要
sha256sum "$HOME/.ollama/models/manifests-v2/ollama.com/library/qwen3/0.6b"

# 远端摘要（registry 不返回 docker-content-digest 头，需自行计算响应体摘要）
curl -s -H "Accept: application/vnd.docker.distribution.manifest.v2+json" \
  https://registry.ollama.ai/v2/library/qwen3/manifests/0.6b | sha256sum
```

两者一致即表示本地副本与官方发布的 manifest 逐字节相同。`scripts/manage_models.py` 已封装该逻辑，自定义模型不在官方库中，会如实标记为"无法比对"。

## 4. 常见问题

| 现象 | 可能原因 | 处理 |
|---|---|---|
| 拉取模型时的进度显示为方块 | 旧版终端字体不显示 Unicode | 更换终端字体，不影响功能 |
| 对话被截断/"卡住" | 上下文窗口不足 | 提高 `OLLAMA_CONTEXT_LENGTH`，或在 WorkBuddy 内调大上下文档位 |
| 速度很慢 | 模型在 CPU 上推理 | `ollama ps` 查看占比；换更小模型或降低量化 |
| 显存不足 | 模型超过显存容量 | 换 Q3/Q4 量化、缩短上下文、关闭并发，或接受部分卸载到内存 |
| Windows AMD 显卡异常 | ROCm 在部分 RX 6000 卡不稳定 | 使用 Vulkan 回退；必要时设 `GGML_VK_VISIBLE_DEVICES` 指定独显索引 |
| 代理环境拉取失败 | 代理证书未安装为系统证书 | 安装代理根证书，仅设置 `HTTPS_PROXY` |
| 版本检查显示"无法比对" | 模型不在官方库（改名或自建） | 属预期行为，非故障 |

## 4.1 Workmummy 自身的安装与卸载

| 动作 | 命令 |
|---|---|
| 安装（macOS/Linux） | `bash install.sh` 或 `curl -fsSL https://raw.githubusercontent.com/gjh614223/Workmummy/main/install.sh \| bash` |
| 安装（Windows） | `.\install.ps1` 或 `irm https://raw.githubusercontent.com/gjh614223/Workmummy/main/install.ps1 \| iex` |
| 从本地源码安装 | `bash install.sh --local` / `.\install.ps1 -Local` |
| 查看安装状态 | `python scripts/installer.py status` |
| 卸载 | `bash uninstall.sh --yes` / `.\uninstall.ps1 -Yes` |

安装器做四件事：把技能复制到 `~/.workbuddy/skills/workmummy`；生成命令行入口（POSIX 为 `~/.local/bin/workmummy`，Windows 为 `%LOCALAPPDATA%\Workmummy\workmummy.cmd`）；在 Windows 上把该目录加入用户 `PATH` 并注册「应用和功能」卸载项；写安装记录到 `~/.workbuddy/workmummy/install-record.json`。

**卸载默认保留已下载的模型权重**——模型由 Ollama 管理，不属于本技能；需要清理时单独执行 `ollama rm <模型名>`。

## 5. 来源（MLA 格式）

"Windows." Ollama, docs.ollama.com/windows. Accessed 29 Nov. 2026.

"Local FAQ." Ollama, docs.ollama.com/faq. Accessed 29 Nov. 2026.

"模型配置 | WorkBuddy." WorkBuddy, www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model. Accessed 29 Nov. 2026.
