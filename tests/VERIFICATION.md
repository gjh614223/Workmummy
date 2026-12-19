# 验证方式说明（Workmummy 独立安装器增量）

## 0. 安全前提

本开发/验证环境运行着真实 WorkBuddy。所有自动化验证遵守：

- 不启动、不关闭、不强杀真实 WorkBuddy 进程；WorkBuddy 控制全部经
  `ProcessController` 协议注入的 `MockProcessController`。
- 测试进程显式设置 `WORKMUMMY_NO_WB_CONTROL=1`，`make_controller()` 必走 Mock。
- 不发起真实网络推理请求、不下载任何模型；Ollama HTTP 与 `chat_once` 均被 Mock。
- 配置测试只写 `tests/_tmp_*` 临时目录，不触碰真实 `~/.workbuddy/` 文件。
- `workbuddy_control.py` / `install_wizard.py` 源码中不存在强制结束进程的 API。

## 1. 静态检查

```bash
# 编译全部改动/新增脚本（只生成 __pycache__，不执行业务逻辑）
python -m py_compile scripts/win_subprocess.py scripts/paths.py \
  scripts/workbuddy_control.py scripts/install_wizard.py scripts/installer.py \
  scripts/cat_companion.py scripts/selection_bridge.py scripts/parallel_inference.py \
  scripts/inference_panel.py scripts/build_standalone.py \
  ../model-manager-gui/app/win_subprocess.py \
  ../model-manager-gui/app/core.py ../model-manager-gui/app/installer.py

# 红线 grep：对 WorkBuddy 不得出现强杀 API
grep -nE 'taskkill|TerminateProcess' scripts/workbuddy_control.py scripts/install_wizard.py
# 期望：无匹配（model-manager-gui/app/core.py 中的 taskkill 仅作用于 Ollama，允许）
```

## 2. 隔离单元测试（全 Mock）

工作目录：`workmummy/`

```bash
WORKMUMMY_NO_WB_CONTROL=1 python -m unittest discover -s tests -p 'test_*.py' -v
```

覆盖：

| 测试文件 | 覆盖范围 |
|---|---|
| `test_workbuddy_control.py` | 全流程阶段顺序、取消零副作用、关闭失败中止安装、安装失败如实回报、重启失败手动入口、无强杀 API |
| `test_selection_bridge.py` | 旧文件兼容、未知字段保留、写前备份、inference 增量键、watcher 提示式回调 |
| `test_parallel_inference.py` | 单模型单次请求、并发上限 ≤4、失败隔离、超时/HTTP 错误、停止机制、事件回调 |
| `test_e2e_mock.py` | 端到端串联、helper 隐藏窗口标志与错误可见性、VBS 文本逐字一致、cat 配置往返、无 7-Zip 优雅降级 |

## 3. 构建期验证

- `build_sfx()` 降级链：优先 7-Zip SFX（`SEVENZIP=<7z.exe 路径>` 可指定）→
  缺失则 Windows 自带 `iexpress.exe /N <sed>` → 两者都不可用才保留 zip，构建不失败。
- IExpress SED：`InstallPrompt/DisplayLicense/FinishMessage` 全空，
  `ShowInstallProgramWindow=0`、`HideExtractionUI=1`、`HideExtractAnimation=1`；
  `AppLaunched=cmd.exe /c install.bat`（裸命令、不带外层引号。旧值
  `AppLaunched="wscript.exe //nologo launch.vbs"` 被 IExpress 的 CreateProcess
  解析为不存在的 exe，运行时报「创建进程 <> 时出错。参数错误。」）。
- 构建期 `refresh_bundled_scripts()` 用当前 `scripts/*.py` 覆盖 onedir 随包脚本，
  避免复用 `bin/workmummy-standalone/` 旧产物时 CAB 内仍是旧向导（缺进度条、
  缺 paths/workbuddy_control 等新模块）。
- `install.bat` 的两条向导分支均以 `ws.Run ..., 1, False`（SW_SHOWNORMAL）启动
  `install_wizard.py`，向导窗口可见；只隐藏 cmd 黑窗与后台安装子进程。启动
  向导的两条分支都不走 CLI 直装。
- 向导确认页主按钮为「安装」，用户点击后才进入编排；进度条按 5 个阶段显示
  0/20/40/60/80/100%，只在主线程 `_poll` 中更新，后台线程仅投递队列。
- 本机实测产物：`dist/workmummy-standalone-installer.exe`（PE/MZ，内含
  install.bat 与 install_wizard.py）与 `dist/workmummy-standalone-win64.zip`。
  解压后的实际窗口行为需在隔离沙箱人工确认（本环境禁止执行安装器）。

## 4. 需人工在隔离环境执行的验收（本环境禁止执行）

1. 准备隔离 Windows 沙箱（非当前会话），双击 SFX 安装器：确认不再出现
   「创建进程 <> 时出错」；IExpress 解压后弹出可见的图形安装对话框。
2. 确认页点「取消」：确认 WorkBuddy 未退出、未安装、配置未变。
3. 点「安装」：确认进度条按 5 阶段推进（0→100%）、各阶段状态显示、正常退出后
   自动重启、悬浮猫立即浮现；后台安装不弹 cmd 黑窗。
4. 悬浮猫菜单：既有 4 项顺序不变，新增两项在分隔线后、退出前；右键退出与拖拽不变。
5. 「打开模型管理器」：确认三 Tab 与下载确认语义无回归。
6. 「多模型推理」：单模型一次请求；多模型并发分块汇总；单模型超时不影响其他。

## 5. 已知环境限制

- 本环境禁止真实进程控制与真实下载，故时序图 A 的真实退出/重启只能在隔离沙箱人工验收。
- 本环境无 7-Zip，但已用系统自带 IExpress 基于现成 `bin/workmummy-standalone/`
  onedir 实际产出单文件 exe；7-Zip SFX 路径仍保留给具备 7-Zip 的构建机。
- 本环境 Python 无 tkinter：即便 PyInstaller 可用，也必须在**带 tkinter 的 Python 构建机**上构建，
  否则随包 workmummy.exe 无法以 runpy 方式启动图形安装向导（spec 已把 tkinter 列入 HIDDEN_IMPORTS）。
- install.bat 的主路径与回退路径都只启动 install_wizard.py，禁止直接 `workmummy.exe install`
  绕过「保存工作」确认与安全退出/重启编排；该约束已加静态回归断言。
