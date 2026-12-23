<#
.SYNOPSIS
    Install dual-ai-codex-orchestrator Antigravity plugin and global `codex-orch` CLI on Windows.
.DESCRIPTION
    Copies plugin files (default `-Mode Copy`, required for Antigravity's Windows plugin scanner
    which skips NTFS junctions) or creates an NTFS directory junction (`-Mode Link`) into
    `%USERPROFILE%\.gemini\config\plugins\dual-ai-codex-orchestrator`, generates
    `%USERPROFILE%\.local\bin\codex-orch.cmd` (plus an optional auto-resolving `codex.cmd` shim
    if native Windows `codex.exe` is installed outside PATH), and adds `%USERPROFILE%\.local\bin` to User PATH.
.EXAMPLE
    .\install.ps1
.EXAMPLE
    .\install.ps1 -Mode Copy -NoTest
#>
[CmdletBinding()]
param(
    [ValidateSet("Copy", "Link")]
    [string]$Mode = "Copy",
    [switch]$NoTest,
    [switch]$NoPathUpdate
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoDir = (Resolve-Path $PSScriptRoot).Path
$PluginName = "dual-ai-codex-orchestrator"
$PluginsRoot = Join-Path $env:USERPROFILE ".gemini\config\plugins"
$TargetPluginDir = Join-Path $PluginsRoot $PluginName
$BinDir = Join-Path $env:USERPROFILE ".local\bin"
$TargetCmd = Join-Path $BinDir "codex-orch.cmd"
$TargetCodexShim = Join-Path $BinDir "codex.cmd"

# 1. Locate Python 3.12+
$PythonExe = $null
foreach ($candidate in @("python", "python3")) {
    $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike "*WindowsApps\python*") {
        $verCheck = & $cmd.Source -c "import sys; print(1 if sys.version_info >= (3, 12) else 0)" 2>$null
        if ($verCheck -eq "1") {
            $PythonExe = $cmd.Source
            break
        }
    }
}
if (-not $PythonExe) {
    $pyLauncher = Get-Command "py" -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        $resolved = & $pyLauncher.Source -3 -c "import sys; print(sys.executable if sys.version_info >= (3, 12) else '')" 2>$null
        if ($resolved -and (Test-Path $resolved)) {
            $PythonExe = $resolved.Trim()
        }
    }
}
if (-not $PythonExe) {
    $fallbackPyCandidates = @()
    if (Test-Path -LiteralPath $TargetCmd) {
        $existingWrapper = Get-Content -LiteralPath $TargetCmd -Raw -Encoding UTF8 -ErrorAction SilentlyContinue
        if ($existingWrapper -match '"([^"]+python\.exe)"') {
            $fallbackPyCandidates += $Matches[1]
        }
    }
    if ($env:LOCALAPPDATA) {
        $fallbackPyCandidates += Get-ChildItem -Path (Join-Path $env:LOCALAPPDATA "Programs\Python\Python3*\python.exe") -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | ForEach-Object { $_.FullName }
    }
    $fallbackPyCandidates += @(
        (Join-Path $env:USERPROFILE "miniconda3\python.exe"),
        (Join-Path $env:USERPROFILE "anaconda3\python.exe"),
        "D:\anaconda3\python.exe",
        "C:\anaconda3\python.exe"
    )
    foreach ($candPath in $fallbackPyCandidates) {
        if ($candPath -and (Test-Path -LiteralPath $candPath)) {
            $verCheck = & $candPath -c "import sys; print(1 if sys.version_info >= (3, 12) else 0)" 2>$null
            if ($verCheck -eq "1") {
                $PythonExe = $candPath
                break
            }
        }
    }
}
if (-not $PythonExe) {
    throw "Python 3.12+ is required on Windows. Install Python 3.12+ and re-run .\install.ps1."
}

New-Item -ItemType Directory -Force -Path $PluginsRoot, $BinDir | Out-Null

