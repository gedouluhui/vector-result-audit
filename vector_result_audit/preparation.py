"""One validated retrieval context with reusable, numerically equivalent vectors."""
import hashlib
from dataclasses import dataclass

from .context import canonical_bytes, canonical_context
from .distance import _normalized
from .schema import InputError, validate_snapshot


def validate_chunk_size(chunk_size):
    if chunk_size is None:
        return None
    if type(chunk_size) is not int or chunk_size < 1:
        raise InputError("chunk_size: expected a positive integer or null")
    return chunk_size


@dataclass(frozen=True, slots=True)
class PreparedSnapshot:
    """Private validated data and caches scoped to one audit/comparison.

    Cosine vectors are immutable tuples normalized with the same binary64
    policy as ``reference``. Other metrics reuse the validated private lists.
    No cache is shared between calls, so later caller mutation cannot poison it.
    """

    data: dict
    context: dict
    fingerprint: str
    corpus_vectors: tuple
    query_vectors: tuple

    def corpus_chunks(self, chunk_size):
        size = len(self.data["corpus"]) if chunk_size is None else chunk_size
        for start in range(0, len(self.data["corpus"]), size):
            end = start + size
            yield self.data["corpus"][start:end], self.corpus_vectors[start:end]


def prepare_snapshot(data, *, max_work):
    """Validate once, canonicalize once, and cache vectors where safe."""
    validated = validate_snapshot(data, max_work=max_work)
    context = canonical_context(validated)
    fingerprint = hashlib.sha256(canonical_bytes(context)).hexdigest()
    if validated["metric"] == "cosine":
        corpus_vectors = tuple(tuple(_normalized(item["vector"])) for item in validated["corpus"])
        query_vectors = tuple(tuple(_normalized(query["vector"])) for query in validated["queries"])
    else:
        corpus_vectors = tuple(item["vector"] for item in validated["corpus"])
        query_vectors = tuple(query["vector"] for query in validated["queries"])
    return PreparedSnapshot(validated, context, fingerprint, corpus_vectors, query_vectors)
