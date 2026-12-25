#Requires -Version 7
#Requires -RunAsAdministrator
<#
.SYNOPSIS
  Start repaired disks with a real Windows in Hyper-V, with Secure Boot that trusts only Microsoft's Windows key.
.DESCRIPTION
  QEMU's Secure Boot firmware hangs with Windows 11 on some hosts. Hyper-V's doesn't. The disks come from
  tests/faults/realwin.py, converted to VHDX with "qemu-img convert -O vhdx". Do that inside the container and stream
  the file out of it: Docker's shared folders can't cope with files of this size. Windows changes only a throwaway layer on top of them.
  Creates VMs named SRTest-Windows-*, and removes only those with its own note. They get no network.
.PARAMETER Stick
  A second disk, changed for good: the stand-in stick of realwin_tools.py, for a disk that hands over to Windows' own tools.
  Windows is up only after those are done and the VM has restarted; what they did is then in winre\...\status.txt on that disk.
.EXAMPLE
  .\tests\hyperv\Test-RealWindows.ps1 -Disk out\win\hv\repaired.vhdx
#>
param([Parameter(Mandatory)][string[]]$Disk, [int]$TimeoutSec = 90, [string]$Stick)
$ErrorActionPreference = 'Stop'
$note, $signal = 'SystemRevive throwaway test VM', 'SYSTEMREVIVE-WINDOWS-IS-UP'

function Remove-TestVM([string]$Name) {
    $vm = Get-VM -Name $Name -ErrorAction SilentlyContinue
    if (-not $vm) { return }
    if ($vm.Notes -ne $note) { throw "VM '$Name' exists but was not made by this script" }
    if ($vm.State -ne 'Off') { Stop-VM $vm -TurnOff -Force }
    Remove-VM $vm -Force
}

$runs = @()
try {
    foreach ($d in Get-Item $Disk) {
        $name = "SRTest-Windows-$($d.BaseName)"
        Remove-TestVM $name
        $layer = Join-Path $d.DirectoryName "$($d.BaseName).$([guid]::NewGuid().ToString('N').Substring(0, 8)).layer.vhdx"
        New-VHD -Path $layer -ParentPath $d.FullName -Differencing | Out-Null
        $vm = New-VM -Name $name -Generation 2 -MemoryStartupBytes 4GB -VHDPath $layer -Path $d.DirectoryName
        Set-VM $vm -Notes $note -ProcessorCount 4 -StaticMemory -AutomaticCheckpointsEnabled $false -CheckpointType Disabled `
            -AutomaticStartAction Nothing -AutomaticStopAction TurnOff
        Get-VMNetworkAdapter $vm | Remove-VMNetworkAdapter
        if ($Stick) { Add-VMHardDiskDrive $vm -Path (Get-Item $Stick).FullName }
        Set-VMComPort $vm -Number 1 -Path "\\.\pipe\$name"
        Set-VMFirmware $vm -EnableSecureBoot On -SecureBootTemplate MicrosoftWindows
        $runs += [pscustomobject]@{ Name = $name; Layer = $layer; Pipe = $null; Read = $null; Buf = [byte[]]::new(4096); Text = ''; Up = $null }
    }
    $clock = [Diagnostics.Stopwatch]::StartNew()
    foreach ($r in $runs) { Start-VM $r.Name }
    while ($clock.Elapsed.TotalSeconds -lt $TimeoutSec -and ($runs.Up -contains $null)) {
        foreach ($r in $runs | Where-Object { $null -eq $_.Up }) {
            if (-not $r.Pipe) {
                $p = [IO.Pipes.NamedPipeClientStream]::new('.', $r.Name, 'InOut', 'Asynchronous')
                try { $p.Connect(200); $r.Pipe = $p } catch { $p.Dispose(); continue }
            }
            if (-not $r.Read) { $r.Read = $r.Pipe.ReadAsync($r.Buf, 0, $r.Buf.Length) }
            if ($r.Read.IsCompleted) {
                $n = $r.Read.IsFaulted ? 0 : $r.Read.Result
                $r.Read = $null
                if (-not $n) { $r.Pipe.Dispose(); $r.Pipe = $null; continue }      # closed by a restart: connect again
                $r.Text += [Text.Encoding]::ASCII.GetString($r.Buf, 0, $n)
                if ($r.Text -match $signal) { $r.Up = [int]$clock.Elapsed.TotalSeconds }
            }
        }
        Start-Sleep -Milliseconds 200
    }
    foreach ($r in $runs) {
        $fw = Get-VMFirmware $r.Name
        $beat = (Get-VMIntegrationService $r.Name | Where-Object Name -eq 'Heartbeat').PrimaryStatusDescription
        [pscustomobject]@{ VM = $r.Name; UpAfterSeconds = $r.Up; SecureBoot = $fw.SecureBoot; Trusts = $fw.SecureBootTemplate; Heartbeat = $beat }
    }
} finally {
    foreach ($r in $runs) {
        if ($r.Pipe) { $r.Pipe.Dispose() }
        Remove-TestVM $r.Name
        if (Test-Path $r.Layer) { Remove-Item $r.Layer }
    }
}
if ($runs.Up -contains $null) { throw 'a Windows did not start' }
