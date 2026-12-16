#!/usr/bin/env python3
"""Deploy contracts/hearsay.py to GenLayer Studionet with Consensus v0.6 fees.

    python scripts/deploy.py                      # throwaway key, funded by sim_fundAccount
    DEPLOYER_KEY=0x... python scripts/deploy.py   # your own funded key
"""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from chain import Chain, ChainError  # noqa: E402


def main():
    key = os.environ.get("DEPLOYER_KEY")
    state = {"keys": {"deployer": key}} if key else {}
    try:
        chain = Chain(state, ("deployer",))
        print("deployer", chain.address("deployer"))
        if not key:
            chain.fund("deployer", 5 * 10**18)
        address = chain.deploy("deployer", (ROOT / "contracts" / "hearsay.py").read_text(encoding="utf-8"))
        print("Hearsay deployed at", address)
        print(json.loads(chain.read("stats", [])))
    except ChainError as error:
        print("error:", error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
