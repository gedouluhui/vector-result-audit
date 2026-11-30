"""End-to-end tests for the explicit pytest retrieval regression plugin."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from test_audit import snapshot

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = "vector_result_audit.pytest_plugin"
ARTIFACT_JSON = "retrieval-regression.json"
ARTIFACT_HTML = "retrieval-regression.html"


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _capture(capture_id, producer="offline-test"):
    return {"capture_id": capture_id, "captured_at": "2026-01-01T00:00:00Z",
            "producer": producer, "parameters": {"fixture": capture_id}}


def _write_manifest(folder, before, after, *, producer="offline-test"):
    baseline = folder / "baseline.json"
    candidate = folder / "candidate.json"
    baseline.write_text(json.dumps(before), encoding="utf-8")
    candidate.write_text(json.dumps(after), encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "baseline": {"path": baseline.name, "sha256": _sha(baseline),
                     "capture": _capture("baseline", producer)},
        "candidate": {"path": candidate.name, "sha256": _sha(candidate),
                      "capture": _capture("candidate", producer)},
    }
    path = folder / "capture-manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def _run_gate(folder, manifest, artifact_dir=None):
    target = folder / "test_gate_target.py"
    marker = folder / "target-ran.txt"
    target.write_text(
        "import os\nfrom pathlib import Path\n"
        "def test_target_runs_after_a_passing_gate():\n"
        f"    Path(os.environ['GATE_MARKER']).write_text('ran', encoding='utf-8')\n"
        "    assert True\n",
        encoding="utf-8",
    )
    artifacts = Path(artifact_dir) if artifact_dir is not None else folder / "artifacts"
    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
               PYTHONIOENCODING="utf-8", GATE_MARKER=str(marker))
    command = [sys.executable, "-m", "pytest", "-p", PLUGIN,
               "--retrieval-manifest", str(manifest),
               "--retrieval-artifact-dir", str(artifacts), "-q", str(target)]
    result = subprocess.run(command, cwd=folder, env=env, capture_output=True,
                            text=True, encoding="utf-8", timeout=30)
    return result, artifacts, marker


def _comparable_pair():
    before = snapshot([{"id": "a"}, {"id": "b"}], min_recall=1.0)
    after = snapshot([{"id": "a"}, {"id": "c"}], min_recall=1.0)
    return before, after


def test_comparable_retrieval_capture_passes_and_runs_target_tests(tmp_path):
    before, after = _comparable_pair()
    manifest = _write_manifest(tmp_path, before, after)
    result, artifacts, marker = _run_gate(tmp_path, manifest)
    assert result.returncode == 0, result.stdout + result.stderr
    assert marker.read_text(encoding="utf-8") == "ran"
    report = json.loads((artifacts / ARTIFACT_JSON).read_text(encoding="utf-8"))
    assert report["status"] == "PASS"
    assert report["comparison"]["status"] == "PASS"
    assert (artifacts / ARTIFACT_HTML).is_file()


def test_incomparable_capture_is_error_and_emits_provenance_artifact(tmp_path):
    before, after = _comparable_pair()
    after["corpus"][0]["vector"] = [2]
    manifest = _write_manifest(tmp_path, before, after)
    result, artifacts, marker = _run_gate(tmp_path, manifest)
    assert result.returncode == 2, result.stdout + result.stderr
    assert not marker.exists()
    report = json.loads((artifacts / ARTIFACT_JSON).read_text(encoding="utf-8"))
    assert report["status"] == "ERROR"
    assert "incomparable corpus" in report["error"]
    assert report["comparison"] is None
    assert report["manifest_sha256"] == _sha(manifest)
    assert report["inputs"]["baseline"]["sha256"] == _sha(tmp_path / "baseline.json")
    assert report["inputs"]["candidate"]["sha256"] == _sha(tmp_path / "candidate.json")
    assert report["provenance"]["baseline"]["capture_id"] == "baseline"
    assert report["provenance"]["candidate"]["parameters"] == {"fixture": "candidate"}
    html = (artifacts / ARTIFACT_HTML).read_text(encoding="utf-8")
    assert "incomparable corpus" in html
    assert "baseline" in html


def test_missing_strict_neighbor_fails_gate_and_artifact_has_evidence(tmp_path):
    before = snapshot([{"id": "a"}, {"id": "b"}], min_recall=1.0)
    after = snapshot([{"id": "b"}, {"id": "c"}], min_recall=1.0)
    producer = '<script>alert("untrusted")</script>'
    manifest = _write_manifest(tmp_path, before, after, producer=producer)
    result, artifacts, marker = _run_gate(tmp_path, manifest)
    assert result.returncode == 1, result.stdout + result.stderr
    assert not marker.exists()
    report = json.loads((artifacts / ARTIFACT_JSON).read_text(encoding="utf-8"))
    assert report["status"] == "FAIL"
    comparison = report["comparison"]
    assert comparison["queries"][0]["recall_delta"] == -0.5
    candidate_query = comparison["candidate_audit"]["queries"][0]
    assert candidate_query["missing_strict_count"] == 1
    assert candidate_query["missing_strict_witnesses"][0]["id"] == "a"
    assert report["provenance"]["baseline"]["producer"] == producer
    serialized = json.dumps(report, allow_nan=False)
    assert '"vector"' not in serialized
    html = (artifacts / ARTIFACT_HTML).read_text(encoding="utf-8")
    assert "Missing strictly-better neighbors" in html
    assert "&lt;script&gt;" in html
    assert "<script>" not in html
    assert report["manifest_sha256"] in html


def test_changed_capture_bytes_do_not_bypass_manifest_hash(tmp_path):
    before, after = _comparable_pair()
    manifest = _write_manifest(tmp_path, before, after)
    (tmp_path / "candidate.json").write_text(json.dumps(after) + "\n", encoding="utf-8")
    result, artifacts, marker = _run_gate(tmp_path, manifest)
    assert result.returncode == 2, result.stdout + result.stderr
    assert not marker.exists()
    report = json.loads((artifacts / ARTIFACT_JSON).read_text(encoding="utf-8"))
    assert report["status"] == "ERROR"
    assert "sha256" in report["error"].lower()
    assert report["inputs"]["candidate"]["path"].endswith("candidate.json")


def test_manifest_and_snapshot_reads_are_bounded_before_allocation(tmp_path, monkeypatch):
    from pathlib import Path
    from vector_result_audit import pytest_plugin as plugin

    before, after = _comparable_pair()
    manifest = _write_manifest(tmp_path, before, after)
    original_open = Path.open
    reads = []

    class TrackedStream:
        def __init__(self, stream):
            self.stream = stream
        def __enter__(self):
            self.stream.__enter__()
            return self
        def __exit__(self, *args):
            return self.stream.__exit__(*args)
        def read(self, size=-1):
            reads.append(size)
            return self.stream.read(size)

    def tracked_open(path, *args, **kwargs):
        return TrackedStream(original_open(path, *args, **kwargs))

    monkeypatch.setattr(Path, 'open', tracked_open)
    loaded, _ = plugin.load_manifest(manifest)
    plugin._verified_snapshot(loaded['baseline'], 'baseline', 1000000)
    assert reads and all(0 <= size <= plugin.MAX_BYTES + 1 for size in reads), reads


def test_artifact_second_publication_failure_restores_old_pair(tmp_path, monkeypatch):
    from vector_result_audit import pytest_plugin as plugin

    artifacts = tmp_path / 'artifacts'
    artifacts.mkdir()
    json_path = artifacts / plugin.ARTIFACT_JSON
    html_path = artifacts / plugin.ARTIFACT_HTML
    json_path.write_text('old-json', encoding='utf-8')
    html_path.write_text('old-html', encoding='utf-8')
    artifact = {'schema_version': 1, 'artifact_type': 'pytest_retrieval_gate',
                'tool_version': 'test', 'status': 'ERROR', 'manifest_sha256': '0' * 64,
                'provenance': {}, 'inputs': {}, 'comparison': None, 'error': 'injected'}
    import os
    original_replace = os.replace
    calls = 0
    def fail_second(source, destination):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError('injected second artifact publication failure')
        return original_replace(source, destination)
    monkeypatch.setattr(os, 'replace', fail_second)
    with pytest.raises(OSError):
        plugin._write_artifact(artifact, artifacts, [])
    assert json_path.read_text(encoding='utf-8') == 'old-json'
    assert html_path.read_text(encoding='utf-8') == 'old-html'
    assert sorted(path.name for path in artifacts.iterdir()) == [plugin.ARTIFACT_HTML, plugin.ARTIFACT_JSON]


def test_artifact_second_publication_failure_removes_new_pair(tmp_path, monkeypatch):
    from vector_result_audit import pytest_plugin as plugin

    artifacts = tmp_path / 'artifacts'
    artifacts.mkdir()
    artifact = {'schema_version': 1, 'artifact_type': 'pytest_retrieval_gate',
                'tool_version': 'test', 'status': 'ERROR', 'manifest_sha256': '0' * 64,
                'provenance': {}, 'inputs': {}, 'comparison': None, 'error': 'injected'}
    import os
    original_replace = os.replace
    calls = 0
    def fail_second(source, destination):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError('injected second artifact publication failure')
        return original_replace(source, destination)
    monkeypatch.setattr(os, 'replace', fail_second)
    with pytest.raises(OSError):
        plugin._write_artifact(artifact, artifacts, [])
    assert list(artifacts.iterdir()) == []


def test_repository_readme_manifest_is_hash_bound_and_comparable(tmp_path):
    from vector_result_audit.pytest_plugin import run_retrieval_gate

    manifest = ROOT / "tests" / "fixtures" / "retrieval" / "capture-manifest.json"
    report = run_retrieval_gate(manifest, tmp_path / "artifacts")
    assert report["status"] == "PASS", report["error"]
    assert report["comparison"]["queries"][0]["recall_delta"] == 0.0
    assert (tmp_path / "artifacts" / ARTIFACT_HTML).is_file()


def test_malformed_manifest_cannot_replace_discovered_snapshot_at_artifact_path(tmp_path):
    before, after = _comparable_pair()
    artifacts = tmp_path / "plugin-gate"
    artifacts.mkdir()
    candidate = artifacts / ARTIFACT_JSON
    candidate.write_text(json.dumps(after), encoding="utf-8")
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps(before), encoding="utf-8")
    manifest = tmp_path / "capture-manifest.json"
    manifest.write_text(json.dumps({
        "schema_version": 1,
        "baseline": {"path": baseline.name, "sha256": _sha(baseline),
                     "capture": _capture("baseline")},
        "candidate": {"path": "plugin-gate/" + ARTIFACT_JSON, "sha256": _sha(candidate),
                      "capture": _capture("candidate")},
    }), encoding="utf-8")
    manifest.write_bytes(manifest.read_bytes().rstrip()[:-1])  # Truncated; paths remain discoverable.
    original = candidate.read_bytes()

    result, _, marker = _run_gate(tmp_path, manifest, artifacts)

    assert result.returncode == 2, result.stdout + result.stderr
    assert "retrieval gate: ERROR" in result.stdout
    assert not marker.exists()
    assert candidate.read_bytes() == original
    assert not (artifacts / ARTIFACT_HTML).exists()


def test_manifest_requires_capture_provenance(tmp_path):
    before, after = _comparable_pair()
    manifest = _write_manifest(tmp_path, before, after)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    del data["baseline"]["capture"]
    manifest.write_text(json.dumps(data), encoding="utf-8")
    result, artifacts, marker = _run_gate(tmp_path, manifest)
    assert result.returncode == 2, result.stdout + result.stderr
    assert not marker.exists()
    report = json.loads((artifacts / ARTIFACT_JSON).read_text(encoding="utf-8"))
    assert report["status"] == "ERROR"
    assert "capture" in report["error"]
