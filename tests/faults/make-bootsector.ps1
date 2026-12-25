<#
.SYNOPSIS
  Saves the first sectors Windows writes when it formats a drive, for the BIOS guest with a real Windows.
.DESCRIPTION
  mkfs.ntfs can't make them. Only touches a virtual disk file that it makes itself in -Folder. Needs an administrator.
#>
param([Parameter(Mandatory)][string]$Folder)
$ErrorActionPreference = 'Stop'
$vhd = Join-Path (Get-Item $Folder).FullName 'bootsector.vhd'
if (Test-Path $vhd) { throw "$vhd exists already" }
New-VHD -Path $vhd -SizeBytes 96MB -Fixed | Out-Null
$disk = Mount-VHD -Path $vhd -NoDriveLetter -Passthru | Get-Disk
try {
    if ($disk.Location -ne $vhd) { throw "unexpected disk $($disk.Location)" }
    $disk | Initialize-Disk -PartitionStyle MBR
    $part = New-Partition -DiskNumber $disk.Number -UseMaximumSize -IsActive -AssignDriveLetter
    $letter = $part.DriveLetter
    # Formatting needs a letter: make sure that it's the new virtual disk's.
    if (-not $letter -or (Get-Partition -DriveLetter $letter | Get-Disk).Location -ne $vhd) { throw 'the drive letter is not the new disk' }
    Format-Volume -DriveLetter $letter -FileSystem NTFS -Confirm:$false | Out-Null
    $offset = $part.Offset
} finally { Dismount-VHD -Path $vhd }
$f = [IO.File]::OpenRead($vhd)
try {
    $data = [byte[]]::new(8192)
    $f.Position = $offset
    [void]$f.Read($data, 0, 8192)
} finally { $f.Dispose() }
[IO.File]::WriteAllBytes((Join-Path (Get-Item $Folder).FullName 'bootsector.bin'), $data)
Remove-Item $vhd
"saved, NTFS at $offset"
