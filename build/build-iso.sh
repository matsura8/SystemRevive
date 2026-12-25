#!/bin/bash
# Runs inside the build container.
#   /src   : repository (bind mount, may be a Windows drive: never build on it)
#   /build : Linux-native work area (Docker volume), chroot lives here
# Usage: build-iso [edition]     edition = standard (default) | lite | libre
set -euo pipefail

EDITION="${1:-standard}"
SRC=/src
WORK=/build/work
OUT="$SRC/out"

case "$EDITION" in
  standard|lite|libre) ;;
  *) echo "unknown edition: $EDITION" >&2; exit 2 ;;
esac

echo "==> SystemRevive build: edition=$EDITION live-build=$(dpkg-query -W -f='${Version}' live-build)"

# Fresh copy of the live-build config into the work area. The chroot and apt
# cache under $WORK/cache are kept between runs to speed up rebuilds.
mkdir -p "$WORK"
rsync -a --delete \
  --exclude=/cache --exclude=/chroot --exclude=/binary --exclude=/.build \
  "$SRC/build/live-build/" "$WORK/"

# Install the revive Python package and its launcher into the image.
PYDEST="$WORK/config/includes.chroot/usr/lib/python3/dist-packages"
mkdir -p "$PYDEST"
rsync -a --delete --exclude=__pycache__ "$SRC/revive/" "$PYDEST/revive/"
SHARE="$WORK/config/includes.chroot/usr/share/systemrevive"
mkdir -p "$SHARE"
rsync -a --delete "$SRC/kb/" "$SHARE/kb/"

# The AI: its program inside the system, the models as plain files on the stick, where
# only the parts in use are read into memory. /llama and /models are optional mounts.
LLAMADEST="$WORK/config/includes.chroot/usr/lib/systemrevive/llama"
MODELDEST="$WORK/config/includes.binary/models"
mkdir -p "$LLAMADEST" "$MODELDEST"
if [ -x /llama/llama-server ]; then
  rsync -a --delete --exclude=llama-bench --exclude=llama-quantize --exclude='libllama-bench*' --exclude='libllama-quantize*' \
    /llama/ "$LLAMADEST/"
  python3 -I "$SRC/model/fetch.py" --place "$EDITION" /models "$MODELDEST"
else
  echo "==> No AI: building a rules-only ISO"
  rm -rf "${LLAMADEST:?}"/* "${MODELDEST:?}"/*
fi
DOCDEST="$WORK/config/includes.chroot/usr/share/doc/systemrevive"
mkdir -p "$DOCDEST"
cp "$SRC/PLAN.md" "$SRC/README.md" "$SRC/LICENSE" "$DOCDEST/"

# Edition-specific package lists.
if [ "$EDITION" = "libre" ]; then
  rm -f "$WORK/config/package-lists/firmware.list.chroot"
fi
echo "$EDITION" > "$WORK/config/includes.chroot/etc/systemrevive-edition"
# A PC clock that is earlier than this was reset (empty CMOS battery).
date +%s > "$WORK/config/includes.chroot/etc/systemrevive-build"

# In BIOS mode a stick is the first disk itself. This starts the second one from the stick's menu.
cp /usr/lib/syslinux/modules/bios/chain.c32 "$WORK/config/bootloaders/isolinux/"

# Files from a Windows checkout lose their exec bits; restore them.
chmod +x "$WORK"/auto/* "$WORK"/config/hooks/live/* \
         "$WORK"/config/includes.chroot/usr/bin/* 2>/dev/null || true

cd "$WORK"
export SYSTEMREVIVE_EDITION="$EDITION"
# Always rebuild the chroot so config changes take effect; the downloaded
# packages in $WORK/cache are reused.
lb clean >/dev/null 2>&1 || true
lb config
lb build 2>&1 | tee build.log

ISO=$(ls -1 "$WORK"/*.iso 2>/dev/null | head -n1 || true)
if [ -z "$ISO" ]; then
  echo "!! build produced no ISO; see $WORK/build.log" >&2
  exit 1
fi

mkdir -p "$OUT"
NAME="systemrevive-${EDITION}-$(date -u +%Y%m%d).iso"
SUM=$(sha256sum < "$ISO" | cut -d' ' -f1)
echo "$SUM  $NAME" > "$OUT/$NAME.sha256"
cp build.log "$OUT/${NAME%.iso}.build.log"
# Docker Desktop's shared folders sometimes fail with "Cannot allocate memory" on files of this size: try again, and compare.
for try in 1 2 failed; do
    if [ $try = failed ]; then          # scripts/build.ps1 fetches it in another way
        rm -f "$OUT/$NAME"
        echo "==> The image couldn't be copied to $OUT. It is in $ISO." >&2
        exit 3
    fi
    dd if="$ISO" of="$OUT/$NAME" bs=1M status=none && [ "$(sha256sum < "$OUT/$NAME" | cut -d' ' -f1)" = "$SUM" ] && break
    sleep 10
done
echo "==> Built $OUT/$NAME ($(du -h "$OUT/$NAME" | cut -f1))"
