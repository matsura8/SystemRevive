#!/bin/bash
# Where do two ISOs differ? Runs in the systemrevive-build image: compare-isos.sh one.iso two.iso
# Exit code 0: they are the same file. See docs/reproducible.md.
set -uo pipefail
[ $# = 2 ] || { echo "usage: $0 one.iso two.iso" >&2; exit 2; }
[ -r "$1" ] && [ -r "$2" ] || { echo "can't read both ISOs" >&2; exit 2; }
cmp "$1" "$2" && { echo "the same: $(sha256sum < "$1" | cut -d' ' -f1)"; exit 0; }
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT

# Names, kinds, permissions, owners, dates and contents of a folder, one line each
list() {
  (cd "$1" && find . -printf '%P|%y %m %U:%G %T@ %l\n' | LC_ALL=C sort > "$2.meta"
   find . -type f -print0 | LC_ALL=C sort -z | xargs -0 -P8 -n64 sha256sum | sed 's/^\(\S*\)  \.\/\(.*\)/\2|\1/' | LC_ALL=C sort > "$2.sums")
}

part() {        # name, folder 1, folder 2
  list "$2" "$W/1" & list "$3" "$W/2" & wait
  echo "== $1: contents"; diff "$W/1.sums" "$W/2.sums" | head -60
  echo "== $1: names, permissions, dates"; diff "$W/1.meta" "$W/2.meta" | head -60
}

unpack() {      # iso, folder
  mkdir -p "$2"
  xorriso -osirrox on -indev "$1" -extract / "$2/iso" > /dev/null 2>&1
  unsquashfs -q -n -d "$2/root" "$2/iso/live/filesystem.squashfs" > /dev/null
  mkdir "$2/initrd"
  # Several archives one after another: processor updates as they are, then the compressed rest.
  (cd "$2/initrd" && cp "$2/iso/live/initrd.img" ../rest && while [ "$(head -c 6 ../rest)" = 070701 ]; do
    n=$(cpio -idmu < ../rest 2>&1 | sed -n 's/ blocks\?$//p')
    tail -c +$((n * 512 + 1)) ../rest > ../next && mv ../next ../rest
  done; zstd -dqc ../rest | cpio -idmu --quiet)
}
unpack "$1" "$W/a" & unpack "$2" "$W/b" & wait
part "disc" "$W/a/iso" "$W/b/iso"
part "system" "$W/a/root" "$W/b/root"
part "start-up image" "$W/a/initrd" "$W/b/initrd"
echo "== first differing bytes of the ISOs"; cmp -l "$1" "$2" | head -5
exit 1
