<#
.SYNOPSIS
Sets the user-level environment variables that .mcp.json needs to start the devicefarm MCP server.

.DESCRIPTION
Creates a 32-byte random token once in %LOCALAPPDATA%\devicefarm\DF_TOKEN_CLAUDE_CODE.token
(kept on reruns unless -Rotate is given) and stores it in DF_TOKEN_CLAUDE_CODE. Points
DEVICEFARM_CONFIG at the operator file. Restart Claude Code afterwards so it sees both.
The token is never printed.

.EXAMPLE
.\tools\setup-mcp-windows.ps1
.\tools\setup-mcp-windows.ps1 -Config D:\farm\farm.toml -Rotate
#>
[CmdletBinding()]
param(
    [string] $Config = (Join-Path $env:USERPROFILE ".devicefarm\farm.toml"),
    [switch] $Rotate
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $Config)) {
    throw "Operator file not found: $Config. Copy docs/farm.example.toml there and edit it."
}

$tokenDir = Join-Path $env:LOCALAPPDATA "devicefarm"
$tokenFile = Join-Path $tokenDir "DF_TOKEN_CLAUDE_CODE.token"

if ($Rotate -or -not (Test-Path -LiteralPath $tokenFile)) {
    New-Item -ItemType Directory -Force -Path $tokenDir | Out-Null
    $bytes = New-Object byte[] 32
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($bytes) } finally { $generator.Dispose() }
    $secret = [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
    [System.IO.File]::WriteAllText($tokenFile, $secret, [System.Text.Encoding]::ASCII)
    Write-Host "Created a new token in $tokenFile"
}

$token = [System.IO.File]::ReadAllText($tokenFile).Trim()
$configPath = (Resolve-Path -LiteralPath $Config).ProviderPath
[Environment]::SetEnvironmentVariable("DF_TOKEN_CLAUDE_CODE", $token, "User")
[Environment]::SetEnvironmentVariable("DEVICEFARM_CONFIG", $configPath, "User")

Write-Host "DF_TOKEN_CLAUDE_CODE set (length $($token.Length)); DEVICEFARM_CONFIG = $configPath"
Write-Host "Restart Claude Code, then run /mcp to reconnect devicefarm."
