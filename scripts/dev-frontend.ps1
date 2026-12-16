<#
.SYNOPSIS
    Builds Electron Main/Preload, starts Vite renderer dev server, and launches Electron.
.DESCRIPTION
    Does not depend on caller's working directory. Gracefully terminates Vite on exit.
#>
[CmdletBinding()]
param(
    [int]$VitePort = 5173
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$DesktopDir = Join-Path $RepoRoot 'apps\desktop'
$NodeModules = Join-Path $DesktopDir 'node_modules'
$ElectronExe = Join-Path $DesktopDir 'node_modules\electron\dist\electron.exe'

if (-not (Test-Path $NodeModules)) {
    Write-Error "Frontend dependencies not found at '$NodeModules'. Run 'npm ci' in apps/desktop first."
    exit 1
}

function Stop-ProcessTree {
    param([int]$ProcessId)
    if ($ProcessId -gt 0) {
        & taskkill.exe /PID $ProcessId /T /F 2>$null | Out-Null
    }
}

$ViteProc = $null

Push-Location $DesktopDir
try {
    Write-Host '[Saarthi] Building Electron Main & Preload...' -ForegroundColor Cyan
    & npm.cmd run dev:main
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to build Electron Main/Preload (exit code $LASTEXITCODE)."
    }

    $DevUrl = "http://127.0.0.1:$VitePort"
    Write-Host "[Saarthi] Starting Vite dev server on $DevUrl ..." -ForegroundColor Cyan
    $ViteProc = Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', "npx.cmd vite --port $VitePort" -WorkingDirectory $DesktopDir -PassThru -NoNewWindow

    $Deadline = (Get-Date).AddSeconds(20)
    $ViteReady = $false
    while ((Get-Date) -lt $Deadline) {
        if ($ViteProc.HasExited) {
            throw "Vite dev server exited prematurely with code $($ViteProc.ExitCode)."
        }
        try {
            $Resp = Invoke-WebRequest -Uri $DevUrl -UseBasicParsing -TimeoutSec 2
            if ($Resp.StatusCode -eq 200) {
                $ViteReady = $true
                break
            }
        }
        catch {
            Start-Sleep -Milliseconds 400
        }
    }

    if (-not $ViteReady) {
        throw "Timed out waiting for Vite dev server on $DevUrl."
    }

    if (-not (Test-Path $ElectronExe)) {
        throw "Electron executable not found at '$ElectronExe'."
    }

    Write-Host '[Saarthi] Launching Electron desktop window...' -ForegroundColor Green
    Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
    $env:VITE_DEV_SERVER_URL = $DevUrl
    $ElectronProc = Start-Process -FilePath $ElectronExe -ArgumentList '.' -WorkingDirectory $DesktopDir -PassThru -Wait
    exit $ElectronProc.ExitCode
}
finally {
    Remove-Item Env:VITE_DEV_SERVER_URL -ErrorAction SilentlyContinue
    if ($null -ne $ViteProc -and -not $ViteProc.HasExited) {
        Write-Host '[Saarthi] Stopping Vite dev server...' -ForegroundColor Yellow
        Stop-ProcessTree -ProcessId $ViteProc.Id
    }
    Pop-Location
}
