<#
.SYNOPSIS
Starts `devicefarm serve` on Windows with a generated bearer token.

.DESCRIPTION
The token is created once from a cryptographic random source and kept in
%LOCALAPPDATA%\devicefarm\<variable>.token, so clients keep working across restarts.
It lives under your profile, where the inherited ACL already limits it to you.
Use -Rotate to replace it. The token is never printed unless you pass -ShowToken.

.EXAMPLE
.\tools\serve-windows.ps1 -Config ~/work/farm.toml
.\tools\serve-windows.ps1 -Config ~/work/farm.toml -Caller claude-code -Port 8001 -ShowToken
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string] $Config,
    # Must match the caller named in farm.toml; the variable is DF_TOKEN_<CALLER>, with
    # '-' written as '_' and upper-cased, as the farm expects.
    [string] $Caller = "claude-code",
    [string] $BindHost = "127.0.0.1",
    [int] $Port = 8000,
    [switch] $Rotate,
    [switch] $ShowToken
)

$ErrorActionPreference = "Stop"

$variable = "DF_TOKEN_" + ($Caller.ToUpperInvariant() -replace "[^A-Z0-9]", "_")
$tokenDir = Join-Path $env:LOCALAPPDATA "devicefarm"
$tokenFile = Join-Path $tokenDir "$variable.token"

if ($Rotate -or -not (Test-Path -LiteralPath $tokenFile)) {
    New-Item -ItemType Directory -Force -Path $tokenDir | Out-Null
    $bytes = New-Object byte[] 32
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($bytes) } finally { $generator.Dispose() }
    $secret = [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
    [System.IO.File]::WriteAllText($tokenFile, $secret, [System.Text.Encoding]::ASCII)
    Write-Host "Created a new token in $tokenFile"
}

Set-Item -Path "env:$variable" -Value ([System.IO.File]::ReadAllText($tokenFile).Trim())
if ($ShowToken) {
    Write-Host "$variable = $((Get-Item "env:$variable").Value)"
} else {
    Write-Host "Token is in $variable (read it from $tokenFile, or rerun with -ShowToken)"
}

$configPath = (Resolve-Path -LiteralPath $Config).ProviderPath
$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot
try {
    & uv run devicefarm serve --config $configPath --host $BindHost --port $Port
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
