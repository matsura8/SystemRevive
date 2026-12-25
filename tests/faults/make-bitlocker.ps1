<#
.SYNOPSIS
  Makes BitLocker test disks: our made-up Windows disk, encrypted by the real BitLocker.
.DESCRIPTION
  Linux tools can't create BitLocker drives, so this needs Windows Pro with Hyper-V's disk tools, as administrator.
  It only touches virtual disk files that it makes itself in -Folder. The keys are random, belong to these files
  only, and are written next to them.
    plain.raw    the disk to encrypt (a copy of /fixtures/winuefi.raw)
    xts.raw      today's encryption (XTS-AES 128), with a recovery key and a password
    cbc.raw      the older one (AES-CBC 128), with a recovery key
    paused.raw   protection suspended: Windows keeps the key readable on the disk
#>
param([Parameter(Mandatory)][string]$Folder)
$ErrorActionPreference = 'Stop'
$plain = Get-Item (Join-Path $Folder 'plain.raw')

foreach ($kind in 'xts', 'cbc', 'paused') {
    $vhd = Join-Path $plain.DirectoryName "$kind.vhd"
    $raw = Join-Path $plain.DirectoryName "$kind.raw"
    foreach ($old in $vhd, $raw) { if (Test-Path $old) { Remove-Item $old } }
    New-VHD -Path $vhd -SizeBytes $plain.Length -Fixed | Out-Null
    # A fixed VHD is the disk's contents and a 512-byte footer.
    $in = [IO.File]::OpenRead($plain.FullName); $out = [IO.File]::OpenWrite($vhd)
    try { $in.CopyTo($out, 4MB) } finally { $in.Dispose(); $out.Dispose() }
    $disk = Mount-VHD -Path $vhd -NoDriveLetter -Passthru | Get-Disk
    try {
        if ($disk.Location -ne $vhd) { throw "unexpected disk $($disk.Location)" }
        if ($disk.IsOffline) { $disk | Set-Disk -IsOffline $false }
        if ($disk.IsReadOnly) { $disk | Set-Disk -IsReadOnly $false }
        # BitLocker wants a drive letter; it goes away with the disk.
        $where = [char[]](90..71) | Where-Object { -not (Get-PSDrive $_ -ErrorAction SilentlyContinue) -and -not (Test-Path "${_}:\") } |
            Select-Object -First 1 | ForEach-Object { "${_}:" }
        Add-PartitionAccessPath -DiskNumber $disk.Number -PartitionNumber 3 -AccessPath $where
        for ($i = 0; -not (Test-Path "$where\Windows"); $i++) { if ($i -gt 20) { throw "$where can't be opened" }; Start-Sleep -Milliseconds 500 }
        $method = if ($kind -eq 'cbc') { 'Aes128' } else { 'XtsAes128' }
        Enable-BitLocker -MountPoint $where -EncryptionMethod $method -RecoveryPasswordProtector -UsedSpaceOnly -WarningAction SilentlyContinue -ErrorAction Stop | Out-Null
        $end = (Get-Date).AddMinutes(2)
        while (($v = Get-BitLockerVolume -MountPoint $where -ErrorAction Stop).VolumeStatus -notlike 'FullyEncrypted*') {
            if ((Get-Date) -gt $end) { throw "encrypting takes too long: $($v.VolumeStatus) $($v.EncryptionPercentage)%" }
            Start-Sleep 1
        }
        $keys = @{ recovery = ($v.KeyProtector | Where-Object KeyProtectorType -eq RecoveryPassword).RecoveryPassword
                   id = ($v.KeyProtector | Where-Object KeyProtectorType -eq RecoveryPassword).KeyProtectorId }
        if ($kind -eq 'xts') {
            $keys.password = 'Test-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
            Add-BitLockerKeyProtector -MountPoint $where -PasswordProtector -Password (ConvertTo-SecureString $keys.password -AsPlainText -Force) -WarningAction SilentlyContinue | Out-Null
        }
        if ($kind -eq 'paused') {
            manage-bde.exe -protectors -disable $where | Out-Null
            if ($LASTEXITCODE) { throw 'suspending the protection failed' }
        }
        $keys | ConvertTo-Json | Set-Content (Join-Path $plain.DirectoryName "$kind.json")
        $v = Get-BitLockerVolume -MountPoint $where
        "{0}: {1}, {2}, protection {3}, protectors {4}" -f $kind, $v.VolumeStatus, $v.EncryptionMethod, $v.ProtectionStatus, ($v.KeyProtector.KeyProtectorType -join '+')
    } finally { Dismount-VHD -Path $vhd }
    Rename-Item $vhd "$kind.raw"
    $f = [IO.File]::OpenWrite($raw); try { $f.SetLength($plain.Length) } finally { $f.Dispose() }
}
