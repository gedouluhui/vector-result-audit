#!/usr/bin/env python3
"""Benchmark a fixed 10k-document/50-query/10-dimensional offline comparison."""
import argparse
import copy
import hashlib
import json
import math
import sys
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vector_result_audit import compare_snapshots  # noqa: E402  (after sys.path bootstrap)

DOCUMENTS = 10_000
QUERIES = 50
DIMENSIONS = 10
K = 10
DEFAULT_MAX_SECONDS = 30.0
DEFAULT_CHUNK_SIZE = 512


def _vector(seed):
    return [(((seed + 3) * (axis + 5) + (seed // 7) * (axis + 2)) % 97 - 48) / 13.0
            for axis in range(DIMENSIONS)]


def make_performance_fixture():
    """Return independent, deterministic comparable snapshots with empty results."""
    baseline = {
        "schema_version": 1,
        "metric": "l2",
        "k": K,
        "corpus": [{"id": f"doc-{index}", "vector": _vector(index)}
                   for index in range(DOCUMENTS)],
        "queries": [{"id": f"query-{index}", "vector": _vector(index + 17),
                     "eligible_ids": None, "results": []}
                    for index in range(QUERIES)],
    }
    return baseline, copy.deepcopy(baseline)


def fixture_metadata():
    baseline, candidate = make_performance_fixture()
    encoded = json.dumps([baseline, candidate], sort_keys=True, separators=(",", ":"),
                         ensure_ascii=True, allow_nan=False).encode("ascii")
    return {"documents": DOCUMENTS, "queries": QUERIES, "dimensions": DIMENSIONS, "k": K,
            "scalar_work_per_snapshot": DOCUMENTS * QUERIES * DIMENSIONS,
            "default_max_seconds": DEFAULT_MAX_SECONDS,
            "fixture_sha256": hashlib.sha256(encoded).hexdigest()}


def benchmark(*, max_seconds=DEFAULT_MAX_SECONDS, chunk_size=DEFAULT_CHUNK_SIZE):
    if type(max_seconds) not in (int, float) or not math.isfinite(max_seconds) or max_seconds <= 0:
        raise ValueError("max_seconds must be a positive finite number")
    if type(chunk_size) is not int or chunk_size < 1:
        raise ValueError("chunk_size must be a positive integer")
    baseline, candidate = make_performance_fixture()
    started = perf_counter()
    report = compare_snapshots(baseline, candidate, chunk_size=chunk_size)
    elapsed = perf_counter() - started
    return {"status": report["status"], "elapsed_seconds": elapsed,
            "max_seconds": float(max_seconds), "within_local_threshold": elapsed <= max_seconds,
            "chunk_size": chunk_size, **fixture_metadata()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-only", action="store_true", help="validate fixed fixture metadata without benchmarking")
    parser.add_argument("--max-seconds", type=float, default=DEFAULT_MAX_SECONDS,
                        help="conservative local comparison ceiling (default: 30)")
    parser.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE,
                        help="corpus scan chunk size (default: 512)")
    args = parser.parse_args(argv)
    try:
        result = fixture_metadata() if args.fixture_only else benchmark(
            max_seconds=args.max_seconds, chunk_size=args.chunk_size)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if args.fixture_only or (result["status"] == "PASS" and result["within_local_threshold"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
