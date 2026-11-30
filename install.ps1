# Workmummy one-click installer (Windows PowerShell)
#
# Usage:
#   irm https://raw.githubusercontent.com/gjh614223/Workmummy/main/install.ps1 | iex
#   .\install.ps1            # download from GitHub and install
#   .\install.ps1 -Local     # install from the current source directory (dev/offline)
#
# After installation: fully exit WorkBuddy (including the tray process) and
# restart it, otherwise the skill list will not refresh.
#
# NOTE: this file must be stored as UTF-8 WITH BOM. Windows PowerShell 5.1
# decodes .ps1 files without a BOM as ANSI (GBK on Chinese Windows), which
# mangles the text below and breaks the parser.
[CmdletBinding()]
param(
    [switch]$Local,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

# Make the Python child encode its output in the same code page this console
# uses. Forcing UTF-8 here would desynchronise the parent and child: Windows
# PowerShell 5.1 decodes a native command's stdout with its own
# [Console]::OutputEncoding, so the bytes must match what the reader expects
# or the Chinese output turns into mojibake.
try {
    $codePage = [Console]::OutputEncoding.CodePage
    if ($codePage -gt 0) {
        $env:PYTHONIOENCODING = "cp$codePage"
        [Console]::OutputEncoding = [Text.Encoding]::GetEncoding($codePage)
    }
} catch { }

$Repo = 'gjh614223/Workmummy'
$SkillName = 'workmummy'
$SkillsDir = Join-Path $env:USERPROFILE '.workbuddy\skills'
$Target = Join-Path $SkillsDir $SkillName

function Resolve-Python {
    # The inline Python code must not contain double quotes. PowerShell strips
    # them when passing an argument to a native command, so a quoted format
    # string arrives unquoted and fails to parse.
    foreach ($candidate in @('python', 'python3', 'py')) {
        try {
            $cmd = Get-Command $candidate -ErrorAction Stop
            if (-not $cmd.Source) { continue }
            # Skip the Microsoft Store app-execution alias: it opens the Store
            # instead of running Python.
            if ($cmd.Source -like '*\Microsoft\WindowsApps\*') { continue }
            $probe = & $cmd.Source -c "import sys;print(sys.version_info[0]*100+sys.version_info[1])" 2>$null
            if ($LASTEXITCODE -eq 0 -and $probe -match '^\d+$' -and [int]$probe -ge 308) {
                return $cmd.Source
            }
        } catch { continue }
    }
    throw 'Python 3.8 or newer is required. Install it and run this script again.'
}

function Get-ProxyCandidates {
    # Ordered proxy candidates: environment variables first, then the Windows
    # system proxy. A direct connection is always attempted last.
    $list = New-Object System.Collections.ArrayList
    foreach ($var in @('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy')) {
        $value = [Environment]::GetEnvironmentVariable($var)
        if ($value -and -not $list.Contains($value)) { [void]$list.Add($value) }
    }
    try {
        $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
        $server = (Get-ItemProperty -Path $key -Name ProxyServer -ErrorAction Stop).ProxyServer
        if ($server) {
            $hostPort = $server
            if ($server -like '*=*') {
                $map = @{}
                foreach ($part in ($server -split ';')) {
                    if ($part -like '*=*') {
                        $kv = $part -split '=', 2
                        $map[$kv[0].Trim()] = $kv[1].Trim()
                    }
                }
                if ($map['https']) { $hostPort = $map['https'] }
                elseif ($map['http']) { $hostPort = $map['http'] }
            }
            if ($hostPort -and -not $hostPort.StartsWith('http')) { $hostPort = "http://$hostPort" }
            if ($hostPort -and -not $list.Contains($hostPort)) { [void]$list.Add($hostPort) }
        }
    } catch { }
    return $list
}

function Get-RemoteFile {
    param([string]$Uri, [string]$OutFile)
    # Default (system proxy) first, then every explicit candidate, then direct.
    $problems = @()
    try {
        Invoke-WebRequest -Uri $Uri -OutFile $OutFile -UseBasicParsing -TimeoutSec 90 -ErrorAction Stop
        return
    } catch { $problems += "default -> $($_.Exception.Message)" }
    foreach ($proxy in (Get-ProxyCandidates)) {
        try {
            Invoke-WebRequest -Uri $Uri -OutFile $OutFile -UseBasicParsing -TimeoutSec 90 -Proxy $proxy -ErrorAction Stop
            return
        } catch { $problems += "proxy $proxy -> $($_.Exception.Message)" }
    }
    throw ("Download failed: $Uri`n" + ($problems -join "`n"))
}

$Python = Resolve-Python
$TempDir = $null

try {
    if ($Local) {
        $SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path
        Write-Host "Installing from the local source directory: $SourceDir"
    } else {
        $TempDir = Join-Path $env:TEMP ("workmummy-" + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $TempDir -Force | Out-Null
        $Zip = Join-Path $TempDir 'skill.zip'
        Write-Host "Downloading $Repo ..."
        Get-RemoteFile -Uri "https://github.com/$Repo/archive/refs/heads/main.zip" -OutFile $Zip
        Expand-Archive -Path $Zip -DestinationPath $TempDir -Force
        $SourceDir = Get-ChildItem -Path $TempDir -Directory -Recurse -Depth 1 |
            Where-Object { $_.Name -eq $SkillName } |
            Select-Object -First 1 -ExpandProperty FullName
        if (-not $SourceDir) {
            $SourceDir = (Get-ChildItem -Path $TempDir -Directory | Select-Object -First 1).FullName
        }
        if (-not $SourceDir) { throw 'The downloaded archive is empty.' }
    }

    $Installer = Join-Path $SourceDir 'scripts\installer.py'
    if (-not (Test-Path $Installer)) { throw "Installer script not found: $Installer" }

    $InstallerArgs = @($Installer, 'install', '--target', $Target)
    if ($Force) { $InstallerArgs += '--force' }
    & $Python @InstallerArgs
    if ($LASTEXITCODE -ne 0) { throw "Installation failed with exit code $LASTEXITCODE" }
} finally {
    if ($TempDir -and (Test-Path $TempDir)) {
        Remove-Item -Recurse -Force $TempDir -ErrorAction SilentlyContinue
    }
}

Write-Host ''
Write-Host 'Done. Next steps:'
Write-Host '  1. Fully exit WorkBuddy (including the tray process) and restart it'
Write-Host "  2. In Experts > Skills > Connectors > Skills, confirm $SkillName is enabled"
Write-Host '  3. Start a new task and say "deploy a local LLM for this computer"'
Write-Host '  4. Command-line entry point: %LOCALAPPDATA%\workmummy\workmummy.cmd help'
