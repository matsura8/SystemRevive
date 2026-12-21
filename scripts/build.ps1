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
    [switch]$CleanCache
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot

if ($CleanCache) { docker volume rm systemrevive-build 2>$null | Out-Null }

docker build -t systemrevive-build -f "$repo\build\Containerfile" "$repo\build"
if ($LASTEXITCODE) { throw 'building the build container failed' }

# The chroot is built in a Docker volume: Windows drives can't hold device
# nodes or Linux permissions.
docker run --rm --privileged `
    -v "${repo}:/src" -v systemrevive-build:/build `
    systemrevive-build $Edition
if ($LASTEXITCODE) { throw "ISO build failed (see .\out\*.build.log)" }
