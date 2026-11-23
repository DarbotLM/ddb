[CmdletBinding()]
param(
    [string]$SourceRoot = (Join-Path $PSScriptRoot ".."),
    [string]$InstallRoot = "C:\Users\darbot\.local\darbot\ddb",
    [int]$ApiPort = 8530,
    [int]$McpPort = 3001,
    [switch]$Start
)

$ErrorActionPreference = "Stop"
$source = [IO.Path]::GetFullPath($SourceRoot)
$pythonPackage = Join-Path $source "ddb"
$mcpSource = Join-Path $pythonPackage "mcp"
$scripts = Join-Path $source "scripts"
$installedSource = Join-Path $InstallRoot "source\ddb"
$installedScripts = Join-Path $InstallRoot "source\scripts"
$data = Join-Path $InstallRoot "data"

foreach ($requiredPath in @($pythonPackage, $mcpSource, $scripts)) {
    if (-not (Test-Path $requiredPath)) {
        throw "DDB source path was not found: $requiredPath"
    }
}

New-Item -ItemType Directory -Force -Path $InstallRoot, $installedSource, $installedScripts, $data | Out-Null
Copy-Item (Join-Path $pythonPackage "*") $installedSource -Recurse -Force
Copy-Item (Join-Path $scripts "install-ddb-reference-schemas.py") `
    (Join-Path $installedScripts "install-ddb-reference-schemas.py") -Force

$venv = Join-Path $InstallRoot "venv"
if (-not (Test-Path (Join-Path $venv "Scripts\python.exe"))) {
    & py -m venv $venv
    if ($LASTEXITCODE) {
        throw "Python virtual environment creation failed."
    }
}
$python = Join-Path $venv "Scripts\python.exe"
$originalPath = $env:PATH
$env:PATH = "$(Join-Path $venv 'Scripts');C:\Windows\System32;C:\Windows"
try {
    & $python -m pip install -e $installedSource
    if ($LASTEXITCODE) {
        throw "DDB Python package installation failed."
    }
}
finally {
    $env:PATH = $originalPath
}

& $python `
    (Join-Path $installedScripts "install-ddb-reference-schemas.py") `
    --target (Join-Path $data "schemas") `
    --create-reference-microdb `
    --microdb-path (Join-Path $data "reference\ddb_agent_memory.ddb")

Push-Location (Join-Path $installedSource "mcp")
try {
    npm ci --omit=dev
    if ($LASTEXITCODE) {
        throw "DDB MCP dependency installation failed."
    }
}
finally {
    Pop-Location
}

New-NetFirewallRule `
    -DisplayName "Darbot DDB API $ApiPort" `
    -Direction Inbound `
    -Action Allow `
    -Protocol TCP `
    -LocalPort $ApiPort `
    -Profile Any `
    -ErrorAction SilentlyContinue | Out-Null
New-NetFirewallRule `
    -DisplayName "Darbot DDB MCP $McpPort" `
    -Direction Inbound `
    -Action Allow `
    -Protocol TCP `
    -LocalPort $McpPort `
    -Profile Any `
    -ErrorAction SilentlyContinue | Out-Null

if ($Start) {
    & (Join-Path $PSScriptRoot "Start-DDB-Windows.ps1") `
        -InstallRoot $InstallRoot `
        -ApiPort $ApiPort `
        -McpPort $McpPort
}
