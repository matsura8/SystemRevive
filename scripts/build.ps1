<#
.SYNOPSIS
  Build the SystemRevive ISO with Docker (Linux engine). Output goes to .\out\
.EXAMPLE
  .\scripts\build.ps1
  .\scripts\build.ps1 -Edition libre
#>
param(
    [ValidateSet('standard', 'lite', 'libre')]
    [string]$Edition = 'standard',
    [switch]$CleanCache,
    [switch]$NoAI
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot

if ($CleanCache) { docker volume rm systemrevive-build 2>$null | Out-Null }

docker build -t systemrevive-build -f "$repo\build\Containerfile" "$repo\build"
if ($LASTEXITCODE) { throw 'building the build container failed' }

$ai = @()
if (-not $NoAI) {
    docker build -t systemrevive-llama -f "$repo\build\llama.Containerfile" "$repo\build"
    if ($LASTEXITCODE) { throw 'building llama.cpp failed' }
    # Downloads only what this edition needs and checks it against model/manifest.json.
    docker run --rm --entrypoint python3 -v "${repo}:/src:ro" -v systemrevive-models:/models `
        systemrevive-build -I /src/model/fetch.py --edition $Edition /models
    if ($LASTEXITCODE) { throw 'fetching the AI models failed' }
    docker run --rm -v systemrevive-llama:/llama systemrevive-llama cp -a /opt/llama/. /llama/
    if ($LASTEXITCODE) { throw 'copying llama.cpp failed' }
    $ai = '-v', 'systemrevive-llama:/llama:ro', '-v', 'systemrevive-models:/models:ro'
}

# The chroot is built in a Docker volume: Windows drives can't hold device
# nodes or Linux permissions.
docker run --rm --privileged `
    -v "${repo}:/src" -v systemrevive-build:/build @ai `
    systemrevive-build $Edition
if ($LASTEXITCODE) { throw "ISO build failed (see .\out\*.build.log)" }
