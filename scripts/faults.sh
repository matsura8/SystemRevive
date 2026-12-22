#!/bin/bash
# Fast fault matrix, inside the systemrevive-dev image. Arguments go to pytest.
cd /src && exec python3 -m pytest -q -n "${JOBS:-6}" -p no:cacheprovider --tb=line -W ignore tests/faults/test_matrix.py "$@"
