param([Parameter(ValueFromRemainingArguments = $true)][string[]]$AgyArguments)
$ErrorActionPreference = 'Stop'
$prefDir = if ($env:ANTICX_PREFERENCES_DIR) { $env:ANTICX_PREFERENCES_DIR } else { Join-Path $env:LOCALAPPDATA 'AI Quota Meter' }
$toggle = Join-Path $prefDir 'auto-orchestration'
$enabled = $false
if (Test-Path -LiteralPath $toggle -PathType Leaf) {
    $value = (Get-Content -Raw -LiteralPath $toggle).Trim().ToLowerInvariant()
    $enabled = $value -in @('on', 'true', '1')
}
if (-not $enabled) {
    throw 'AI 额度中的「自动编排」开关未打开，已忽略跨 Agent 调用。'
}
$agyCandidates = @(Get-Command agy -CommandType Application -ErrorAction SilentlyContinue)
$agy = $agyCandidates | Where-Object { $_.Source -like '*.exe' } | Select-Object -First 1
if (-not $agy) { $agy = $agyCandidates | Select-Object -First 1 }
$binary = if ($agy) { $agy.Source } else { Join-Path $env:LOCALAPPDATA 'agy\bin\agy.exe' }
if (-not (Test-Path -LiteralPath $binary -PathType Leaf)) { throw 'Install and sign in to Antigravity CLI first.' }
$default = Join-Path $prefDir 'antigravity-model'
$explicit = $AgyArguments | Where-Object { $_ -match '^--(?:model|effort)(?:=|$)' }
if (-not $explicit -and (Test-Path -LiteralPath $default -PathType Leaf)) {
    $model = (Get-Content -Raw -LiteralPath $default).Trim()
    if ($model) {
        if ($model -notmatch '^[a-z][a-z0-9]+(?:[.-][a-z0-9]+)+$' -or ($model.Split('-') -contains 'orchestrator')) {
            throw 'The saved Antigravity model is invalid. Select a model in AI Quota Meter.'
        }
        & $binary --model $model @AgyArguments
        exit $LASTEXITCODE
    }
}
& $binary @AgyArguments
exit $LASTEXITCODE
