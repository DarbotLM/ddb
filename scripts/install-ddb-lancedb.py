#!/usr/bin/env python3
"""Create the DDB LanceDB reference tables without overwriting existing data."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ddb"))

from schemas.lancedb import (configured_catalog, create_reference_database,
                             create_reference_indexes)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", type=Path, required=True, help="Local LanceDB directory")
    parser.add_argument("--dimensions", type=int, required=True, help="Embedding model dimensions")
    parser.add_argument("--model", required=True, help="Exact embedding model identifier/revision")
    parser.add_argument("--metric", choices=["cosine", "l2", "dot"], default="cosine")
    parser.add_argument("--indexes", action="store_true", help="Build indexes on populated tables")
    args = parser.parse_args()
    catalog = configured_catalog(dimensions=args.dimensions, model=args.model, metric=args.metric)
    tables = create_reference_database(args.path, catalog)
    print(json.dumps({"path": str(args.path.resolve()), "tables": list(tables)}, indent=2))
    if args.indexes:
        print(json.dumps(create_reference_indexes(tables, catalog), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
