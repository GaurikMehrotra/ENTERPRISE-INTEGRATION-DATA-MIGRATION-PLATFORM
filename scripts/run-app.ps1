<#
.SYNOPSIS
    Starts the whole application with one command: PostgreSQL + Redis (Docker), database migrations,
    demo systems, API, worker and the web app. Press Ctrl+C in this window to stop everything.

.DESCRIPTION
    Run from the repository root (Windows PowerShell 5.1 or PowerShell 7):
        powershell -ExecutionPolicy Bypass -File scripts\run-app.ps1
    Then open http://localhost:3000, click "Create account" the first time, "Sign in" after that.
    First run: if packages are not installed yet, run scripts\test-all.ps1 once (it installs everything).
    Logs: var\logs\<service>.log. Data is kept between runs ('docker compose down -v' wipes it).
#>
param([switch]$NoBrowser)

$ErrorActionPreference = "Stop"
$OnWindows = ($PSVersionTable.PSEdition -eq "Desktop") -or ($IsWindows -eq $true)
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$LogDir = Join-Path $Root "var\logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Root "var\storage") | Out-Null
if ($OnWindows) { $Py = Join-Path $Root ".venv\Scripts\python.exe"; $Npm = "npm.cmd" }
else { $Py = Join-Path $Root ".venv/bin/python"; $Npm = "npm" }
$env:PYTHONUTF8 = "1"
$env:EIP_STORAGE_ROOT = "../var/storage"
$env:EIP_SQLITE_SOURCE_ROOT = "../sample_data"
$Started = New-Object System.Collections.ArrayList

function Say([string]$text, [string]$color = "Gray") { Write-Host $text -ForegroundColor $color }
function Fail([string]$text) { Say "ERROR: $text" Red; throw "stopped" }

function Test-Port([int]$port) {
    $c = New-Object System.Net.Sockets.TcpClient
    try { $c.Connect("127.0.0.1", $port); return $true } catch { return $false } finally { $c.Close() }
}

function Get-PortOwner([int]$port) {
    try {
        $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop | Select-Object -First 1
        $proc = Get-Process -Id $conn.OwningProcess -ErrorAction Stop
        return "$($proc.ProcessName) (pid $($proc.Id))"
    } catch { return "unknown program" }
}

