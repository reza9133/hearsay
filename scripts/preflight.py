#!/usr/bin/env python3
"""Release gate to run before deploying: lint, schema against the pinned runner, tests."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for command in (
    ["genvm-lint", "lint", "contracts/hearsay.py"],
    [sys.executable, "scripts/abi_schema.py"],
    [sys.executable, "-m", "pytest", "-q"],
):
    print("$", " ".join(command))
    if subprocess.run(command, cwd=ROOT).returncode:
        sys.exit("preflight failed")
print("preflight passed")
