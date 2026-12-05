"""Regression coverage for retrieval preparation reuse and chunk invariance."""
import copy
import inspect
import sys
import unittest

from test_audit import snapshot

from vector_result_audit import audit_snapshot, compare_snapshots
from vector_result_audit.audit import _query
from vector_result_audit.context import canonical_context
from vector_result_audit.distance import _normalized
from vector_result_audit.schema import validate_snapshot


def _count_calls(function, callback):
    """Count real function calls without depending on which module imported it."""
    code = function.__code__
    calls = 0

    def profile(frame, event, arg):
        nonlocal calls
        if event == "call" and frame.f_code is code:
            calls += 1

    previous = sys.getprofile()
    sys.setprofile(profile)
    try:
        result = callback()
    finally:
        sys.setprofile(previous)
    return result, calls


def cosine_snapshot():
    return {
        "schema_version": 1,
        "metric": "cosine",
        "k": 2,
        "corpus": [
            {"id": "a", "vector": [100.0, 0.0]},
            {"id": "b", "vector": [0.0, 2.0]},
            {"id": "c", "vector": [3.0, 4.0]},
            {"id": "d", "vector": [-5.0, 0.0]},
        ],
        "queries": [
            {"id": f"q-{index}", "vector": vector, "eligible_ids": None,
             "results": [{"id": "a"}, {"id": "c"}]}
            for index, vector in enumerate(([1.0, 0.0], [0.0, 7.0], [2.0, -3.0]))
        ],
    }


class RetrievalCacheTests(unittest.TestCase):
    def test_compare_validates_and_canonicalizes_each_snapshot_once(self):
        before = snapshot()
        after = snapshot([{"id": "a"}, {"id": "c"}])

        def compare():
            return compare_snapshots(before, after)

        report, validations = _count_calls(validate_snapshot, compare)
        _, canonicalizations = _count_calls(canonical_context, compare)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(validations, 2)
        self.assertEqual(canonicalizations, 2)

    def test_cosine_normalizes_each_corpus_vector_once_not_once_per_query(self):
        data = cosine_snapshot()
        report, normalizations = _count_calls(_normalized, lambda: audit_snapshot(data))
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(normalizations, len(data["corpus"]) + len(data["queries"]))

    def test_audit_results_are_invariant_to_corpus_chunk_boundaries(self):
        self.assertIn("chunk_size", inspect.signature(audit_snapshot).parameters)
        for data in (snapshot(), cosine_snapshot()):
            original = copy.deepcopy(data)
            whole = audit_snapshot(data, chunk_size=10_000)
            for chunk_size in (1, 2, 3, 7):
                with self.subTest(metric=data["metric"], chunk_size=chunk_size):
                    self.assertEqual(audit_snapshot(data, chunk_size=chunk_size), whole)
            self.assertEqual(data, original)

    def test_comparison_results_are_invariant_to_corpus_chunk_boundaries(self):
        self.assertIn("chunk_size", inspect.signature(compare_snapshots).parameters)
        before = cosine_snapshot()
        after = copy.deepcopy(before)
        after["queries"] = [{**query, "results": [{"id": "a"}, {"id": "b"}]}
                            for query in after["queries"]]
        whole = compare_snapshots(before, after, chunk_size=10_000)
        for chunk_size in (1, 3, 5):
            with self.subTest(chunk_size=chunk_size):
                self.assertEqual(compare_snapshots(before, after, chunk_size=chunk_size), whole)

    def test_invalid_chunk_size_is_an_input_error(self):
        from vector_result_audit import InputError

        for value in (0, -1, True, 1.5, "2"):
            with self.subTest(value=value), self.assertRaises(InputError):
                audit_snapshot(snapshot(), chunk_size=value)

    def test_legacy_private_query_entry_point_keeps_uncached_behavior(self):
        data = validate_snapshot(cosine_snapshot())
        expected = audit_snapshot(cosine_snapshot())["queries"]
        actual = [_query(data, query) for query in data["queries"]]
        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
