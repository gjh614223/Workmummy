# Workmummy — WorkBuddy Local LLM Plugin

**Version 1.4.0 · Skill code licensed under MIT · Last verified 19 December 2026**

---

## 1. Overview

Workmummy turns a local computer into a private, offline-capable large-language-model (LLM) service and connects it to WorkBuddy as a custom model. Beyond first-time deployment, it manages the full lifecycle of local models: **pull the newest release from the official library at any time, detect and apply updates, uninstall models, auto-configure the host machine in one command, and update or uninstall the plugin itself.**

| Capability | How it is delivered |
|---|---|
| Detect hardware and recommend a fitting model | `detect_hardware.py`, `recommend_model.py` |
| Deploy a model through Ollama | `auto_setup.py`, `manage_models.py` |
| Connect it to WorkBuddy as a custom model | `auto_setup.py --connect`, plus `references/workbuddy_setup.md` |
| Download the newest model version on demand | `manage_models.py latest` / `pull --latest` |
| Detect and apply model updates | `manage_models.py check` / `update` |
| Uninstall a model | `manage_models.py remove` |
| Auto-configure the personal computer | `auto_setup.py --repair --deploy --connect --yes` |
| In-app download manager | `model_manager_mcp.py` — MCP stdio server loaded by WorkBuddy, with download control, progress and storage management |
| Graphical management | `panel.py` — a local web panel on `127.0.0.1:8777` |
| Update / uninstall the plugin itself | `self_update.py`, `installer.py` |

Three properties follow from the local deployment architecture. First, conversation data remains on the host machine; WorkBuddy's official documentation lists data privacy and intranet compliance as intended scenarios for local deployment. Second, no paid API key or per-token fee is required when using a locally running model. Third, the model can run without an internet connection once it has been downloaded. These properties are documented by WorkBuddy ("Model Configuration").

**Relationship to third-party client enhancers.** Tools such as WorkDaddy are standalone desktop applications that attach to a running WorkBuddy client over the local debugging protocol and inject panels into it. Workmummy takes a different, non-invasive route: it never modifies the client binary and never attaches to a running client process. It delivers equivalent management capability through three independent surfaces — natural-language conversation, a `workmummy` command line, and a local web panel. Consequently Workmummy cannot add panels inside the WorkBuddy window itself; use the standalone panel or the command line for that.

**License boundary.** The source code of this skill is distributed under the MIT License (see `LICENSE`). The model weights it recommends are third-party artifacts governed by their own licenses. MIT does not extend to those weights. Model licenses differ by family: Qwen3, gpt-oss and Mistral Small use Apache 2.0; DeepSeek-R1, Phi and GLM use MIT; Llama uses a community license that is not OSI-approved; Gemma 1–3 use a custom terms-of-use agreement, while Gemma 4 uses Apache 2.0. Readers must verify the license on the official model repository before commercial use.

---

## 2. Prerequisites

| Requirement | Detail |
|---|---|
| WorkBuddy | Desktop client with support for custom models. WorkBuddy officially supports local Ollama deployment. |
| Python | Version 3.8 or newer. All bundled scripts use only the Python standard library; no third-party packages are required. |
| Ollama | Version 0.40.18 or a comparable recent release. The skill can guide installation if it is absent. |
| Disk space | At least 4 GB for the Ollama binaries, plus space for model weights. Model files range from roughly 0.5 GB to more than 40 GB. |
| Memory | 8 GB of system memory for 3B-class models; 16 GB for 7B–8B models. See the hardware table in section 6.2. |
| Network | Required to download the skill package, the model weights, and to query the official model library. Inference itself is offline. |

**Speculation note.** The memory figures in this document are conservative estimates for Q4 quantization at approximately 8k context, compiled from public guides. Actual usage depends on context length, concurrency, and runtime overhead. Always confirm with `ollama ps` after loading a model.

---

## 3. Installation

