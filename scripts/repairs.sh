#!/bin/bash
# Repair matrix, inside the systemrevive-dev image. Arguments go to pytest.
# Fast with /tmp in RAM: docker run --tmpfs /tmp:size=14g,exec ... Disk images of passed tests are dropped.
cd /src && exec python3 -m pytest -q -n "${JOBS:-12}" -p no:cacheprovider -o tmp_path_retention_policy=failed --tb=short -W ignore "${TESTS:-tests/faults/test_repair.py}" "$@"
