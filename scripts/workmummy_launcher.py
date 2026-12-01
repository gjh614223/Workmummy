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
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

USAGE = """Workmummy - WorkBuddy local LLM management tool (standalone)

Usage: workmummy.exe <command> [arguments...]

Commands:
  setup             one-command auto-configuration (detect -> select -> deploy -> connect)
  doctor            diagnostics only, changes nothing
  models            model lifecycle (list / tags / latest / pull / update / remove)
  panel             open the local management panel
  update            update Workmummy itself to the latest release
  check-update      check whether a newer Workmummy exists
  version           show version information
  uninstall         remove this skill (downloaded models are kept)

Examples:
  workmummy.exe doctor
  workmummy.exe models list
  workmummy.exe version
"""

DISPATCH = {
    "setup": ("auto_setup.py", []),
    "doctor": ("auto_setup.py", ["--check-only"]),
    "models": ("manage_models.py", []),
    "panel": ("panel.py", []),
    "update": ("self_update.py", ["update"]),
    "check-update": ("self_update.py", ["check"]),
    "version": ("self_update.py", ["version"]),
    "uninstall": ("self_update.py", ["uninstall"]),
}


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
    """Locate the on-disk skill directory that owns the scripts folder."""
    override = os.environ.get("WORKMUMMY_SKILL_ROOT")
    if override and (Path(override) / "scripts").is_dir():
        return Path(override).resolve()

    exe = Path(sys.executable).resolve()
    for candidate in (exe.parent, exe.parent.parent):
        if (candidate / "scripts").is_dir():
            return candidate

    default = Path.home() / ".workbuddy" / "skills" / "workmummy"
    if (default / "scripts").is_dir():
        return default

    embedded = _embedded_root()
    if embedded:
        return embedded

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

    if not argv or argv[0].lower() in ("-h", "--help", "help"):
        print(USAGE)
        return 0

    cmd = argv[0].lower()
    if cmd not in DISPATCH:
        print(f"Error: unknown subcommand '{argv[0]}'", file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return 2

    root = find_skill_root()
    script_name, prefix = DISPATCH[cmd]
    return run_script(root / "scripts" / script_name, prefix + argv[1:])


if __name__ == "__main__":
    _configure_streams()
    sys.exit(main())
