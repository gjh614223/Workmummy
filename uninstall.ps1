# Workmummy uninstaller (Windows PowerShell)
#
# Usage:
#   .\uninstall.ps1 -Yes
#
# It can also be launched from Settings > Apps > Workmummy.
# Downloaded model weights are kept by default (models belong to Ollama).
#
# NOTE: this file must be stored as UTF-8 WITH BOM. Windows PowerShell 5.1
# decodes .ps1 files without a BOM as ANSI (GBK on Chinese Windows), which
# mangles the text below and breaks the parser.
[CmdletBinding()]
param(
    [switch]$Yes
)

$ErrorActionPreference = 'Stop'

# Match the Python child's output encoding to this console's code page so the
# Chinese output is not rendered as mojibake.
try {
    $codePage = [Console]::OutputEncoding.CodePage
    if ($codePage -gt 0) {
        $env:PYTHONIOENCODING = "cp$codePage"
        [Console]::OutputEncoding = [Text.Encoding]::GetEncoding($codePage)
    }
} catch { }

$SkillName = 'workmummy'
$Target = Join-Path $env:USERPROFILE ".workbuddy\skills\$SkillName"
$Installer = Join-Path $Target 'scripts\installer.py'

if (-not (Test-Path $Installer)) {
    Write-Host "$SkillName was not found at $Target. Nothing to uninstall."
    exit 0
}

function Resolve-Python {
    # The inline Python code must not contain double quotes: PowerShell strips
    # them when passing an argument to a native command.
    foreach ($candidate in @('python', 'python3', 'py')) {
        try {
            $cmd = Get-Command $candidate -ErrorAction Stop
            if (-not $cmd.Source) { continue }
            if ($cmd.Source -like '*\Microsoft\WindowsApps\*') { continue }
            $probe = & $cmd.Source -c "import sys;print(sys.version_info[0]*100+sys.version_info[1])" 2>$null
            if ($LASTEXITCODE -eq 0 -and $probe -match '^\d+$' -and [int]$probe -ge 308) {
                return $cmd.Source
            }
        } catch { continue }
    }
    throw 'Python is required to uninstall. Install it and try again.'
}

$Python = Resolve-Python

$UninstallArgs = @($Installer, 'uninstall', '--target', $Target)
if ($Yes) { $UninstallArgs += '--yes' }

& $Python @UninstallArgs
$code = $LASTEXITCODE

if ($code -eq 10) {
    Write-Host ''
    Write-Host 'Add the -Yes parameter to confirm the uninstall.'
    exit 0
}
exit $code
