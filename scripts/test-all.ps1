<#
.SYNOPSIS
  Complete test run of the platform with one command (Windows PowerShell 5.1+, or PowerShell 7 on any OS).

.DESCRIPTION
  1. Checks prerequisites (Python 3.12, Node, Docker, free ports).
  2. Creates .venv and installs the core package, the backend and the frontend dependencies.
  3. Static and unit checks: lint + code security scan (ruff), dependency vulnerability audits (pip-audit,
     npm audit), core unit tests with coverage (>= 85%), Project 2 reuse-guide examples, standalone example,
     frontend type check, frontend production build.
  4. Starts PostgreSQL + Redis (docker compose), applies migrations, starts the demo systems, API, worker and web app.
  5. API integration, conflict and security tests, the Playwright browser test, and the load test.
  6. Stops everything it started and prints a PASS/FAIL summary. Logs go to var\test-logs\.

  Run from the repository root:
      powershell -ExecutionPolicy Bypass -File scripts\test-all.ps1
  (The -ExecutionPolicy Bypass applies to this one run only; it changes no system setting.)

.PARAMETER SkipInfra
  Do not start/stop docker compose; use a PostgreSQL and Redis that are already running on 5432/6379.
.PARAMETER SkipPlaywrightInstall
  Do not install Playwright/Chromium (use when they are already available).
.PARAMETER SkipLoad
  Skip the load/performance test (it takes about 4 minutes).
