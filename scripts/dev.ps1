[CmdletBinding()]
param(
    [switch]$Setup,
    [switch]$Stop,
    [string]$OllamaUrl,
    [ValidateRange(1024, 65535)] [int]$DatabasePort = 15433
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"
$Compose = Join-Path $Root "deploy\compose.dev.yml"
$StatePath = Join-Path $Root ".aura-dev-processes.json"
$LogDirectory = Join-Path $Root ".aura-dev-logs"
$ComposeProject = "aura-dev-local"
$processes = @()
$startedDatabase = $false

function Save-State {
    @{ processes = $processes; started_database = $startedDatabase; project = $ComposeProject; database_port = $DatabasePort } |
        ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $StatePath
}

function Fail([string]$Message) { throw "AURA local startup: $Message" }

function Read-DotEnv([string]$Path) {
    $values = @{}
    if (Test-Path -LiteralPath $Path) {
        foreach ($line in Get-Content -LiteralPath $Path) {
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$' -and $Matches[1] -notmatch '^\s*#') {
                $values[$Matches[1]] = $Matches[2].Trim('"').Trim("'")
            }
        }
    }
    return $values
}

function Test-LocalPortFree([int]$Port, [string]$Purpose) {
    $listener = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($listener) { Fail "port $Port is already occupied (needed for $Purpose). No existing process was stopped." }
}

function Wait-Http([string]$Uri, [string]$Label, [int]$Seconds = 60) {
    $until = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $until) {
        try { Invoke-RestMethod -Uri $Uri -TimeoutSec 2 | Out-Null; return }
        catch { Start-Sleep -Milliseconds 500 }
    }
    Fail "$Label did not become healthy at $Uri. Check sanitized logs in .aura-dev-logs."
}

function Stop-ManagedProcess([int]$Id, [string]$ExpectedMarker) {
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$Id" -ErrorAction SilentlyContinue
    if (-not $proc) { return $true }
    $command = [string]$proc.CommandLine
    if ($command.IndexOf($ExpectedMarker, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
        # Start-Process may launch a runtime parent which owns the listening
        # child (notably Next.js). Stop only descendants of the validated PID.
        $all = @(Get-CimInstance Win32_Process)
        $tree = @($Id)
        $frontier = @($Id)
        while ($frontier.Count -gt 0) {
            $nextFrontier = @()
            foreach ($parentId in $frontier) {
                foreach ($child in $all | Where-Object { $_.ParentProcessId -eq $parentId }) {
                    $tree += [int]$child.ProcessId
                    $nextFrontier += [int]$child.ProcessId
                }
            }
            $frontier = $nextFrontier
        }
        foreach ($treeId in @($tree | Select-Object -Unique | Sort-Object -Descending)) {
            Stop-Process -Id $treeId -Force -ErrorAction SilentlyContinue
        }
        Write-Host "Stopped AURA-managed process tree rooted at $Id."
        return $true
    } else {
        Write-Warning "Process $Id no longer matches its AURA marker; leaving it untouched."
        return $false
    }
}

if ($Stop) {
    if (Test-Path -LiteralPath $StatePath) {
        $state = Get-Content -LiteralPath $StatePath -Raw | ConvertFrom-Json
        $processesStopped = $true
        foreach ($entry in @($state.processes)) {
            if (-not (Stop-ManagedProcess ([int]$entry.pid) ([string]$entry.marker))) { $processesStopped = $false }
        }
        if ($state.started_database -eq $true) {
            $containerId = docker ps -aq --filter "name=^/aura-dev-pgvector$"
            $container = if ($containerId) { docker inspect $containerId | ConvertFrom-Json } else { $null }
            if ($container -and $container[0].Config.Labels.'com.aura.managed-by' -eq "task32-development") {
                docker compose -p $ComposeProject -f $Compose stop postgres | Out-Null
                Write-Host "Stopped only the Task 32 disposable PostgreSQL container; its named volume was retained."
            }
        }
        if ($processesStopped) { Remove-Item -LiteralPath $StatePath -Force }
        else { Write-Warning "Launcher state retained because a process did not match its ownership marker." }
    } else { Write-Host "No AURA development processes are recorded; nothing was stopped." }
    exit 0
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Fail "Docker CLI is required for the isolated pgvector database and tool sandbox." }
docker info 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "Docker Desktop is not ready." }
$Python = Join-Path $Backend ".venv\Scripts\python.exe"
$Node = (Get-Command node -ErrorAction SilentlyContinue).Source
if (-not (Test-Path -LiteralPath $Python)) { Fail "backend virtual environment is missing. Create backend\.venv and install requirements.txt plus requirements-execution.txt." }
if (-not $Node) { Fail "Node.js is not on PATH." }
if (-not (Test-Path -LiteralPath (Join-Path $Frontend "node_modules\next\dist\bin\next"))) { Fail "frontend dependencies are missing. Run npm ci in frontend." }
Push-Location $Backend
try {
    & $Python -c "import fastapi, sqlalchemy, langgraph, playwright, reportlab, docx"
    if ($LASTEXITCODE -ne 0) { Fail "backend execution dependencies are incomplete. Install requirements.txt and requirements-execution.txt in backend\.venv." }
} finally { Pop-Location }

