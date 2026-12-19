# Workmummy macOS 安装说明

本包是 Workmummy 的 **macOS 源码分发版**，与 Windows 独立程序包
（`workmummy-standalone-win64.zip`）分开维护，互不覆盖。

## 为什么是源码包

Workmummy 本体是 Python 编写的工作室技能，macOS 的官方安装路径一直是
`install.sh` + `installer.py`。PyInstaller 不支持跨平台编译，Windows 主机
无法产出 macOS 原生 `.app` / `.dmg`，因此本分发包提供完整源码，统一 LF
换行并保留可执行权限，在 macOS 上解压后一条命令即可安装。

## 前置条件

- macOS 10.15 或更高版本
- Python 3.8 或更高版本（`python3 --version` 检查）
- 安装完成后需重启 WorkBuddy 才能加载技能

## 安装步骤

```bash
# 1. 解压
tar -xzf workmummy-macos-<VERSION>.tar.gz
cd workmummy

# 2. 校验（可选，包内含 SHA256SUMS）
shasum -a 256 -c SHA256SUMS

# 3. 从本地源码安装
bash install.sh --local

# 4. 完全退出 WorkBuddy（含托盘）后重启，技能列表才会刷新
```

安装器会把技能复制到 `~/.workbuddy/skills/workmummy`，注册命令行入口
`~/.local/bin/workmummy`，并在 `~/.workbuddy/mcp.json` 中注册下载管理 MCP
（原文件备份为 `mcp.json.bak`）。

## 验证安装

```bash
# 技能是否落盘
ls ~/.workbuddy/skills/workmummy/VERSION

# 命令行入口
~/.local/bin/workmummy help

# 环境体检（只读）
python3 ~/.workbuddy/skills/workmummy/scripts/auto_setup.py --check-only
```

## 与 Windows 版本的区别

| 项目 | macOS 分发包 | Windows 独立程序包 |
|---|---|---|
| 文件名 | `workmummy-macos-<VERSION>.tar.gz` | `workmummy-standalone-win64.zip` |
| 运行依赖 | Python 3.8+ | 内嵌 Python 3.13，无需系统 Python |
| 安装入口 | `bash install.sh --local` | 双击 `install.bat` 向导 |
| 桌面悬浮猫 | Python tkinter 环境需可用 | 内嵌运行时直接支持 |

两者共用同一套脚本与版本号，功能一致，仅分发形态不同。
