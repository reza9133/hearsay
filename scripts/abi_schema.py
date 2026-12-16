#!/usr/bin/env python3
"""Load the contract against the exact runner Studionet executes and write abi/hearsay.abi.json.

genvm-linter 0.11.0 cannot unpack v0.4 runner archives, so `genvm-lint validate` and `schema`
fail on v0.6.0-rc16; this does the same job through the SDK itself."""

import importlib.util
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

from gltest.direct.sdk_loader import setup_sdk_paths

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "contracts" / "hearsay.py"

setup_sdk_paths(CONTRACT, "v0.6.0-rc16")
os.environ["GENERATING_DOCS"] = "true"
sys.modules["_genlayer_wasi"] = MagicMock()  # the host interface only exists inside GenVM
spec = importlib.util.spec_from_file_location("hearsay_schema", CONTRACT)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

from genlayer._internal.get_schema import get_schema  # noqa: E402

schema = get_schema(module.Hearsay)
schema = json.loads(schema) if isinstance(schema, str) else schema
target = ROOT / "abi" / "hearsay.abi.json"
target.parent.mkdir(exist_ok=True)
target.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
print(f"{len(schema['methods'])} public methods -> {target.relative_to(ROOT)}")