$envPath = Join-Path $Backend ".env"
if (-not (Test-Path -LiteralPath $envPath)) {
    if (-not $Setup) { Fail "backend/.env is missing. Run scripts/dev.ps1 -Setup once to create a local-only configuration." }
    $envFile = Join-Path $Backend ".env.example"
    $jwtBytes = New-Object byte[] 48
    $fernetBytes = New-Object byte[] 32
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $random.GetBytes($jwtBytes); $random.GetBytes($fernetBytes) } finally { $random.Dispose() }
    $secret = [Convert]::ToBase64String($jwtBytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
    $fernet = [Convert]::ToBase64String($fernetBytes).Replace('+', '-').Replace('/', '_')
    $content = (Get-Content -LiteralPath $envFile -Raw).Replace('postgresql+psycopg://your_database_user:your_database_password@127.0.0.1:5432/aura_db', 'postgresql+psycopg://aura_dev:aura_dev_local_only@127.0.0.1:15433/aura_dev')
    $content = $content.Replace('JWT_SECRET_KEY=replace-with-a-unique-random-secret', "JWT_SECRET_KEY=$secret")
    $content = $content.Replace('INTEGRATION_TOKEN_KEY=', "INTEGRATION_TOKEN_KEY=$fernet")
    Add-Content -LiteralPath $envPath -Value $content -NoNewline
    Write-Host "Created backend/.env with generated local secrets and a loopback-only disposable database URL."
}
$config = Read-DotEnv $envPath

$composeContainerId = docker ps -aq --filter "name=^/aura-dev-pgvector$"
$composeContainer = if ($composeContainerId) { docker inspect $composeContainerId | ConvertFrom-Json } else { $null }
if (-not $composeContainer) {
    $occupied = Get-NetTCPConnection -State Listen -LocalPort $DatabasePort -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($occupied) { Fail "port $DatabasePort is occupied by a container or process not owned by this launcher. It was left untouched." }
    $env:AURA_DEV_DB_PORT = "$DatabasePort"
    docker compose -p $ComposeProject -f $Compose up -d postgres
    if ($LASTEXITCODE -ne 0) { Fail "could not start the dedicated pgvector container." }
    $startedDatabase = $true
    Save-State
} elseif ($composeContainer[0].Config.Labels.'com.aura.managed-by' -ne "task32-development") {
    Fail "container aura-dev-pgvector exists without the Task 32 ownership label; it was left untouched."
} else {
    # Ownership is proven by the immutable Compose label. Preserve that fact
    # across launcher retries so -Stop can safely stop only this container.
    $startedDatabase = $true
    if ($composeContainer[0].State.Status -ne "running") {
        $occupied = Get-NetTCPConnection -State Listen -LocalPort $DatabasePort -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($occupied) { Fail "port $DatabasePort is occupied by another process; the stopped AURA database was left untouched." }
        $env:AURA_DEV_DB_PORT = "$DatabasePort"
        docker compose -p $ComposeProject -f $Compose up -d postgres
        if ($LASTEXITCODE -ne 0) { Fail "could not restart the owned pgvector container." }
    }
}

$identity = $null
for ($attempt = 0; $attempt -lt 60; $attempt++) {
    try {
        $identity = docker exec aura-dev-pgvector psql -U aura_dev -d aura_dev -Atc "select current_database() || '|' || current_user || '|' || current_setting('port')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $identity.Trim() -eq "aura_dev|aura_dev|5432") { break }
        $identity = $null
    } catch { $identity = $null }
    Start-Sleep -Seconds 1
}
if (-not $identity) { Fail "disposable pgvector did not pass authenticated SQL identity readiness." }

foreach ($portCheck in @(@{ port = 8000; purpose = "FastAPI" }, @{ port = 8091; purpose = "worker health" }, @{ port = 3000; purpose = "Next.js" })) {
    Test-LocalPortFree ([int]$portCheck.port) ([string]$portCheck.purpose)
}
if (-not (Test-Path -LiteralPath $LogDirectory)) { New-Item -ItemType Directory -Path $LogDirectory | Out-Null }
$env:AURA_DEV_DB_PORT = "$DatabasePort"
$env:DATABASE_URL = "postgresql+psycopg://aura_dev:aura_dev_local_only@127.0.0.1:$DatabasePort/aura_dev"
if (-not $config.AI_PROVIDER) { $env:AI_PROVIDER = "ollama" } else { $env:AI_PROVIDER = $config.AI_PROVIDER }
if ($OllamaUrl) { $env:OLLAMA_URL = $OllamaUrl }
elseif ($env:AURA_DEV_OLLAMA_URL) { $env:OLLAMA_URL = $env:AURA_DEV_OLLAMA_URL }
elseif (-not $config.OLLAMA_URL) { $env:OLLAMA_URL = "http://127.0.0.1:11434" }
else { $env:OLLAMA_URL = $config.OLLAMA_URL }
if (-not $config.OLLAMA_MODEL) { $env:OLLAMA_MODEL = "qwen2.5:1.5b" } else { $env:OLLAMA_MODEL = $config.OLLAMA_MODEL }
$env:AURA_TOOL_WORKSPACE_DB = Join-Path $Root ".aura-dev-workspace.sqlite3"
$env:AURA_TOOL_ENDPOINTS = "{}"
$env:AURA_GOOGLE_WRITES_ENABLED = "false"
$env:AI_PROVIDER = "ollama"
$env:NEXT_TELEMETRY_DISABLED = "1"
$env:AURA_TOOL_SANDBOX_IMAGE = ""
$sandboxImage = $config.AURA_TOOL_SANDBOX_IMAGE
if ($sandboxImage -and $sandboxImage -match '^sha256:[a-f0-9]{64}$') {
    docker image inspect $sandboxImage 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { $env:AURA_TOOL_SANDBOX_IMAGE = $sandboxImage }
    else { Write-Warning "Configured sandbox image is not present locally; sandbox execution remains unavailable and fails closed." }
} else { Write-Warning "No pinned sandbox image is configured; sandbox execution remains unavailable and fails closed." }

