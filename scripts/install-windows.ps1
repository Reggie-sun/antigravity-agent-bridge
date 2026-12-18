param(
    [Parameter(Mandatory = $true)]
    [string]$BridgeUrl,

    [string]$NodePath = ""
)

$ErrorActionPreference = "Stop"

if (-not $NodePath) {
    $cmd = Get-Command node -ErrorAction SilentlyContinue
    if (-not $cmd) {
        throw "Node.js is required. Install Node.js or pass -NodePath explicitly."
    }
    $NodePath = $cmd.Source
}

$repoRoot = Split-Path -Parent $PSScriptRoot
$srcProxy = Join-Path $repoRoot "client\stdio_proxy.mjs"
$srcWatch = Join-Path $repoRoot "client\bridge_watch.mjs"
if (-not (Test-Path $srcProxy)) {
    throw "Cannot find $srcProxy"
}
if (-not (Test-Path $srcWatch)) {
    throw "Cannot find $srcWatch"
}

$installDir = Join-Path $env:USERPROFILE ".local\share\antigravity-bridge"
New-Item -ItemType Directory -Force -Path $installDir | Out-Null
$dstProxy = Join-Path $installDir "stdio_proxy.mjs"
$dstWatch = Join-Path $installDir "bridge_watch.mjs"
Copy-Item -Path $srcProxy -Destination $dstProxy -Force
Copy-Item -Path $srcWatch -Destination $dstWatch -Force

$cfgDir = Join-Path $env:USERPROFILE ".gemini\config"
New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null
$cfgPath = Join-Path $cfgDir "mcp_config.json"

$raw = ""
if (Test-Path $cfgPath) {
    $raw = Get-Content -Path $cfgPath -Raw -Encoding UTF8
}
if ($raw -and $raw.Trim().Length -gt 0) {
    $obj = $raw | ConvertFrom-Json
} else {
    $obj = [PSCustomObject]@{}
}

if (-not ($obj.PSObject.Properties.Name -contains "mcpServers")) {
    $obj | Add-Member -NotePropertyName "mcpServers" -NotePropertyValue ([PSCustomObject]@{})
}

$entry = [PSCustomObject]@{
    command        = $NodePath
    args           = @($dstProxy)
    env            = [PSCustomObject]@{ BRIDGE_URL = $BridgeUrl }
    timeoutSeconds = 300
}

if ($obj.mcpServers.PSObject.Properties.Name -contains "agent-bridge") {
    $obj.mcpServers."agent-bridge" = $entry
} else {
    $obj.mcpServers | Add-Member -NotePropertyName "agent-bridge" -NotePropertyValue $entry
}

$jsonOut = ($obj | ConvertTo-Json -Depth 10) + "`n"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($cfgPath, $jsonOut, $utf8NoBom)

Write-Host "Installed stdio_proxy.mjs to $dstProxy"
Write-Host "Updated $cfgPath (agent-bridge configured)"
Write-Host "Refresh MCP Servers or restart Antigravity to activate."
