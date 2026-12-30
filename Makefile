# SystemRevive build entry points (Linux hosts and CI). Needs Docker.
EDITION ?= standard
DOCKER  ?= docker
# VM tests to run side by side (each uses 2 CPUs and 3 GB of RAM)
JOBS    ?= 3
BUILD_IMAGE := systemrevive-build
TEST_IMAGE  := systemrevive-test
DEV_IMAGE   := systemrevive-dev
FIXTURES    := systemrevive-fixtures
KVM := $(shell [ -w /dev/kvm ] && echo --device /dev/kvm)

.PHONY: iso images ai test-ai test-unit test-vm test clean-cache guests test-faults test-repairs test-windows-tools broken-guests test-stops-boot test-reproducible

images:
	$(DOCKER) build -t $(BUILD_IMAGE) -f build/Containerfile build
	$(DOCKER) build -t $(TEST_IMAGE) -f tests/vm/Containerfile tests/vm

# llama.cpp and the models of this edition, checked against model/manifest.json
ai: images
	$(DOCKER) build -t systemrevive-llama -f build/llama.Containerfile build
	$(DOCKER) run --rm --entrypoint python3 -v "$(CURDIR)":/src:ro -v systemrevive-models:/models \
	  $(BUILD_IMAGE) -I /src/model/fetch.py --edition $(EDITION) /models
	$(DOCKER) run --rm -v systemrevive-llama:/llama systemrevive-llama cp -a /opt/llama/. /llama/

# make iso AI= builds one without the AI
AI ?= ai
iso: images $(AI)
	$(DOCKER) run --rm --privileged -e SOURCE_DATE_EPOCH="$$(git log -1 --format=%ct 2>/dev/null)" \
	  -v "$(CURDIR)":/src -v systemrevive-build:/build \
	  $(if $(AI),-v systemrevive-llama:/llama:ro -v systemrevive-models:/models:ro) \
	  $(BUILD_IMAGE) $(EDITION)

test-unit: images
	$(DOCKER) run --rm -v "$(CURDIR)":/src -w /src $(TEST_IMAGE) \
	  python3 -m pytest -q tests/unit

test-vm: images
	$(DOCKER) run --rm $(KVM) -v "$(CURDIR)":/src -v $(FIXTURES):/fixtures -w /src $(TEST_IMAGE) \
	  python3 -m pytest -v -n $(JOBS) tests/vm $(PYTEST_ARGS)

test: test-unit test-faults test-vm

# Does the same source give the same ISO? (docs/reproducible.md)
test-reproducible:
	bash scripts/reproducible.sh

# Release gate for the AI: better than the rules on cases it was never tuned on, nothing harmful
test-ai: ai
	$(DOCKER) run --rm --network none -v "$(CURDIR)":/src -v systemrevive-models:/models systemrevive-llama \
	  python3 model/evaluate.py --set heldout --gate $(EDITION) --threads $(shell nproc) --slots 4

# --- fault matrix (docs/diagnosis.md) ---
DEV = $(DOCKER) run --rm --privileged -v "$(CURDIR)":/src -v $(FIXTURES):/fixtures -w /src $(DEV_IMAGE)
SEED = cp --sparse=always $$k.raw $$k.seed && python3 /src/tests/faults/guestvm.py seed $$k.seed $$k && mv $$k.seed $$k.raw

# Small Debian systems (UEFI and BIOS) to break; started once so they have logs.
guests: images
	$(DOCKER) build -t $(DEV_IMAGE) -f tests/faults/Containerfile build/live-build/config/package-lists
	$(DEV) bash tests/faults/make-guests.sh
	$(DOCKER) run --rm $(KVM) -v "$(CURDIR)":/src -v $(FIXTURES):/fixtures -w /fixtures $(TEST_IMAGE) \
	  bash -ec 'for k in uefi bios; do $(SEED); done'

test-faults:
	$(DOCKER) run --rm -v $(FIXTURES):/fixtures debian:trixie-slim test -f /fixtures/bios.raw || $(MAKE) guests
	$(DEV) bash scripts/faults.sh

# Repair every broken disk, then start the repaired guests (docs/repair.md).
test-repairs:
	$(DOCKER) run --rm -v $(FIXTURES):/fixtures debian:trixie-slim test -f /fixtures/bios.raw || $(MAKE) guests
	$(DEV) bash scripts/repairs.sh
	$(DEV) env TESTS=tests/faults/test_repair_safety.py bash scripts/repairs.sh
	$(DEV) env JOBS=1 TESTS=tests/faults/test_stick.py bash scripts/repairs.sh
	$(DEV) env TESTS=tests/faults/test_handoff.py bash scripts/repairs.sh
	$(DEV) env TESTS=tests/faults/test_media.py bash scripts/repairs.sh
	$(DOCKER) run --rm $(KVM) -v "$(CURDIR)":/src -v $(FIXTURES):/fixtures -w /src $(TEST_IMAGE) \
	  python3 -m pytest -q -n $(JOBS) tests/faults/test_repaired_boots.py

# Windows' own repair tools on real, damaged guests. Needs the disks from tests/faults/make-windows.sh (docs/repair.md).
WINTOOLS := uefi:files uefi:index bios:files bios:index
test-windows-tools:
	sh scripts/wintools.sh $(WINTOOLS)

# About 20 GB in the Docker volume; also enables the fault tests in test-vm.
broken-guests:
	$(DEV) python3 tests/faults/cases.py build /fixtures/broken $(CASES)

test-stops-boot: broken-guests
	$(DOCKER) run --rm $(KVM) -v "$(CURDIR)":/src -v $(FIXTURES):/fixtures -w /src $(TEST_IMAGE) \
	  python3 -m pytest -q -n $(JOBS) tests/faults/test_stops_boot.py

# Drop the cached chroot and package downloads.
clean-cache:
	$(DOCKER) volume rm systemrevive-build
