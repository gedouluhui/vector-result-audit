"""Dependency-free, byte-bound capture manifests and PASS-artifact promotion."""
import hashlib
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

from .audit import VERSION
from .compare import compare_snapshots
from .output import aliases, atomic_write, preflight
from .report_compare import render_comparison_html
from .schema import DEFAULT_MAX_WORK, MAX_BYTES, InputError, _fields, _identifier, parse_snapshot

SHA256 = re.compile(r"[0-9a-f]{64}\Z")
ARTIFACT_JSON = "retrieval-regression.json"
ARTIFACT_HTML = "retrieval-regression.html"
PROMOTION_JSON = "promotion.json"


def json_text(value):
    return json.dumps(value, indent=2, ensure_ascii=True, allow_nan=False) + "\n"


def _type_strict_equal(left, right):
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(
            _type_strict_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _type_strict_equal(a, b) for a, b in zip(left, right, strict=True))
    return left == right


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError(f"duplicate manifest JSON key: {key!r}")
        result[key] = value
    return result


def _reject_constant(value):
    raise InputError(f"nonfinite manifest JSON literal: {value}")


def _read_limited(path, limit=MAX_BYTES):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(limit + 1)
    except OSError as exc:
        raise InputError(f"cannot read {Path(path).name}: {exc}") from exc
    if len(raw) > limit:
        raise InputError(f"{Path(path).name} exceeds {limit} byte limit")
    return raw


def _decode_json(raw, label):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=_reject_constant)
    except (UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, InputError):
            raise
        raise InputError(f"invalid UTF-8 {label} JSON: {exc}") from exc


def _no_vectors(value, path="capture.parameters"):
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise InputError(f"{path}: object keys must be strings")
            if key in {"vector", "vectors"}:
                raise InputError(f"{path}: manifests must not contain vectors")
            _no_vectors(item, path + "." + key)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _no_vectors(item, f"{path}[{index}]")
    elif isinstance(value, float) and not math.isfinite(value):
        raise InputError(f"{path}: nonfinite numbers are not supported")