### 3.1 Option A — One-click installer (recommended)

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/gjh614223/Workmummy/main/install.sh | bash
```

```powershell
# Windows PowerShell
irm https://raw.githubusercontent.com/gjh614223/Workmummy/main/install.ps1 | iex
```

The installer downloads the repository archive, copies the skill into `~/.workbuddy/skills/workmummy`, and then:

- creates a command-line entry point — `~/.local/bin/workmummy` on macOS/Linux, `%LOCALAPPDATA%\Workmummy\workmummy.cmd` on Windows;
- on Windows, adds that directory to the user `PATH` and registers an uninstall entry under *Settings → Apps → Workmummy*;
- registers the `workmummy` MCP server in `~/.workbuddy/mcp.json`, so WorkBuddy loads the in-app download manager on startup; the previous file is backed up as `mcp.json.bak` and any other MCP entries are left untouched;
- writes an installation record to `~/.workbuddy/workmummy/install-record.json`.

Uninstalling reverses all of it, including the MCP entry. A failed MCP registration never blocks the installation — the skill works without it.

Review the script source in the repository root before executing it; piping a remote script into a shell executes code from the network. Use `install.sh --local` / `install.ps1 -Local` to install from a source tree you have already downloaded.

### 3.2 Option B — Clone from GitHub

```bash
git clone https://github.com/gjh614223/Workmummy.git ~/.workbuddy/skills/workmummy
```

```powershell
git clone https://github.com/gjh614223/Workmummy.git "$env:USERPROFILE\.workbuddy\skills\workmummy"
```

Repository names on GitHub are case-sensitive in raw-file URLs. Use the exact spelling `Workmummy` with an uppercase first letter.

### 3.3 Option C — Install from the ZIP attachment (offline, no Git required)

1. Obtain `workmummy.zip` from the distribution channel provided with this documentation. It contains the files and preserves the directory structure shown in section 9.
2. Extract the archive. The extracted top-level folder must be `workmummy` and must contain `SKILL.md` at its root. If extraction produces an extra nested folder, move the inner folder up.
3. Copy the entire `workmummy` folder into the user-level skill directory:

   ```bash
   cp -R workmummy ~/.workbuddy/skills/
   ```

   ```powershell
   Copy-Item -Recurse workmummy "$env:USERPROFILE\.workbuddy\skills\"
   ```

To share the skill within a single project instead of across all projects, place the folder in `{project}/.workbuddy/skills/` and commit it to that project's repository.

### 3.3.1 macOS source distribution

`dist/workmummy-macos-<VERSION>.tar.gz` is the macOS distribution. It ships the full source with LF line endings and executable permissions, and is separate from the Windows standalone build — neither overwrites the other. PyInstaller cannot cross-compile, so macOS uses the source + `install.sh` path; Python 3.8+ is required. See `INSTALL-macOS.md` inside the archive for the full procedure and verification steps.

```bash
tar -xzf workmummy-macos-<VERSION>.tar.gz && cd workmummy
bash install.sh --local
```

### 3.4 Option D — Standalone executable on Windows (no Python required)

`dist/workmummy-standalone-win64.zip` contains a self-contained build (about 10 MB compressed, 24 MB extracted) that embeds a Python 3.13 runtime. It runs on Windows without a system Python installation, so it is suitable for machines where Python is absent or cannot be installed.

```powershell
# Download the distribution archive and unpack it
irm https://raw.githubusercontent.com/gjh614223/Workmummy/main/dist/workmummy-standalone-win64.zip -OutFile workmummy-standalone-win64.zip
Expand-Archive workmummy-standalone-win64.zip -DestinationPath . -Force
```

**Easiest install:** after extracting, double-click **`install.bat`** in the unpacked folder. A graphical wizard opens and:

1. prompts you to **force-quit WorkBuddy** (window + tray icon);
2. after you click *I've quit — install now*, it installs the skill in the background;
3. shows **`OK: true`** in a window that stays open (never flashes away);
4. **immediately launches the 🐱 floating companion** — no need to wait for a restart;
5. detects **Ollama** — if absent, offers an *Install Ollama automatically* button that runs the official installer (`irm https://ollama.com/install.ps1 | iex`) in the background with live progress. Skipping it or a failure does not affect the workmummy installation, and the manual command is shown on failure.

If no Python with tkinter is available, the wizard falls back to a command-line install that also prints a clear `OK: true` banner. No command line and no hunting for the executable in either case.

Alternatively run it yourself:

```powershell
.\workmummy\workmummy.exe version
.\workmummy\workmummy.exe doctor
```

