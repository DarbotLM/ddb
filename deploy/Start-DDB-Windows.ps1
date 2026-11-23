[CmdletBinding()]
param(
    [string]$InstallRoot = "C:\Users\darbot\.local\darbot\ddb",
    [int]$ApiPort = 8530,
    [int]$McpPort = 3001
)

$ErrorActionPreference = "Stop"
$python = Join-Path $InstallRoot "venv\Scripts\python.exe"
$source = Join-Path $InstallRoot "source\ddb"
$mcp = Join-Path $source "mcp"
$data = Join-Path $InstallRoot "data"
$logs = Join-Path $InstallRoot "logs"

foreach ($requiredPath in @($python, (Join-Path $source "darbotdb"), (Join-Path $mcp "dist\server.js"))) {
    if (-not (Test-Path $requiredPath)) {
        throw "Required DDB runtime path was not found: $requiredPath"
    }
}

New-Item -ItemType Directory -Force -Path $data, $logs | Out-Null

foreach ($port in @($ApiPort, $McpPort)) {
    $listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($listener) {
        $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
        throw "Refusing to replace unrelated listener on port ${port}: $($process.CommandLine)"
    }
}

$apiEnvironment = @{
    DDB_HOSTS = "http://127.0.0.1:8529"
    DDB_DATABASE = "txt2kg"
    DDB_USERNAME = "root"
    DDB_PASSWORD = ""
    API_PORT = [string]$ApiPort
    MICRO_DATA_ROOT = $data
}
$mcpEnvironment = @{
    DDB_API_URL = "http://127.0.0.1:$ApiPort"
    MCP_PORT = [string]$McpPort
}

foreach ($item in $apiEnvironment.GetEnumerator()) {
    Set-Item -Path ("Env:" + $item.Key) -Value $item.Value
}
$apiProcess = Start-Process `
    -FilePath $python `
    -ArgumentList @(
        "-m",
        "uvicorn",
        "darbotdb.api.main:app",
        "--host",
        "0.0.0.0",
        "--port",
        $ApiPort
    ) `
    -WorkingDirectory $source `
    -RedirectStandardOutput (Join-Path $logs "api.out.log") `
    -RedirectStandardError (Join-Path $logs "api.err.log") `
    -PassThru

foreach ($item in $mcpEnvironment.GetEnumerator()) {
    Set-Item -Path ("Env:" + $item.Key) -Value $item.Value
}
$mcpProcess = Start-Process `
    -FilePath (Get-Command node -ErrorAction Stop).Source `
    -ArgumentList @("dist/server.js") `
    -WorkingDirectory $mcp `
    -RedirectStandardOutput (Join-Path $logs "mcp.out.log") `
    -RedirectStandardError (Join-Path $logs "mcp.err.log") `
    -PassThru

[pscustomobject]@{
    apiProcessId = $apiProcess.Id
    apiUrl = "http://127.0.0.1:$ApiPort"
    mcpProcessId = $mcpProcess.Id
    mcpUrl = "http://127.0.0.1:$McpPort/mcp"
    graphEngineReachability = "http://127.0.0.1:8529"
} | ConvertTo-Json -Depth 4 -Compress