def capture_metadata(value, path="capture"):
    """Validate caller-declared provenance without treating it as trusted proof."""
    _fields(value, {"capture_id", "captured_at", "producer"}, {"parameters"}, path)
    capture_id = _identifier(value["capture_id"], path + ".capture_id")
    producer = _identifier(value["producer"], path + ".producer")
    captured_at = value["captured_at"]
    if not isinstance(captured_at, str):
        raise InputError(path + ".captured_at: expected an ISO 8601 string")
    try:
        parsed = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InputError(path + ".captured_at: expected an ISO 8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InputError(path + ".captured_at: timestamp must include a timezone")
    parameters = value.get("parameters", {})
    if not isinstance(parameters, dict):
        raise InputError(path + ".parameters: expected an object")
    _no_vectors(parameters)
    try:
        json_text(parameters)
    except (TypeError, ValueError, RecursionError) as exc:
        raise InputError(path + ".parameters: expected finite JSON-safe values") from exc
    return {"capture_id": capture_id, "captured_at": captured_at,
            "producer": producer, "parameters": parameters}


def default_capture(side):
    return {"capture_id": side, "captured_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "producer": "vector-result-audit", "parameters": {}}


def _portable_relative_parts(value, path):
    relative = _identifier(value, path)
    posix = PurePosixPath(relative)
    windows = PureWindowsPath(relative)
    if (posix.is_absolute() or windows.drive or windows.root or ".." in posix.parts or not posix.parts or
            "\\" in relative or "\x00" in relative or relative in {".", ""}):
        raise InputError(path + ": expected a portable relative path without '..'")
    return posix.parts


def relative_path(path, directory):
    try:
        value = os.path.relpath(Path(path).resolve(), Path(directory).resolve())
        value = PurePosixPath(*Path(value).parts).as_posix()
    except (OSError, ValueError) as exc:
        raise InputError(f"cannot make snapshot path relative to manifest: {exc}") from exc
    return PurePosixPath(*_portable_relative_parts(value, "snapshot path")).as_posix()


def _manifest_entry(value, path, directory):
    _fields(value, {"path", "sha256", "capture"}, set(), path)
    parts = _portable_relative_parts(value["path"], path + ".path")
    digest = value["sha256"]
    if not isinstance(digest, str) or SHA256.fullmatch(digest) is None:
        raise InputError(path + ".sha256: expected 64 lowercase hexadecimal characters")
    try:
        target = (Path(directory) / Path(*parts)).resolve()
        target.relative_to(Path(directory).resolve())
    except (OSError, ValueError) as exc:
        raise InputError(path + ".path: snapshot must remain within the manifest directory tree") from exc
    return {"path": str(target), "sha256": digest,
            "capture": capture_metadata(value["capture"], path + ".capture")}


def load_manifest(path):
    """Return (normalized manifest, exact manifest bytes SHA256)."""
    path = Path(path)
    raw = _read_limited(path)
    value = _decode_json(raw, "manifest")
    _fields(value, {"schema_version", "baseline", "candidate"}, set(), "manifest")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise InputError("manifest.schema_version: expected integer 1")
    manifest = {"schema_version": 1,
                "baseline": _manifest_entry(value["baseline"], "baseline", path.parent),
                "candidate": _manifest_entry(value["candidate"], "candidate", path.parent)}
    if aliases(Path(manifest["baseline"]["path"]), Path(manifest["candidate"]["path"])):
        raise InputError("baseline and candidate capture paths alias; distinct captures are required")
    return manifest, hashlib.sha256(raw).hexdigest()


def discover_manifest_paths(path):
    """Best-effort input discovery for stdout protection when a manifest is malformed."""
    path = Path(path)
    try:
        text = _read_limited(path).decode("utf-8")
    except (InputError, UnicodeError):
        return []
    discovered = []
    for match in re.finditer(r'("(?:[^"\\]|\\.)*")\s*:\s*("(?:[^"\\]|\\.)*")', text):
        try:
            key = json.loads(match.group(1))
            value = json.loads(match.group(2))
        except (ValueError, RecursionError):
            continue
        if key != "path" or not isinstance(value, str) or not value or "\x00" in value:
            continue
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = path.parent / candidate
        try:
            discovered.append(candidate.resolve())
        except (OSError, ValueError):
            continue
    return discovered


def verified_snapshot(entry, side, max_work=DEFAULT_MAX_WORK):
    raw = _read_limited(Path(entry["path"]))
    actual = hashlib.sha256(raw).hexdigest()
    if actual != entry["sha256"]:
        raise InputError(f"{side} capture sha256 mismatch: manifest has {entry['sha256']}, bytes have {actual}")
    return parse_snapshot(raw, max_work=max_work)


def verified_pair(manifest, max_work=DEFAULT_MAX_WORK):
    return {side: verified_snapshot(manifest[side], side, max_work) for side in ("baseline", "candidate")}


def capture_manifest(baseline, candidate, manifest_path, *, baseline_capture=None,
                     candidate_capture=None, max_work=DEFAULT_MAX_WORK, force=False):
    """Write a vector-free manifest after validating comparable exact snapshot bytes."""
    baseline, candidate, manifest_path = Path(baseline), Path(candidate), Path(manifest_path)
    if aliases(baseline, candidate):
        raise InputError("baseline and candidate snapshot paths alias; distinct captures are required")
    if aliases(manifest_path, baseline) or aliases(manifest_path, candidate):
        raise InputError("manifest output aliases a snapshot input")
    preflight([manifest_path], [baseline, candidate], force)
    entries, snapshots = {}, {}
    for side, source, metadata in (("baseline", baseline, baseline_capture),
                                   ("candidate", candidate, candidate_capture)):
        raw = _read_limited(source)
        digest = hashlib.sha256(raw).hexdigest()
        entries[side] = {"path": relative_path(source, manifest_path.parent), "sha256": digest,
                         "capture": capture_metadata(default_capture(side) if metadata is None else metadata,
                                                     side + ".capture")}
        snapshots[side] = parse_snapshot(raw, max_work=max_work)
    compare_snapshots(snapshots["baseline"], snapshots["candidate"], max_work=max_work)
    manifest = {"schema_version": 1, **entries}
    text = json_text(manifest)
    atomic_write(manifest_path, text, force)
    return {"status": "PASS", "manifest_path": str(manifest_path.resolve()),
            "manifest_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "baseline_sha256": entries["baseline"]["sha256"],
            "candidate_sha256": entries["candidate"]["sha256"]}


def _bound_comparison(manifest, manifest_hash, max_work, max_recall_drop):
    snapshots = verified_pair(manifest, max_work=max_work)
    comparison = compare_snapshots(snapshots["baseline"], snapshots["candidate"],
                                   max_recall_drop=max_recall_drop, max_work=max_work)
    comparison.update({"manifest_sha256": manifest_hash,
                       "baseline_input_sha256": manifest["baseline"]["sha256"],
                       "candidate_input_sha256": manifest["candidate"]["sha256"],
                       "baseline_capture": manifest["baseline"]["capture"],
                       "candidate_capture": manifest["candidate"]["capture"]})
    return comparison


def _canonical_artifact(raw, label):
    artifact = _decode_json(raw, label)
    try:
        canonical = json_text(artifact).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise InputError(f"{label}: expected finite JSON-safe values") from exc
    if raw != canonical:
        raise InputError(f"{label} sha256 binding requires canonical artifact bytes; reformatting is a mutation")
    return artifact


def promote_artifact(artifact_path, manifest_path, output_dir, *, outputs=None,
                     max_work=DEFAULT_MAX_WORK, max_recall_drop=None, force=False):
    """Promote a canonical PASS pytest artifact only while all captured bytes still match.

    Evidence is regenerated from the verified snapshots, never copied from untrusted JSON/HTML.
    """
    artifact_path, manifest_path, output_dir = Path(artifact_path), Path(manifest_path), Path(output_dir)
    if aliases(artifact_path, manifest_path):
        raise InputError("artifact and capture manifest paths alias")
    artifact_raw = _read_limited(artifact_path)
    artifact_hash = hashlib.sha256(artifact_raw).hexdigest()
    artifact = _canonical_artifact(artifact_raw, "artifact")
    _fields(artifact, {"schema_version", "artifact_type", "status", "manifest_sha256",
                       "provenance", "inputs", "comparison", "error"},
            {"tool_version"}, "artifact")
    if type(artifact["schema_version"]) is not int or artifact["schema_version"] != 1:
        raise InputError("artifact.schema_version: expected integer 1")
    if artifact["artifact_type"] != "pytest_retrieval_gate":
        raise InputError("artifact.artifact_type: expected pytest_retrieval_gate")
    if artifact["status"] != "PASS" or artifact["comparison"] is None or artifact["error"] is not None:
        raise InputError("promotion requires a PASS artifact with a comparison and no error")
    _no_vectors(artifact, "artifact")

    manifest, manifest_hash = load_manifest(manifest_path)
    if artifact["manifest_sha256"] != manifest_hash:
        raise InputError("artifact manifest sha256 mismatch: capture manifest bytes have changed")
    if not isinstance(artifact["inputs"], dict) or set(artifact["inputs"]) != {"baseline", "candidate"}:
        raise InputError("artifact.inputs: expected baseline and candidate bindings")
    expected_provenance = {side: manifest[side]["capture"] for side in ("baseline", "candidate")}
    if (not isinstance(artifact["provenance"], dict) or
            set(artifact["provenance"]) != {"baseline", "candidate"} or
            not _type_strict_equal(artifact["provenance"], expected_provenance)):
        raise InputError("artifact provenance does not match capture manifest")
    for side in ("baseline", "candidate"):
        binding = artifact["inputs"][side]
        _fields(binding, {"path", "sha256"}, set(), f"artifact.inputs.{side}")
        expected_binding = {"path": manifest[side]["path"], "sha256": manifest[side]["sha256"]}
        if not _type_strict_equal(binding, expected_binding):
            raise InputError(f"artifact {side} input hash binding does not match capture manifest")
    if max_recall_drop is None:
        recorded = artifact["comparison"]
        if not isinstance(recorded, dict) or type(recorded.get("max_recall_drop")) not in (int, float):
            raise InputError("artifact comparison is missing its recall-drop policy")
        max_recall_drop = recorded["max_recall_drop"]
    comparison = _bound_comparison(manifest, manifest_hash, max_work, max_recall_drop)
    if comparison["status"] != "PASS":
        raise InputError("promotion requires current comparable snapshots to PASS")
    if not _type_strict_equal(artifact["comparison"], comparison):
        raise InputError("artifact sha256 evidence comparison does not match current verified capture evidence")

    names = (ARTIFACT_JSON, ARTIFACT_HTML, PROMOTION_JSON) if outputs is None else tuple(outputs)
    protected = [artifact_path, manifest_path, Path(manifest["baseline"]["path"]),
                 Path(manifest["candidate"]["path"])]
    paths = [Path(output_dir) / name for name in names]
    if any(aliases(path, source) for path in paths for source in protected):
        raise InputError("promotion output aliases an artifact, manifest, or snapshot input")
    if len(names) != 3 or len(set(names)) != 3:
        raise InputError("promotion requires three distinct output paths")
    output_dir.mkdir(parents=True, exist_ok=True)
    preflight(paths, protected, force)
    promoted = {"schema_version": 1, "artifact_type": "pytest_retrieval_gate",
                "tool_version": VERSION, "status": "PASS", "manifest_sha256": manifest_hash,
                "provenance": artifact["provenance"], "inputs": artifact["inputs"],
                "comparison": comparison, "error": None}
    _no_vectors(promoted, "promoted artifact")
    promoted_text = json_text(promoted)
    receipt = {"schema_version": 1, "receipt_type": "capture_promotion", "status": "PASS",
               "artifact_sha256": artifact_hash, "promoted_sha256": hashlib.sha256(promoted_text.encode("utf-8")).hexdigest(),
               "manifest_sha256": manifest_hash, "baseline_sha256": manifest["baseline"]["sha256"],
               "candidate_sha256": manifest["candidate"]["sha256"], "vectors_included": False}
    texts = (promoted_text, render_comparison_html(comparison), json_text(receipt))
    for path, text in zip(paths, texts, strict=True):
        atomic_write(path, text, force)
    return receipt


# Short aliases for callers that use the command names as API verbs.
create_capture_manifest = capture_manifest
promote = promote_artifact
