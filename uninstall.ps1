# Workmummy 卸载器（Windows PowerShell）
#
# 用法:
#   .\uninstall.ps1 -Yes
#
# 也可通过「设置 → 应用 → Workmummy」调用本脚本。
# 默认保留已下载的模型权重（模型由 Ollama 管理，不属于本技能）。
[CmdletBinding()]
param(
    [switch]$Yes
)

$ErrorActionPreference = 'Stop'
$SkillName = 'workmummy'
$Target = Join-Path $env:USERPROFILE ".workbuddy\skills\$SkillName"
$Installer = Join-Path $Target 'scripts\installer.py'

if (-not (Test-Path $Installer)) {
    Write-Host "未找到已安装的 $SkillName（$Target），无需卸载。"
    exit 0
}

$Python = $null
foreach ($candidate in @('python', 'python3', 'py')) {
    try {
        $cmd = Get-Command $candidate -ErrorAction Stop
        $version = & $cmd.Source -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>$null
        if ($LASTEXITCODE -eq 0 -and $version) { $Python = $cmd.Source; break }
    } catch { continue }
}
if (-not $Python) { throw '需要 Python 才能卸载，请先安装 Python。' }

$UninstallArgs = @($Installer, 'uninstall', '--target', $Target)
if ($Yes) { $UninstallArgs += '--yes' }

& $Python @UninstallArgs
$code = $LASTEXITCODE

if ($code -eq 10) {
    Write-Host ''
    Write-Host '加 -Yes 参数以确认执行卸载。'
    exit 0
}
exit $code
