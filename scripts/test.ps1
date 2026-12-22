<#
.SYNOPSIS
  Run SystemRevive tests in Docker.
.EXAMPLE
  .\scripts\test.ps1                 # unit tests + VM boot tests on the newest ISO
  .\scripts\test.ps1 -Unit           # unit tests only
  .\scripts\test.ps1 -Variant uefi-sb-2023
#>
param(
    [switch]$Unit,
    [string]$Variant,
    [string]$Iso,
    [int]$Jobs = 3    # VM tests to run side by side (2 CPUs and 3 GB of RAM each)
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot

docker build -t systemrevive-test -f "$repo\tests\vm\Containerfile" "$repo\tests\vm"
if ($LASTEXITCODE) { throw 'building the test container failed' }

docker run --rm -v "${repo}:/src" -w /src systemrevive-test python3 -m pytest -q tests/unit
if ($LASTEXITCODE) { throw 'unit tests failed' }
if ($Unit) { return }

# Docker Desktop (WSL 2) exposes /dev/kvm when nested virtualization works.
$kvm = @()
docker run --rm --device /dev/kvm systemrevive-test true 2>$null
if ($LASTEXITCODE -eq 0) { $kvm = @('--device', '/dev/kvm') }
else { Write-Warning 'No KVM in Docker: VM tests will use slow software emulation.' }

$envArgs = @()
if ($Iso) { $envArgs = @('-e', "REVIVE_ISO=/src/out/$(Split-Path -Leaf $Iso)") }
$select = @()
if ($Variant) { $select = @('-k', $Variant) }

docker run --rm @kvm @envArgs -v "${repo}:/src" -w /src systemrevive-test `
    python3 -m pytest -v -n $Jobs tests/vm @select
if ($LASTEXITCODE) { throw 'VM boot tests failed (serial logs in tests\vm\runs\)' }