**Important — do not copy `workmummy.exe` on its own.** This is an onedir build: the executable loads `python313.dll` and other runtime files from the `_internal\` folder beside it. Running the `.exe` by itself produces `Failed to load Python DLL ...\_internal\python313.dll` and exits immediately. Always run it from inside the extracted `workmummy\` folder, or use `install.bat`.

**Why a folder and not a single .exe.** An earlier build shipped one self-extracting `.exe`. On Windows machines with endpoint protection enabled, that build failed to start: the extractor could not write its bundled `VCRUNTIME140.dll` into the temporary directory and aborted with `Failed to extract VCRUNTIME140.dll: Permission denied`. The copy in the repository kept working only because it had already been vetted, so a freshly downloaded copy did not run. The current build keeps the runtime libraries on disk next to the executable instead of extracting them at every start, which removes the failure mode entirely. Keep `workmummy.exe` and its `_internal\` folder together — moving the executable on its own breaks it.

**Double-click behaviour.** Double-clicking `workmummy.exe` opens an interactive menu instead of printing help and closing the window. Choose `1` to install or update the skill, `2` to check installation status, `3` to run diagnostics, `4` to open the panel, or `5` to show the version. After each action the window waits for Enter before returning to the menu, so status and error messages stay visible. The window closes only when you choose `0`. Scripted calls are unaffected: passing any argument (for example `workmummy.exe doctor`) runs that command directly without the menu, and a no-argument call whose stdin is not interactive prints help and exits as before.

The executable also embeds a copy of the skill scripts and the version file. When a skill installation is present it runs the on-disk scripts, so updates to the scripts take effect without rebuilding the executable. If no installed skill is found it falls back to the embedded copy; in that fallback the self-update and self-uninstall commands have no installed skill directory to act on. The installer copies the whole standalone program into the skill's `bin\workmummy-standalone\` folder and into `%LOCALAPPDATA%\workmummy\workmummy-standalone\`, so `workmummy install` keeps both copies in step with the build.

To install the skill from the command line instead of the menu:

```powershell
.\workmummy.exe install    # install / update the skill in WorkBuddy
.\workmummy.exe status     # show the current installation status
```

To rebuild it from source, install PyInstaller and run:

```bash
python -m pip install pyinstaller
python -m PyInstaller --clean --distpath dist --workpath build workmummy.spec
```

### 3.5 Activation — does WorkBuddy need to be closed?

| Question | Answer |
|---|---|
| Does the file copy alone make the skill available? | The files must land in a directory WorkBuddy scans — `~/.workbuddy/skills/{skill-name}/` for user-wide availability, or `{project}/.workbuddy/skills/{skill-name}/` for a single project. A ZIP merely downloaded to the Downloads folder is not loaded. |
| Must the folder name match the skill name? | Yes. The `name` field in the `SKILL.md` frontmatter must equal the folder name, otherwise the loader cannot resolve the entry. For this skill both are `workmummy`. |
| Is a full client restart required? | Recommended but not always mandatory. WorkBuddy scans the skill directory when a task starts, so starting a **new task** is usually sufficient for the skill to appear and be callable. |
| What still requires a full restart? | Enabling or disabling a skill, and replacing an already-loaded skill's files, take effect for newly started conversations. A skill already loaded into the running conversation remains usable in that conversation, but a full exit — including the tray process — followed by a relaunch forces a clean rescan. |
| How to exit completely on Windows? | Close the window, then right-click the WorkBuddy tray icon and choose *Quit* / *Exit*. Confirm that no `WorkBuddy.exe` process remains in Task Manager. Relaunch from the Start menu or the desktop shortcut. |

**Recommended sequence for a first installation.** (1) Run the installer or copy the folder into the skill directory. (2) Open the Skills panel via the left sidebar *Experts · Skills · Connectors* → *Skills* tab and confirm `workmummy` appears under *Installed*. (3) Start a **new task**. (4) If it does not appear, fully exit the client including the tray process, relaunch, and open a new task.

**Installation success is explicit.** Both `install.bat` and the interactive menu (`workmummy.exe` → `1`) print a clear `OK: true — Workmummy installed` banner when the install succeeds. The only thing left to do is **force-quit WorkBuddy and relaunch it** — no other manual configuration is required. The MCP entry, PATH entry, uninstall record and the 🐱 companion autostart are all set up automatically.

---

## 4. Three Ways to Drive Workmummy

### 4.1 Conversation

Ask in natural language; the skill runs the same scripts:

- "Set up a local LLM based on my computer's hardware."
- "What is the newest version of qwen3 I can download?"
- "Check whether any of my local models have updates."
- "Uninstall the qwen3:0.6b model."
- "Run a health check and configure my computer automatically."

### 4.2 Command line

The installer creates a `workmummy` entry point. On Windows this is `%LOCALAPPDATA%\workmummy\workmummy.cmd`; if `workmummy.exe` is also present in that directory (see section 3.4), Windows resolves `workmummy` to the `.exe` because executable files take precedence over batch files. On macOS/Linux the entry point is `~/.local/bin/workmummy`.

| Command | Effect |
|---|---|
| `workmummy install` | Install or update the Workmummy skill in WorkBuddy |
| `workmummy status` | Show installation status (skill directory, version, entry point) |
| `workmummy setup` | One-command auto-configuration: diagnose → repair → select → deploy → connect → verify |
| `workmummy doctor` | Diagnostics only; changes nothing |
| `workmummy models list` | List installed models with manifest status |
| `workmummy models discover` | List model families available in the official library |
| `workmummy models tags {model}` | List every available tag with size and publication age |
| `workmummy models latest {model}` | Select the newest available tag |
| `workmummy models pull {model}` | Download a model (`--latest` selects the newest tag) |
| `workmummy models update --all` | Re-download every model that has a newer version |
| `workmummy models remove {model}` | Uninstall a model |
| `workmummy panel` | Start the local management panel |
| `workmummy update` | Update Workmummy itself to the latest release |
| `workmummy check-update` | Check whether a newer Workmummy exists |
| `workmummy version` | Show version information |
| `workmummy uninstall` | Remove Workmummy (keeps downloaded model weights) |

### 4.3 In-app download manager (MCP)

`scripts/model_manager_mcp.py` is registered in `~/.workbuddy/mcp.json` as a stdio MCP server named `workmummy`. WorkBuddy starts it as a child process when the host launches and terminates it when the host exits; it owns no window and does not block normal WorkBuddy operation. This is the integration path that satisfies host-bound lifecycle — WorkBuddy does not publish an API for injecting panels into its main window.

Ask in WorkBuddy chat, for example "open the model download manager" or "show download progress", and the assistant calls these tools and renders the result in the conversation:

| Tool | Purpose |
|---|---|
| `models_list` | installed models with size and manifest status |
| `models_catalog` / `models_tags` | discover downloadable families and tags |
| `download_start` | start a background pull; returns a task id |
| `download_status` | state, progress %, speed, ETA and errors |
| `download_pause` / `download_resume` / `download_cancel` | control a task |
| `storage_info` / `storage_set` | inspect and save the model directory |

Two implementation boundaries are reported honestly to the user: (1) Ollama has no true resumable pause, so `download_pause` terminates the pull process and `download_resume` restarts it (Ollama reuses cached layers); (2) `storage_set` writes `~/.workbuddy/workmummy/config.json` only — Ollama reads `OLLAMA_MODELS` at process start, so a restart is required and the server never edits the Ollama database.

The server speaks newline-delimited JSON-RPC over stdio and returns results in the standard MCP shape (`content: [{type: "text", text: …}]`), so the host renders tool output directly. Progress text is sanitised before display: ANSI escapes, Braille spinner frames and block progress-bar glyphs are stripped, and the status line is reduced to a readable phase such as `pulling manifest` or `verifying sha256 digest`. A terminal status (`Paused by user`, `Cancelled by user`, `Download complete`) is never overwritten by late output from the background reader.

A full client exit (including the tray process) and relaunch is required for a newly added `mcp.json` entry to be loaded. To remove the integration, delete the `workmummy` entry from `mcp.json`; no client files are modified.

### 4.4 Local management panel

```bash
python scripts/panel.py          # or: workmummy panel
```

The panel opens `http://127.0.0.1:8777/` and shows:

