function Install-AnticxDirectory {
    param(
        [Parameter(Mandatory)][string]$Staged,
        [Parameter(Mandatory)][string]$Destination,
        [switch]$SkipIdentical,
        [scriptblock]$ValidateInstalled,
        [scriptblock]$Prepare
    )
    $gate = [IO.File]::Open("$Destination.install-lock", 'OpenOrCreate', 'ReadWrite', 'None')
    $backup = $null
    $installed = $false
    try {
        if (Test-Path -LiteralPath $Destination) {
            $prior = Get-Item -LiteralPath $Destination -Force
            if (!$prior.PSIsContainer -or ($prior.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw "Invalid installation directory $Destination"
            }
            if ($SkipIdentical -and (Test-AnticxSameFiles $Staged $Destination)) {
                if ($ValidateInstalled) { & $ValidateInstalled $Destination }
                return
            }
        }
        if ($Prepare) { & $Prepare $Destination }
        if (Test-Path -LiteralPath $Destination) {
            $parent = Split-Path -Parent $Destination
            $backup = Join-Path $parent ('.anticx-backup-' + [Guid]::NewGuid().ToString('N'))
            $null = New-Item -ItemType Directory -Path $backup
            [IO.Directory]::Move($Destination, (Join-Path $backup 'previous'))
        }
        [IO.Directory]::Move($Staged, $Destination)
        $installed = $true
        if ($ValidateInstalled) { & $ValidateInstalled $Destination }
        if ($backup) {
            Write-Host "Backup: $backup/previous"
            $staleBackups = Get-ChildItem -LiteralPath (Split-Path -Parent $Destination) -Directory -Filter '.anticx-backup-*' -Force |
                Where-Object { $_.FullName -ne $backup } |
                Sort-Object LastWriteTimeUtc -Descending |
                Select-Object -Skip 1
            foreach ($old in $staleBackups) {
                try { Remove-Item -LiteralPath $old.FullName -Recurse -Force } catch {}
            }
        }
    }
    catch {
        if ($installed) { [IO.Directory]::Move($Destination, $Staged) }
        if ($backup) {
            $previous = Join-Path $backup 'previous'
            if (Test-Path -LiteralPath $previous) {
                try { [IO.Directory]::Move($previous, $Destination) }
                catch { throw "Rollback could not restore $Destination. Backup at $previous. $_" }
            }
            [IO.Directory]::Delete($backup)
        }
        throw
    }
    finally { $gate.Dispose() }
}

function Test-AnticxSameFiles([string]$Staged, [string]$Destination) {
    $files = @(Get-ChildItem -LiteralPath $Staged -Recurse -File -Force)
    if ($files.Count -ne @(Get-ChildItem -LiteralPath $Destination -Recurse -File -Force).Count) {
        return $false
    }
    foreach ($file in $files) {
        $prior = Join-Path $Destination ($file.FullName.Substring($Staged.Length + 1))
        if (!(Test-Path -LiteralPath $prior -PathType Leaf) -or
            (Get-FileHash -LiteralPath $file.FullName).Hash -ne (Get-FileHash -LiteralPath $prior).Hash) {
            return $false
        }
    }
    return $true
}

function Test-AnticxWindowsExecutable([string]$Path) {
    $reader = [IO.BinaryReader]::new([IO.File]::OpenRead($Path))
    try {
        if ($reader.BaseStream.Length -lt 64 -or $reader.ReadUInt16() -ne 0x5A4D) { return $false }
        $reader.BaseStream.Position = 60
        $offset = $reader.ReadInt32()
        if ($offset -lt 64 -or $offset + 6L -gt $reader.BaseStream.Length) { return $false }
        $reader.BaseStream.Position = $offset
        return $reader.ReadUInt32() -eq 0x4550 -and $reader.ReadUInt16() -in @(0x8664, 0xAA64)
    }
    finally { $reader.Dispose() }
}
