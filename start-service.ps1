# Start bmad-studio on 127.0.0.1:5024 (loopback only; external access goes through the reverse proxy).
# Settings are read from .env in this folder by bmad_studio.core.settings (see .env.example).
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if ($userPath) { $env:Path = $userPath + ';' + $env:Path }

# Build the web UI (served by FastAPI at /) when web/dist is missing or older than its sources:
# any file under web/src, or web/index.html, package.json, package-lock.json, vite.config.ts, tsconfig.json.
# A running service still needs a restart to serve a new build.
function Test-WebDistStale {
    param([string]$WebDir)
    $distIndex = Join-Path $WebDir 'dist/index.html'
    if (-not (Test-Path -LiteralPath $distIndex)) { return $true }
    $builtAt = (Get-Item -LiteralPath $distIndex).LastWriteTimeUtc
    $sources = @(Get-ChildItem -LiteralPath (Join-Path $WebDir 'src') -Recurse -File -ErrorAction SilentlyContinue)
    foreach ($name in 'index.html', 'package.json', 'package-lock.json', 'vite.config.ts', 'tsconfig.json') {
        $path = Join-Path $WebDir $name
        if (Test-Path -LiteralPath $path) { $sources += Get-Item -LiteralPath $path }
    }
    foreach ($file in $sources) {
        if ($file.LastWriteTimeUtc -gt $builtAt) { return $true }
    }
    return $false
}

if (Test-WebDistStale -WebDir (Join-Path $PSScriptRoot 'web')) {
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'web/node_modules'))) {
        & npm --prefix web ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    & npm --prefix web run build
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

# "python -m uvicorn" == "uvicorn": the uvicorn.exe shim in .venv is blocked by Windows Application Control here.
# --no-proxy-headers keeps request.client.host as the real TCP peer so bmad-studio's BMAD_STUDIO_TRUSTED_PROXIES handles X-Forwarded-*.
& uv run python -m uvicorn bmad_studio.api.app:app --host 127.0.0.1 --port 5024 --workers 1 --no-proxy-headers
exit $LASTEXITCODE
