# 免费本地模型目录、硬件档位与许可证

> 事实说明：本文档中的显存/内存数值是 **Q4 量化、约 8k 上下文下的估计值**，来自公开指南的交叉整理，非官方承诺。实际占用受上下文长度、并发数、量化方式影响，须以 `ollama ps` 实测为准。模型名称与许可证可能随版本变化，部署前应回官方仓库核对。

## 1. 硬件档位对照（估计值）

| 档位 | 参数规模 | Q4 量化体积 | 最低内存/显存 | 典型设备 |
|---|---|---|---|---|
| 极轻量 | 0.5B–1B | 0.5–1 GB | 约 4 GB 内存 | 老旧笔记本、树莓派 |
| 入门 | 3B–4B | 2–2.5 GB | 6–8 GB 内存 | 8 GB 内存笔记本 |
| 主流甜点 | 7B–8B | 4–5 GB | 约 8 GB 显存或 16 GB 内存 | 普通独显 / 16 GB 笔记本 |
| 进阶 | 12B–14B | 7–9 GB | 16 GB 显存或 32 GB 内存 | 高端笔记本 / 16 GB 显卡 |
| 工作站 | 27B–32B | 13–20 GB | 24 GB 显存 | RTX 3090/4090 级别 |
| 高端 | 70B | 34–43 GB | 48 GB 显存或多卡 | A6000 / 双卡 / 大内存 Mac |
| 超大 | 120B+ MoE | 60 GB+ | 多卡 / 集群 | 数据中心级 |

经验公式：模型体积（GB）≈ 参数量（B）× 每权重字节数。Q4 约 0.5 字节/权重，FP16 约 2 字节/权重。另需为上下文与运行开销预留 1–2 GB。

Apple Silicon 采用统一内存，显存可用量约为系统内存的 60%–75%，例如 64 GB 内存可跑 70B 级 Q4 模型。

**实测提示（2026-11-29）**：极低参数模型（如 qwen3:0.6b）虽可成功拉取并以 100% GPU 加载，但在实测中出现 `prediction aborted, token repeat limit reached`（HTTP 500）的推理错误，而 4B 模型在同一环境与提示下正常返回。因此：极小模型仅适合作为"能跑通"的最低门槛验证，实际使用建议 4B 及以上。`verify_ollama.py` 已能自动区分此类「模型质量问题」与「服务不可达」。

## 2. 模型 → 用途 → 硬件推荐表

| Ollama tag | 参数 | 许可证 | 主要用途 | 预计最低内存/显存 |
|---|---|---|---|---|
| `qwen3:0.6b` | 0.6B | Apache 2.0 | 极轻量、中文 | ~1 GB |
| `qwen3:1.7b` | 1.7B | Apache 2.0 | 低配、中文 | ~2 GB |
| `gemma3:1b` | 1B | Gemma Terms of Use | 极轻量 | ~1.5 GB |
| `llama3.2:3b` | 3B | Llama Community License | 通用、工具调用 | ~3.5 GB |
| `qwen3:4b` | 4B | Apache 2.0 | 中文、工具调用 | ~4 GB |
| `qwen3:8b` | 8B | Apache 2.0 | 中文、推理、工具调用（推荐默认） | ~7 GB |
| `llama3.1:8b` | 8B | Llama Community License | 英文、代码、工具调用 | ~6.2 GB |
| `deepseek-r1:8b` | 8B | MIT | 推理、代码 | ~6 GB |
| `gemma3:12b` | 12B | Gemma Terms of Use | 多模态（图像）、通用 | ~10 GB |
| `qwen3:14b` | 14B | Apache 2.0 | 中文、推理、代码 | ~11 GB |
| `deepseek-r1:14b` | 14B | MIT | 推理、代码 | ~11 GB |
| `qwen2.5-coder:14b` | 14B | Apache 2.0 | 代码专用 | ~10 GB |
| `gpt-oss:20b` | 20B MoE | Apache 2.0 | 通用、推理、工具调用 | ~12 GB |
| `gemma3:27b` | 27B | Gemma Terms of Use | 多模态、强指令跟随 | ~19 GB |
| `qwen3:32b` | 32B | Apache 2.0 | 中文、推理、代码 | ~22 GB |
| `llama3.3:70b` | 70B | Llama Community License | 通用、推理 | ~45 GB |
| `deepseek-r1:70b` | 70B | MIT | 推理 | ~45 GB |

