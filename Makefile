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

.PHONY: iso images test-unit test-vm test clean-cache guests test-faults broken-guests test-stops-boot

images:
	$(DOCKER) build -t $(BUILD_IMAGE) -f build/Containerfile build
	$(DOCKER) build -t $(TEST_IMAGE) -f tests/vm/Containerfile tests/vm

iso: images
	$(DOCKER) run --rm --privileged \
	  -v "$(CURDIR)":/src -v systemrevive-build:/build \
	  $(BUILD_IMAGE) $(EDITION)

test-unit: images
	$(DOCKER) run --rm -v "$(CURDIR)":/src -w /src $(TEST_IMAGE) \
	  python3 -m pytest -q tests/unit

test-vm: images
	$(DOCKER) run --rm $(KVM) -v "$(CURDIR)":/src -v $(FIXTURES):/fixtures -w /src $(TEST_IMAGE) \
	  python3 -m pytest -v -n $(JOBS) tests/vm $(PYTEST_ARGS)

test: test-unit test-faults test-vm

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

# About 20 GB in the Docker volume; also enables the fault tests in test-vm.
broken-guests:
	$(DEV) python3 tests/faults/cases.py build /fixtures/broken $(CASES)

test-stops-boot: broken-guests
	$(DOCKER) run --rm $(KVM) -v "$(CURDIR)":/src -v $(FIXTURES):/fixtures -w /src $(TEST_IMAGE) \
	  python3 -m pytest -q -n $(JOBS) tests/faults/test_stops_boot.py

# Drop the cached chroot and package downloads.
clean-cache:
	$(DOCKER) volume rm systemrevive-build
