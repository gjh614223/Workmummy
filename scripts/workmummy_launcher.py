"""Workmummy standalone executable entry point.

This module is bundled with PyInstaller.  It embeds a Python runtime and acts
as a drop-in replacement for the interpreter referenced by ``sys.executable``
in the Workmummy scripts.  Two invocation forms are supported:

  1. ``workmummy.exe <subcommand> [args]``   - CLI dispatch, mirrors bin/workmummy
  2. ``workmummy.exe <path/to/script.py> [args]`` - run a script directly; this
     is emitted internally when scripts call ``[sys.executable, script, ...]``

Scripts are executed from disk with ``runpy`` so ``__file__`` keeps pointing at
the real skill directory.  A copy of the scripts is embedded in the executable
as a fallback for standalone distribution.

Double-click behaviour (Windows): with no arguments and an interactive stdin,
the program shows an interactive menu instead of printing help and exiting
immediately.  This keeps status and error messages visible instead of the
console window flashing and disappearing.
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

USAGE = """Workmummy - WorkBuddy local LLM management tool (standalone)
Usage: workmummy.exe <command> [arguments...]

Commands:
  install           install or update the Workmummy skill in WorkBuddy
  status            show the current installation status
  setup             one-command auto-configuration (detect -> select -> deploy -> connect)
  doctor            diagnostics only, changes nothing
  models            model lifecycle (list / tags / latest / pull / update / remove)
  panel             open the local management panel
  update            update Workmummy itself to the latest release
  check-update      check whether a newer Workmummy exists
  version           show version information
  uninstall         remove this skill (downloaded models are kept)

Examples:
  workmummy.exe install
  workmummy.exe status
  workmummy.exe doctor
  workmummy.exe models list
  workmummy.exe version
"""

DISPATCH = {
    "install": ("installer.py", ["install"]),
    "status": ("installer.py", ["status"]),
    "setup": ("auto_setup.py", []),
    "doctor": ("auto_setup.py", ["--check-only"]),
    "models": ("manage_models.py", []),
    "panel": ("panel.py", []),
    "update": ("self_update.py", ["update"]),
    "check-update": ("self_update.py", ["check"]),
    "version": ("self_update.py", ["version"]),
    "uninstall": ("self_update.py", ["uninstall"]),
}

# 独立程序（onedir 构建）所在的目录名。向上查找技能根时必须跳过它，
# 否则会把独立程序目录误当成技能根。
_STANDALONE_DIR_NAMES = {"workmummy-standalone", "_internal"}

MENU = """
============================================================
  Workmummy - WorkBuddy local LLM management tool
============================================================

  1) Install / update the Workmummy skill
  2) Show installation status
  3) Run environment diagnostics (doctor)
  4) Open the local management panel
  5) Show version
  0) Exit

  Type a number and press Enter.