- an environment card: Python version, Ollama installation and service state, model-directory consistency, WorkBuddy configuration count, hardware summary;
- the local model table with a **new version available** marker per model and inline *Update* / *Uninstall* actions;
- a search box for the official library: enter a model name, list its published tags with sizes and dates, and download any tag or the newest one;
- a live task log that streams `ollama pull` / `ollama rm` output;
- one-click *Diagnose and connect*.

The panel binds to `127.0.0.1` only and is not reachable from the network. Use `--port` to change the port.

### 4.5 🐱 Desktop companion (floating model-pool manager)

Installation registers a small always-on-top cat icon that starts automatically at login (Windows Startup folder, silent VBS launcher). It stays visible across all windows, can be dragged anywhere, and right-click exits. Click the cat to open the menu:

- **🔄 Switch primary model** — pick a new primary from the pool or from downloaded models.
- **⏹ Stop current model** — lists models from `ollama ps` and stops the selected one.
- **⬇ Load / download another model** — background `ollama pull` with visible result; downloaded models can be set as primary directly.
- **⭐ Manage pool** — add/remove models so several stay ready for instant switching (联合多模型待命切换).

State lives in `~/.workbuddy/workmummy/cat-companion.json` (`primary` + `pool`). To start it manually: `python scripts/cat_companion.py` (needs a Python with tkinter; the installer finds one automatically). The companion only manages Ollama models and its own local config — it never modifies WorkBuddy's own configuration.

---

## 5. Complete Usage Workflow

### Step 0 — Diagnose

```bash
python scripts/auto_setup.py --check-only
```

Reports Python version, Ollama installation and service reachability, model-directory consistency, existing WorkBuddy model entries, and hardware. Each line states a conclusion and, when it fails, the corrective action.

### Step 1 — Detect hardware

```bash
python scripts/detect_hardware.py --json -o hardware.json
```

Reports operating system, CPU, total system memory, GPU name and reported VRAM, available disk space, and whether Ollama is installed. Failed probes are reported as "unknown" rather than guessed. On Windows the script uses PowerShell/CIM; on macOS `sysctl` and `system_profiler`; on Linux it reads `/proc` and calls `nvidia-smi` when available. The Windows `AdapterRAM` field is a 32-bit value and may be capped at 4 GB for larger cards, so the script flags such readings as potentially unreliable.

### Step 2 — Select a model

```bash
python scripts/recommend_model.py --hardware hardware.json --use general
```

The script computes two budgets: a **fast budget** (VRAM that can hold the model entirely in GPU memory) and a **total budget** (VRAM plus a portion of system memory, because Ollama can offload layers to RAM). Each recommendation is labelled with a speed tier. The `--use` parameter accepts `general`, `chinese`, `code`, `reasoning`, `vision`, and `extreme-light`. For WorkBuddy Agent tasks, prefer a model with tool-calling support; without it the assistant degrades to plain chat.

### Step 3 — Install Ollama, if required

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

```bash
ollama pull {model-tag}
```

To take the newest published tag instead of a fixed one:

```bash
python scripts/manage_models.py pull qwen3 --latest --yes
```

### Step 5 — Verify the local service

```bash
python scripts/verify_ollama.py --model {model-tag}
```

The script checks the OpenAI-compatible `/v1/models` endpoint and issues a minimal chat completion request. It resolves Ollama's implicit `:latest` tag, so `my-model` is accepted when the service reports `my-model:latest`. It distinguishes four failure types: `model_quality` (for example, a `token repeat limit` error from a very small model), `load_timeout` (the model is still being loaded into memory — raise `--timeout` or pre-warm with `ollama run`), `service_unreachable`, and `http_error`. A `model_quality` failure does not indicate a deployment fault.

### Step 6 — Connect the model to WorkBuddy

Configuration is performed in the graphical interface; WorkBuddy does not require manual editing of configuration files.

