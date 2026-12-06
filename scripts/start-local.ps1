<#
Starts the whole local stack: analytics PostgreSQL (Docker), the Unity Catalog stack when initialised (Docker),
the API and the Control Plane (production build).

    .\scripts\start-local.ps1                         # API :8000, UI :3000 -> open http://127.0.0.1:3000
    .\scripts\start-local.ps1 -ApiPort 8010 -UiPort 3010   # side by side with another instance

Prerequisites (once): .venv with `pip install -e ".[dev]"`, `npm install` in apps/control-plane, the git-ignored
`.env` and `infra/analytics-db/.env` (docs/analytics/VERIFICATION.md §1.1) and a bootstrapped `datalab_analytics`.
API and UI run in their own windows; close them to stop. The DB keeps running: stop it with
`docker compose -f infra/analytics-db/docker-compose.yml stop` (never `down -v`: that deletes the volume).
#>
param([int]$ApiPort = 8000, [int]$UiPort = 3000, [switch]$SkipBuild)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Push-Location $root
try {

docker compose -f infra/analytics-db/docker-compose.yml up -d --wait
if ($LASTEXITCODE -ne 0) { throw "analytics database did not start (is Docker running?)" }

# Unity Catalog source (optional): only if it was initialised (infra/unity-catalog/.env + .state from uc_admin.py).
# Starts UC, object storage, STS emulation, the token issuer and the isolated uc-runtime; the API holds no UC token.
if ((Test-Path infra/unity-catalog/.env) -and (Test-Path infra/unity-catalog/.state/conf/server.properties)) {
  docker compose -f infra/unity-catalog/docker-compose.yml --env-file infra/unity-catalog/.env up -d --wait
  if ($LASTEXITCODE -ne 0) { Write-Warning "Unity Catalog stack did not become healthy: uc_commerce will show unavailable" }
}

$ui = "http://127.0.0.1:$UiPort"
$env:DATALAB_CORS_ORIGINS = "$ui,http://localhost:$UiPort"
Start-Process -FilePath "$root\.venv\Scripts\python.exe" -WorkingDirectory $root `
  -ArgumentList '-m', 'uvicorn', 'datalab.api.app:app', '--host', '127.0.0.1', '--port', "$ApiPort"

Set-Location "$root\apps\control-plane"
$env:NEXT_PUBLIC_API_URL = "http://127.0.0.1:$ApiPort"  # baked into the bundle at build time
if ($SkipBuild) {
  $hits = Get-ChildItem .next\static -Recurse -Filter *.js -ErrorAction SilentlyContinue |
    Select-String -SimpleMatch $env:NEXT_PUBLIC_API_URL -List | Measure-Object
  if ($hits.Count -eq 0) {
    throw "the existing build does not target $env:NEXT_PUBLIC_API_URL; run without -SkipBuild"
  }
} else {
  npm run build
  if ($LASTEXITCODE -ne 0) { throw "Control Plane build failed" }
}
Start-Process -FilePath "npm.cmd" -ArgumentList 'run', 'start', '--', '-H', '127.0.0.1', '-p', "$UiPort"
Write-Host "Open $ui  (API http://127.0.0.1:$ApiPort)"

} finally { Pop-Location }
