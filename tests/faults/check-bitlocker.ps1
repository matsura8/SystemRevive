<#
.SYNOPSIS
  Lets Windows itself check BitLocker disks that SystemRevive repaired (test_repair_encrypted.py keeps them).
.DESCRIPTION
  For every NAME.raw with a NAME.json (recovery key, and hashes of files as Linux reads them) in -Folder: makes a virtual
  disk from a copy, unlocks it with the recovery key, runs chkdsk without changes, and compares the files.
  It only attaches virtual disk files that it makes itself. Needs an administrator and Hyper-V's disk tools.
#>
param([Parameter(Mandatory)][string]$Folder)
$ErrorActionPreference = 'Stop'
$bad = 0
foreach ($raw in Get-ChildItem $Folder -Filter *.raw) {
    $want = Get-Content ($raw.FullName -replace '\.raw$', '.json') -Raw | ConvertFrom-Json
    $vhd = $raw.FullName -replace '\.raw$', '.check.vhd'
    if (Test-Path $vhd) { Remove-Item $vhd }
    New-VHD -Path $vhd -SizeBytes $raw.Length -Fixed | Out-Null
    $in = [IO.File]::OpenRead($raw.FullName); $out = [IO.File]::OpenWrite($vhd)
    try { $in.CopyTo($out, 4MB) } finally { $in.Dispose(); $out.Dispose() }
    $disk = Mount-VHD -Path $vhd -NoDriveLetter -Passthru | Get-Disk
    try {
        if ($disk.Location -ne $vhd) { throw "unexpected disk $($disk.Location)" }
        if ($disk.IsOffline) { $disk | Set-Disk -IsOffline $false }
        if ($disk.IsReadOnly) { $disk | Set-Disk -IsReadOnly $false }
        $where = [char[]](90..71) | Where-Object { -not (Get-PSDrive $_ -ErrorAction SilentlyContinue) -and -not (Test-Path "${_}:\") } |
            Select-Object -First 1 | ForEach-Object { "${_}:" }
        Add-PartitionAccessPath -DiskNumber $disk.Number -PartitionNumber 3 -AccessPath $where
        for ($i = 0; -not ($v = Get-BitLockerVolume -MountPoint $where -ErrorAction SilentlyContinue); $i++) { if ($i -gt 20) { throw 'no BitLocker volume' }; Start-Sleep -Milliseconds 500 }
        $locked = $v.LockStatus
        Unlock-BitLocker -MountPoint $where -RecoveryPassword $want.recovery | Out-Null
        for ($i = 0; -not (Test-Path "$where\Windows"); $i++) { if ($i -gt 20) { throw "$where can't be opened" }; Start-Sleep -Milliseconds 500 }
        $v = Get-BitLockerVolume -MountPoint $where
        $said = chkdsk.exe $where; $rc = $LASTEXITCODE
        $names = @($want.files.PSObject.Properties | Where-Object Name -NotLike 'System Volume Information*')      # Windows lets nobody read those
        $wrong = @($names | Where-Object {
            -not (Test-Path -LiteralPath "$where\$($_.Name)") -or (Get-FileHash -LiteralPath "$where\$($_.Name)" -Algorithm MD5).Hash -ne $_.Value } | ForEach-Object Name)
        # Our made-up Windows drive has a small log file, which chkdsk mentions on the untouched disk too. Nothing else may come up.
        $odd = @($said | Where-Object { $_.Trim() -and $_ -notmatch '^(Progress:| Phase duration|Total duration|Stage \d|  \d+ .*(processed|scanned|recovered to lost and found)\.| *\d+ (KB|bytes|total|allocation)|The type of|Volume label|WARNING!  /F|Running CHKDSK|(File|Index|Security descriptor) verification completed|Windows has |Please run chkdsk|No further action|CHKDSK is adjusting the size of the log file)' })
        $ok = $rc -in 0, 3 -and -not $odd -and -not $wrong -and $locked -eq 'Locked' -and $v.ProtectionStatus -eq 'On'
        $said | Set-Content ($raw.FullName -replace '\.raw$', '.chkdsk.txt')
        if (-not $ok) { $bad++; $odd }
        '{0,-32} {1}: was {2}, {3}, protection {4}, chkdsk {5} with {9} other complaints, files {6} compared, {7} differ {8}' -f $raw.BaseName, $(if ($ok) { 'good' } else { 'BAD' }),
            $locked, $v.VolumeStatus, $v.ProtectionStatus, $rc, $names.Count, $wrong.Count, ($wrong -join ', '), $odd.Count
    } finally { Dismount-VHD -Path $vhd; Remove-Item $vhd }
}
"$bad bad"
exit $bad
