#!/bin/sh
# A disk with a real Windows on it, from a Windows image the user has. Runs in the systemrevive-dev container:
#   make-windows.sh <uefi|bios> <install.wim> <number of the edition> <disk to make> [bootsector.bin]
# Only partitions and files are made here. The boot files come from SystemRevive's own repair (realwin.py).
set -eu
kind=$1 wim=$2 index=$3 img=$4 sectors=${5:-}
[ ! -e "$img" ] || { echo "$img exists already"; exit 1; }
truncate -s 48G "$img.part"
part() { losetup -f --show -o "$(($1 << 20))" --sizelimit "$(($2 << 20))" "$img.part"; }
if [ "$kind" = uefi ]; then
    sgdisk -U 5ad2ba7e-3c5b-4ee1-9e35-0f6b1c2d3e4f -n 1:1M:+260M -t 1:ef00 -c "1:EFI system partition" \
        -n 2:261M:+16M -t 2:0c01 -n 3:277M:+47104M -t 3:0700 -n 4:47381M:0 -t 4:2700 "$img.part" >/dev/null
    boot=$(part 1 260) sys=$(part 277 47104)
    mkfs.fat -F 32 -n SYSTEM "$boot" >/dev/null
else
    printf 'label: dos\nlabel-id: 0x1badb007\n2048,100M,7,*\n,47104M,7\n' | sfdisk -q "$img.part"
    boot=$(part 1 100) sys=$(part 101 47104)
    mkfs.ntfs -Q -F -L System -p 2048 -H 255 -S 63 "$boot" >/dev/null 2>&1
fi
trap 'losetup -d $boot $sys' EXIT
mkfs.ntfs -Q -F -L Windows "$sys" >/dev/null 2>&1
wimlib-imagex apply "$wim" "$index" "$sys" >/dev/null
if [ -n "$sectors" ]; then       # as if Windows had formatted it; the numbers about this partition stay
    dd if="$sectors" of="$sys" bs=1 count=3 conv=notrunc status=none
    dd if="$sectors" of="$sys" bs=1 skip=84 seek=84 count=8108 conv=notrunc status=none
fi
sync
trap - EXIT
losetup -d "$boot" "$sys"
mv "$img.part" "$img"