.PARAMETER KeepRunning
  Leave the services running at the end (open http://localhost:3000 to look around).
#>
param(
    [switch]$SkipInfra,
    [switch]$SkipPlaywrightInstall,
    [switch]$SkipLoad,
    [switch]$KeepRunning
)

$ErrorActionPreference = "Continue"
$OnWindows = ($PSVersionTable.PSEdition -eq "Desktop") -or ($IsWindows -eq $true)
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$LogDir = Join-Path $Root "var\test-logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $Root "var\storage") | Out-Null

if ($OnWindows) {
    $Py = Join-Path $Root ".venv\Scripts\python.exe"
    $Npm = "npm.cmd"; $Npx = "npx.cmd"
} else {
    $Py = Join-Path $Root ".venv/bin/python"
    $Npm = "npm"; $Npx = "npx"
}
$env:PYTHONUTF8 = "1"
$env:EIP_STORAGE_ROOT = "../var/storage"
$env:EIP_SQLITE_SOURCE_ROOT = "../sample_data"

$Results = New-Object System.Collections.ArrayList
$Started = New-Object System.Collections.ArrayList
$InfraStarted = $false
$InfraWasRunning = $false

function Write-Title([string]$text) { Write-Host ""; Write-Host "=== $text ===" -ForegroundColor Cyan }

function Add-Result([string]$name, [bool]$ok, [string]$note = "") {
    $r = "FAIL"; if ($ok) { $r = "PASS" }
    [void]$Results.Add([pscustomobject]@{ Step = $name; Result = $r; Note = $note })
    if ($ok) { Write-Host "PASS  $name" -ForegroundColor Green } else { Write-Host "FAIL  $name $note" -ForegroundColor Red }
}

function Add-Skip([string]$name, [string]$why) {
    [void]$Results.Add([pscustomobject]@{ Step = $name; Result = "SKIP"; Note = $why })
    Write-Host "SKIP  $name ($why)" -ForegroundColor Yellow
}

# Runs a native command, shows its output, returns $true when the exit code is 0.
function Invoke-Native([string]$exe, [string[]]$arguments, [string]$dir = $Root) {
    Push-Location $dir
    try {
        & $exe @arguments | Out-Host
        return ($LASTEXITCODE -eq 0)
    } catch {
        Write-Host "  could not run ${exe}: $_" -ForegroundColor Red
        return $false
    } finally {
        Pop-Location
    }
}

function Test-Port([int]$port) {
    $c = New-Object System.Net.Sockets.TcpClient
    try { $c.Connect("127.0.0.1", $port); return $true } catch { return $false } finally { $c.Close() }
}

function Wait-Http([string]$url, [int]$seconds) {
    $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) {
        try {
            $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3
            if ($r.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Start-Service2([string]$name, [string]$exe, [string[]]$arguments, [string]$dir) {
    $out = Join-Path $LogDir "$name.log"
    $err = Join-Path $LogDir "$name.err.log"
    $p = @{ FilePath = $exe; ArgumentList = $arguments; WorkingDirectory = $dir; PassThru = $true
            RedirectStandardOutput = $out; RedirectStandardError = $err }
    if ($OnWindows) { $p.WindowStyle = "Hidden" }
    $proc = Start-Process @p
    [void]$Started.Add([pscustomobject]@{ Name = $name; Proc = $proc })
    Write-Host "  started $name (pid $($proc.Id)), log: var\test-logs\$name.log"
    return $proc
}

# Best effort: names the program listening on a port (Windows only; elsewhere returns "unknown").
function Get-PortOwner([int]$port) {
    try {
        $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop | Select-Object -First 1
        $proc = Get-Process -Id $conn.OwningProcess -ErrorAction Stop
        $name = "$($proc.ProcessName) (pid $($proc.Id))"
        if ($proc.ProcessName -match "docker|wslrelay|vpnkit") {
            $c = @(& docker ps --filter "publish=$port" --format "{{.Names}} [{{.Image}}]" 2>$null)
            if ($c.Count -gt 0) { $name += " - Docker container: $($c -join ', ')" }
        }
        return $name
    } catch { return "unknown program" }
}

function Select-FreePort([int[]]$candidates, [string]$what) {
    foreach ($p in $candidates) {
        if (-not (Test-Port $p)) {
            if ($p -ne $candidates[0]) { Write-Host "  $what will use port $p instead of $($candidates[0])" -ForegroundColor Yellow }
            return $p
        }
        Write-Host "  port $p is used by: $(Get-PortOwner $p)" -ForegroundColor Yellow
    }
    return 0
}

function Show-LogTail([string]$name) {
    foreach ($f in @("$name.log", "$name.err.log")) {
        $path = Join-Path $LogDir $f
        if (Test-Path $path) {
            Write-Host "  --- last lines of var\test-logs\$f ---" -ForegroundColor DarkGray
            Get-Content $path -Tail 15 | ForEach-Object { Write-Host "  $_" -ForegroundColor DarkGray }
        }
    }
}

function Stop-Everything {
    if ($KeepRunning) {
        Write-Host ""
        Write-Host "Services left running (-KeepRunning). Web: http://localhost:3000  API docs: http://127.0.0.1:8000/api/docs" -ForegroundColor Yellow
        Write-Host "To stop them later, close this window or run: Stop-Process -Id $(($Started | ForEach-Object { $_.Proc.Id }) -join ',')"
        return
    }
    Write-Title "Stopping services"
    foreach ($s in $Started) {
        if (-not $s.Proc.HasExited) {
            if ($OnWindows) { & taskkill.exe /PID $s.Proc.Id /T /F | Out-Null }
            else { Stop-Process -Id $s.Proc.Id -Force -ErrorAction SilentlyContinue }
            Write-Host "  stopped $($s.Name)"
        }
    }
    if ($InfraStarted) {
        Invoke-Native "docker" @("compose", "stop") | Out-Null
        Write-Host "  stopped PostgreSQL and Redis containers (data kept; 'docker compose down -v' wipes it)"
    }
}

function Show-Summary {
    Write-Title "SUMMARY"
    foreach ($r in $Results) {
        $color = "Green"; if ($r.Result -eq "FAIL") { $color = "Red" } elseif ($r.Result -eq "SKIP") { $color = "Yellow" }
        $line = "{0,-5} {1}" -f $r.Result, $r.Step
        if ($r.Result -ne "PASS" -and $r.Note) { $line += "  $($r.Note)" }
        Write-Host $line -ForegroundColor $color
    }
    Write-Host ""
    $failed = @($Results | Where-Object { $_.Result -eq "FAIL" }).Count
    if ($failed -eq 0) {
        Write-Host "ALL CHECKS PASSED" -ForegroundColor Green
    } else {
        Write-Host "$failed CHECK(S) FAILED - logs are in var\test-logs\" -ForegroundColor Red
    }
    return $failed
}

try {
    # ---------------------------------------------------------------- 1. prerequisites
    Write-Title "1. Prerequisites"
    $pyCmd = $null
    if ($OnWindows) {
        try { & py -3.12 --version | Out-Host; if ($LASTEXITCODE -eq 0) { $pyCmd = @("py", "-3.12") } } catch { }
    } else {
        if (Get-Command python3.12 -ErrorAction SilentlyContinue) { $pyCmd = @("python3.12") }
    }
    if (-not $pyCmd -and -not (Test-Path $Py)) {
        Add-Result "Python 3.12 found" $false "(install Python 3.12 from python.org, tick 'Add to PATH')"
        throw "missing prerequisite"
    }
    Add-Result "Python 3.12 found" $true
    $nodeOk = Invoke-Native "node" @("--version")
    Add-Result "Node.js found" $nodeOk
    if (-not $nodeOk) { throw "missing prerequisite" }
    if (-not $SkipInfra) {
        $dockerOk = Invoke-Native "docker" @("info", "--format", "Docker server {{.ServerVersion}}")
        Add-Result "Docker running" $dockerOk "(start Docker Desktop and wait until it says 'running')"
        if (-not $dockerOk) { throw "missing prerequisite" }
    }
    $busy = @()
    $ports = @(8000, 8100, 3000)
    foreach ($port in $ports) { if (Test-Port $port) { $busy += $port } }
    foreach ($port in $busy) { Write-Host "  port $port is used by: $(Get-PortOwner $port)" -ForegroundColor Yellow }
    Add-Result "Ports free ($($ports -join ', '))" ($busy.Count -eq 0) "(in use: $($busy -join ', ') - close the terminals or programs still running the API, demo systems or web app, then rerun)"
    if ($busy.Count -gt 0) { throw "ports in use" }

    if (-not $SkipInfra) {
        # Database and Redis: reuse this project's own running containers; if another program already holds
        # 5432/6379, run this project's containers on spare host ports instead of touching that program.
        $running = @()
        try { $running = @(& docker compose ps --status running --services 2>$null) } catch { }
        $InfraWasRunning = ($running -contains "postgres") -and ($running -contains "redis")
        if ($InfraWasRunning) {
            $pgPort = 5432; $redisPort = 6379
            try {
                $pg = (& docker compose port postgres 5432 2>$null | Select-Object -First 1)
                $rd = (& docker compose port redis 6379 2>$null | Select-Object -First 1)
                if ($pg) { $pgPort = [int]($pg.ToString().Split(":")[-1]) }
                if ($rd) { $redisPort = [int]($rd.ToString().Split(":")[-1]) }
            } catch { }
            Write-Host "  reusing this project's running PostgreSQL (:$pgPort) and Redis (:$redisPort) containers"
        } else {
            $pgPort = Select-FreePort @(5432, 55432, 55433) "PostgreSQL"
            $redisPort = Select-FreePort @(6379, 56379, 56380) "Redis"
        }
        $portsOk = ($pgPort -gt 0) -and ($redisPort -gt 0)
        Add-Result "Database/Redis ports (PostgreSQL :$pgPort, Redis :$redisPort)" $portsOk "(no free port found; see the lines above for which programs hold them)"
        if (-not $portsOk) { throw "no free database ports" }
        $env:EIP_PG_PORT = "$pgPort"
        $env:EIP_REDIS_PORT = "$redisPort"
        $env:EIP_DATABASE_URL = "postgresql+asyncpg://eip_app:eip_app_dev@localhost:$pgPort/eip"
        $env:EIP_MIGRATION_DATABASE_URL = "postgresql+psycopg2://eip:eip_dev@localhost:$pgPort/eip"
        $env:EIP_REDIS_URL = "redis://localhost:$redisPort/0"
    }

    # ---------------------------------------------------------------- 2. install
    Write-Title "2. Install dependencies"
    if (-not (Test-Path $Py)) {
        $venvOk = Invoke-Native $pyCmd[0] (@($pyCmd | Select-Object -Skip 1) + @("-m", "venv", ".venv"))
        if (-not $venvOk) { Add-Result "Create .venv" $false; throw "venv failed" }
    }
    $pipOk = (Invoke-Native $Py @("-m", "pip", "install", "-q", "-U", "pip")) -and
             (Invoke-Native $Py @("-m", "pip", "install", "-q", "-e", "packages/integration_core[jsonschema,test]",
                                  "-e", "backend[test]", "pytest-cov", "ruff", "pip-audit"))
    Add-Result "Python packages installed" $pipOk
    if (-not $pipOk) { throw "pip install failed" }
    $npmOk = Invoke-Native $Npm @("install", "--no-audit", "--no-fund") (Join-Path $Root "frontend")
    Add-Result "Frontend packages installed" $npmOk
    if (-not $npmOk) { throw "npm install failed" }
    if (-not $SkipPlaywrightInstall) {
        $pwOk = (Invoke-Native $Npm @("install", "--no-save", "--no-audit", "--no-fund", "playwright") (Join-Path $Root "frontend")) -and
                (Invoke-Native $Npx @("playwright", "install", "chromium") (Join-Path $Root "frontend"))
        Add-Result "Playwright + Chromium installed" $pwOk
    }

    # ---------------------------------------------------------------- 3. checks without services
    Write-Title "3. Lint and security scan of the code (ruff, including bandit security rules)"
    Add-Result "Lint + code security scan" (Invoke-Native $Py @("-m", "ruff", "check", "."))

    Write-Title "3. Known-vulnerability scan of dependencies"
    Add-Result "Python dependency audit" (Invoke-Native $Py @("-m", "pip_audit", "--skip-editable"))
    Add-Result "Frontend dependency audit" (Invoke-Native $Npm @("audit", "--omit=dev") (Join-Path $Root "frontend"))

    Write-Title "3a. Core unit tests + coverage (integration-core)"
    Add-Result "Core unit tests" (Invoke-Native $Py @("-m", "pytest", "packages/integration_core/tests", "-q",
        "--cov=integration_core", "--cov-report=term", "--cov-report=html", "--cov-fail-under=85")) "(coverage report: htmlcov\index.html; must be >= 85%)"

    Write-Title "3b. Project 2 reuse-guide examples"
    Add-Result "Reuse guide examples" (Invoke-Native $Py @("scripts/check_reuse_guide.py"))

    Write-Title "3c. Standalone core example"
    Add-Result "Standalone example" (Invoke-Native $Py @("packages/integration_core/examples/standalone_pipeline.py"))

    Write-Title "3d. Frontend type check"
    Add-Result "Frontend type check" (Invoke-Native $Npx @("tsc", "--noEmit", "-p", ".") (Join-Path $Root "frontend"))

    Write-Title "3e. Frontend production build"
    $buildOk = Invoke-Native $Npm @("run", "build") (Join-Path $Root "frontend")
    Add-Result "Frontend build" $buildOk

    # ---------------------------------------------------------------- 4. start the stack
    Write-Title "4. Start database, Redis and the application"
    if (-not $SkipInfra) {
        $InfraStarted = -not $InfraWasRunning   # only stop the containers at the end if this run started them
        $infraOk = Invoke-Native "docker" @("compose", "up", "-d", "--wait")
        Add-Result "PostgreSQL + Redis started" $infraOk
        if (-not $infraOk) { throw "docker compose failed" }
    }
    $migOk = $false
    for ($i = 1; $i -le 10 -and -not $migOk; $i++) {
        $migOk = Invoke-Native $Py @("-m", "alembic", "upgrade", "head") (Join-Path $Root "backend")
        if (-not $migOk) { Write-Host "  database not ready yet, retrying in 3 s ($i/10)"; Start-Sleep -Seconds 3 }
    }
    Add-Result "Database migrations" $migOk
    if (-not $migOk) { throw "migrations failed" }

    $backend = Join-Path $Root "backend"
    Start-Service2 "demo-systems" $Py @("-m", "uvicorn", "demo_systems.app:app", "--host", "127.0.0.1", "--port", "8100", "--no-server-header") $backend | Out-Null
    Start-Service2 "api" $Py @("-m", "uvicorn", "eip.main:app", "--host", "127.0.0.1", "--port", "8000", "--no-server-header") $backend | Out-Null
    Start-Service2 "worker" $Py @("-m", "eip.worker") $backend | Out-Null
    $demoUp = $false
    for ($i = 0; $i -lt 60 -and -not $demoUp; $i++) { $demoUp = Test-Port 8100; if (-not $demoUp) { Start-Sleep -Seconds 1 } }
    Add-Result "Demo systems up (:8100)" $demoUp
    if (-not $demoUp) { Show-LogTail "demo-systems" }
    $apiUp = Wait-Http "http://127.0.0.1:8000/readyz" 90
    Add-Result "API ready (:8000)" $apiUp
    if (-not $apiUp) { Show-LogTail "api"; throw "API did not start" }
    Start-Sleep -Seconds 2
    $workerAlive = -not ($Started | Where-Object { $_.Name -eq "worker" }).Proc.HasExited
    Add-Result "Worker running" $workerAlive
    if (-not $workerAlive) { Show-LogTail "worker"; throw "worker exited" }

    # ---------------------------------------------------------------- 5. tests against the stack
    Write-Title "5a. API integration, conflict and security tests"
    Add-Result "API integration tests" (Invoke-Native $Py @("-m", "pytest", "backend/tests", "-v"))

    Write-Title "5b. Browser (UI) test"
    if (-not $buildOk) {
        Add-Skip "Browser UI test" "frontend build failed"
    } else {
        # Relative path on purpose: Windows PowerShell 5.1 does not quote Start-Process arguments, and the
        # repository path may contain spaces. Every argument passed to Start-Process below is space-free.
        Start-Service2 "web" "node" @("node_modules/next/dist/bin/next", "start", "-p", "3000") (Join-Path $Root "frontend") | Out-Null
        $webUp = Wait-Http "http://localhost:3000/login" 90
        Add-Result "Web app up (:3000)" $webUp
        if ($webUp) {
            # The API security tests end by exhausting the per-address sign-up/login limit (60 s window).
            Write-Host "  waiting 65 s for the API rate-limit window to reset..."
            Start-Sleep -Seconds 65
            Add-Result "Browser UI test" (Invoke-Native "node" @("frontend/tests/ui-smoke.cjs"))
        } else {
            Show-LogTail "web"
        }
    }

    Write-Title "6. Load and performance test"
    if ($SkipLoad) {
        Add-Skip "Load test" "-SkipLoad"
    } else {
        Add-Result "Load test" (Invoke-Native $Py @("backend/tests/load/run_load_test.py")) "(report: var\test-logs\load-report.md)"
    }
} catch {
    Write-Host ""
    Write-Host "Stopped early: $_" -ForegroundColor Red
} finally {
    Stop-Everything
    $failed = Show-Summary
}
if ($failed -gt 0) { exit 1 } else { exit 0 }
