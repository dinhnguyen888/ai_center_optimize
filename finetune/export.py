#!/usr/bin/env python3
"""Operator entry point for XML-to-JSONL extraction; no schedule is installed here.

JSONL is one JSON object per line. This CLI resumes explicit run IDs, retains
revision checkpoints and requires a configured Codex token budget. It never trains
or automatically approves a sample and never invokes the project's test suite.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ceca_center.models.schemas import ServiceError
from ceca_center.models.store import Store
from ceca_center.settings import Settings
from finetune.nightly import Nightly


def main():
    """Run one low-priority extraction or resume a manifest; print only summary codes."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--resume")
    args = parser.parse_args()
    try:
        from ceca_center.addons.datasets.schema import migrate
        store = Store(Settings.from_env())
        migrate(store)
        print(json.dumps(Nightly(store).run(args.resume)))
    except ServiceError as error:
        print(json.dumps({"error": error.code}), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
