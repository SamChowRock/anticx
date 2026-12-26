[CmdletBinding()]
param([string]$CodexPath)
$ErrorActionPreference = 'Stop'
if (-not $CodexPath) {
    $candidates = @(Get-Command codex -CommandType Application -ErrorAction SilentlyContinue)
    $exe = $candidates | Where-Object { $_.Source -like '*.exe' } | Select-Object -First 1
    if (-not $exe) { $exe = $candidates | Select-Object -First 1 }
    $CodexPath = if ($exe) { $exe.Source } else { Join-Path $env:LOCALAPPDATA 'Programs\OpenAI\Codex\bin\codex.exe' }
}
if (-not (Test-Path -LiteralPath $CodexPath -PathType Leaf)) {
    throw 'Install the native Windows Codex CLI or supply -CodexPath.'
}
$raw = & $CodexPath mcp get agentbridge --json
if ($LASTEXITCODE -ne 0) { throw 'Configure the AgentBridge MCP server in Codex first.' }
$server = ($raw -join [Environment]::NewLine) | ConvertFrom-Json
$transport = $server.transport
if ($transport.type -ne 'stdio' -or [IO.Path]::GetFileNameWithoutExtension($transport.command) -ne 'node') {
    throw 'This installer supports an existing local Node-based AgentBridge MCP server.'
}
$directory = Join-Path $env:LOCALAPPDATA 'AI Quota Meter'
$destination = Join-Path $directory 'bridge.mjs'
$preference = Join-Path $directory 'gemini-model'
$argsBefore = @($transport.args)
if ($argsBefore.Count -in 2,3 -and $argsBefore[0] -eq $destination) {
    $main = $argsBefore[1]
    $alreadyLinked = $argsBefore.Count -eq 3 -and $argsBefore[2] -eq $preference
} elseif ($argsBefore.Count -eq 2 -and $argsBefore[1] -eq 'bridge') {
    $main = $argsBefore[0]
    $alreadyLinked = $false
} else {
    throw 'The existing AgentBridge arguments do not match a supported standard installation.'
}
if (-not [IO.Path]::IsPathRooted($main) -or -not (Test-Path -LiteralPath $main -PathType Leaf)) {
    throw 'The AgentBridge Node entry point must be an absolute path to the installed module.'
}
$bridge = Join-Path (Split-Path (Split-Path $main)) 'bridge\mcp.js'
if (-not (Test-Path -LiteralPath $bridge -PathType Leaf)) {
    throw 'The installed AgentBridge package does not expose its MCP bridge at the expected path.'
}
New-Item -ItemType Directory -Force -Path $directory | Out-Null
$temp = Join-Path $directory ("bridge-" + [Guid]::NewGuid().ToString("N") + ".mjs")
try {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'bridge.mjs') -Destination $temp
    if (Test-Path -LiteralPath $destination) { [IO.File]::Replace($temp, $destination, $null) }
    else { [IO.File]::Move($temp, $destination) }
} finally {
    if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp }
}
if ($alreadyLinked) {
    Write-Host 'AgentBridge already uses AI Quota Meter. Restart Codex to reload it.'
    return
}

$utf8 = [Text.UTF8Encoding]::new($false)
$psi = [Diagnostics.ProcessStartInfo]::new()
$psi.FileName = $CodexPath
$psi.Arguments = 'app-server'
$psi.WorkingDirectory = $env:USERPROFILE
$psi.UseShellExecute = $false
$psi.CreateNoWindow = $true
$psi.RedirectStandardInput = $true
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.StandardOutputEncoding = $utf8
$process = [Diagnostics.Process]::Start($psi)
try {
    $discarded = $process.StandardError.BaseStream.CopyToAsync([IO.Stream]::Null)
    $inputStream = [IO.StreamWriter]::new($process.StandardInput.BaseStream, $utf8)
    $inputStream.AutoFlush = $true
    function Invoke-AppServer($Request) {
        $inputStream.WriteLine(($Request | ConvertTo-Json -Depth 8 -Compress))
        $deadline = [DateTime]::UtcNow.AddSeconds(15)
        while ([DateTime]::UtcNow -lt $deadline) {
            $next = $process.StandardOutput.ReadLineAsync()
            $remaining = [Math]::Max(1, [int]($deadline - [DateTime]::UtcNow).TotalMilliseconds)
            if (-not $next.Wait($remaining) -or $null -eq $next.Result) { throw 'Codex App Server did not reply.' }
            $message = $next.Result | ConvertFrom-Json
            if ($message.id -eq $Request.id) {
                if ($message.error) { throw "Codex App Server rejected $($Request.method)." }
                return $message.result
            }
        }
        throw 'Codex App Server timed out.'
    }
    Invoke-AppServer @{ id = 1; method = 'initialize'; params = @{
        clientInfo = @{ name = 'ai_quota_windows'; title = 'AI Quota Meter'; version = '1.0' }
    } } | Out-Null
    $inputStream.WriteLine('{"method":"initialized"}')
    Invoke-AppServer @{ id = 2; method = 'config/value/write'; params = @{
        keyPath = 'mcp_servers.agentbridge.args'
        value = @($destination, $main, $preference)
        mergeStrategy = 'replace'
    } } | Out-Null
    Write-Host 'AgentBridge linked. Restart Codex once to use menu selections.'
} finally {
    if (-not $process.HasExited) { $process.Kill() }
    $process.Dispose()
}