1. Open Settings → Models → Custom Models → Add Model. The model selector in the conversation area also offers a configuration shortcut.
2. Select the **Ollama** provider if available; otherwise choose Custom.
3. Fill in three fields:

   | Field | Value | Note |
   |---|---|---|
   | Base URL | `http://127.0.0.1:11434/v1` | The `/v1` suffix is required. Omitting it causes 404 errors or no output. |
   | API Key | Any placeholder, for example `ollama` | Local Ollama does not validate keys. Models pointing to localhost are exempt from the "missing API key" restriction. |
   | Model name | The exact tag from `ollama list` | Include the colon and version suffix. |

4. Enable **Tool Calling**. This is required for Agent features such as reading local files. If the model supports images, enable image input as well.
5. Set input and output limits according to the model's context window; lower them if memory is constrained.
6. Click **Test Connection**, then **Save** only after the test succeeds.
7. Fully exit the WorkBuddy client, including the tray process, and restart it. Select the model from the Custom Models group in the model selector.

Configuration is stored locally in `workbuddy/models.json` (the legacy path `~/.codebuddy/models.json` remains readable) and is not uploaded to the cloud.

The automated equivalent is `python scripts/auto_setup.py --connect --yes`, which writes the same fields into `workbuddy/models.json` after backing up the previous file. It writes an entry **only for a model that is actually installed** (or that was just downloaded with `--deploy`); if the target model is missing, the step is skipped with an explicit message instead of registering a model that cannot run.

> If you invoke Ollama from a location that is not on `PATH` — the Windows desktop build under `%LOCALAPPDATA%\Programs\Ollama`, or `~/.ollama/bin/ollama` on Linux and macOS — Workmummy still finds it: the executable is resolved against those known locations as well as `PATH`.

### Step 7 — Verify with a real task

Do not validate with a trivial prompt such as "hello". A short prompt succeeds even with a small context window and can hide configuration problems. Instead:

1. Run `ollama ps` and confirm the context size and GPU/CPU split.
2. Ask WorkBuddy to perform a task that requires reading a local file or invoking a tool, such as summarising a document.
3. Confirm that the tool-call loop completes. Only then is the installation verified.

---

## 6. Downloading and Updating Models in Detail

### 6.1 Where the version data comes from

| Question | Data source | Note |
|---|---|---|
| Which tags exist, how large, when published | `https://ollama.com/library/{model}/tags` | The Ollama library page for the model family. |
| Has the local copy changed upstream | `https://registry.ollama.ai/v2/library/{model}/manifests/{tag}` | The OCI manifest as served by the Ollama registry. |
| What is installed locally | `ollama list` plus the local manifest files | Manifest bytes are read from disk and hashed. |

**Update detection is a digest comparison, not a version string.** The registry does not return a `docker-content-digest` header for this endpoint, so Workmummy computes the SHA-256 of the manifest response body and compares it with the SHA-256 of the local manifest file. Verified on 30 November 2026: for `qwen3:0.6b` both are `7df6b6e09427a769808717c0a93cadc4ae99ed4eb8bf5ca557c90846becea435` over identical 858-byte payloads. Equal digests mean the local copy is byte-identical to the published manifest.

**Local manifest locations.** Ollama 0.40.x writes to `{models-dir}/manifests-v2/ollama.com/library/{name}/{tag}`; older releases use `{models-dir}/manifests/registry.ollama.ai/library/{name}/{tag}`. Workmummy checks both. On Windows the effective `{models-dir}` is the value stored in `%LOCALAPPDATA%\Ollama\db.sqlite` (table `settings`, column `models`), which **overrides** the `OLLAMA_MODELS` environment variable.

**What "latest" means.** The library page publishes every tag with a relative publication age ("2 months ago"). Its resolution is coarse: for a single family every tag often shows the same age, so publication time alone cannot separate versions. Workmummy therefore decides in this order:

1. exclude quantization and derivative variants (`-q4_K_M`, `-q8_0`, `-fp16`, `-instruct`, `-thinking`, dated snapshots such as `-2507`);
2. prefer the tag carrying the official **latest** badge, which is Ollama's recommended build for that family;
3. otherwise take the most recently published group, breaking ties by parameter count and flagging the result as ambiguous.

The script prints the chosen tag, its size, its publication age, the reason for the choice, and any same-batch alternatives, so the decision stays auditable. Verified on 30 November 2026: for `qwen3` it selects `qwen3:8b` (the official `latest` badge), and for `llama3.3` it selects `llama3.3:70b`.

**Models outside the official library.** A renamed or hand-built model (for example `my-model:latest`) has no entry in the official registry. Workmummy reports it as *not-in-registry* / *cannot be compared* instead of guessing.

### 6.2 Commands

