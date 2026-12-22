#!/bin/bash
# Builds bootable Debian guests for the fault matrix (privileged container).
#   /fixtures/uefi.raw  GPT: ESP + ext4 root + swap, signed shim/GRUB
#   /fixtures/bios.raw  MBR: ext4 root + swap, GRUB in the MBR gap
# Both print a login prompt on ttyS0 when they boot.
set -euo pipefail
OUT=${1:-/fixtures}
for i in $(seq 0 63); do [ -b /dev/loop$i ] || mknod /dev/loop$i b 7 $i; done
W=$(mktemp -d)
LOOP=""
cleanup() {
  set +e
  for m in dev/pts dev proc sys boot/efi ""; do mountpoint -q "$W/mnt/$m" && umount "$W/mnt/$m"; done
  [ -n "$LOOP" ] && losetup -d "$LOOP"
  rm -f /dev/loop*p*; rm -rf "$W"
}
trap cleanup EXIT

PK=systemd-sysv,udev,linux-image-amd64,initramfs-tools,zstd,e2fsprogs,dosfstools,kmod,login,passwd
[ -s "$OUT/root.tar" ] || mmdebstrap --variant=apt --include=$PK,grub-efi-amd64-signed,shim-signed,grub-pc-bin,grub-efi-amd64-bin,grub2-common \
  --dpkgopt='path-exclude=/usr/share/doc/*' --dpkgopt='path-exclude=/usr/share/locale/*' --dpkgopt='path-exclude=/usr/share/man/*' \
  trixie "$OUT/root.tar" "deb http://deb.debian.org/debian trixie main"

# Containers have no udev: create the partition nodes by hand.
attach() {
  LOOP=$(losetup -fP --show "$1")
  for s in /sys/block/${LOOP#/dev/}/${LOOP#/dev/}p*; do
    n=/dev/$(basename "$s"); rm -f "$n"; mknod "$n" b $(tr : ' ' < "$s/dev")
  done
}

build() {
  local kind=$1 raw=$W/$1.raw root swap
  truncate -s 1600M "$raw"
  if [ "$kind" = uefi ]; then
    sfdisk -q "$raw" <<< $'label: gpt\nsize=100M, type=U, name=ESP\nsize=1400M, type=L, name=root\ntype=S, name=swap'
    root=2; swap=3
  else
    sfdisk -q "$raw" <<< $'label: dos\nstart=2048, size=1500M, type=83, bootable\ntype=82'
    root=1; swap=2
  fi
  attach "$raw"
  mkfs.ext4 -q -L root "${LOOP}p$root"; mkswap -q "${LOOP}p$swap" >/dev/null
  mkdir -p "$W/mnt"; mount "${LOOP}p$root" "$W/mnt"
  tar -C "$W/mnt" -xf "$OUT/root.tar" --exclude=./dev/*
  local ru su eu=""
  ru=$(blkid -s UUID -o value -c /dev/null "${LOOP}p$root"); su=$(blkid -s UUID -o value -c /dev/null "${LOOP}p$swap")
  if [ "$kind" = uefi ]; then
    mkfs.vfat -F32 -n ESP "${LOOP}p1" >/dev/null
    mkdir -p "$W/mnt/boot/efi"; mount "${LOOP}p1" "$W/mnt/boot/efi"
    eu=$(blkid -s UUID -o value -c /dev/null "${LOOP}p1")
  fi
  {
    echo "UUID=$ru / ext4 errors=remount-ro 0 1"
    [ -n "$eu" ] && echo "UUID=$eu /boot/efi vfat umask=0077 0 1"
    echo "UUID=$su none swap sw 0 0"
  } > "$W/mnt/etc/fstab"
  echo guest-$kind > "$W/mnt/etc/hostname"
  echo 'root:guest' | chroot "$W/mnt" chpasswd
  mkdir -p "$W/mnt/var/log/journal"
  printf 'GRUB_TIMEOUT=0\nGRUB_CMDLINE_LINUX="console=ttyS0"\nGRUB_TERMINAL=serial\nGRUB_DISABLE_OS_PROBER=true\n' > "$W/mnt/etc/default/grub"
  mount -t proc proc "$W/mnt/proc"; mount -t sysfs sys "$W/mnt/sys"; mount --bind /dev "$W/mnt/dev"
  if [ "$kind" = uefi ]; then
    chroot "$W/mnt" grub-install --target=x86_64-efi --no-nvram --uefi-secure-boot --efi-directory=/boot/efi --bootloader-id=debian
    chroot "$W/mnt" grub-install --target=x86_64-efi --no-nvram --uefi-secure-boot --efi-directory=/boot/efi --removable
  else
    chroot "$W/mnt" grub-install --target=i386-pc --modules='part_msdos ext2' "$LOOP"
  fi
  # grub-mkconfig only writes root=UUID= when udev's link exists.
  mkdir -p /dev/disk/by-uuid; ln -sf "${LOOP}p$root" "/dev/disk/by-uuid/$ru"
  chroot "$W/mnt" update-grub
  rm -f "/dev/disk/by-uuid/$ru"
  grep -q "root=UUID=$ru" "$W/mnt/boot/grub/grub.cfg" || { echo "grub.cfg has no root UUID" >&2; exit 1; }
  umount "$W/mnt/dev" "$W/mnt/proc" "$W/mnt/sys"; [ -n "$eu" ] && umount "$W/mnt/boot/efi"
  umount "$W/mnt"; losetup -d "$LOOP"; LOOP=""; rm -f /dev/loop*p*
  cp --sparse=always "$raw" "$OUT/$kind.raw"; rm "$raw"
  echo "built $kind.raw ($(du -h "$OUT/$kind.raw" | cut -f1))"
}
build uefi
build bios
