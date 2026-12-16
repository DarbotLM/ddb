[CmdletBinding()]
param(
    [string]$InstallRoot = (Join-Path $env:LOCALAPPDATA 'DarbotLabs\DDB'),
    [int]$ApiPort = 8530,
    [int]$McpPort = 3001,
    [switch]$Start
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path

& (Join-Path $repoRoot 'deploy\Install-DDB-Windows.ps1') `
    -SourceRoot $repoRoot `
    -InstallRoot $InstallRoot `
    -ApiPort $ApiPort `
    -McpPort $McpPort `
    -Start:$Start
