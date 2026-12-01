@echo off
rem Workmummy - WorkBuddy local LLM management tool (Windows command entry point)
rem Locates the skill root (the parent of bin\), then forwards the subcommand
rem to the matching Python script under scripts\.
rem
rem Two batch pitfalls are handled explicitly:
rem   * shift does not change %*, so the remaining arguments are re-collected
rem     in a loop and passed through %ARGS%;
rem   * "if cond cmd1 & cmd2" runs cmd2 unconditionally, so each assignment
rem     gets its own if line.

setlocal EnableDelayedExpansion

set "SCRIPT_DIR=%~dp0"
for %%I in ("%SCRIPT_DIR%..") do set "SKILL_ROOT=%%~fI"
set "SCRIPTS_DIR=%SKILL_ROOT%\scripts"

if not exist "%SCRIPTS_DIR%" (
    echo Error: cannot locate the skill root or scripts directory.>&2
    echo   bin directory tried : %SCRIPT_DIR%>&2
    echo   skill root tried   : %SKILL_ROOT%>&2
    echo   scripts tried      : %SCRIPTS_DIR%>&2
    exit /b 1
)

rem --- locate a usable Python interpreter ---
set "PY_CMD="
where python >nul 2>&1 && (
    python -c "import sys; sys.exit(0 if sys.version_info>=(3,8) else 1)" >nul 2>&1 && set "PY_CMD=python"
)
if not defined PY_CMD (
    where py >nul 2>&1 && (
        py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,8) else 1)" >nul 2>&1 && set "PY_CMD=py -3"
    )
)
if not defined PY_CMD (
    where python3 >nul 2>&1 && (
        python3 -c "import sys; sys.exit(0 if sys.version_info>=(3,8) else 1)" >nul 2>&1 && set "PY_CMD=python3"
    )
)
if not defined PY_CMD (
    echo Error: no usable Python interpreter found.>&2
    echo   tried: python, py -3, python3 - each must be Python 3.8 or newer>&2
    exit /b 127
)

if "%~1"=="" goto usage
if /I "%~1"=="help" goto usage
if /I "%~1"=="-h" goto usage
if /I "%~1"=="--help" goto usage

set "CMD=%~1"
shift

set "SCRIPT="
set "SUB="
set "EXTRA="
if /I "%CMD%"=="install"      set "SCRIPT=%SCRIPTS_DIR%\installer.py"
if /I "%CMD%"=="install"      set "SUB=install"
if /I "%CMD%"=="status"       set "SCRIPT=%SCRIPTS_DIR%\installer.py"
if /I "%CMD%"=="status"       set "SUB=status"
if /I "%CMD%"=="setup"        set "SCRIPT=%SCRIPTS_DIR%\auto_setup.py"
if /I "%CMD%"=="doctor"       set "SCRIPT=%SCRIPTS_DIR%\auto_setup.py"
if /I "%CMD%"=="doctor"       set "EXTRA=--check-only"
if /I "%CMD%"=="models"       set "SCRIPT=%SCRIPTS_DIR%\manage_models.py"
if /I "%CMD%"=="panel"        set "SCRIPT=%SCRIPTS_DIR%\panel.py"
if /I "%CMD%"=="update"       set "SCRIPT=%SCRIPTS_DIR%\self_update.py"
if /I "%CMD%"=="update"       set "SUB=update"
if /I "%CMD%"=="check-update" set "SCRIPT=%SCRIPTS_DIR%\self_update.py"
if /I "%CMD%"=="check-update" set "SUB=check"
if /I "%CMD%"=="version"      set "SCRIPT=%SCRIPTS_DIR%\self_update.py"
if /I "%CMD%"=="version"      set "SUB=version"
if /I "%CMD%"=="uninstall"    set "SCRIPT=%SCRIPTS_DIR%\self_update.py"
if /I "%CMD%"=="uninstall"    set "SUB=uninstall"

if not defined SCRIPT (
    echo Error: unknown subcommand '%CMD%'>&2
    goto usage
)
if not exist "%SCRIPT%" (
    echo Error: target script not found: %SCRIPT%>&2
    exit /b 1
)

rem --- re-collect the remaining arguments (shift alone does not rewrite %*) ---
set "ARGS="
:collect
if "%~1"=="" goto run
set "ARGS=!ARGS! "%~1""
shift
goto collect

:run
%PY_CMD% "%SCRIPT%" %SUB% %EXTRA% %ARGS%
exit /b %ERRORLEVEL%

:usage
echo Workmummy - WorkBuddy local LLM management tool
echo.
echo Usage: workmummy ^<command^> [arguments...]
echo.
echo Commands:
echo   install           install or update the Workmummy skill in WorkBuddy
echo   status            show the current installation status
echo   setup             one-command auto-configuration (detect -^> select -^> deploy -^> connect)
echo   doctor            diagnostics only, changes nothing
echo   models            model lifecycle ^(list / discover / tags / latest / pull / update / remove^)
echo   panel             open the local management panel
echo   update            update Workmummy itself to the latest release
echo   check-update      check whether a newer Workmummy exists
echo   version           show version information
echo   uninstall         remove this skill ^(downloaded models are kept^)
echo.
echo The command line is for manual and scripted use. In a WorkBuddy chat,
echo simply asking in natural language runs the same workflow.
echo.
echo Examples:
echo   workmummy models list
echo   workmummy models latest qwen3
echo   workmummy models pull qwen3:8b
echo   workmummy setup --use general
exit /b 0
