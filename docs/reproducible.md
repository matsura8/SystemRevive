# The same source gives the same ISO

Anyone can build an ISO from the same commit and compare its SHA-256 with a published one. If they match, the published
ISO contains what the source says and nothing else.

## What makes it so

- **One state of Debian.** The build container and all packages on the stick come from a dated image and from
  [snapshot.debian.org](https://snapshot.debian.org), both named in `build/Containerfile` and `build/llama.Containerfile`.
- **One date.** Every file made by the build gets the date of the last commit (`SOURCE_DATE_EPOCH`), and so does the ISO's name.
- **Same permissions and owners**, whether the source was checked out on Windows or Linux.
- **Nothing random.** `0300-same-every-time.hook.chroot` removes what packages make up while they are installed.
- The AI program is compiled from a fixed release, and the models are checked against `model/manifest.json`.

Commit before you build: with uncommitted changes the ISO still carries the last commit's date.

## Check it

```sh
make test-reproducible
```

This builds the ISO twice from nothing, without the AI, under different conditions, and compares them. To see where two ISOs differ:

```sh
docker run --rm --entrypoint bash -v "$PWD":/src systemrevive-build /src/scripts/compare-isos.sh /src/out/one.iso /src/out/two.iso
```

## Newer packages

Security updates reach the stick only when this state is moved forward. Put a newer dated `debian:trixie-…` image with its
digest, and a newer time, into **both** Containerfiles. A unit test checks that they agree. Do this before every release.

## Limits

- The fine-tuned Lite model isn't published. Other computers use the original model instead, so their Standard and Lite ISOs
  differ from the maintainer's in `models/lite.gguf` and its notes. Builds without the AI (`make iso AI=`) aren't affected.
- The builds were compared on x86-64 PCs with Docker only.
