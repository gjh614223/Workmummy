# WorkBuddy Local LLM Setup

**Version 1.0.0 · Skill code licensed under MIT · Last verified 29 November 2026**

---

## 1. Overview

This skill turns a local computer into a private, offline-capable large-language-model (LLM) service and connects it to WorkBuddy as a custom model. It performs four tasks in sequence: it detects the host hardware, recommends free open-weight models that fit the available memory, deploys the chosen model through Ollama, and verifies that WorkBuddy can call the model through an OpenAI-compatible endpoint.

Three properties follow from the local deployment architecture. First, conversation data remains on the host machine; WorkBuddy's official documentation lists data privacy and intranet compliance as intended scenarios for local deployment. Second, no paid API key or per-token fee is required when using a locally running model. Third, the model can run without an internet connection once it has been downloaded. These properties are documented by WorkBuddy ("Model Configuration").

**License boundary.** The source code of this skill is distributed under the MIT License (see `LICENSE`). The model weights it recommends are third-party artifacts governed by their own licenses. MIT does not extend to those weights. Model licenses differ by family: Qwen3, gpt-oss and Mistral Small use Apache 2.0; DeepSeek-R1, Phi and GLM use MIT; Llama uses a community license that is not OSI-approved; Gemma 1–3 use a custom terms-of-use agreement, while Gemma 4 uses Apache 2.0. Readers must verify the license on the official model repository before commercial use.

---

## 2. Prerequisites

| Requirement | Detail                                                                                                                         |
| ----------- | ------------------------------------------------------------------------------------------------------------------------------ |
| WorkBuddy   | Desktop client with support for custom models. WorkBuddy officially supports local Ollama deployment.                          |
| Python      | Version 3 or newer. All bundled scripts use only the Python standard library; no third-party packages are required.            |
| Ollama      | Version 0.40.18 or a comparable recent release. The skill can guide installation if it is absent.                              |
| Disk space  | At least 4 GB for the Ollama binaries, plus space for model weights. Model files range from roughly 0.5 GB to more than 40 GB. |
| Memory      | 8 GB of system memory for 3B-class models; 16 GB for 7B–8B models. See the hardware table in section 6.2.                      |
| Network     | Required only to download the skill package and the model weights. Inference itself is offline.                                |

**Speculation note.** The memory figures in this document are conservative estimates for Q4 quantization at approximately 8k context, compiled from public guides. Actual usage depends on context length, concurrency, and runtime overhead. Always confirm with `ollama ps` after loading a model.

---

## 3. Obtaining and Installing the Skill Package (the Attachment)

This section explains how to obtain the skill files and place them where WorkBuddy loads them. The package is a ZIP archive named `workbuddy-local-llm-setup.zip`; it contains 12 files and preserves the directory structure shown in section 8.

### 3.1 Option A — Install from the ZIP attachment (offline, no Git required)

1. Obtain the ZIP file `workbuddy-local-llm-setup.zip` from the distribution channel provided with this documentation.
2. Extract the archive with Windows Explorer, macOS Archive Utility, or `unzip`. The extracted top-level folder must be `workbuddy-local-llm-setup`; it must contain `SKILL.md` at its root. If extraction produces an extra nested folder, move the inner folder up so that `SKILL.md` sits directly inside `workbuddy-local-llm-setup`.
3. Copy the entire `workbuddy-local-llm-setup` folder into the user-level skill directory:
   ```bash
   # macOS / Linux
   cp -R workbuddy-local-llm-setup ~/.workbuddy/skills/
   ```
   ```powershell
   # Windows PowerShell
   Copy-Item -Recurse workbuddy-local-llm-setup "$env:USERPROFILE\.workbuddy\skills\"
   ```
