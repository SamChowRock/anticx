$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/install-windows-lib.ps1"
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("anticx-installer-" + [guid]::NewGuid())
try {
    $null = New-Item -ItemType Directory $tmp
    $stage = Join-Path $tmp 'stage'
    $dest = Join-Path $tmp 'AI 额度'
    $null = New-Item -ItemType Directory $stage,$dest
    Set-Content -LiteralPath "$stage/version" -Value 'new'
    Set-Content -LiteralPath "$dest/version" -Value 'old'
    $failed = $false
    try { Install-AnticxDirectory $stage $dest -ValidateInstalled { throw 'simulated launch failure' } }
    catch { if ($_.Exception.Message -ne 'simulated launch failure') { throw }; $failed = $true }
    if (!$failed -or (Get-Content -LiteralPath "$dest/version") -ne 'old' -or !(Test-Path -LiteralPath $stage)) {
        throw 'Rollback did not restore both directories'
    }
    Install-AnticxDirectory $stage $dest
    $backup = Get-ChildItem -LiteralPath $tmp -Force -Directory -Filter '.anticx-backup-*'
    if ($backup.Count -ne 1 -or (Get-Content "$($backup.FullName)/previous/version") -ne 'old' -or
        (Get-Content -LiteralPath "$dest/version") -ne 'new') { throw 'Upgrade or backup failed' }
}
finally { if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force } }

# Exercise the public installer with no desktop, registry or real plugin changes.
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("anticx-package-" + [guid]::NewGuid())
try {
    $src = Join-Path $tmp 'src'
    $dest = Join-Path $tmp 'system tray'
    $zip = Join-Path $tmp 'current.zip'
    $null = New-Item -ItemType Directory $src,$dest -Force
    Set-Content -LiteralPath "$dest/version" -Value 'old'
    Set-Content -LiteralPath "$src/AIQuotaMeter.exe" -Value 'not an executable'
    Compress-Archive -Path "$src/*" -DestinationPath $zip
    $params = @{ InstallDir = $dest; PackagePath = $zip; NoLaunch = $true; NoShortcut = $true
                 SkipCodex = $true; SkipAntigravity = $true }
    $installer = Join-Path $PSScriptRoot '../Install.ps1'
    $failed = $false
    try { & $installer @params }
    catch { $failed = $_.Exception.Message -match 'valid Windows' }
    if (!$failed -or (Get-Content "$dest/version") -ne 'old') { throw 'Corrupt package replaced old installation' }

    # An isolated PE header fixture. The test does not run this file.
    $header = [byte[]]::new(70)
    $header[0]=0x4d; $header[1]=0x5a; $header[60]=64
    $header[64]=0x50; $header[65]=0x45; $header[68]=0x64; $header[69]=0x86
    [IO.File]::WriteAllBytes("$src/AIQuotaMeter.exe", $header)
    Set-Content -LiteralPath "$src/version" -Value 'new'
    Compress-Archive -Path "$src/*" -DestinationPath $zip -Force
    & $installer @params
    if ((Get-Content "$dest/version") -ne 'new') { throw 'The installer did not activate the new package' }
    $before = @(Get-ChildItem -LiteralPath $tmp -Force -Directory -Filter '.anticx-backup-*')
    & $installer @params
    $after = @(Get-ChildItem -LiteralPath $tmp -Force -Directory -Filter '.anticx-backup-*')
    if ($before.Count -ne 1 -or $after.Count -ne 1 -or (Get-Content "$($after[0].FullName)/previous/version") -ne 'old') {
        throw 'An identical package created an extra backup or lost the previous version'
    }
}
finally { if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force } }
