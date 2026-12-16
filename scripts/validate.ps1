<#
.SYNOPSIS
    Runs full Phase 2 repository validation (Frontend, Backend, License, Security Hygiene).
.DESCRIPTION
    Location-independent PowerShell script suitable for local pre-PR checks.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$DesktopDir = Join-Path $RepoRoot 'apps\desktop'
$BackendDir = Join-Path $RepoRoot 'apps\backend'
$PythonExe = Join-Path $BackendDir '.venv\Scripts\python.exe'
$InfraScript = Join-Path $RepoRoot 'tests\infrastructure\validate_repo.py'

function Invoke-Step {
    param(
        [string]$Label,
        [string]$WorkingDir,
        [scriptblock]$Command
    )
    Write-Host "`n==> $Label" -ForegroundColor Cyan
    Push-Location $WorkingDir
    try {
        & $Command
        if ($LASTEXITCODE -ne 0) {
            throw "Step failed: $Label (exit code $LASTEXITCODE)"
        }
    }
    finally {
        Pop-Location
    }
}

if (-not (Test-Path (Join-Path $DesktopDir 'node_modules'))) {
    throw "Frontend node_modules missing. Run 'npm ci' in apps/desktop first."
}
if (-not (Test-Path $PythonExe)) {
    throw "Backend Python venv missing at '$PythonExe'."
}

Invoke-Step -Label 'Frontend: ESLint' -WorkingDir $DesktopDir -Command { & npm.cmd run lint }
Invoke-Step -Label 'Frontend: Prettier format check' -WorkingDir $DesktopDir -Command { & npm.cmd run format:check }
Invoke-Step -Label 'Frontend: TypeScript strict typecheck' -WorkingDir $DesktopDir -Command { & npm.cmd run typecheck }
Invoke-Step -Label 'Frontend: Vitest unit tests' -WorkingDir $DesktopDir -Command { & npm.cmd test }
Invoke-Step -Label 'Frontend: Build (Main + Preload + Renderer)' -WorkingDir $DesktopDir -Command { & npm.cmd run build }
Invoke-Step -Label 'Frontend: Dependency vulnerability audit (high+)' -WorkingDir $DesktopDir -Command { & npm.cmd audit --audit-level=high }

Invoke-Step -Label 'Backend: Ruff lint' -WorkingDir $BackendDir -Command { & $PythonExe -m ruff check . }
Invoke-Step -Label 'Backend: Ruff format check' -WorkingDir $BackendDir -Command { & $PythonExe -m ruff format --check . }
Invoke-Step -Label 'Backend: MyPy strict typecheck' -WorkingDir $BackendDir -Command { & $PythonExe -m mypy . }
Invoke-Step -Label 'Backend: Pytest bootstrap suite' -WorkingDir $BackendDir -Command { & $PythonExe -m pytest }
Invoke-Step -Label 'Backend: License audit (no AGPL)' -WorkingDir $BackendDir -Command {
    $LicJson = & (Join-Path $BackendDir '.venv\Scripts\pip-licenses.exe') --format=json
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $LicJson | & $PythonExe -c "import json,sys; pkgs=json.load(sys.stdin); bad=[p for p in pkgs if 'AGPL' in p.get('License','').upper()]; print('Checked', len(pkgs), 'Python packages'); sys.exit('Banned AGPL license found: ' + str(bad) if bad else 0)"
}

Invoke-Step -Label 'Infrastructure: Repository structure & secret-free hygiene check' -WorkingDir $RepoRoot -Command {
    & $PythonExe $InfraScript
}

Write-Host "`nALL PHASE 2 VALIDATIONS PASSED." -ForegroundColor Green