4. Restart the WorkBuddy client so that the skill list is refreshed.
5. Confirm installation by checking that the following path exists and contains `SKILL.md`:
   ```bash
   # macOS / Linux
   ls ~/.workbuddy/skills/workbuddy-local-llm-setup/SKILL.md

   # Windows PowerShell
   Test-Path "$env:USERPROFILE\.workbuddy\skills\workbuddy-local-llm-setup\SKILL.md"
   ```

To share the skill within a single project instead of across all projects, place the folder in `<project>/.workbuddy/skills/` and commit it to that project's repository.

### 3.2 Option B — Clone from GitHub

```bash
# macOS / Linux
git clone https://github.com/gjh614223/Workmummy.git ~/.workbuddy/skills/workbuddy-local-llm-setup
```

```powershell
# Windows PowerShell
git clone https://github.com/gjh614223/Workmummy.git "$env:USERPROFILE\.workbuddy\skills\workbuddy-local-llm-setup"
```

Note that repository names on GitHub are case-sensitive in raw-file URLs. Use the exact spelling `Workmummy` with an uppercase first letter.

### 3.3 Option C — One-click installer

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/gjh614223/Workmummy/main/install.sh | bash
```

```powershell
# Windows PowerShell
irm https://raw.githubusercontent.com/gjh614223/Workmummy/main/install.ps1 | iex
```

The script downloads the repository archive into the user-level skill directory. Review the script source in the repository root before executing it; piping a remote script into a shell executes code from the network.

---

## 4. Triggering the Skill

After installation and restart, invoke the skill with a natural-language request in WorkBuddy. Representative prompts:

- "Set up a local LLM based on my computer's hardware."
- "Recommend free models that can run on my machine and deploy one."
- "Connect my local Ollama model to WorkBuddy."

The skill executes the seven-step workflow in section 5. It requests explicit consent before downloading any model, because model files can be several gigabytes in size.

---

## 5. Complete Usage Workflow

### Step 1 — Detect hardware

The skill runs `scripts/detect_hardware.py`, which reports operating system, CPU, total system memory, GPU name and reported VRAM, available disk space, and whether Ollama is installed. Failed probes are reported as "unknown" rather than guessed. To save a machine-readable record:

```bash
python scripts/detect_hardware.py --json -o hardware.json
```

On Windows the script uses PowerShell/CIM; on macOS it uses `sysctl` and `system_profiler`; on Linux it reads `/proc` and calls `nvidia-smi` when available. The Windows `AdapterRAM` field is a 32-bit value and may be capped at 4 GB for larger cards, so the script flags such readings as potentially unreliable.

### Step 2 — Select a model

The skill runs `scripts/recommend_model.py` against the hardware record. It computes two budgets: a **fast budget** (VRAM that can hold the model entirely in GPU memory) and a **total budget** (VRAM plus a portion of system memory, because Ollama can offload layers to RAM). Each recommendation is labelled with a speed tier.

```bash
python scripts/recommend_model.py --hardware hardware.json --use general
```

The `--use` parameter accepts `general`, `chinese`, `code`, `reasoning`, `vision`, and `extreme-light`. For WorkBuddy Agent tasks, prefer a model with tool-calling support; without it the assistant degrades to plain chat.

### Step 3 — Install Ollama, if required

If Ollama is not present, the skill provides platform-specific installation commands. Official installation methods are:

```bash
# Linux
curl -fsSL https://ollama.com/install.sh | sh

# macOS
brew install ollama
```

```powershell
# Windows (official installer)
irm https://ollama.com/install.ps1 | iex
```

On Windows, Ollama requires Windows 10 22H2 or newer; NVIDIA cards require driver 551.61 or newer, and AMD cards require a ROCm v7-capable or Vulkan-capable driver. After installation the service listens on `http://127.0.0.1:11434` and exposes an OpenAI-compatible API.

### Step 4 — Download a model

See section 6 for the full procedure. In brief, the skill asks for confirmation, then executes:

```bash
ollama pull <model-tag>
```

### Step 5 — Verify the local service

