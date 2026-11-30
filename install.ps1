# Workmummy 一键安装器（Windows PowerShell）
#
# 用法:
#   irm https://raw.githubusercontent.com/gjh614223/Workmummy/main/install.ps1 | iex
#   .\install.ps1            # 从 GitHub 下载并安装
#   .\install.ps1 -Local     # 从当前源码目录安装（开发/离线场景）
#
# 安装完成后：完全退出 WorkBuddy（含托盘进程）再重启，技能列表才会刷新。
[CmdletBinding()]
param(
    [switch]$Local,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

$Repo = 'gjh614223/Workmummy'
$SkillName = 'workmummy'
$SkillsDir = Join-Path $env:USERPROFILE '.workbuddy\skills'
$Target = Join-Path $SkillsDir $SkillName

function Resolve-Python {
    foreach ($candidate in @('python', 'python3', 'py')) {
        try {
            $cmd = Get-Command $candidate -ErrorAction Stop
            $version = & $cmd.Source -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>$null
            if ($LASTEXITCODE -eq 0 -and $version) {
                $parts = $version.Trim().Split('.')
                if ([int]$parts[0] -gt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 8)) {
                    return $cmd.Source
                }
            }
        } catch { continue }
    }
    throw '需要 Python 3.8 或更高版本，请先安装后重试。'
}

$Python = Resolve-Python
$TempDir = $null

try {
    if ($Local) {
        $SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path
        Write-Host "从本地源码安装：$SourceDir"
    } else {
        $TempDir = Join-Path $env:TEMP ("workmummy-" + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $TempDir -Force | Out-Null
        $Zip = Join-Path $TempDir 'skill.zip'
        Write-Host "正在下载 $Repo ..."
        Invoke-WebRequest -Uri "https://github.com/$Repo/archive/refs/heads/main.zip" -OutFile $Zip -UseBasicParsing
        Expand-Archive -Path $Zip -DestinationPath $TempDir -Force
        $SourceDir = Get-ChildItem -Path $TempDir -Directory -Recurse -Depth 1 |
            Where-Object { $_.Name -eq $SkillName } |
            Select-Object -First 1 -ExpandProperty FullName
        if (-not $SourceDir) {
            $SourceDir = (Get-ChildItem -Path $TempDir -Directory | Select-Object -First 1).FullName
        }
        if (-not $SourceDir) { throw '压缩包内容为空。' }
    }

    $Installer = Join-Path $SourceDir 'scripts\installer.py'
    if (-not (Test-Path $Installer)) { throw "未找到安装脚本：$Installer" }

    $InstallerArgs = @($Installer, 'install', '--target', $Target)
    if ($Force) { $InstallerArgs += '--force' }
    & $Python @InstallerArgs
    if ($LASTEXITCODE -ne 0) { throw "安装失败，退出码 $LASTEXITCODE" }
} finally {
    if ($TempDir -and (Test-Path $TempDir)) {
        Remove-Item -Recurse -Force $TempDir -ErrorAction SilentlyContinue
    }
}

Write-Host ''
Write-Host '完成。后续步骤：'
Write-Host '  1. 完全退出 WorkBuddy（含托盘进程）后重新启动'
Write-Host "  2. 在「专家·技能·连接器 → 技能」中确认 $SkillName 已启用"
Write-Host '  3. 新建任务后可直接说「根据我的电脑配置部署本地大模型」'
Write-Host "  4. 命令行入口：%LOCALAPPDATA%\workmummy\workmummy.cmd help"
