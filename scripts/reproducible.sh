#!/bin/bash
# Builds the ISO twice from nothing, without the AI, and compares: once from this folder, once from a copy with other
# owners, permissions and dates, on fewer processors. About 6 minutes and 15 GB. See docs/reproducible.md.
set -euo pipefail
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/.."
HERE=$(pwd -W 2>/dev/null || pwd)
DATE=$(git log -1 --format=%ct)
docker build -q -t systemrevive-build -f build/Containerfile build
# Work areas of its own, removed afterwards
A=$(docker volume create) B=$(docker volume create) SRC=$(docker volume create)
trap 'docker volume rm "$A" "$B" "$SRC" > /dev/null' EXIT
git ls-files -co --exclude-standard | tar -c --mode=u=rw,go=r --owner=1000 --group=1000 --mtime=2001-01-01 -T - |
  docker run --rm -i --entrypoint sh -v "$SRC":/src systemrevive-build -c 'mkdir /src/out && tar -x -C /src'
mkdir -p out

build() {       # source, work area, more options
  local src=$1 work=$2; shift 2
  docker run --rm --privileged -e SOURCE_DATE_EPOCH="$DATE" -v "$src":/src:ro --tmpfs /src/out:size=2g -v "$work":/build "$@" systemrevive-build
}
build "$HERE" "$A" > /dev/null & first=$!
build "$SRC" "$B" --cpus 2 -h otherhost > /dev/null & second=$!
wait $first
wait $second
docker run --rm --entrypoint bash -v "$HERE/scripts":/s:ro -v "$A":/a:ro -v "$B":/b:ro systemrevive-build \
  /s/compare-isos.sh /a/work/live-image-amd64.hybrid.iso /b/work/live-image-amd64.hybrid.iso
