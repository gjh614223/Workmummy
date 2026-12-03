#!/usr/bin/env python3
"""图形安装向导的引导器。

由 install.bat 用「当前可用的任意 Python」调用。它负责：
  1. 复用 installer._tkinter_python() 找到带 tkinter 的解释器；
  2. 用那个解释器启动 install_wizard.py；
  3. 找不到时返回退出码 2，让 bat 降级到命令行安装。

这样把「探测带 tkinter 的解释器」的逻辑收敛到 installer 一处，
避免 install.bat 只会试 python / py -3 而漏掉 uv 等安装的 Python。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    # 从同目录的 installer.py 载入解释器探测函数（纯标准库，安全）。
    sys.path.insert(0, str(HERE))
    try:
        import installer
    except ImportError as exc:
        print(f"[wizard-launcher] 无法载入 installer.py: {exc}", file=sys.stderr)
        return 2

    py = installer._tkinter_python()
    if not py:
        print("[wizard-launcher] 未找到带 tkinter 的 Python，降级命令行安装。",
              file=sys.stderr)
        return 2

    wizard = HERE / "install_wizard.py"
    if not wizard.exists():
        print(f"[wizard-launcher] 未找到向导脚本: {wizard}", file=sys.stderr)
        return 2

    try:
        proc = subprocess.run([py, str(wizard)], cwd=str(HERE.parent))
        return proc.returncode
    except OSError as exc:
        print(f"[wizard-launcher] 启动向导失败: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