"""


def _configure_streams() -> None:
    """Restore the requested output encoding inside the frozen executable.

    PyInstaller ignores PYTHONIOENCODING and PYTHONUTF8 by design.  Without
    this shim, Chinese text is mojibake under a GBK console and characters
    such as '✓' raise UnicodeEncodeError.
    """
    requested = os.environ.get("PYTHONIOENCODING", "")
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            if requested:
                stream.reconfigure(encoding=requested, errors="replace")
            else:
                stream.reconfigure(errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def _embedded_root() -> Path | None:
    """Return the root of the scripts bundled inside the executable."""
    base = getattr(sys, "_MEIPASS", None)
    if not base:
        return None
    root = Path(base) / "workmummy"
    return root if (root / "scripts").is_dir() else None


def find_skill_root() -> Path:
    """Locate the skill directory that owns the scripts folder.

    Priority order matters:

    1. ``WORKMUMMY_SKILL_ROOT`` — explicit override.
    2. The embedded copy inside the standalone program.  When the program
       runs from an extracted folder it carries its own scripts, and using
       them avoids copying a skill directory onto itself (the installed
       directory would be both source and target, which silently installs
       nothing).
    3. A skill directory above the executable on disk.
    4. The default installed location.
    """
    override = os.environ.get("WORKMUMMY_SKILL_ROOT")
    if override and (Path(override) / "scripts").is_dir():
        return Path(override).resolve()

    # 技能根必须有 launcher 自身，不能只凭任意 scripts/ 目录判断。
    # 否则上级路径里诸 WorkBuddy\resources\vendor\python\scripts 会被误认，
    # 导致安装去错误目录找 installer.py、静默失败且不输出 OK。
    def is_skill_root(candidate: Path) -> bool:
        return (candidate / "scripts" / "workmummy_launcher.py").is_file()

    # 源码态：本脚本所在项目的根目录最可靠。
    source_root = Path(__file__).resolve().parent.parent
    if not getattr(sys, "frozen", False) and is_skill_root(source_root):
        return source_root

    # 独立程序自带的那份脚本优先：它是"发行版"，比磁盘上可能过期的安装更可靠。
    embedded = _embedded_root()
    if embedded and is_skill_root(embedded):
        return embedded

    exe = Path(sys.executable).resolve()
    # 逐级向上查找。跳过独立程序目录（bin\workmummy-standalone\）：
    # 它内部含 _internal\ 与 exe，本身不是技能根，若误判会让安装器把
    # 已安装的技能目录当成源目录自我覆盖，而运行中的 DLL 无法被替换。
    for candidate in exe.parents:
        if candidate.name in _STANDALONE_DIR_NAMES:
            continue
        if is_skill_root(candidate):
            return candidate

    default = Path.home() / ".workbuddy" / "skills" / "workmummy"
    if is_skill_root(default):
        return default

    raise SystemExit(
        "Error: cannot locate the Workmummy scripts directory.\n"
        "Install the skill first, or set WORKMUMMY_SKILL_ROOT."
    )


def run_script(script: Path, args: list[str]) -> int:
    """Execute *script* as __main__ with a correct __file__ and sys.path."""
    script = script.resolve()
    if not script.is_file():
        raise SystemExit(f"Error: target script not found: {script}")
    scripts_dir = str(script.parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    sys.argv = [str(script), *args]
    runpy.run_path(str(script), run_name="__main__")
    return 0


def _run_command(cmd: str, extra: list[str] | None = None) -> int:
    """Dispatch one menu command and return its exit code."""
    if cmd not in DISPATCH:
        print(f"Error: unknown subcommand '{cmd}'", file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return 2
    root = find_skill_root()
    script_name, prefix = DISPATCH[cmd]
    return run_script(root / "scripts" / script_name, prefix + (extra or []))


OK_BANNER = """
  ============================================================
    OK: true   -   Workmummy 安装完成
  ============================================================
   接下来只需：强制退出 WorkBuddy 并重新启动。
   无需任何额外手动配置。重启后 🐱 悬浮助手会自动出现。
  ============================================================
"""


def _pause(message: str = "Press Enter to continue...") -> None:
    """Keep the console window open so status/errors stay visible."""
    try:
        input(message)
    except (EOFError, KeyboardInterrupt):
        pass


def _interactive_menu() -> int:
    """Double-click entry: loop over a menu, never exit on a single action.

    Each command runs, its output stays on screen, and control returns to the
    menu.  The window closes only when the user chooses Exit.
    """
    actions = {
        "1": ("install", []),
        "2": ("status", []),
        "3": ("doctor", []),
        "4": ("panel", []),
        "5": ("version", []),
    }
    while True:
        print(MENU)
        try:
            choice = input("Select [0]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if choice in ("0", "", "q", "Q", "exit", "quit"):
            return 0
        if choice in actions:
            cmd, extra = actions[choice]
            print(f"\n--- {cmd} ---")
            try:
                rc = _run_command(cmd, extra)
            except SystemExit as exc:
                rc = exc.code if isinstance(exc.code, int) else 1
            except Exception as exc:  # keep unexpected errors visible
                print(f"\n[ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
                rc = 1
            print(f"\n--- {cmd} finished (exit code {rc}) ---")
            if cmd == "install" and rc == 0:
                print(OK_BANNER)
            _pause()
        else:
            print("Invalid selection. Please enter 0-5.")


def main() -> int:
    argv = sys.argv[1:]

    # Internal form: <script.py> [args].  Emitted by subprocess calls that use
    # sys.executable, which is this exe when launched through the CLI.
    if argv and argv[0].lower().endswith(".py"):
        candidate = Path(argv[0])
        if not candidate.is_absolute() or not candidate.is_file():
            root = None
            try:
                root = find_skill_root()
            except SystemExit:
                pass
            if root and (root / "scripts" / candidate.name).is_file():
                candidate = root / "scripts" / candidate.name
        return run_script(candidate, argv[1:])

    # Double-click with no arguments on an interactive console: show the menu.
    # Non-interactive callers (scripts, pipes) still get help and exit 0.
    # WORKMUMMY_INTERACTIVE=1 forces the menu even without a tty (useful in
    # constrained terminals and for automated testing).
    if not argv:
        forced = os.environ.get("WORKMUMMY_INTERACTIVE", "") in ("1", "true", "yes")
        if forced or (sys.stdin is not None and sys.stdin.isatty()):
            return _interactive_menu()
        print(USAGE)
        return 0

    if argv[0].lower() in ("-h", "--help", "help"):
        print(USAGE)
        return 0

    return _run_command(argv[0].lower(), argv[1:])


if __name__ == "__main__":
    _configure_streams()
    sys.exit(main())