```bash
# What is installed, and is the manifest on disk?
python scripts/manage_models.py list

# Which model families can be downloaded?
python scripts/manage_models.py discover --filter qwen

# Every published tag of one model
python scripts/manage_models.py tags qwen3

# The newest tag, optionally constrained by a memory budget
python scripts/manage_models.py latest qwen3 --fit-gb 8
python scripts/manage_models.py latest qwen3 --use-hardware

# Which installed models have a newer version upstream?
python scripts/manage_models.py check --all

# Download
python scripts/manage_models.py pull qwen3:8b --yes
python scripts/manage_models.py pull qwen3 --latest --yes

# Update everything that is outdated
python scripts/manage_models.py update --all --yes

# Uninstall a model (deletes the local weights)
python scripts/manage_models.py remove qwen3:8b --yes
```

Every destructive action requires `--yes`. Without it the script prints what it would do and exits with code 10, which lets shell scripts branch on the outcome.

### 6.3 Confirm and manage downloads

```bash
ollama list                 # downloaded models and sizes
ollama show qwen3:8b        # model details
ollama run qwen3:8b         # interactive test
ollama ps                   # currently loaded models and CPU/GPU split
```

### 6.4 Remove downloaded models

```bash
ollama rm qwen3:8b          # remove a model and reclaim disk space
ollama stop qwen3:8b        # unload a model from memory
```

`workmummy models remove {model} --yes` runs `ollama stop` first and then `ollama rm`. The order matters: the Ollama process keeps a handle on the weight file of any model it has loaded, and on Windows the removal then fails with `Access is denied`. The result is a half-removed model — the entry disappears from `ollama list` while the `sha256-*` blob is still on disk. Stopping first releases the handle and the removal completes. If a removal ever fails this way, quit Ollama completely (Windows tray icon, macOS menu bar) and run it again; a blob left behind after the model is gone can be deleted manually from the blobs directory.

Models are stored in the user home directory by default. To relocate them, set the `OLLAMA_MODELS` environment variable and restart Ollama — but note that on Windows the desktop app overrides that variable with the value stored in its own database, as described in section 6.1. To use a proxy for downloads, set `HTTPS_PROXY`; Ollama uses HTTPS for model pulls, and setting `HTTP_PROXY` may disrupt client connections.

### 6.5 If the model does not fit in VRAM

Ollama offloads model layers to system memory when VRAM is insufficient. The model still runs, but generation is substantially slower. Options, in order of preference, are: select a smaller model, use a lower quantization such as Q3, shorten the context with `OLLAMA_CONTEXT_LENGTH`, or quantize the KV cache with `OLLAMA_KV_CACHE_TYPE=q8_0`.

---

## 7. Updating and Uninstalling Workmummy

```bash
python scripts/self_update.py version        # local and remote versions
python scripts/self_update.py check          # exit code 10 when an update exists
python scripts/self_update.py update --yes   # apply the update
python scripts/self_update.py uninstall --yes # remove the plugin
python scripts/installer.py status            # installation status
```

Self-update downloads the `main` branch archive from `https://github.com/gjh614223/Workmummy`, backs up every file it is about to overwrite into `{skill-dir}/.backup/{timestamp}/`, and only then replaces them. Downloaded model weights and `workbuddy/models.json` are never touched.

Uninstalling removes the skill directory, the command-line entry point, the `PATH` entry and the Windows uninstall registration. **Model weights are kept by default** — they belong to Ollama, not to this plugin. Remove them explicitly with `ollama rm {model}` or `workmummy models remove {model} --yes`.

### 7.1 Install and uninstall scope

The command-line entry point, the `PATH` entry, the Windows uninstall registration and the install record are **global side effects**. They belong to exactly one installation, and Workmummy refuses to touch them for anything else:

| Command | Effect |
|---|---|
| `installer.py install --target {dir}` where `{dir}` is `~/.workbuddy/skills/workmummy` | Full install: files, entry point, `PATH`, uninstall registration, install record |
| `installer.py install --target {other-dir}` | **Side-load**: files only. The global entry point, `PATH`, registration and record are left untouched. Use `{other-dir}/bin/workmummy` to run this copy |
| `installer.py uninstall --target {dir}` where `{dir}` is the recorded installation | Full uninstall: directory, entry point, `PATH`, registration, record |
| `installer.py uninstall --target {other-dir}` | Removes that directory only. The current installation keeps working |

This matters in practice: running an install/uninstall round-trip against a scratch directory to test something must never take the real installation down with it.

Two additional safety rules apply to the skill's own uninstaller:

- `self_update.py uninstall` resolves its target from the install record, so running it from a Git clone uninstalls the **installed** copy, not the source tree.
- A directory containing `.git` is treated as a source checkout and is never deleted unless `--force` is passed.

---

## 8. Script Reference

All scripts live in `scripts/` and require only Python 3.8+.

| Script | Purpose | Key parameters |
|---|---|---|
| `auto_setup.py` | Diagnose, repair, select, deploy, connect, verify | `--check-only`, `--repair`, `--deploy`, `--connect`, `--yes`, `--use`, `--model`, `--context`, `--output` |
| `detect_hardware.py` | Report OS, CPU, RAM, GPU/VRAM, disk, Ollama status | `--json`, `-o {file}` |
| `recommend_model.py` | Recommend models by memory budget and use case | `--hardware {file}`, `--ram-gb`, `--vram-gb`, `--use`, `--top`, `--json` |
| `verify_ollama.py` | Check the OpenAI-compatible endpoint and run one inference | `--model {tag}`, `--base`, `--timeout`, `--json` |
| `manage_models.py` | Model lifecycle: list, discover, tags, latest, check, pull, update, remove | `--json`, `--timeout`, `--proxy`, `--models-dir`, `--yes`, `--fit-gb`, `--use-hardware`, `--all` |
| `panel.py` | Local web management panel | `--host`, `--port`, `--no-browser` |
| `self_update.py` | Update or uninstall Workmummy itself | `--skill-root`, `--repo`, `--ref`, `--yes`, `--dry-run`, `--json` |
| `installer.py` | Install / uninstall / status | `--target`, `--force`, `--yes` |

