#!/usr/bin/env python3
"""Run deterministic Stage 3 fault injections; never calls a model provider."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from alphax.stage3_faults import run_fault_matrix, write_fault_report  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    matrix = run_fault_matrix()
    write_fault_report(args.output_dir, matrix)
    print(json.dumps({"output_dir": str(args.output_dir),
                      "by_arm": {
                          arm: {"checks": rows["checks"], "passed": rows["passed"], "pass_rate": rows["pass_rate"]}
                          for arm, rows in json.loads((args.output_dir / "summary.json").read_text())["by_arm"].items()
                      }}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
