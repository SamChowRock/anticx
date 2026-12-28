param(
    [switch]$SkipApp,
    [switch]$SkipAntigravity,
    [switch]$SkipCodex,
    [switch]$NoLaunch,
    [switch]$NoShortcut,
    [switch]$Rebuild,
    [string]$PackagePath,
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'AIQuotaMeter')
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$Installed = @()
$Skipped = @()

. (Join-Path $RepoRoot 'scripts/install-windows-lib.ps1')

function Get-InstalledQuotaMeter([string]$Directory) {
    $path = Join-Path $Directory 'AIQuotaMeter.exe'
    Get-Process -Name AIQuotaMeter -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -eq $path }
}

if (-not $SkipApp) {
    $InstallDir = [IO.Path]::GetFullPath($InstallDir)
    if ($Rebuild) {
        if ($PackagePath) { throw 'Choose either -Rebuild or -PackagePath.' }
        & (Join-Path $RepoRoot 'quota-meter/windows/Publish.ps1') -Package
    }
    if (!$PackagePath) { $PackagePath = Join-Path $RepoRoot 'quota-meter/releases/AIQuotaMeter-win-x64.zip' }
    if (Test-Path -LiteralPath $PackagePath -PathType Leaf) {
        $parent = Split-Path -Parent $InstallDir
        $null = New-Item -ItemType Directory -Path $parent -Force
        $stage = Join-Path $parent ('.anticx-install-' + [guid]::NewGuid().ToString('N'))
        $null = New-Item -ItemType Directory -Path $stage
        $wasRunning = $false
        try {
            Expand-Archive -LiteralPath $PackagePath -DestinationPath $stage
            if (!(Test-AnticxWindowsExecutable (Join-Path $stage 'AIQuotaMeter.exe'))) {
                throw 'Installation package does not contain a valid Windows x64 or ARM64 executable.'
            }
            $wasRunning = [bool](Get-InstalledQuotaMeter $InstallDir)
            Install-AnticxDirectory $stage $InstallDir -SkipIdentical -Prepare {
                param($dir)
                foreach ($proc in @(Get-InstalledQuotaMeter $dir)) {
                    Stop-Process -InputObject $proc -ErrorAction Stop
                    if (!$proc.WaitForExit(3000)) { throw 'AIQuotaMeter did not exit.' }
                }
            } -ValidateInstalled {
                param($dir)
                if (!$NoLaunch -and !(Get-InstalledQuotaMeter $dir)) {
                    if ([Environment]::OSVersion.Platform -ne 'Win32NT') {
                        throw 'Use -NoLaunch when checking a Windows package on another OS.'
                    }
                    $proc = Start-Process -FilePath (Join-Path $dir 'AIQuotaMeter.exe') -WorkingDirectory $dir -PassThru
                    if ($proc.WaitForExit(1000)) { throw "AIQuotaMeter exited during startup with code $($proc.ExitCode)." }
                }
            }
        } catch {
            if ($wasRunning -and !(Get-InstalledQuotaMeter $InstallDir)) {
                try { Start-Process -FilePath (Join-Path $InstallDir 'AIQuotaMeter.exe') -WorkingDirectory $InstallDir }
                catch { Write-Warning "Could not restart the previous version. $_" }
            }
            throw
        } finally {
            if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
        }

        $exePath = Join-Path $InstallDir 'AIQuotaMeter.exe'
        if (!$NoShortcut -and [Environment]::OSVersion.Platform -eq 'Win32NT') {
            try {
                $startMenu = [Environment]::GetFolderPath('Programs')
                $shell = New-Object -ComObject WScript.Shell
                $shortcut = $shell.CreateShortcut((Join-Path $startMenu 'AI 额度.lnk'))
                $shortcut.TargetPath = $exePath
                $shortcut.WorkingDirectory = $InstallDir
                $shortcut.Save()
            } catch { Write-Warning "Could not create Start Menu shortcut. $_" }
        }
        $Installed += "AI 额度桌面端 -> $exePath"
    } elseif ($PSBoundParameters.ContainsKey('PackagePath') -or $Rebuild) {
        throw "Missing installation package $PackagePath"
    } else {
        Write-Warning "Release archive not found at $PackagePath. Use -Rebuild to package the current source."
        $Skipped += 'AI 额度桌面端 (未找到发行包)'
    }
} else {
    $Skipped += 'AI 额度桌面端 (-SkipApp)'
}