---

## 9. Project Structure

```
workmummy/
├── SKILL.md                      # Skill entry point and workflow
├── VERSION                       # Plugin version, consumed by self_update.py
├── bin/
│   ├── workmummy                 # POSIX command-line entry point
│   └── workmummy.cmd             # Windows command-line entry point
├── scripts/
│   ├── auto_setup.py             # One-command configuration and diagnostics
│   ├── detect_hardware.py        # Cross-platform hardware detection
│   ├── recommend_model.py        # Model recommendation by hardware and use case
│   ├── verify_ollama.py          # OpenAI-compatible endpoint verification
│   ├── manage_models.py          # Model lifecycle management
│   ├── panel.py                  # Local management panel
│   ├── self_update.py            # Plugin self-update and self-uninstall
│   ├── installer.py              # Cross-platform installer and uninstaller
│   ├── model_manager_mcp.py      # MCP stdio server for the in-app download manager
│   └── workmummy_launcher.py     # Entry point for the standalone executable
├── workmummy.spec                # PyInstaller build specification
├── dist/
│   └── workmummy.exe             # Standalone Windows executable (no Python needed)
├── references/
│   ├── model_catalog.md          # Model catalog, hardware tiers, licenses, MLA citations
│   ├── installation.md           # Ollama installation and environment variables
│   └── workbuddy_setup.md        # WorkBuddy integration and troubleshooting
├── install.sh                    # One-click installer (macOS/Linux)
├── install.ps1                   # One-click installer (Windows)
├── uninstall.sh                  # Uninstaller (macOS/Linux)
├── uninstall.ps1                 # Uninstaller (Windows)
├── LICENSE                       # MIT
└── README.md
```

---

## 10. Troubleshooting

| Symptom | Likely cause | Action |
|---|---|---|
| No output or HTTP 404 in WorkBuddy | Base URL missing `/v1`, or service not running | Verify `curl http://127.0.0.1:11434/v1/models` and re-check the URL |
| Model not found (HTTP 400/404) | Model name does not match the tag | Copy the exact name from `ollama list` |
| Model greyed out with an error icon | Incomplete endpoint or key configuration | Reopen the configuration panel and complete the fields |
| Tools are not invoked | Tool Calling disabled | Enable the Tool Calling option and re-save |
| Output truncated | Context window too small | Raise `OLLAMA_CONTEXT_LENGTH` and the WorkBuddy context setting |
| `token repeat limit reached` | Model-quality issue, common below 1B | Use a 4B or larger model; this is not a deployment failure |
| Verification reports `load_timeout` | The model is still being loaded into memory | Raise `--timeout` (for example `--timeout 180`) or run `ollama run {model}` once to warm the weights |
| Very slow generation | Model running on CPU | Check `ollama ps`; reduce model size or quantization |
| `/v1/models` returns an empty list and `ollama list` shows nothing, although model files exist on disk | The model path is wrong. On Windows the Ollama desktop app stores it in `%LOCALAPPDATA%\Ollama\db.sqlite` (table `settings`, column `models`), which **overrides** the `OLLAMA_MODELS` environment variable. Read the `server config` line in the server log to find the effective value. Run `python scripts/auto_setup.py --repair --yes` to correct it, then restart Ollama. |
| Model name rejected although `ollama list` shows a similar name | Ollama resolves an implicit `:latest` tag, so `my-model` and `my-model:latest` both work; a wrong base name still fails. |
| "Cannot be compared" in the update check | The model is not in the official library | Renamed or hand-built models cannot be version-checked; this is expected |
| The panel will not start | The port is occupied | Start it with `python scripts/panel.py --port 9000` |
| Removing a model reports `Access is denied` | Ollama still holds the weight file of a loaded model | Workmummy stops the model first; if it still fails, quit Ollama completely (Windows tray / macOS menu bar) and retry. The `sha256-*` blob may need to be deleted by hand |
| `install.ps1` fails with `unexpected token` or shows mojibake | The file was saved as UTF-8 **without** a BOM, so Windows PowerShell 5.1 decoded it as ANSI and broke the parser | Keep the BOM. The files in this repository are stored as UTF-8 with BOM and CRLF; re-download them rather than re-saving them by hand |
| The installer claims Python is missing although Python is installed | The inline probe passed a double-quoted format string to Python; PowerShell strips those quotes and the snippet fails to parse | The bundled installer probes the version without quotes and skips the Microsoft Store alias |
| The update check reports the remote version as unknown | No route to GitHub | Workmummy tries the proxy from `--proxy`, then `HTTPS_PROXY`/`HTTP_PROXY`, then the Windows system proxy, then a direct connection. Pass one explicitly with `python scripts/self_update.py check --proxy http://127.0.0.1:7890` |
| The local service is reported as unreachable although Ollama is running | A proxy environment variable without `NO_PROXY` sends `127.0.0.1` requests to the proxy | Workmummy bypasses the proxy for local endpoints; if you use your own scripts, add `NO_PROXY=127.0.0.1,localhost` |
| `ollama` is reported as not installed although Ollama is installed | The executable is not on `PATH` | Workmummy also looks in the standard install locations; on Windows the desktop build lives in `%LOCALAPPDATA%\Programs\Ollama\ollama.exe` |
| `workmummy` is not recognised as a command | The entry point was not created, or the terminal was opened before installation | Re-run the installer; open a new terminal so the updated `PATH` takes effect |
| `workmummy.exe` reports `ModuleNotFoundError` for a standard-library module such as `urllib.error` | The build predates the explicit hidden-import list | Rebuild with `workmummy.spec`, which declares the modules loaded dynamically through `runpy` |
| `workmummy.exe` shows mojibake or raises `UnicodeEncodeError` on `✓` | PyInstaller ignores `PYTHONIOENCODING`/`PYTHONUTF8`; the console falls back to a legacy code page | Use a build that calls `_configure_streams()` in the launcher, or set `PYTHONIOENCODING=utf-8` in the environment |
| Configuration changes not applied | Client or tray process still running | Exit WorkBuddy completely, including the tray icon, then restart |

