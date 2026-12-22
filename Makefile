# SystemRevive build entry points (Linux hosts and CI). Needs Docker.
EDITION ?= standard
DOCKER  ?= docker
# VM tests to run side by side (each uses 2 CPUs and 3 GB of RAM)
JOBS    ?= 3
BUILD_IMAGE := systemrevive-build
TEST_IMAGE  := systemrevive-test
KVM := $(shell [ -w /dev/kvm ] && echo --device /dev/kvm)

.PHONY: iso images test-unit test-vm test clean-cache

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
	$(DOCKER) run --rm $(KVM) -v "$(CURDIR)":/src -w /src $(TEST_IMAGE) \
	  python3 -m pytest -v -n $(JOBS) tests/vm $(PYTEST_ARGS)

test: test-unit test-vm

# Drop the cached chroot and package downloads.
clean-cache:
	$(DOCKER) volume rm systemrevive-build
