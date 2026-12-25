#!/bin/sh
# Windows' own repair tools on real, damaged Windows guests (tests/faults/realwin_tools.py). Needs /dev/kvm and the disks
# from tests/faults/make-windows.sh. Usage: scripts/wintools.sh uefi:index bios:index ...
# With WINDOWS_ISO=<path of an ISO of the same Windows> also: found (after lost), nowinre, badwinre.
set -e
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1
src=$(pwd -W 2>/dev/null || pwd)
box="docker run --rm --privileged -v $src:/src -v systemrevive-fixtures:/fixtures -w /src"
[ -z "$WINDOWS_ISO" ] || box="$box -v $(dirname "$WINDOWS_ISO"):/iso:ro -e WINDOWS_ISO=/iso/$(basename "$WINDOWS_ISO")"
py="python3 tests/faults/realwin_tools.py"
$box --tmpfs /tmp:size=6g,exec systemrevive-dev $py make "$@"
$box --device /dev/kvm systemrevive-test $py run "$@"
$box --tmpfs /tmp:size=6g,exec systemrevive-dev $py read "$@"
$box --device /dev/kvm systemrevive-test $py start "$@"
