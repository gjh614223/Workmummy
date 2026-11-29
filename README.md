# WorkBuddy Local LLM Setup

A WorkBuddy Skill that detects your machine's hardware, recommends free open-weight models that fit it, deploys them locally with Ollama, and connects them to WorkBuddy as custom models. Your data stays on your device, works offline, and costs no API tokens.

> **License note:** The Skill code is MIT licensed. The model weights it recommends carry their own licenses (Apache 2.0, MIT, community licenses, or custom terms). **MIT does not cover the model weights.** See [references/model_catalog.md](references/model_catalog.md).

## Features

- Cross-platform hardware detection (Windows / macOS / Linux). Failed probes are marked as "unknown" rather than guessed.
- Model recommendations by VRAM/RAM tier and use case (general / Chinese / coding / reasoning / vision / ultra-light).
- Ollama installation guidance and OpenAI-compatible endpoint verification.
- Step-by-step WorkBuddy integration with troubleshooting (tool-calling toggle, context settings, real-task verification).

## Installation (choose one)

### Option 1: Git clone (recommended)

```bash
# User-level Skill: available in all projects
git clone https://github.com/gjh614223/Workmummy.git ~/.workbuddy/skills/workbuddy-local-llm-setup
```

Windows (Git Bash or PowerShell):

```powershell
git clone https://github.com/gjh614223/Workmummy.git "$env:USERPROFILE\.workbuddy\skills\workbuddy-local-llm-setup"
```

### Option 2: Download ZIP

1. Open <https://github.com/gjh614223/Workmummy> and choose Code → Download ZIP.
2. Unzip to obtain the `workbuddy-local-llm-setup` directory.
3. Move that directory into `~/.workbuddy/skills/` (user-level) or `<project>/.workbuddy/skills/` (project-level).

### Option 3: One-click installer

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/gjh614223/Workmummy/main/install.sh | bash
```

```powershell
# Windows PowerShell
irm https://raw.githubusercontent.com/gjh614223/Workmummy/main/install.ps1 | iex
```

The script downloads the repository into the user-level Skill directory. Review the script in the repository root before running it.

### Option 4: Project-level sharing

Place the directory in a project's `.workbuddy/skills/` folder to share it with collaborators through that repository.

## Quick start

After installation, tell WorkBuddy:

- "Set up a local LLM based on my computer's hardware."
- "Connect Ollama as a local model."
- "Recommend free models that can run on my machine."

The Skill runs: hardware detection → model selection → deployment after your confirmation → WorkBuddy integration → real-task verification. **It asks for your consent before downloading any model** and never silently pulls multi-gigabyte files.

You can also run the scripts directly:

```bash
python scripts/detect_hardware.py --json -o hardware.json
python scripts/recommend_model.py --hardware hardware.json --use general
python scripts/verify_ollama.py --model <your-model-tag>
```

Replace `<your-model-tag>` with the exact tag shown by `ollama list`. Model names must match that tag **exactly**, including the colon and version suffix. The scripts use only the Python 3 standard library, with no third-party packages required.

## Model selection notes

- For WorkBuddy Agent features, prefer models that support **tool calling**; without it the model degrades to plain chat.
- Very small models (1B or less) can load successfully yet produce unstable output. Use **4B or above** for real work.
- When VRAM is insufficient, Ollama offloads part of the model to system memory. This runs larger models but is significantly slower. Check `ollama ps` for the actual CPU/GPU split.
- Memory figures are estimates for Q4 quantization at roughly 8k context; verify against `ollama ps`.

## Project structure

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

## Facts and disclaimers

- WorkBuddy's local deployment support is based on its official documentation; Ollama hardware and license information is drawn from public sources, with MLA citations in `references/model_catalog.md`.
- Memory and VRAM figures are estimates; actual usage depends on context length, quantization, and concurrency. Model names and licenses can change—verify against the official repository before deployment.
- "Free to download" does not mean "MIT licensed." The Llama Community License and Gemma 1–3 terms include additional restrictions; evaluate them before commercial use.
- This Skill does not transmit your hardware information, conversations, or any API Key.

## License

[MIT](LICENSE) © 2026 gjh614223