---

## 11. Facts, Estimates, and Disclaimers

- **Documented facts.** WorkBuddy's support for local Ollama deployment, the 11434 port, the OpenAI-compatible interface, and the requirement to enable tool calling are stated in WorkBuddy's official "Model Configuration" documentation. Ollama installation requirements, the `/v1` API surface, and the registry manifest endpoint are stated in the official Ollama documentation.
- **Estimates.** Memory and VRAM figures are planning estimates for Q4 quantization at approximately 8k context, drawn from public guides. They are not vendor guarantees. Actual usage must be checked with `ollama ps`.
- **Observed results.** On 30 November 2026 the digest comparison was verified byte-for-byte for `qwen3:0.6b`; the panel, the update check, and the installer were exercised on Windows with Ollama 0.40.19. Results on other hardware may differ.
- **Judgement calls.** "Newest tag" and "newer version" are engineering heuristics described in section 6.1 — a publication-age ordering and a manifest-digest comparison. They are not official version contracts, and a custom model outside the official library cannot be checked at all.
- **Licensing.** "Free to download" does not mean "MIT licensed." Llama Community License and Gemma 1–3 terms impose additional conditions. Evaluate them before commercial use, and verify the license on the official repository because license families change across releases.
- **Privacy.** The scripts do not transmit hardware information, conversations, or API keys. The panel binds to `127.0.0.1` only. Model configuration is stored locally by WorkBuddy. The only outbound requests are to `ollama.com`, `registry.ollama.ai`, and `raw.githubusercontent.com` for version and tag lookups.

---

## 12. References (MLA)

"Model Configuration | WorkBuddy - AI Agent Office Paradigm." *WorkBuddy*, www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Model. Accessed 30 Nov. 2026.

"Windows." *Ollama*, docs.ollama.com/windows. Accessed 30 Nov. 2026.

"Local FAQ." *Ollama*, docs.ollama.com/faq. Accessed 30 Nov. 2026.

"qwen3: Tags." *Ollama Library*, ollama.com/library/qwen3/tags. Accessed 30 Nov. 2026.

"API Reference." *Ollama*, docs.ollama.com/api. Accessed 30 Nov. 2026.

"WorkDaddy." *GitHub*, github.com/babygoton/WorkDaddy. Accessed 30 Nov. 2026.

"Ollama VRAM Requirements: Complete 2026 Guide to GPU Memory for Local LLMs." *LocalLLM.in*, localllm.in/blog/ollama-vram-requirements-for-local-llms. Accessed 29 Nov. 2026.

"LLM VRAM Calculator: Can Your GPU Run It? (2026)." *PromptZone*, www.promptzone.com/llm-gpu-calculator. Accessed 29 Nov. 2026.

"本地运行 Ollama 的硬件要求：内存、显卡、CPU." *Agent Lingshu*, www.ainomam.com/zh/post/run-ollama-locally-requirements-2026. Accessed 29 Nov. 2026.

"開源模型怎麼選？一次搞懂 Llama、Qwen、DeepSeek 授權與量化規格." *Ted聊科技*, adersaytech.com/ai-hardware/open-source-llm-family-guide.html. Accessed 29 Nov. 2026.

"开放权重与闭源模型：定义、许可证条款、数据与生命周期、自托管取舍与选型清单." *AIMap智图*, aimap.page/zh-hans/learn/ai-business/open-vs-closed. Accessed 29 Nov. 2026.

---

## 13. License

[MIT](LICENSE) © 2026 gjh614223

The MIT License applies to the skill source code and documentation only. It does not apply to third-party model weights downloaded through Ollama.
