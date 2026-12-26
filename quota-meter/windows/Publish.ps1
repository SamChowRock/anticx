[CmdletBinding()]
param(
    [ValidateSet('win-x64','win-arm64')][string]$Runtime = 'win-x64',
    [switch]$Package
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/../../scripts/install-windows-lib.ps1"
if (-not (Get-Command dotnet -ErrorAction SilentlyContinue)) { throw 'Install the .NET 10 SDK before building.' }
$quotaDir = Split-Path -Parent $PSScriptRoot
$parent = Join-Path $quotaDir 'build/windows'
$output = Join-Path $parent $Runtime
$null = New-Item -ItemType Directory -Path $parent -Force
$stage = Join-Path $parent ('.anticx-publish-' + [guid]::NewGuid().ToString('N'))
try {
    dotnet publish (Join-Path $PSScriptRoot 'Tray/Quota.Tray.csproj') -c Release -r $Runtime --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -p:DebugType=None -o $stage
    if ($LASTEXITCODE -ne 0) { throw 'Windows publish failed.' }
    if (!(Test-AnticxWindowsExecutable (Join-Path $stage 'AIQuotaMeter.exe'))) { throw 'Windows executable is invalid.' }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'README.md') -Destination $stage
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'AgentBridge') -Destination $stage -Recurse
    Install-AnticxDirectory $stage $output
    if ($Package) {
        $release = Join-Path $quotaDir 'releases'
        $null = New-Item -ItemType Directory -Path $release -Force
        $archive = Join-Path $release "AIQuotaMeter-$Runtime.zip"
        $tmp = Join-Path $release ([guid]::NewGuid().ToString('N') + '.tmp')
        try {
            [IO.Compression.ZipFile]::CreateFromDirectory($output, $tmp)
            if ([IO.File]::Exists($archive)) {
                $backup = Join-Path $release ("AIQuotaMeter-$Runtime-" + [guid]::NewGuid().ToString('N') + '.backup.zip')
                [IO.File]::Replace($tmp, $archive, $backup)
                Write-Host "Backup: $backup"
                $staleArchives = Get-ChildItem -LiteralPath $release -File -Filter "AIQuotaMeter-$Runtime-*.backup.zip" |
                    Where-Object { $_.FullName -ne $backup } |
                    Sort-Object LastWriteTimeUtc -Descending |
                    Select-Object -Skip 1
                foreach ($old in $staleArchives) {
                    try { Remove-Item -LiteralPath $old.FullName -Force } catch {}
                }
            } else {
                [IO.File]::Move($tmp, $archive)
            }
            Write-Host $archive
        } finally { if ([IO.File]::Exists($tmp)) { [IO.File]::Delete($tmp) } }
    }
    Write-Host (Join-Path $output 'AIQuotaMeter.exe')
} finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
}