## 3. 许可证：必须如实告知用户

**关键事实：「免费下载」不等于「MIT 许可」。** 本技能代码采用 MIT，但模型本身许可证各异。

| 许可证 | 代表模型 | 是否标准开源 | 关键义务/限制 |
|---|---|---|---|
| Apache 2.0 | Qwen3、gpt-oss、Gemma 4、Mistral Small、OLMo | 是（OSI 认可） | 保留版权与许可声明，修改文件需注明，含专利授权 |
| MIT | DeepSeek-R1、Phi、GLM-4.5/5 | 是（OSI 认可） | 保留版权与许可声明，无明确专利授权 |
| Llama Community License | Llama 3.x / 4 | 否（非 OSI） | 月活超 7 亿须申请授权；衍生模型名称须以 "Llama" 开头；须标注 "Built with Llama"；遵守使用政策；Llama 4 多模态对欧盟主体有授权保留 |
| Gemma Terms of Use | Gemma 1–3、3n | 否（自定义条款） | 禁止用途政策须传递给下游；衍生品含蒸馏模型；Google 保留远程限制权；Gemma 4 起改为 Apache 2.0 |
| Mistral Research License | Ministral 研究权重 | 否 | 仅限研究，商用须另取得许可 |

**给用户的标准提示语（建议逐字使用）：**

> 「这些模型都可免费本地运行，但许可证不同：Qwen3、gpt-oss 等是 Apache 2.0，DeepSeek-R1、Phi 等是 MIT，这两类属标准开源许可，商用限制少。Llama 系列是社区许可（非 OSI 标准），Gemma 1–3 是自定义使用条款，均有额外限制，商用前请核对官方模型卡。本 skill 自身的 MIT 许可不覆盖模型权重。」

## 4. 选型决策规则

1. **优先工具调用能力**：WorkBuddy 的 Agent 功能依赖 Tool Calling，因此同等硬件下优先带 `tool-calling` 标记的模型（如 qwen3:8b），否则退化为纯聊天。
2. **中文优先**：中文用户默认推荐 Qwen 系列；英文为主可考虑 Llama/Gemma。
3. **推理密集**：数学、复杂推理优先 DeepSeek-R1 蒸馏版或 qwen3 推理档。
4. **多模态**：需要识图时选 gemma3:12b/27b 或 qwen 视觉模型，并确认显存余量。
5. **显存不足时**：降低量化（Q4 → Q3）、缩短 `OLLAMA_CONTEXT_LENGTH`、关闭并发，或换更小模型；不要承诺"一定能跑"。

## 5. 来源（MLA 格式）

Works Cited

"模型配置 | WorkBuddy - AI Agent 办公新范式." WorkBuddy, www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model. Accessed 29 Nov. 2026.

"Ollama VRAM Requirements: Complete 2026 Guide to GPU Memory for Local LLMs." LocalLLM.in, localllm.in/blog/ollama-vram-requirements-for-local-llms. Accessed 29 Nov. 2026.

"LLM VRAM Calculator: Can Your GPU Run It? (2026)." PromptZone, www.promptzone.com/llm-gpu-calculator. Accessed 29 Nov. 2026.

"本地运行 Ollama 的硬件要求：内存、显卡、CPU." Agent Lingshu, www.ainomam.com/zh/post/run-ollama-locally-requirements-2026. Accessed 29 Nov. 2026.

"開源模型怎麼選？一次搞懂 Llama、Qwen、DeepSeek 授權與量化規格." Ted聊科技, adersaytech.com/ai-hardware/open-source-llm-family-guide.html. Accessed 29 Nov. 2026.

"开放权重与闭源模型：定义、许可证条款、数据与生命周期、自托管取舍与选型清单." AIMap智图, aimap.page/zh-hans/learn/ai-business/open-vs-closed. Accessed 29 Nov. 2026.

"Local FAQ." Ollama, docs.ollama.com/faq. Accessed 29 Nov. 2026.

"Windows." Ollama, docs.ollama.com/windows. Accessed 29 Nov. 2026.
