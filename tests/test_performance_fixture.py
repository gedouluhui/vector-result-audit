"""The local benchmark fixture is fixed, deterministic, and within the default budget."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "benchmark_retrieval.py"


def _fixture_metadata():
    result = subprocess.run([sys.executable, str(SCRIPT), "--fixture-only"], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def test_performance_fixture_has_fixed_10k_50_10_shape():
    metadata = _fixture_metadata()
    assert metadata["documents"] == 10_000
    assert metadata["queries"] == 50
    assert metadata["dimensions"] == 10
    assert metadata["k"] == 10
    assert metadata["scalar_work_per_snapshot"] == 5_000_000
    assert metadata["default_max_seconds"] == 30.0


def test_performance_fixture_is_deterministic():
    first = _fixture_metadata()
    second = _fixture_metadata()
    assert first == second
    assert len(first["fixture_sha256"]) == 64
