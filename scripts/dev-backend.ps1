<#
.SYNOPSIS
    Starts the Saarthi Python FastAPI backend for local development.
.DESCRIPTION
    Binds strictly to 127.0.0.1. Does not depend on caller's working directory.
    Never prints credentials or secrets.
#>
[CmdletBinding()]
param(
    [int]$Port = 8765
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot 'apps\backend'
$PythonExe = Join-Path $BackendDir '.venv\Scripts\python.exe'

if (-not (Test-Path $PythonExe)) {
    Write-Error "Backend virtual environment not found at '$PythonExe'. Run setup instructions in docs/DEVELOPMENT-SETUP.md first."
    exit 1
}

Push-Location $BackendDir
try {
    Write-Host "[Saarthi] Starting FastAPI backend on http://127.0.0.1:$Port ..." -ForegroundColor Cyan
    & $PythonExe -m uvicorn app.main:app --host 127.0.0.1 --port $Port --reload
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
