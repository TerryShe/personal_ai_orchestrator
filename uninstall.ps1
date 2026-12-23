<#
.SYNOPSIS
    Uninstall dual-ai-codex-orchestrator plugin and global Windows CLI shims.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$PluginName = "dual-ai-codex-orchestrator"
$TargetPluginDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\$PluginName"
$BinDir = Join-Path $env:USERPROFILE ".local\bin"

foreach ($shimName in @("codex-orch.cmd", "codex.cmd")) {
    $shimPath = Join-Path $BinDir $shimName
    if (Test-Path -LiteralPath $shimPath) {
        $raw = Get-Content -LiteralPath $shimPath -Raw -Encoding UTF8
        if ($raw -match "managed-by:\s*dual-ai-codex-orchestrator") {
            Remove-Item -LiteralPath $shimPath -Force
            Write-Host "Removed CLI wrapper: $shimPath"
        }
    }
}

if (Test-Path -LiteralPath $TargetPluginDir) {
    $item = Get-Item -LiteralPath $TargetPluginDir -Force
    $isReparse = [bool]($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)
    if ($isReparse) {
        [System.IO.Directory]::Delete($TargetPluginDir, $false)
        Write-Host "Removed plugin junction: $TargetPluginDir"
    } else {
        $pj = Join-Path $TargetPluginDir "plugin.json"
        if ((Test-Path -LiteralPath $pj) -and ((Get-Content -LiteralPath $pj -Raw -Encoding UTF8) -match "`"name`"\s*:\s*`"$PluginName`"")) {
            Remove-Item -LiteralPath $TargetPluginDir -Recurse -Force
            Write-Host "Removed plugin directory: $TargetPluginDir"
        } else {
            Write-Warning "Skipped unrecognized directory: $TargetPluginDir"
        }
    }
}

Write-Host "Uninstall complete."