function Wait-Http([string]$url, [int]$seconds) {
    $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) {
        try { if ((Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200) { return $true } } catch { }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Show-LogTail([string]$name) {
    foreach ($f in @("$name.log", "$name.err.log")) {
        $path = Join-Path $LogDir $f
        if (Test-Path $path) {
            Say "  --- last lines of var\logs\$f ---" DarkGray
            Get-Content $path -Tail 20 | ForEach-Object { Say "  $_" DarkGray }
        }
    }
}

function Start-Svc([string]$name, [string]$exe, [string[]]$arguments, [string]$dir) {
    # Start-Process does not quote arguments on Windows PowerShell 5.1: every argument here is space-free.
    $p = @{ FilePath = $exe; ArgumentList = $arguments; WorkingDirectory = $dir; PassThru = $true
            RedirectStandardOutput = (Join-Path $LogDir "$name.log"); RedirectStandardError = (Join-Path $LogDir "$name.err.log") }
    if ($OnWindows) { $p.WindowStyle = "Hidden" }
    $proc = Start-Process @p
    [void]$Started.Add([pscustomobject]@{ Name = $name; Proc = $proc })
    Say "  started $name"
}

function Stop-All {
    if ($Started.Count -eq 0) { return }
    Say ""
    Say "Stopping..." Cyan
    foreach ($s in $Started) {
        if (-not $s.Proc.HasExited) {
            if ($OnWindows) { & taskkill.exe /PID $s.Proc.Id /T /F 2>&1 | Out-Null }
            else { Stop-Process -Id $s.Proc.Id -Force -ErrorAction SilentlyContinue }
            Say "  stopped $($s.Name)"
        }
    }
    & docker compose stop 2>&1 | Out-Null
    Say "  stopped PostgreSQL and Redis (your data is kept)"
}

try {
    Say "=== Starting the Enterprise Integration Platform ===" Cyan

    # 1. Checks
    if (-not (Test-Path $Py)) { Fail "Python environment missing. Run once: powershell -ExecutionPolicy Bypass -File scripts\test-all.ps1" }
    if (-not (Test-Path (Join-Path $Root "frontend\node_modules"))) { Fail "Frontend packages missing. Run once: powershell -ExecutionPolicy Bypass -File scripts\test-all.ps1" }
    & docker info --format "{{.ServerVersion}}" 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "Docker is not running. Start Docker Desktop, wait until it says 'running', then rerun." }
    $busy = @(8000, 8100, 3000 | Where-Object { Test-Port $_ })
    if ($busy.Count -gt 0) {
        foreach ($port in $busy) { Say "  port $port is used by: $(Get-PortOwner $port)" Yellow }
        Fail "Ports $($busy -join ', ') are in use (an earlier run is probably still open). Close that window, or run:`n  Get-NetTCPConnection -LocalPort 8000,8100,3000 -State Listen | ForEach-Object { Stop-Process -Id `$_.OwningProcess -Force }"
    }

    # 2. Database + Redis: this project's containers if already running, otherwise a free host port
    $running = @(& docker compose ps --status running --services 2>$null)
    if (($running -contains "postgres") -and ($running -contains "redis")) {
        $pgPort = [int]((& docker compose port postgres 5432 2>$null | Select-Object -First 1).ToString().Split(":")[-1])
        $redisPort = [int]((& docker compose port redis 6379 2>$null | Select-Object -First 1).ToString().Split(":")[-1])
    } else {
        $pgPort = @(5432, 55432, 55433) | Where-Object { -not (Test-Port $_) } | Select-Object -First 1
        $redisPort = @(6379, 56379, 56380) | Where-Object { -not (Test-Port $_) } | Select-Object -First 1
        if (-not $pgPort -or -not $redisPort) { Fail "No free port for PostgreSQL/Redis (tried 5432, 55432, 55433 / 6379, 56379, 56380)." }
    }
    $env:EIP_PG_PORT = "$pgPort"
    $env:EIP_REDIS_PORT = "$redisPort"
    $env:EIP_DATABASE_URL = "postgresql+asyncpg://eip_app:eip_app_dev@localhost:$pgPort/eip"
    $env:EIP_MIGRATION_DATABASE_URL = "postgresql+psycopg2://eip:eip_dev@localhost:$pgPort/eip"
    $env:EIP_REDIS_URL = "redis://localhost:$redisPort/0"
    Say "Database and Redis (PostgreSQL :$pgPort, Redis :$redisPort)..." Cyan
    & docker compose up -d --wait 2>&1 | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail "docker compose could not start PostgreSQL/Redis (see the lines above)." }

    Say "Database migrations..." Cyan
    $migOk = $false
    for ($i = 1; $i -le 10 -and -not $migOk; $i++) {
        Push-Location (Join-Path $Root "backend")
        & $Py -m alembic upgrade head 2>&1 | Out-File (Join-Path $LogDir "migrations.log") -Encoding utf8
        $migOk = ($LASTEXITCODE -eq 0)
        Pop-Location
        if (-not $migOk) { Start-Sleep -Seconds 3 }
    }
    if (-not $migOk) { Show-LogTail "migrations"; Fail "database migrations failed" }

    # 3. Web build (only when missing)
    if (-not (Test-Path (Join-Path $Root "frontend\.next\BUILD_ID"))) {
        Say "Building the web app (first run only, about a minute)..." Cyan
        Push-Location (Join-Path $Root "frontend")
        & $Npm run build 2>&1 | Out-File (Join-Path $LogDir "web-build.log") -Encoding utf8
        $buildOk = ($LASTEXITCODE -eq 0)
        Pop-Location
        if (-not $buildOk) { Show-LogTail "web-build"; Fail "web app build failed" }
    }

    # 4. Services
    Say "Starting services..." Cyan
    $backend = Join-Path $Root "backend"
    Start-Svc "demo-systems" $Py @("-m", "uvicorn", "demo_systems.app:app", "--host", "127.0.0.1", "--port", "8100", "--no-server-header") $backend
    Start-Svc "api" $Py @("-m", "uvicorn", "eip.main:app", "--host", "127.0.0.1", "--port", "8000", "--no-server-header") $backend
    Start-Svc "worker" $Py @("-m", "eip.worker") $backend
    Start-Svc "web" "node" @("node_modules/next/dist/bin/next", "start", "-p", "3000") (Join-Path $Root "frontend")

    if (-not (Wait-Http "http://127.0.0.1:8000/readyz" 90)) { Show-LogTail "api"; Fail "the API did not start" }
    if (-not (Wait-Http "http://localhost:3000/login" 90)) { Show-LogTail "web"; Fail "the web app did not start" }

    Say ""
    Say "=== The app is running ===" Green
    Say "  Web app:   http://localhost:3000   (first time: 'Create account'; after that: 'Sign in')" Green
    Say "  API docs:  http://127.0.0.1:8000/api/docs" Green
    Say "  Logs:      var\logs\" Green
    Say "Press Ctrl+C in this window to stop everything." Yellow
    if (-not $NoBrowser) { try { Start-Process "http://localhost:3000" } catch { } }

    # 5. Keep running; if a service crashes, show why and stop
    while ($true) {
        Start-Sleep -Seconds 2
        $dead = $Started | Where-Object { $_.Proc.HasExited } | Select-Object -First 1
        if ($dead) { Say "$($dead.Name) stopped unexpectedly:" Red; Show-LogTail $dead.Name; break }
    }
} catch {
    if ("$_" -ne "stopped") { Say "ERROR: $_" Red }
} finally {
    Stop-All
}
