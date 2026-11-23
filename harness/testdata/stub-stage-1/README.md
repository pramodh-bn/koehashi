# Intentionally empty stub stage folder

This folder is the Stage 1 harness red-green stub. It deliberately contains
no `Dockerfile`, no `RUN.md`, no `KEY_TEST.md` and no service code, so the
Stage 1 acceptance harness must fail against it.

Reproduce the red-green run from the repository root:

    python harness/stage1.py --stage-dir harness/testdata/stub-stage-1 --port 18080

Expected: FAIL lines and exit code 1 (never 0).
