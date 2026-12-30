"""The build takes everything from one state of Debian (docs/reproducible.md)."""
import os
import re

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def read(path):
    with open(os.path.join(REPO, path), encoding="utf-8") as f:
        return f.read()


def test_one_state_of_debian():
    pins = [re.findall(r"^ARG (?:DEBIAN|SNAPSHOT)=(.*)$", read(f"build/{n}"), re.M) for n in ("Containerfile", "llama.Containerfile")]
    assert pins[0] == pins[1]
    image, snapshot = pins[0]
    day = re.fullmatch(r"debian:trixie-(\d{8})@sha256:[0-9a-f]{64}", image)
    assert day and re.fullmatch(r"\d{8}T\d{6}Z", snapshot)
    assert day[1] <= snapshot[:8], "the image would be newer than the packages"


def test_nothing_unpinned():
    for name in ("Containerfile", "llama.Containerfile"):
        assert set(re.findall(r"^FROM (\S+)", read(f"build/{name}"), re.M)) == {"${DEBIAN}"}
    config = read("build/live-build/auto/config")
    for source in re.findall(r"--mirror-(?:bootstrap|chroot\S*) \"(.*)\"", config):
        assert "snapshot.debian.org" in source and "$SNAPSHOT" in source
    assert "--apt-indices false" in config, "today's package lists would end up in the image"
