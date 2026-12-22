#Requires -Version 7
#Requires -RunAsAdministrator
<#
.SYNOPSIS
  Boot the SystemRevive ISO in throwaway Hyper-V VMs and check that it starts
  and leaves internal disks alone.
.DESCRIPTION
  Creates VMs named SRTest-*, runs them side by side, and removes them again.
  Only VMs this script created (matching name and notes) are ever touched.
  Needs about 16 GB of free RAM. Results go to out\hyperv\<variant>\.
.EXAMPLE
  .\tests\hyperv\Test-HyperV.ps1
  .\tests\hyperv\Test-HyperV.ps1 -Variant gen2-sb-stick -Keep
#>
param(
    [string]$Iso,
    [string[]]$Variant,
    [int]$TimeoutSec = 180,
    [switch]$Keep          # leave the VMs in place for manual poking
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$work = Join-Path $repo 'out\hyperv'
$note = 'SystemRevive throwaway test VM'
if (-not $Iso) {
    $Iso = (Get-ChildItem "$repo\out\*.iso" | Sort-Object LastWriteTime | Select-Object -Last 1).FullName
}
if (-not $Iso) { throw 'no ISO found: build one first' }

# (Re)build the disk images when the ISO or the recipe is newer.
$stick = Get-Item "$work\stick.vhdx" -ErrorAction SilentlyContinue
$inputs = Get-Item $Iso, "$PSScriptRoot\make-disks.sh"
if (-not $stick -or ($inputs | Where-Object LastWriteTime -gt $stick.LastWriteTime)) {
    Write-Host 'building disk images'
    New-Item -ItemType Directory -Force $work | Out-Null
    $isoRel = [IO.Path]::GetRelativePath($repo, (Resolve-Path $Iso)) -replace '\\', '/'
    docker run --rm --privileged -v "${repo}:/src" debian:trixie `
        bash /src/tests/hyperv/make-disks.sh "/src/$isoRel" /src/out/hyperv 2>&1 | Select-Object -Last 2
    if ($LASTEXITCODE) { throw 'building the disk images failed' }
}

# Template: which Microsoft keys the VM's firmware trusts.
$all = @(
    @{ Name = 'gen1-dvd';      Gen = 1; Media = 'dvd';   Fw = 'bios'; Sb = 'n/a' }
    @{ Name = 'gen1-stick';    Gen = 1; Media = 'stick'; Fw = 'bios'; Sb = 'n/a' }
    @{ Name = 'gen2-dvd';      Gen = 2; Media = 'dvd';   Fw = 'uefi'; Sb = 'off' }
    @{ Name = 'gen2-stick';    Gen = 2; Media = 'stick'; Fw = 'uefi'; Sb = 'off' }
    @{ Name = 'gen2-sb-dvd';   Gen = 2; Media = 'dvd';   Fw = 'uefi'; Sb = 'on'; Template = 'MicrosoftUEFICertificateAuthority' }
    @{ Name = 'gen2-sb-stick'; Gen = 2; Media = 'stick'; Fw = 'uefi'; Sb = 'on'; Template = 'MicrosoftUEFICertificateAuthority' }
    # Trusts only Windows, like a Secured-core PC: must refuse the stick.
    @{ Name = 'gen2-sb-windows-only'; Gen = 2; Media = 'stick'; Fw = 'uefi'; Sb = 'on'; Template = 'MicrosoftWindows'; Refuse = $true }
)
$variants = if ($Variant) { $all | Where-Object { $_.Name -in $Variant } } else { $all }
if (-not $variants) { throw "no such variant; choose from: $($all.Name -join ', ')" }

function Remove-TestVM([string]$Name) {
    $vm = Get-VM -Name $Name -ErrorAction SilentlyContinue
    if (-not $vm) { return }
    if ($vm.Notes -ne $note) { throw "VM '$Name' exists but was not made by this script" }
    if ($vm.State -ne 'Off') { Stop-VM $vm -TurnOff -Force }
    Remove-VM $vm -Force
}

function Get-VMObject([string]$Name) {
    Get-CimInstance -Namespace root\virtualization\v2 -ClassName Msvm_ComputerSystem -Filter "ElementName='$Name'"
}

function Save-Screenshot([string]$Name, [string]$Path) {
    $w = 1024; $h = 768
    $svc = Get-CimInstance -Namespace root\virtualization\v2 -ClassName Msvm_VirtualSystemManagementService
    $settings = Get-CimAssociatedInstance (Get-VMObject $Name) -ResultClassName Msvm_VirtualSystemSettingData |
        Where-Object VirtualSystemType -eq 'Microsoft:Hyper-V:System:Realized'
    $r = Invoke-CimMethod $svc -MethodName GetVirtualSystemThumbnailImage -Arguments @{
        TargetSystem = [ciminstance]$settings; WidthPixels = [uint16]$w; HeightPixels = [uint16]$h }
    if (-not $r.ImageData) { return }
    Add-Type -AssemblyName System.Drawing
    $bmp = [Drawing.Bitmap]::new($w, $h, [Drawing.Imaging.PixelFormat]::Format16bppRgb565)
    $data = $bmp.LockBits([Drawing.Rectangle]::new(0, 0, $w, $h), 'WriteOnly', $bmp.PixelFormat)
    [Runtime.InteropServices.Marshal]::Copy([byte[]]$r.ImageData, 0, $data.Scan0, $w * $h * 2)
    $bmp.UnlockBits($data)
    $bmp.Save($Path, [Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
}

# Types into the root shell on tty1; the answers come back over serial.
$probe = '{ echo PROBE-BEGIN; echo "[md]"; grep ^md /proc/mdstat; echo "[dm]"; ls /dev/mapper; ' +
    'echo "[swap]"; tail -n +2 /proc/swaps; echo "[mounts]"; findmnt -rno SOURCE,TARGET,OPTIONS | grep ^/dev; ' +
    'echo "[disks]"; lsblk -rno NAME,FSTYPE,LABEL; echo "[failed]"; systemctl --failed --plain --no-legend; echo "[shell]"; echo "$-"; ' +
    'echo "[lockdown]"; cat /sys/kernel/security/lockdown; echo "[virt]"; systemd-detect-virt; echo PROBE-END; } >/dev/ttyS0 2>&1'

$scanPlain = [Collections.Generic.Dictionary[string, int]]::new()
$scanShift = [Collections.Generic.Dictionary[string, int]]::new()
foreach ($row in @(
        @(0x02, '1234567890-=', '!@#$%^&*()_+'), @(0x10, 'qwertyuiop[]', 'QWERTYUIOP{}'),
        @(0x1E, "asdfghjkl;'``", 'ASDFGHJKL:"~'), @(0x2B, '\zxcvbnm,./', '|ZXCVBNM<>?'))) {
    for ($i = 0; $i -lt $row[1].Length; $i++) {
        $scanPlain[[string]$row[1][$i]] = $row[0] + $i
        $scanShift[[string]$row[2][$i]] = $row[0] + $i
    }
}
$scanPlain[' '] = 0x39; $scanPlain["`n"] = 0x1C

function Send-Keys([string]$Name, [string]$Text, [switch]$NoEnter) {
    # Msvm_Keyboard.TypeText garbles input for Linux guests, so send US-layout
    # set 1 scancodes (key down, then key up = code + 0x80).
    $kbd = Get-CimAssociatedInstance (Get-VMObject $Name) -ResultClassName Msvm_Keyboard
    if (-not $NoEnter) { $Text += "`n" }
    foreach ($c in $Text.ToCharArray()) {
        $shift = $scanShift.ContainsKey([string]$c)
        $code = if ($shift) { $scanShift[[string]$c] } else { $scanPlain[[string]$c] }
        if (-not $code) { throw "no scancode for '$c'" }
        $seq = if ($shift) { 0x2A, $code, ($code + 0x80), 0xAA } else { $code, ($code + 0x80) }
        Invoke-CimMethod $kbd -MethodName TypeScancodes -Arguments @{ Scancodes = [byte[]]$seq } | Out-Null
    }
}

$runs = @()
try {
    foreach ($v in $variants) {
        $vmName = "SRTest-$($v.Name)"
        $dir = Join-Path $work $v.Name
        Remove-TestVM $vmName
        if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
        New-Item -ItemType Directory $dir | Out-Null

        $mem = if ($v.Refuse) { 1GB } else { 2560MB }
        $vm = New-VM -Name $vmName -Generation $v.Gen -MemoryStartupBytes $mem -NoVHD -Path $dir
        Set-VM $vm -Notes $note -ProcessorCount 2 -StaticMemory -AutomaticCheckpointsEnabled $false `
            -CheckpointType Disabled -AutomaticStartAction Nothing -AutomaticStopAction TurnOff
        Get-VMNetworkAdapter $vm | Remove-VMNetworkAdapter
        Set-VMComPort $vm -Number 1 -Path "\\.\pipe\$vmName"

        $victim = "$dir\victim.vhdx"
        Copy-Item "$work\victim.vhdx" $victim
        if ($v.Media -eq 'stick') {
            New-VHD -Path "$dir\stick.vhdx" -ParentPath "$work\stick.vhdx" -Differencing | Out-Null
        }
        if ($v.Gen -eq 1) {
            if ($v.Media -eq 'stick') {
                Add-VMHardDiskDrive $vm -ControllerType IDE -ControllerNumber 0 -ControllerLocation 0 -Path "$dir\stick.vhdx"
                Get-VMDvdDrive $vm | Remove-VMDvdDrive
                Set-VMBios $vm -StartupOrder IDE, CD, LegacyNetworkAdapter, Floppy
            } else {
                Set-VMDvdDrive -VMName $vmName -Path $Iso
                Set-VMBios $vm -StartupOrder CD, IDE, LegacyNetworkAdapter, Floppy
            }
            Add-VMHardDiskDrive $vm -ControllerType IDE -ControllerNumber 0 -ControllerLocation 1 -Path $victim
        } else {
            # Internal disk first: the guest then usually sees it before the stick.
            Add-VMHardDiskDrive $vm -Path $victim
            if ($v.Media -eq 'stick') { $boot = Add-VMHardDiskDrive $vm -Path "$dir\stick.vhdx" -Passthru }
            else { $boot = Add-VMDvdDrive $vm -Path $Iso -Passthru }
            if ($v.Template) { Set-VMFirmware $vm -EnableSecureBoot On -SecureBootTemplate $v.Template -FirstBootDevice $boot }
            else { Set-VMFirmware $vm -EnableSecureBoot Off -FirstBootDevice $boot }
        }
        $runs += [pscustomobject]@{
            V = $v; VM = $vmName; Dir = $dir; Text = [Text.StringBuilder]::new(); Pipe = $null; Read = $null
            Buf = [byte[]]::new(65536); State = 'boot'; BootSec = $null; ProbeAt = $null; Tries = 0; Problems = @()
        }
    }

    $clock = [Diagnostics.Stopwatch]::StartNew()
    foreach ($r in $runs) { Start-VM $r.VM }
    Write-Host "started $($runs.Count) VMs"

    while ($clock.Elapsed.TotalSeconds -lt $TimeoutSec -and ($runs.State -ne 'done')) {
        foreach ($r in $runs | Where-Object State -ne 'done') {
            if (-not $r.Pipe) {
                $p = [IO.Pipes.NamedPipeClientStream]::new('.', $r.VM, 'InOut', 'Asynchronous')
                try { $p.Connect(200); $r.Pipe = $p } catch { $p.Dispose(); continue }
            }
            while ($true) {
                if (-not $r.Read) { $r.Read = $r.Pipe.ReadAsync($r.Buf, 0, $r.Buf.Length) }
                if (-not $r.Read.IsCompleted) { break }
                $n = if ($r.Read.IsFaulted) { 0 } else { $r.Read.Result }
                $r.Read = $null
                if ($n -eq 0) { break }
                [void]$r.Text.Append([Text.Encoding]::ASCII.GetString($r.Buf, 0, $n))
            }
            $t = $r.Text.ToString()
            $now = $clock.Elapsed.TotalSeconds
            if ($r.State -eq 'boot' -and $t -match 'REVIVE-DIAG: done[^\r\n]*[\r\n]') {
                $r.State = 'probe'; $r.BootSec = [int]$now; $r.ProbeAt = $now + 4
            }
            if ($r.State -eq 'probe' -and $t -match '(?s)PROBE-BEGIN.*PROBE-END') { $r.State = 'done' }
            elseif ($r.State -eq 'probe' -and $now -ge $r.ProbeAt -and $r.Tries -lt 3) {
                Save-Screenshot $r.VM "$($r.Dir)\screen.png"
                Send-Keys $r.VM 's' -NoEnter      # leave the result screen for the shell
                Start-Sleep -Seconds 2
                Send-Keys $r.VM ("`n" + $probe)
                $r.Tries++; $r.ProbeAt = $now + 15
            }
            # A refusal is silent on serial: give it a minute, then judge the screen.
            if ($r.V.Refuse -and $r.State -eq 'boot' -and $now -gt 60) { $r.State = 'done' }
        }
        Start-Sleep -Milliseconds 300
    }

    foreach ($r in $runs) {
        if ($r.V.Refuse) { Save-Screenshot $r.VM "$($r.Dir)\screen.png" }
        $r.Text.ToString() | Set-Content "$($r.Dir)\serial.log" -NoNewline
        if ($r.Pipe) { $r.Pipe.Dispose() }
    }
    if (-not $Keep) {
        # Clean guest shutdown first (it must not write to disks either).
        $runs | ForEach-Object -Parallel {
            if (-not $_.V.Refuse) { Stop-VM $_.VM -Force -ErrorAction SilentlyContinue }
            if ((Get-VM $_.VM).State -ne 'Off') { Stop-VM $_.VM -TurnOff -Force }
        } -ThrottleLimit 8
    }
}
finally {
    if (-not $Keep) { foreach ($r in $runs) { Remove-TestVM $r.VM } }
}

