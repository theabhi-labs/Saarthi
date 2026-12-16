<#
.SYNOPSIS
    Unified Saarthi local development launcher (Phase 4).
.DESCRIPTION
    Builds Electron Main & Preload, starts Vite dev server, and launches Electron.
    Electron Main automatically spawns and supervises the authenticated Python FastAPI sidecar
    on 127.0.0.1:0 with a fresh 256-bit session token, cleaning up process trees on exit.
#>
[CmdletBinding()]
param(
    [int]$VitePort = 5173
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot 'apps\backend'
$DesktopDir = Join-Path $RepoRoot 'apps\desktop'
$PythonExe = Join-Path $BackendDir '.venv\Scripts\python.exe'
$ElectronExe = Join-Path $DesktopDir 'node_modules\electron\dist\electron.exe'

if (-not (Test-Path $PythonExe)) {
    Write-Error "Backend Python venv missing at '$PythonExe'. See docs/DEVELOPMENT-SETUP.md."
    exit 1
}
if (-not (Test-Path $ElectronExe)) {
    Write-Error "Frontend dependencies missing at '$ElectronExe'. Run 'npm ci' in apps/desktop."
    exit 1
}

function Stop-ProcessTree {
    param([int]$ProcessId)
    if ($ProcessId -gt 0) {
        & taskkill.exe /PID $ProcessId /T /F 2>$null | Out-Null
    }
}

$ViteProc = $null
$ElectronProc = $null

try {
    # 1. Build Electron Main & Preload
    Push-Location $DesktopDir
    try {
        Write-Host '[Saarthi] Building Electron Main & Preload...' -ForegroundColor Cyan
        & npm.cmd run dev:main
        if ($LASTEXITCODE -ne 0) {
            throw "Electron Main/Preload TypeScript build failed (exit code $LASTEXITCODE)."
        }
    }
    finally {
        Pop-Location
    }

    # 2. Start Vite renderer dev server
    $DevUrl = "http://127.0.0.1:$VitePort"
    Write-Host "[Saarthi] Starting Vite renderer on $DevUrl ..." -ForegroundColor Cyan
    $ViteProc = Start-Process -FilePath 'cmd.exe' `
        -ArgumentList '/c', "npx.cmd vite --port $VitePort" `
        -WorkingDirectory $DesktopDir `
        -PassThru -NoNewWindow

    $ViteDeadline = (Get-Date).AddSeconds(20)
    $ViteReady = $false
    while ((Get-Date) -lt $ViteDeadline) {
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
        throw "Vite dev server failed to become ready at $DevUrl within 20s."
    }

    # 3. Launch Electron Desktop Shell (Main spawns & supervises Python sidecar)
    Write-Host '[Saarthi] Launching Saarthi Electron (Main will start the authenticated Python sidecar)...' -ForegroundColor Green
    Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
    $env:VITE_DEV_SERVER_URL = $DevUrl
    $ElectronProc = Start-Process -FilePath $ElectronExe -ArgumentList '.' -WorkingDirectory $DesktopDir -PassThru -Wait
    Write-Host "[Saarthi] Electron exited with code $($ElectronProc.ExitCode)." -ForegroundColor Yellow
}
finally {
    Remove-Item Env:VITE_DEV_SERVER_URL -ErrorAction SilentlyContinue
    if ($null -ne $ElectronProc -and -not $ElectronProc.HasExited) {
        Stop-ProcessTree -ProcessId $ElectronProc.Id
    }
    if ($null -ne $ViteProc -and -not $ViteProc.HasExited) {
        Write-Host '[Saarthi] Shutting down Vite process tree...' -ForegroundColor Yellow
        Stop-ProcessTree -ProcessId $ViteProc.Id
    }
    Write-Host '[Saarthi] Graceful shutdown complete.' -ForegroundColor Green
}