if (-not $SkipAntigravity) {
    $srcPlugin = Join-Path $RepoRoot 'antigravity-plugin/anticx'
    $destPlugin = Join-Path $env:USERPROFILE '.gemini/config/plugins/anticx'
    $parent = Split-Path -Parent $destPlugin
    $null = New-Item -ItemType Directory -Force -Path $parent
    $stage = Join-Path $parent ('.anticx-install-' + [guid]::NewGuid().ToString('N'))
    try {
        Copy-Item -LiteralPath $srcPlugin -Destination $stage -Recurse
        Install-AnticxDirectory $stage $destPlugin -SkipIdentical -ValidateInstalled {
            param($dir)
            if (!(Test-Path -LiteralPath (Join-Path $dir 'plugin.json') -PathType Leaf)) {
                throw 'Antigravity plugin manifest is missing.'
            }
        }
    } finally {
        if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    }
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
        if ($LASTEXITCODE -ne 0) { throw 'Codex marketplace registration failed.' }
        & $codex.Source plugin add 'anticx@anticx-local'
        if ($LASTEXITCODE -ne 0) { throw 'Codex plugin installation failed.' }
        $Installed += 'Codex Plugin (anticx) -> anticx@anticx-local'
        $codexHomeDir = if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE '.codex' }
        $rulesSrc = Join-Path $RepoRoot 'antigravity-plugin/anticx/rules/AGENTS.md'
        if (Test-Path -LiteralPath $rulesSrc -PathType Leaf) {
            $null = New-Item -ItemType Directory -Force -Path $codexHomeDir
            $agentsMd = Join-Path $codexHomeDir 'AGENTS.md'
            $beginMarker = '<!-- anticx:rules:begin -->'
            $endMarker = '<!-- anticx:rules:end -->'
            $ruleBody = (Get-Content -LiteralPath $rulesSrc -Raw -Encoding UTF8).Trim()
            $block = "$beginMarker`n$ruleBody`n$endMarker`n"
            $existing = if (Test-Path -LiteralPath $agentsMd -PathType Leaf) { Get-Content -LiteralPath $agentsMd -Raw -Encoding UTF8 } else { '' }
            $pattern = '(?s)' + [regex]::Escape($beginMarker) + '.*?' + [regex]::Escape($endMarker) + "\r?\n?"
            if ([string]::IsNullOrWhiteSpace($existing)) {
                $updated = $block
            } elseif ([regex]::IsMatch($existing, $pattern)) {
                $updated = [regex]::Replace($existing, $pattern, { param($m) $block }, 1)
            } elseif ($existing.TrimStart().StartsWith('# AgentBridge 项目协作') -or $existing.TrimStart().StartsWith('# AntiCX 项目协作')) {
                $backup = Join-Path $codexHomeDir ('AGENTS.md.anticx-backup.' + [guid]::NewGuid().ToString('N').Substring(0, 8))
                Copy-Item -LiteralPath $agentsMd -Destination $backup -Force
                $updated = $block
            } else {
                $sep = if ($existing.EndsWith("`n`n")) { '' } elseif ($existing.EndsWith("`n")) { "`n" } else { "`n`n" }
                $updated = $existing + $sep + $block
            }
            if ($updated -ne $existing) {
                [IO.File]::WriteAllText($agentsMd, $updated, (New-Object Text.UTF8Encoding($false)))
                $Installed += "Codex global rules -> $agentsMd"
            }
        }
        $roles = Join-Path $codexHomeDir 'agents'
        $null = New-Item -ItemType Directory -Force -Path $roles
        $role = Join-Path $roles 'anticx_observer.toml'
        $sourceRole = Join-Path $marketplaceRoot 'plugins/anticx/agents/anticx_observer.toml'
        if (Test-Path -LiteralPath $role) {
            $item = Get-Item -LiteralPath $role -Force
            if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
                (Get-FileHash -LiteralPath $role).Hash -ne (Get-FileHash -LiteralPath $sourceRole).Hash) {
                Write-Warning "Keeping existing Codex role $role. Compare with $sourceRole before using it."
            }
        } else {
            [IO.File]::Copy($sourceRole, $role, $false)
            $Installed += "Codex role -> $role"
        }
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
