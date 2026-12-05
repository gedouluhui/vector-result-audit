"""Third-round CLI/API capture and promotion contracts (TDD red first)."""
import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_audit import snapshot

from vector_result_audit import InputError

ROOT = Path(__file__).resolve().parents[1]


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8", newline="\n")
    return path


def comparable_pair():
    return (snapshot([{"id": "a"}, {"id": "b"}], min_recall=1.0),
            snapshot([{"id": "a"}, {"id": "c"}], min_recall=1.0))


class CaptureManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.before, self.after = comparable_pair()
        self.baseline = write_json(self.folder / "baseline.json", self.before)
        self.candidate = write_json(self.folder / "candidate.json", self.after)
        self.manifest = self.folder / "capture-manifest.json"
        self.capture = {"capture_id": "run-before", "captured_at": "2026-01-01T00:00:00+08:00",
                        "producer": "offline-test", "parameters": {"purpose": "contract"}}

    def invoke(self, *args):
        return subprocess.run([sys.executable, "-m", "vector_result_audit", *map(str, args)],
                              cwd=self.folder, env=dict(os.environ, PYTHONPATH=str(ROOT)),
                              capture_output=True, text=True, encoding="utf-8", timeout=30)

    def test_api_hashes_exact_bytes_and_writes_relative_vector_free_manifest(self):
        from vector_result_audit import capture_manifest
        # Whitespace is significant to byte identity even though JSON values are equal.
        raw = self.candidate.read_bytes() + b"\n"
        self.candidate.write_bytes(raw)
        result = capture_manifest(self.baseline, self.candidate, self.manifest,
                                  baseline_capture=self.capture,
                                  candidate_capture={**self.capture, "capture_id": "run-after"})
        self.assertEqual(result["status"], "PASS")
        data = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(data["baseline"]["path"], "baseline.json")
        self.assertEqual(data["candidate"]["path"], "candidate.json")
        self.assertEqual(data["baseline"]["sha256"], sha(self.baseline.read_bytes()))
        self.assertEqual(data["candidate"]["sha256"], sha(raw))
        self.assertEqual(data["baseline"]["capture"]["captured_at"], "2026-01-01T00:00:00+08:00")
        self.assertNotIn('"vector"', self.manifest.read_text(encoding="utf-8"))

    def test_capture_rejects_snapshots_outside_manifest_directory_tree(self):
        from vector_result_audit import capture_manifest
        source = self.folder / "source"
        source.mkdir()
        self.baseline = self.baseline.rename(source / "baseline.json")
        self.candidate = self.candidate.rename(source / "candidate.json")
        output = self.folder / "evidence" / "manifest.json"
        output.parent.mkdir()
        with self.assertRaisesRegex(InputError, "manifest directory|relative path"):
            capture_manifest(self.baseline, self.candidate, output)
        self.assertFalse(output.exists())

    def test_capture_round_trips_snapshots_in_manifest_subdirectory(self):
        from vector_result_audit import capture_manifest
        from vector_result_audit.capture import load_manifest, verified_pair
        output = self.folder / "evidence" / "manifest.json"
        source = output.parent / "source"
        source.mkdir(parents=True)
        self.baseline = self.baseline.rename(source / "baseline.json")
        self.candidate = self.candidate.rename(source / "candidate.json")
        capture_manifest(self.baseline, self.candidate, output)
        data = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(data["baseline"]["path"], "source/baseline.json")
        self.assertEqual(data["candidate"]["path"], "source/candidate.json")
        manifest, _ = load_manifest(output)
        self.assertEqual(set(verified_pair(manifest)), {"baseline", "candidate"})

    def test_loader_rejects_nonportable_and_escaping_snapshot_paths(self):
        from vector_result_audit import capture_manifest
        from vector_result_audit.capture import load_manifest
        capture_manifest(self.baseline, self.candidate, self.manifest)
        original = json.loads(self.manifest.read_text(encoding="utf-8"))
        for invalid in ("../baseline.json", str(self.baseline.resolve()), "source/../../baseline.json",
                        "source\\baseline.json"):
            changed = copy.deepcopy(original)
            changed["baseline"]["path"] = invalid
            write_json(self.manifest, changed)
            with self.subTest(path=invalid), self.assertRaisesRegex(InputError, "relative path"):
                load_manifest(self.manifest)

    def test_capture_rejects_incomparable_contexts(self):
        from vector_result_audit import capture_manifest
        self.after["corpus"][0]["vector"] = [2]
        write_json(self.candidate, self.after)
        with self.assertRaisesRegex(InputError, "incomparable corpus"):
            capture_manifest(self.baseline, self.candidate, self.manifest)
        self.assertFalse(self.manifest.exists())

    def test_capture_rejects_aliases_and_output_clobber(self):
        from vector_result_audit import capture_manifest
        with self.assertRaisesRegex(InputError, "alias"):
            capture_manifest(self.baseline, self.baseline, self.manifest)
        with self.assertRaisesRegex(InputError, "alias"):
            capture_manifest(self.baseline, self.candidate, self.baseline, force=True)
        self.manifest.write_bytes(b"sentinel")
        with self.assertRaises(InputError):
            capture_manifest(self.baseline, self.candidate, self.manifest)
        self.assertEqual(self.manifest.read_bytes(), b"sentinel")
        try:
            os.link(self.baseline, self.folder / "hardlink.json")
        except OSError:
            return
        with self.assertRaisesRegex(InputError, "alias"):
            capture_manifest(self.baseline, self.folder / "hardlink.json", self.folder / "new.json")

    def test_capture_requires_timezone_and_vector_free_parameters(self):
        from vector_result_audit import capture_manifest
        for capture in ({**self.capture, "captured_at": "2026-01-01T00:00:00"},
                        {**self.capture, "parameters": {"vector": [1, 2]}}):
            with self.subTest(capture=capture), self.assertRaises(InputError):
                capture_manifest(self.baseline, self.candidate, self.manifest, baseline_capture=capture)

    def test_workflow_runs_on_version_tags(self):
        workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn("tags:", workflow)
        self.assertIn("'v*'", workflow)

    def test_cli_capture_manifest_and_exact_byte_mutation_error(self):
        p = self.invoke("capture-manifest", self.baseline, self.candidate, self.manifest,
                        "--baseline-capture-id", "before", "--candidate-capture-id", "after",
                        "--captured-at", "2026-01-01T00:00:00Z", "--producer", "cli-test")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["status"], "PASS")
        raw = self.candidate.read_bytes()
        self.candidate.write_bytes(raw + b" ")  # Valid JSON, different exact bytes.
        from vector_result_audit.capture import load_manifest, verified_snapshot
        loaded, _ = load_manifest(self.manifest)
        with self.assertRaisesRegex(InputError, "sha256 mismatch"):
            verified_snapshot(loaded["candidate"], "candidate")
        # Explicit recapture creates a new identity; it does not silently reuse the old hash.
        p = self.invoke("capture-manifest", self.baseline, self.candidate, self.manifest, "--force")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["candidate_sha256"], sha(raw + b" "))


class PromotionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.before, self.after = comparable_pair()
        self.baseline = write_json(self.folder / "baseline.json", self.before)
        self.candidate = write_json(self.folder / "candidate.json", self.after)
        self.manifest = self.folder / "capture-manifest.json"
        from vector_result_audit import capture_manifest
        capture_manifest(self.baseline, self.candidate, self.manifest)
        from vector_result_audit.pytest_plugin import run_retrieval_gate
        self.artifact_dir = self.folder / "gate"
        self.artifact = run_retrieval_gate(self.manifest, self.artifact_dir)["status"]
        self.artifact_json = self.artifact_dir / "retrieval-regression.json"
        self.output = self.folder / "promoted"

    def write_canonical(self, path, data):
        from vector_result_audit.capture import json_text
        path.write_text(json_text(data), encoding="utf-8", newline="\n")

    def promote(self):
        from vector_result_audit import promote_artifact
        return promote_artifact(self.artifact_json, self.manifest, self.output)

    def test_api_promotes_pass_with_hash_bound_vector_free_evidence(self):
        result = self.promote()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["artifact_sha256"], sha(self.artifact_json.read_bytes()))
        promoted = json.loads((self.output / "retrieval-regression.json").read_text(encoding="utf-8"))
        self.assertEqual(promoted["status"], "PASS")
        self.assertEqual(promoted["comparison"]["candidate_input_sha256"], sha(self.candidate.read_bytes()))
        self.assertNotIn('"vector"', (self.output / "retrieval-regression.json").read_text(encoding="utf-8"))
        self.assertTrue((self.output / "retrieval-regression.html").is_file())
        receipt = json.loads((self.output / "promotion.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["manifest_sha256"], sha(self.manifest.read_bytes()))
        self.assertNotIn('"vector"', (self.output / "promotion.json").read_text(encoding="utf-8"))

    def test_one_byte_mutation_of_every_bound_file_is_error(self):
        originals = {path: path.read_bytes() for path in
                     (self.manifest, self.baseline, self.candidate, self.artifact_json)}
        for path, raw in originals.items():
            with self.subTest(path=path.name):
                changed = bytearray(raw)
                changed[len(changed) // 2] ^= 1
                path.write_bytes(changed)
                try:
                    with self.assertRaisesRegex(InputError, "sha256|manifest|JSON|UTF-8"):
                        self.promote()
                finally:
                    path.write_bytes(raw)

    def test_rejects_fail_artifact_and_stale_artifact_bindings(self):
        artifact = json.loads(self.artifact_json.read_text(encoding="utf-8"))
        for mutation in ("fail", "manifest", "candidate"):
            changed = copy.deepcopy(artifact)
            if mutation == "fail":
                changed["status"] = "FAIL"
            elif mutation == "manifest":
                changed["manifest_sha256"] = "0" * 64
            else:
                changed["comparison"]["candidate_input_sha256"] = "0" * 64
            write_json(self.artifact_json, changed)
            with self.subTest(mutation=mutation), self.assertRaises(InputError):
                self.promote()
        self.assertFalse(self.output.exists())

    def test_promotion_rejects_non_schema_binding_fields_recursively(self):
        original = json.loads(self.artifact_json.read_text(encoding="utf-8"))
        for key, value in (("vector", [0.0, 1.0]), ("unexpected", {"nested": True})):
            artifact = copy.deepcopy(original)
            artifact["inputs"]["baseline"][key] = value
            self.write_canonical(self.artifact_json, artifact)
            with self.subTest(field=key), self.assertRaisesRegex(
                    InputError, "baseline input|binding|fields|vectors|unknown keys"):
                self.promote()
            self.assertFalse(self.output.exists())

    def test_promotion_rejects_bool_int_provenance_mismatch(self):
        from vector_result_audit import capture_manifest
        from vector_result_audit.pytest_plugin import run_retrieval_gate
        capture = {"capture_id": "typed", "captured_at": "2026-01-01T00:00:00Z",
                   "producer": "offline-test", "parameters": {"n": 1}}
        capture_manifest(self.baseline, self.candidate, self.manifest, force=True,
                         baseline_capture=capture, candidate_capture=capture)
        run_retrieval_gate(self.manifest, self.artifact_dir)
        artifact = json.loads(self.artifact_json.read_text(encoding="utf-8"))
        artifact["provenance"]["baseline"]["parameters"]["n"] = True
        self.write_canonical(self.artifact_json, artifact)
        with self.assertRaisesRegex(InputError, "provenance"):
            self.promote()
        self.assertFalse(self.output.exists())

    def test_promotion_rejects_bool_int_comparison_evidence_mismatch(self):
        artifact = json.loads(self.artifact_json.read_text(encoding="utf-8"))
        self.assertEqual(artifact["comparison"]["summary"]["query_count"], 1)
        artifact["comparison"]["summary"]["query_count"] = True
        self.write_canonical(self.artifact_json, artifact)
        with self.assertRaisesRegex(InputError, "comparison"):
            self.promote()
        self.assertFalse(self.output.exists())

    def test_promotion_rejects_output_aliases_and_clobber(self):
        with self.assertRaisesRegex(InputError, "alias"):
            from vector_result_audit import promote_artifact
            promote_artifact(self.artifact_json, self.manifest, self.folder,
                             outputs=(self.manifest,))
        from vector_result_audit import promote_artifact
        with self.assertRaisesRegex(InputError, "alias"):
            promote_artifact(self.artifact_json, self.manifest, self.artifact_dir)
        self.promote()
        with self.assertRaises(InputError):
            self.promote()

    def test_promote_stdout_alias_to_mutated_candidate_cannot_append(self):
        original = self.candidate.read_bytes()
        self.candidate.write_bytes(original + b" ")
        command = [sys.executable, "-m", "vector_result_audit", "promote", str(self.artifact_json),
                   "--manifest", str(self.manifest), "--out", str(self.output)]
        with self.candidate.open("ab") as dest:
            p = subprocess.run(command, cwd=self.folder, env=dict(os.environ, PYTHONPATH=str(ROOT)),
                               stdout=dest, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self.candidate.read_bytes(), original + b" ")
        self.assertEqual(json.loads(p.stderr)["status"], "ERROR")

    def test_malformed_manifest_stdout_alias_to_discovered_candidate_cannot_append(self):
        self.manifest.write_bytes(self.manifest.read_bytes().rstrip()[:-1])  # Invalid JSON; paths remain discoverable.
        original = self.candidate.read_bytes()
        command = [sys.executable, "-m", "vector_result_audit", "promote", str(self.artifact_json),
                   "--manifest", str(self.manifest), "--out", str(self.output)]
        with self.candidate.open("ab") as dest:
            p = subprocess.run(command, cwd=self.folder, env=dict(os.environ, PYTHONPATH=str(ROOT)),
                               stdout=dest, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self.candidate.read_bytes(), original)
        self.assertEqual(json.loads(p.stderr)["status"], "ERROR")

    def test_escaped_manifest_path_key_cannot_append_error_to_stdout_candidate(self):
        raw = self.manifest.read_bytes().replace(
            b'"path": "candidate.json"', b'"pa\\u0074h": "candidate.json"')
        self.manifest.write_bytes(raw.rstrip()[:-1])  # Invalid JSON; candidate key uses a valid JSON escape.
        original = self.candidate.read_bytes()
        command = [sys.executable, "-m", "vector_result_audit", "promote", str(self.artifact_json),
                   "--manifest", str(self.manifest), "--out", str(self.output)]
        with self.candidate.open("ab") as dest:
            p = subprocess.run(command, cwd=self.folder, env=dict(os.environ, PYTHONPATH=str(ROOT)),
                               stdout=dest, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(self.candidate.read_bytes(), original)
        self.assertEqual(json.loads(p.stderr)["status"], "ERROR")

    def test_cli_promote_success_and_mutation_error(self):
        p = subprocess.run([sys.executable, "-m", "vector_result_audit", "promote",
                            str(self.artifact_json), "--manifest", str(self.manifest),
                            "--out", str(self.output)], cwd=self.folder,
                           env=dict(os.environ, PYTHONPATH=str(ROOT)), capture_output=True,
                           text=True, encoding="utf-8", timeout=30)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(json.loads(p.stdout)["status"], "PASS")
        raw = self.candidate.read_bytes()
        self.candidate.write_bytes(raw + b" ")
        p = subprocess.run([sys.executable, "-m", "vector_result_audit", "promote",
                            str(self.artifact_json), "--manifest", str(self.manifest),
                            "--out", str(self.folder / "bad")], cwd=self.folder,
                           env=dict(os.environ, PYTHONPATH=str(ROOT)), capture_output=True,
                           text=True, encoding="utf-8", timeout=30)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)["status"], "ERROR")


class ManifestDiscoveryTests(unittest.TestCase):
    def test_truncated_manifest_discovers_escaped_path_fields_not_unrelated_strings(self):
        from vector_result_audit.capture import discover_manifest_paths

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            manifest = folder / "capture-manifest.json"
            manifest.write_bytes(
                b'{"note":"literal \\"path\\": \\"decoy.json\\"",'
                b'"pa\\u0074hology":"also-decoy.json",'
                b'"baseline":{"\\u0070ath":"baseline\\u002ejson"},'
                b'"candidate":{"pa\\u0074h":"nested/candidate\\u002ejson"}'
            )  # Truncated, but complete path fields remain.
            self.assertEqual(discover_manifest_paths(manifest), [
                (folder / "baseline.json").resolve(),
                (folder / "nested" / "candidate.json").resolve(),
            ])

    def test_manifest_discovery_rejects_oversized_input_before_parsing(self):
        from vector_result_audit.capture import MAX_BYTES, discover_manifest_paths

        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "capture-manifest.json"
            with manifest.open("wb") as stream:
                stream.write(b'{"path":"candidate.json"}')
                stream.truncate(MAX_BYTES + 1)
            self.assertEqual(discover_manifest_paths(manifest), [])


if __name__ == "__main__":
    unittest.main()
