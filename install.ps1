# One-click installer for workbuddy-local-llm-setup (Windows PowerShell)
# Usage: irm https://raw.githubusercontent.com/gjh614223/workbuddy-local-llm-setup/main/install.ps1 | iex
$ErrorActionPreference = 'Stop'

$Repo = 'gjh614223/workbuddy-local-llm-setup'
$SkillName = 'workbuddy-local-llm-setup'
$SkillsDir = Join-Path $env:USERPROFILE '.workbuddy\skills'
$Target = Join-Path $SkillsDir $SkillName
$Zip = Join-Path $env:TEMP "$SkillName.zip"
$Extract = Join-Path $env:TEMP "$SkillName-extract"

Write-Host "Installing $SkillName to $Target"

if (-not (Test-Path $SkillsDir)) {
    New-Item -ItemType Directory -Path $SkillsDir -Force | Out-Null
}

try {
    Invoke-WebRequest -Uri "https://github.com/$Repo/archive/refs/heads/main.zip" -OutFile $Zip -UseBasicParsing
} catch {
    Write-Error "Download failed. Check your network and the repository URL. $_"
    exit 1
}

if (Test-Path $Extract) { Remove-Item -Recurse -Force $Extract }
Expand-Archive -Path $Zip -DestinationPath $Extract -Force

$Source = Get-ChildItem -Path $Extract -Directory | Select-Object -First 1
if (-not $Source) { Write-Error 'Archive is empty'; exit 1 }

if (Test-Path $Target) {
    Write-Warning "Existing installation found at $Target; replacing it."
    Remove-Item -Recurse -Force $Target
}
Copy-Item -Recurse -Force $Source.FullName $Target

Remove-Item -Force $Zip -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force $Extract -ErrorAction SilentlyContinue

Write-Host "Done. Skill installed at $Target"
Write-Host "Restart WorkBuddy to load the skill."