# 2. Safely replace previous install of this exact plugin
if (Test-Path -LiteralPath $TargetPluginDir) {
    $item = Get-Item -LiteralPath $TargetPluginDir -Force
    $isReparse = [bool]($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint)
    if ($isReparse) {
        [System.IO.Directory]::Delete($TargetPluginDir, $false)
    } else {
        $pj = Join-Path $TargetPluginDir "plugin.json"
        $isEmptyDir = @(Get-ChildItem -LiteralPath $TargetPluginDir -Force).Count -eq 0
        $isRecognized = $isEmptyDir -or ((Test-Path -LiteralPath $pj) -and ((Get-Content -LiteralPath $pj -Raw -Encoding UTF8) -match "`"name`"\s*:\s*`"$PluginName`""))
        if ($isRecognized) {
            if ($Mode -eq "Link") {
                Remove-Item -LiteralPath $TargetPluginDir -Recurse -Force
            } else {
                # Clean contents in-place so an active Antigravity directory watcher on $TargetPluginDir never fails with IOException
                Get-ChildItem -LiteralPath $TargetPluginDir -Force | Remove-Item -Recurse -Force
            }
        } else {
            throw "Refusing to overwrite unrecognized directory: $TargetPluginDir"
        }
    }
}

# 3. Install plugin (Junction or Copy)
if ($Mode -eq "Link") {
    New-Item -ItemType Junction -Path $TargetPluginDir -Target $RepoDir | Out-Null
    $ScriptPath = Join-Path $RepoDir "skills\$PluginName\scripts\codex_orch.py"
} else {
    New-Item -ItemType Directory -Force -Path $TargetPluginDir | Out-Null
    Copy-Item -LiteralPath (Join-Path $RepoDir "plugin.json") -Destination $TargetPluginDir -Force
    Copy-Item -LiteralPath (Join-Path $RepoDir "README.md") -Destination $TargetPluginDir -Force
    Copy-Item -LiteralPath (Join-Path $RepoDir "skills") -Destination $TargetPluginDir -Recurse -Force
    $pycache = Join-Path $TargetPluginDir "skills\$PluginName\scripts\__pycache__"
    if (Test-Path -LiteralPath $pycache) {
        Remove-Item -LiteralPath $pycache -Recurse -Force
    }
    $ScriptPath = Join-Path $TargetPluginDir "skills\$PluginName\scripts\codex_orch.py"
}

# 4. Generate UTF-8 safe `codex-orch.cmd` wrapper
$CmdContent = @(
    "@echo off",
    "rem managed-by: dual-ai-codex-orchestrator",
    "setlocal",
    "set `"PYTHONUTF8=1`"",
    "`"$PythonExe`" `"$ScriptPath`" %*",
    "exit /b %ERRORLEVEL%"
) -join "`r`n"
[System.IO.File]::WriteAllText($TargetCmd, $CmdContent + "`r`n", [System.Text.UTF8Encoding]::new($false))

# 5. If `codex` is not already on PATH, generate a dynamic `codex.cmd` shim when Windows Codex Desktop / VS Code binary exists
$ExistingCodex = Get-Command "codex" -ErrorAction SilentlyContinue
$HasExternalCodex = $ExistingCodex -and ($ExistingCodex.Source -ne $TargetCodexShim)
if (-not $HasExternalCodex) {
    $ProviderScript = Join-Path (Split-Path -Parent $ScriptPath) "orch_providers.py"
    $detectedCodex = & $PythonExe $ProviderScript 2>$null
    if ($detectedCodex -and (Test-Path -LiteralPath $detectedCodex.Trim())) {
        $CodexShimContent = @(
            "@echo off",
            "rem managed-by: dual-ai-codex-orchestrator",
            "setlocal",
            "set `"CODEX_EXE=`"",
            ('for /f "usebackq delims=" %%I in (`call "{0}" "{1}"`) do set "CODEX_EXE=%%I"' -f $PythonExe, $ProviderScript),
            "if `"%CODEX_EXE%`"==`"`" (",
            "  echo Error: codex.exe not found. Install Codex CLI or Codex Desktop. 1>&2",
            "  exit /b 127",
            ")",
            "`"%CODEX_EXE%`" %*",
            "exit /b %ERRORLEVEL%"
        ) -join "`r`n"
        [System.IO.File]::WriteAllText($TargetCodexShim, $CodexShimContent + "`r`n", [System.Text.UTF8Encoding]::new($false))
        Write-Host "Installed dynamic codex shim:    $TargetCodexShim -> $($detectedCodex.Trim())"
    }
}

# 6. Add `%USERPROFILE%\.local\bin` to User PATH if missing
if (-not $NoPathUpdate) {
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $segments = @()
    if ($userPath) {
        $segments = $userPath -split ';' | Where-Object { $_.Trim() -ne '' }
    }
    $alreadyInUserPath = $segments | Where-Object { $_.TrimEnd('\') -ieq $BinDir.TrimEnd('\') }
    if (-not $alreadyInUserPath) {
        $newUserPath = ($segments + $BinDir) -join ';'
        [Environment]::SetEnvironmentVariable("Path", $newUserPath, "User")
        Write-Host "Added to User PATH:              $BinDir"
    }
    if (($env:PATH -split ';') -notcontains $BinDir) {
        $env:PATH = "$BinDir;$env:PATH"
    }
}

Write-Host "Installed plugin ($Mode mode):   $TargetPluginDir"
Write-Host "Installed global CLI:            $TargetCmd -> $ScriptPath"
Write-Host "Python runtime:                  $PythonExe"

# 7. Run stdlib self-tests
if (-not $NoTest) {
    $env:PYTHONUTF8 = "1"
    & $PythonExe -m unittest discover -s (Join-Path $RepoDir "skills\$PluginName\scripts") -p "test_*.py" -v
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

Write-Host "Done. Antigravity discovers the plugin automatically on the next turn (open a new terminal for updated PATH)."