```bash
python scripts/verify_ollama.py --model <model-tag>
```

The script checks the OpenAI-compatible `/v1/models` endpoint and issues a minimal chat completion request. It distinguishes three failure types: `model_quality` (for example, a `token repeat limit` error from a very small model), `service_unreachable`, and `http_error`. A `model_quality` failure does not indicate a deployment fault.

### Step 6 — Connect the model to WorkBuddy

Configuration is performed in the graphical interface; WorkBuddy does not require manual editing of configuration files.

1. Open Settings → Models → Custom Models → Add Model. The model selector in the conversation area also offers a configuration shortcut.
2. Select the **Ollama** provider if available; otherwise choose Custom.
3. Fill in three fields:
   | Field      | Value                                 | Note                                                                                                                 |
   | ---------- | ------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
   | Base URL   | `http://127.0.0.1:11434/v1`           | The `/v1` suffix is required. Omitting it causes 404 errors or no output.                                            |
   | API Key    | Any placeholder, for example `ollama` | Local Ollama does not validate keys. Models pointing to localhost are exempt from the "missing API key" restriction. |
   | Model name | The exact tag from `ollama list`      | Include the colon and version suffix.                                                                                |
4. Enable **Tool Calling**. This is required for Agent features such as reading local files. If the model supports images, enable image input as well.
5. Set input and output limits according to the model's context window; lower them if memory is constrained.
6. Click **Test Connection**, then **Save** only after the test succeeds.
7. Fully exit the WorkBuddy client, including the tray process, and restart it. Select the model from the Custom Models group in the model selector.

Configuration is stored locally in `workbuddy/models.json` (the legacy path `~/.codebuddy/models.json` remains readable) and is not uploaded to the cloud.

### Step 7 — Verify with a real task

Do not validate with a trivial prompt such as "hello". A short prompt succeeds even with a small context window and can hide configuration problems. Instead:

1. Run `ollama ps` and confirm the context size and GPU/CPU split.
2. Ask WorkBuddy to perform a task that requires reading a local file or invoking a tool, such as summarising a document.
3. Confirm that the tool-call loop completes. Only then is the installation verified.


## 7. Script Reference

All scripts are in `scripts/` and require only Python 3.

| Script               | Purpose                                                    | Key parameters                                                           |
| -------------------- | ---------------------------------------------------------- | ------------------------------------------------------------------------ |
| `detect_hardware.py` | Report OS, CPU, RAM, GPU/VRAM, disk, Ollama status         | `--json`, `-o <file>`                                                    |
| `recommend_model.py` | Recommend models by memory budget and use case             | `--hardware <file>`, `--ram-gb`, `--vram-gb`, `--use`, `--top`, `--json` |
| `verify_ollama.py`   | Check the OpenAI-compatible endpoint and run one inference | `--model <tag>`, `--base`, `--timeout`, `--json`                         |

---

## 8. Project Structure

```
workbuddy-local-llm-setup/
├── SKILL.md                      # Skill entry point and workflow
├── scripts/
│   ├── detect_hardware.py        # Cross-platform hardware detection
│   ├── recommend_model.py        # Model recommendation by hardware and use case
│   └── verify_ollama.py          # OpenAI-compatible endpoint verification
├── references/
│   ├── model_catalog.md          # Model catalog, hardware tiers, licenses, MLA citations
│   ├── installation.md           # Ollama installation and environment variables
│   └── workbuddy_setup.md        # WorkBuddy integration and troubleshooting
├── install.sh                    # One-click installer (macOS/Linux)
├── install.ps1                   # One-click installer (Windows)
├── LICENSE                       # MIT
└── README.md
```

---

## 9. Troubleshooting

