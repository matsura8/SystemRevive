#!/bin/bash
# Packages that let the encrypted test guests ask for their passphrase at startup (/fixtures/crypt-debs).
# Downloads from Debian only what isn't there yet. Run in the systemrevive-dev container, as root.
set -euo pipefail
dir=${1:-/fixtures/crypt-debs}
mkdir -p "$dir"
chmod 755 "$dir"
cd "$dir"
missing=()
for p in busybox cryptsetup cryptsetup-bin cryptsetup-initramfs dmeventd libaio1t64 libcryptsetup12 \
         libdevmapper-event1.02.1 libedit2 libjson-c5 liblvm2cmd2.03 libpopt0 lvm2; do
    compgen -G "${p}_*.deb" >/dev/null || missing+=("$p")
done
if ((${#missing[@]})); then
    apt-get update -qq
    apt-get download "${missing[@]}"
fi
sha256sum ./*.deb