$ollamaUri = $null
try { $ollamaUri = [uri]$env:OLLAMA_URL } catch { Fail "OLLAMA_URL is invalid; configure an HTTP loopback Ollama endpoint in backend/.env." }
if ($ollamaUri.Host -notin @("127.0.0.1", "localhost", "::1")) { Fail "local development requires a loopback Ollama endpoint; remote providers are disabled by this launcher." }
$ollamaTags = $null
try { $ollamaTags = Invoke-RestMethod -Uri "$($env:OLLAMA_URL.TrimEnd('/'))/api/tags" -TimeoutSec 3 } catch { }
if (-not $ollamaTags -and $ollamaUri.Port -eq 11434 -and (Get-Command ollama -ErrorAction SilentlyContinue)) {
    $ollamaExe = (Get-Command ollama).Source
    $ollamaProcess = Start-Process -FilePath $ollamaExe -ArgumentList "serve" -WorkingDirectory $Root -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $LogDirectory "ollama.log") -RedirectStandardError (Join-Path $LogDirectory "ollama-error.log")
    $processes += @{ pid = $ollamaProcess.Id; marker = "ollama serve" }
    Save-State
    try { $ollamaTags = Invoke-RestMethod -Uri "$($env:OLLAMA_URL.TrimEnd('/'))/api/tags" -TimeoutSec 10 } catch { }
}
if (-not $ollamaTags) { Write-Warning "Ollama is unavailable at the configured loopback endpoint; deterministic fallback remains available. No model was downloaded." }

Push-Location $Backend
try {
    & $Python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { Fail "local Alembic upgrade failed; API and worker were not started." }
} finally { Pop-Location }

$apiArgs = "-m uvicorn app.main:app --host 127.0.0.1 --port 8000"
$api = Start-Process -FilePath $Python -ArgumentList $apiArgs -WorkingDirectory $Backend -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $LogDirectory "api.log") -RedirectStandardError (Join-Path $LogDirectory "api-error.log")
$processes += @{ pid = $api.Id; marker = "uvicorn app.main:app" }
Save-State
Wait-Http "http://127.0.0.1:8000/readyz" "FastAPI" 60

$env:AURA_WORKER_HEALTH_PORT = "8091"
$workerArgs = "-m app.agents.execution.worker"
$worker = Start-Process -FilePath $Python -ArgumentList $workerArgs -WorkingDirectory $Backend -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $LogDirectory "worker.log") -RedirectStandardError (Join-Path $LogDirectory "worker-error.log")
$processes += @{ pid = $worker.Id; marker = "app.agents.execution.worker" }
Save-State
Wait-Http "http://127.0.0.1:8091/readyz" "execution worker" 30

$env:AURA_API_SERVER_URL = "http://127.0.0.1:8000"
$nextScript = Join-Path $Frontend "node_modules\next\dist\bin\next"
$frontendArgs = "`"$nextScript`" dev --hostname 127.0.0.1 --port 3000"
$frontendProcess = Start-Process -FilePath $Node -ArgumentList $frontendArgs -WorkingDirectory $Frontend -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $LogDirectory "frontend.log") -RedirectStandardError (Join-Path $LogDirectory "frontend-error.log")
$processes += @{ pid = $frontendProcess.Id; marker = "node_modules\next\dist\bin\next" }
Save-State
Wait-Http "http://127.0.0.1:3000/login" "Next.js frontend" 90

$modelAvailable = $false
if ($ollamaTags) { $modelAvailable = @($ollamaTags.models | Where-Object { $_.name -eq $env:OLLAMA_MODEL }).Count -gt 0 }
if (-not $modelAvailable) { Write-Warning "Ollama/model unavailable. AURA will use its configured deterministic fallback; no model was downloaded." }
Save-State
Write-Host "AURA development services are ready: http://127.0.0.1:3000/planner/execution (API :8000, worker health :8091, disposable PostgreSQL :$DatabasePort)."
Write-Host "Ollama: $($env:OLLAMA_URL); Google writes are disabled. Logs: .aura-dev-logs. Safe stop: .\scripts\dev.ps1 -Stop"
