#!/bin/bash
# Builds the disk images used by Test-HyperV.ps1. Runs in a privileged Debian
# container:  make-disks.sh <iso> <outdir>
#
#  stick.vhdx   the ISO written raw to a disk, as `dd` or Rufus (DD mode) would
#  victim.vhdx  an "internal disk" holding everything a live system might touch
#               by itself: ext4 with an unreplayed journal, NTFS, swap, LVM, md RAID1, an ESP
#  victim.sha256  hash of the victim's contents (not of the VHDX container)
set -euo pipefail
ISO=$1
OUT=$2
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends \
  qemu-utils gdisk e2fsprogs ntfs-3g dosfstools lvm2 mdadm util-linux >/dev/null 2>&1

W=$(mktemp -d)
RAW=$W/victim.raw
LVMCFG='activation{udev_sync=0 udev_rules=0 verify_udev_operations=0} devices{use_devicesfile=0}'
LOOPS=()
MD=/dev/md127
cleanup() {
  set +e
  mountpoint -q "$W/mnt" && umount "$W/mnt"
  vgchange --config "$LVMCFG" -an revive_test_vg >/dev/null 2>&1
  [ -e "$MD" ] && mdadm --stop "$MD" >/dev/null 2>&1
  for l in "${LOOPS[@]}"; do losetup -d "$l"; done
  rm -rf "$W"
}
trap cleanup EXIT

# Containers start with only the loop nodes that existed at that moment.
for i in $(seq 0 31); do [ -b /dev/loop$i ] || mknod /dev/loop$i b 7 $i; done

truncate -s 1G "$RAW"
sgdisk -Z "$RAW" >/dev/null 2>&1 || true
sgdisk -n1:2048:+200M -t1:8300 -c1:linux-dirty \
       -n2:0:+200M    -t2:0700 -c2:windows \
       -n3:0:+100M    -t3:8200 -c3:swap \
       -n4:0:+150M    -t4:8e00 -c4:lvm \
       -n5:0:+100M    -t5:fd00 -c5:raid-a \
       -n6:0:+100M    -t6:fd00 -c6:raid-b \
       -n7:0:+100M    -t7:ef00 -c7:esp "$RAW" >/dev/null

# Loop device over one partition (partition nodes don't appear in containers).
part() {
  local first last
  first=$(sgdisk -i "$1" "$RAW" | awk '/First sector/{print $3}')
  last=$(sgdisk -i "$1" "$RAW" | awk '/Last sector/{print $3}')
  LOOP=$(losetup -f --show -o $((first * 512)) --sizelimit $(((last - first + 1) * 512)) "$RAW")
  LOOPS+=("$LOOP")
}

part 1; P1=$LOOP; mkfs.ext4 -q -L dirty "$P1"
part 2; mkfs.ntfs -q -f -L WINDOWS "$LOOP" >/dev/null
part 3; mkswap -L victimswap "$LOOP" >/dev/null
part 4; pvcreate --config "$LVMCFG" -q "$LOOP" >/dev/null
vgcreate --config "$LVMCFG" -q revive_test_vg "$LOOP" >/dev/null
lvcreate --config "$LVMCFG" -q -Zn -Wn -L 64M -n data revive_test_vg >/dev/null
part 5; R1=$LOOP
part 6; R2=$LOOP
part 7; mkfs.vfat -F32 -n SYSTEM "$LOOP" >/dev/null
RAID=no
if mdadm --create "$MD" --run --level=1 --metadata=1.2 --raid-devices=2 \
     --assume-clean "$R1" "$R2" >"$W/md.log" 2>&1; then
  RAID=yes
  mdadm --stop "$MD" >/dev/null 2>&1
else
  cat "$W/md.log" >&2
fi

# Copy the disk while ext4 is mounted: the copy has an unreplayed journal, like
# a PC that lost power. Any mount, even read-only, would replay (write) it.
mkdir "$W/mnt"
mount "$P1" "$W/mnt"
for i in $(seq 50); do echo "file $i" > "$W/mnt/f$i"; done
sync
cp --sparse=always "$RAW" "$W/final.raw"
umount "$W/mnt"

START=$(sgdisk -i 1 "$W/final.raw" | awk '/First sector/{print $3}')
sha256sum < "$W/final.raw" | cut -d' ' -f1 > "$OUT/victim.sha256"

rm -f "$OUT/victim.vhdx" "$OUT/stick.vhdx"
qemu-img convert -f raw -O vhdx -o subformat=dynamic "$W/final.raw" "$W/victim.vhdx"
# 1 GB more than the image, so there is room for the REVIVE-DATA partition.
cp "$ISO" "$W/stick.raw"; truncate -s +1G "$W/stick.raw"
qemu-img convert -f raw -O vhdx -o subformat=dynamic "$W/stick.raw" "$W/stick.vhdx"; rm "$W/stick.raw"
cp --sparse=never "$W/victim.vhdx" "$W/stick.vhdx" "$OUT/"
echo "raid=$RAID sha256=$(cat "$OUT/victim.sha256")"
dd if="$W/final.raw" of="$W/p1" bs=512 skip="$START" count=$((200 * 2048)) status=none
dumpe2fs -h "$W/p1" 2>/dev/null | grep -o needs_recovery || echo "WARNING: journal is clean"