| Symptom                             | Likely cause                                   | Action                                                              |
| ----------------------------------- | ---------------------------------------------- | ------------------------------------------------------------------- |
| No output or HTTP 404 in WorkBuddy  | Base URL missing `/v1`, or service not running | Verify `curl http://127.0.0.1:11434/v1/models` and re-check the URL |
| Model not found (HTTP 400/404)      | Model name does not match the tag              | Copy the exact name from `ollama list`                              |
| Model greyed out with an error icon | Incomplete endpoint or key configuration       | Reopen the configuration panel and complete the fields              |
| Tools are not invoked               | Tool Calling disabled                          | Enable the Tool Calling option and re-save                          |
| Output truncated                    | Context window too small                       | Raise `OLLAMA_CONTEXT_LENGTH` and the WorkBuddy context setting     |
| `token repeat limit reached`        | Model-quality issue, common below 1B           | Use a 4B or larger model; this is not a deployment failure          |
| Very slow generation                | Model running on CPU                           | Check `ollama ps`; reduce model size or quantization                |
| Configuration changes not applied   | Client or tray process still running           | Exit WorkBuddy completely, including the tray icon, then restart    |

---

## 10. Facts, Estimates, and Disclaimers

- **Documented facts.** WorkBuddy's support for local Ollama deployment, the 11434 port, the OpenAI-compatible interface, and the requirement to enable tool calling are stated in WorkBuddy's official "Model Configuration" documentation. Ollama installation requirements and environment variables are stated in the official Ollama documentation.
- **Estimates.** Memory and VRAM figures are planning estimates for Q4 quantization at approximately 8k context, drawn from public guides. They are not vendor guarantees. Actual usage must be checked with `ollama ps`.
- **Observed results.** The download of `qwen3:0.6b`, its 100% GPU load, and the `token repeat limit` inference error were observed on 29 November 2026. Results on other hardware may differ.
- **Licensing.** "Free to download" does not mean "MIT licensed." Llama Community License and Gemma 1–3 terms impose additional conditions. Evaluate them before commercial use, and verify the license on the official repository because license families change across releases.
- **Privacy.** The scripts do not transmit hardware information, conversations, or API keys. Model configuration is stored locally by WorkBuddy.

---

## 11. References (MLA)

|                      |                                                                                                                                                                                                                                                                         |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| "Model Configuration | WorkBuddy - AI Agent Office Paradigm." *WorkBuddy*, [www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model](http://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model). Accessed 29 Nov. 2026. |

"Windows." *Ollama*, docs.ollama.com/windows. Accessed 29 Nov. 2026.

"Local FAQ." *Ollama*, docs.ollama.com/faq. Accessed 29 Nov. 2026.

"Ollama VRAM Requirements: Complete 2026 Guide to GPU Memory for Local LLMs." *LocalLLM.in*, localllm.in/blog/ollama-vram-requirements-for-local-llms. Accessed 29 Nov. 2026.

"LLM VRAM Calculator: Can Your GPU Run It? (2026)." *PromptZone*, [www.promptzone.com/llm-gpu-calculator](http://www.promptzone.com/llm-gpu-calculator). Accessed 29 Nov. 2026.

"本地运行 Ollama 的硬件要求：内存、显卡、CPU." *Agent Lingshu*, [www.ainomam.com/zh/post/run-ollama-locally-requirements-2026](http://www.ainomam.com/zh/post/run-ollama-locally-requirements-2026). Accessed 29 Nov. 2026.

"開源模型怎麼選？一次搞懂 Llama、Qwen、DeepSeek 授權與量化規格." *Ted聊科技*, adersaytech.com/ai-hardware/open-source-llm-family-guide.html. Accessed 29 Nov. 2026.

"开放权重与闭源模型：定义、许可证条款、数据与生命周期、自托管取舍与选型清单." *AIMap智图*, aimap.page/zh-hans/learn/ai-business/open-vs-closed. Accessed 29 Nov. 2026.

---

## 12. License

[MIT](LICENSE) © 2026 gjh614223

The MIT License applies to the skill source code and documentation only. It does not apply to third-party model weights downloaded through Ollama.