# Compare the victim disks' contents with the original.
$hashes = @{}
if (-not $Keep) {
    docker run --rm -v "${repo}:/src" -w /src/out/hyperv systemrevive-test bash -c `
        'for d in */victim.vhdx; do (r=$(mktemp); qemu-img convert -f vhdx -O raw "$d" $r; echo "$(dirname $d) $(sha256sum < $r | cut -d" " -f1)"; rm $r) & done; wait' |
        ForEach-Object { $k, $h = $_ -split ' '; $hashes[$k] = $h }
}
$want = (Get-Content "$work\victim.sha256").Trim()

$failed = 0
$report = foreach ($r in $runs) {
    $t = $r.Text.ToString()
    $status = if ($t -match 'REVIVE-STATUS: (boot=ok[^\r\n]*)') { $Matches[1] } else { '' }
    $probeText = if ($t -match '(?s)PROBE-BEGIN(.*?)PROBE-END') { $Matches[1] -replace '\x1b\[[0-9;?]*[A-Za-z]|\r', '' } else { '' }
    $sec = @{}
    foreach ($m in [regex]::Matches($probeText, '(?ms)^\[(\w+)\]\n(.*?)(?=^\[\w+\]\n|\z)')) { $sec[$m.Groups[1].Value] = $m.Groups[2].Value.Trim() }
    if ($r.V.Refuse) {
        if ($status) { $r.Problems += 'booted, but the firmware should have refused it' }
    } elseif (-not $status) { $r.Problems += 'did not boot' }
    else {
        if ($status -notmatch "firmware=$($r.V.Fw) ") { $r.Problems += 'wrong firmware type reported' }
        if ($status -notmatch "secureboot=$($r.V.Sb) ") { $r.Problems += 'wrong Secure Boot state reported' }
        if ($t -notmatch 'REVIVE-DIAG: done') { $r.Problems += 'no diagnosis' }
        if ($r.V.Media -eq 'stick' -and $t -notmatch 'Report saved on this stick') { $r.Problems += 'report not saved on the stick' }
        if (-not $probeText) { $r.Problems += 'no answer from the root shell' }
        else {
            if ($sec.disks -notmatch 'victimswap') { $r.Problems += 'internal disk not visible' }
            if ($sec.md) { $r.Problems += "RAID was assembled: $($sec.md)" }
            if ($sec.dm -replace 'control', '' -match '\S') { $r.Problems += "LVM was activated: $($sec.dm)" }
            if ($sec.swap) { $r.Problems += "swap in use: $($sec.swap)" }
            $bad = $sec.mounts -split "`n" | Where-Object { $_ -and $_ -notmatch ' /(usr/lib/live/mount|run/live)/' }
            if ($bad) { $r.Problems += "disk mounted: $($bad -join '; ')" }
            if ($sec.shell -cnotmatch 'i') { $r.Problems += 'root shell is not interactive (no prompt)' }
            if ($sec.failed) { $r.Problems += "failed units: $($sec.failed)" }
        }
    }
    if (-not $Keep -and $hashes[$r.V.Name] -ne $want) { $r.Problems += 'INTERNAL DISK CONTENTS CHANGED' }
    if ($r.Problems) { $failed++ }
    [pscustomobject]@{
        Variant = $r.V.Name; Result = $(if ($r.Problems) { 'FAIL' } else { 'pass' }); BootSec = $r.BootSec
        Disk = $(if ($Keep) { '-' } elseif ($hashes[$r.V.Name] -eq $want) { 'unchanged' } else { 'CHANGED' })
        Found = ([regex]::Matches($t, 'REVIVE-FINDING: id=(\S+)') | ForEach-Object { $_.Groups[1].Value }) -join ', '
        Lockdown = $sec.lockdown; Problems = $r.Problems -join ' | '
    }
}
$report | Format-Table -AutoSize -Wrap | Out-String -Width 200
if ($failed) { throw "$failed of $($runs.Count) Hyper-V variants failed; see $work" }
