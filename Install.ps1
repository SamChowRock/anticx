param(
    [switch]$SkipApp,
    [switch]$SkipAntigravity,
    [switch]$SkipCodex,
    [switch]$NoLaunch,
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'AIQuotaMeter')
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$Installed = @()
$Skipped = @()

# Sync canonical scripts into both plugin directories before installation
$kitDir = Join-Path $RepoRoot 'agentbridge-kit\current'
if (Test-Path -LiteralPath (Join-Path $kitDir 'takeover.py') -PathType Leaf) {
    foreach ($pluginScripts in @(
        (Join-Path $RepoRoot 'antigravity-plugin\anticx\skills\anticx\scripts'),
        (Join-Path $RepoRoot 'codex-plugin\plugins\anticx\skills\anticx\scripts')
    )) {
        New-Item -ItemType Directory -Force -Path $pluginScripts | Out-Null
        Copy-Item -LiteralPath (Join-Path $kitDir 'takeover.py') -Destination (Join-Path $pluginScripts 'takeover.py') -Force
        Copy-Item -LiteralPath (Join-Path $kitDir 'check_quota_meter.py') -Destination (Join-Path $pluginScripts 'check_quota_meter.py') -Force
        $winPs1 = Join-Path $RepoRoot 'quota-meter\windows\AgentBridge\Start-Antigravity.ps1'
        if (Test-Path -LiteralPath $winPs1 -PathType Leaf) {
            Copy-Item -LiteralPath $winPs1 -Destination (Join-Path $pluginScripts 'Start-Antigravity.ps1') -Force
        }
    }
}

# 1. Install AI Quota Meter Windows app
if (-not $SkipApp) {
    $zipPath = Join-Path $RepoRoot 'quota-meter\releases\AIQuotaMeter-win-x64.zip'
    $exePath = Join-Path $InstallDir 'AIQuotaMeter.exe'

    if (Test-Path -LiteralPath $zipPath -PathType Leaf) {
        Write-Host "==> Installing AI Quota Meter to $InstallDir..."
        Stop-Process -Name 'AIQuotaMeter' -Force -ErrorAction SilentlyContinue
        New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
        Expand-Archive -LiteralPath $zipPath -DestinationPath $InstallDir -Force

        if (Test-Path -LiteralPath $exePath -PathType Leaf) {
            try {
                $startMenu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'
                $shortcutPath = Join-Path $startMenu 'AI 额度.lnk'
                $shell = New-Object -ComObject WScript.Shell
                $shortcut = $shell.CreateShortcut($shortcutPath)
                $shortcut.TargetPath = $exePath
                $shortcut.WorkingDirectory = $InstallDir
                $shortcut.Save()
            } catch {
                Write-Warning "Could not create Start Menu shortcut: $_"
            }

            $Installed += "AI 额度桌面端 -> $exePath"
            if (-not $NoLaunch) {
                Start-Process -FilePath $exePath
            }
        } else {
            Write-Warning "AIQuotaMeter.exe not found after extracting $zipPath."
            $Skipped += 'AI 额度桌面端 (解压后未找到主程序)'
        }
    } else {
        Write-Warning "Release archive not found at $zipPath. Run .\quota-meter\windows\Publish.ps1 to build from source."
        $Skipped += 'AI 额度桌面端 (未找到发行包)'
    }
} else {
    $Skipped += 'AI 额度桌面端 (-SkipApp)'
}

# 2. Install Antigravity Plugin (anticx)
if (-not $SkipAntigravity) {
    $srcPlugin = Join-Path $RepoRoot 'antigravity-plugin\anticx'
    $destPlugin = Join-Path $env:USERPROFILE '.gemini\config\plugins\anticx'
    Write-Host "==> Installing Antigravity plugin (anticx) to $destPlugin..."
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destPlugin) | Out-Null
    if (Test-Path -LiteralPath $destPlugin) {
        Remove-Item -LiteralPath $destPlugin -Recurse -Force
    }
    Copy-Item -LiteralPath $srcPlugin -Destination $destPlugin -Recurse -Force
    $Installed += "Antigravity Plugin (anticx) -> $destPlugin"
} else {
    $Skipped += 'Antigravity Plugin (-SkipAntigravity)'
}

# 3. Install Codex Plugin (anticx)
if (-not $SkipCodex) {
    $codex = Get-Command codex -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($codex) {
        $marketplaceRoot = Join-Path $RepoRoot 'codex-plugin'
        Write-Host "==> Installing Codex plugin (anticx) via $($codex.Source)..."
        & $codex.Source plugin marketplace add $marketplaceRoot
        & $codex.Source plugin add 'anticx@anticx-local'
        $Installed += 'Codex Plugin (anticx) -> anticx@anticx-local'
    } else {
        Write-Warning 'Codex CLI not found in PATH; skipping Codex plugin install.'
        $Skipped += 'Codex Plugin (未检测到 codex CLI)'
    }
} else {
    $Skipped += 'Codex Plugin (-SkipCodex)'
}

Write-Host ''
Write-Host '=== 安装完成 ==='
foreach ($item in $Installed) { Write-Host "  [OK] $item" }
foreach ($item in $Skipped) { Write-Host "  [SKIP] $item" }
Write-Host ''
Write-Host '下一步：'
Write-Host '  1. 在系统托盘打开「AI 额度」并按需登录 Codex CLI 与 Antigravity CLI (agy login)。'
Write-Host '  2. 需要跨 Agent 协作或低额度接力时，在「AI 额度」面板顶部打开「自动编排」开关。'
