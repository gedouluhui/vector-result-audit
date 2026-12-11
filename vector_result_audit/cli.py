"""CLI with conservative output handling. No engine connections or credentials."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

from . import __version__, audit_snapshot
from .capture import capture_manifest, default_capture, discover_manifest_paths, promote_artifact
from .compare import compare_snapshots
from .output import OutputError, atomic_write, emit, emit_error_to_stderr, preflight, protect_stdout
from .report import render_html
from .report_compare import render_comparison_html
from .schema import DEFAULT_MAX_WORK, InputError, read_snapshot

_EXAMPLES = """examples:
  vector-audit demo --out audit-demo
  vector-audit check snapshot.json --baseline baseline.json
"""

def _json(data):
    return json.dumps(data, indent=2, ensure_ascii=True, allow_nan=False) + "\n"


def demo_snapshots():
    """Synthetic controls, deliberately not recordings from a database."""
    corpus = [{"id": "closest", "vector": [0, 0]}, {"id": "tie-east", "vector": [1, 0]},
              {"id": "tie-west", "vector": [-1, 0]}, {"id": "filtered", "vector": [0, 0.25]}]
    base = {"schema_version": 1, "metric": "l2", "score_kind": "squared_l2", "k": 2,
            "min_recall": 1.0, "corpus": corpus}
    clean = {**base, "queries": [{"id": "synthetic-valid-tie", "vector": [0, 0],
              "eligible_ids": ["closest", "tie-east", "tie-west"],
              "results": [{"id": "closest", "score": 0}, {"id": "tie-west", "score": 1}]}]}
    broken = {**base, "queries": [
        {"id": "synthetic-boundary-trap", "vector": [0, 0], "eligible_ids": ["closest", "tie-east", "tie-west"],
         "results": [{"id": "tie-east", "score": 1}, {"id": "tie-west", "score": 1}]},
        {"id": "synthetic-filter-leak", "vector": [0, 0], "eligible_ids": ["closest", "tie-east", "tie-west"],
         "results": [{"id": "filtered", "score": 0.25}, {"id": "closest", "score": 0}]},
        {"id": "synthetic-duplicate", "vector": [0, 0], "eligible_ids": None,
         "results": [{"id": "closest", "score": 0}, {"id": "closest", "score": 0}]}]}
    return {"clean": clean, "broken": broken}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="vector-audit", description="Offline vector-result contracts, not embedding relevance.",
        epilog=_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="audit one explicit JSON snapshot")
    check.add_argument("input", type=Path)
    compare = commands.add_parser("compare", help="gate regressions after proving snapshots comparable")
    compare.add_argument("baseline", type=Path)
    compare.add_argument("candidate", type=Path)
    compare.add_argument("--max-recall-drop", type=float, default=0.0)
    for command in (check, compare):
        command.add_argument("--json", dest="json_path", type=Path)
        command.add_argument("--html", dest="html_path", type=Path)
        command.add_argument("--max-work", type=int, default=DEFAULT_MAX_WORK)
        command.add_argument("--force", action="store_true", help="replace report files, never inputs")
    capture_cmd = commands.add_parser("capture-manifest", help="bind two comparable captures by exact bytes")
    capture_cmd.add_argument("baseline", type=Path)
    capture_cmd.add_argument("candidate", type=Path)
    capture_cmd.add_argument("manifest", type=Path)
    capture_cmd.add_argument("--baseline-capture-id")
    capture_cmd.add_argument("--candidate-capture-id")
    capture_cmd.add_argument("--captured-at", help="timezone-qualified ISO 8601 timestamp for both captures")
    capture_cmd.add_argument("--producer", help="capture producer identifier")
    capture_cmd.add_argument("--max-work", type=int, default=DEFAULT_MAX_WORK)
    capture_cmd.add_argument("--force", action="store_true", help="replace the manifest, never snapshots")
    promote_cmd = commands.add_parser("promote", help="publish a still-valid PASS retrieval artifact")
    promote_cmd.add_argument("artifact", type=Path)
    promote_cmd.add_argument("--manifest", required=True, type=Path)
    promote_cmd.add_argument("--out", required=True, type=Path, help="promotion evidence directory")
    promote_cmd.add_argument("--max-work", type=int, default=DEFAULT_MAX_WORK)
    promote_cmd.add_argument("--max-recall-drop", type=float, default=None)
    promote_cmd.add_argument("--force", action="store_true", help="replace promotion reports, never inputs")
    demo = commands.add_parser("demo", help="create synthetic normal/error controls and actual reports")
    demo.add_argument("--out", required=True, type=Path, help="new output directory; must not already exist")
    args = parser.parse_args(argv)
    protected_paths = []
    try:
        if args.command == "demo":
            args.out.mkdir(parents=False, exist_ok=False)
            outcomes = {}
            for name, data in demo_snapshots().items():
                report = audit_snapshot(data)
                for suffix, text in ((".json", _json(data)), (".report.json", _json(report)), (".html", render_html(report))):
                    atomic_write(args.out / (name + suffix), text)
                outcomes[name] = report["status"]
            emit(_json({"status": "DEMO_READY", "synthetic": True, "audits": outcomes}))
            return 0
        if args.command == "capture-manifest":
            protected_paths = [args.baseline, args.candidate, args.manifest]
            metadata = {}
            for side in ("baseline", "candidate"):
                capture = default_capture(side)
                capture_id = getattr(args, side + "_capture_id")
                if capture_id is not None:
                    capture["capture_id"] = capture_id
                if args.captured_at is not None:
                    capture["captured_at"] = args.captured_at
                if args.producer is not None:
                    capture["producer"] = args.producer
                metadata[side + "_capture"] = capture
            report = capture_manifest(args.baseline, args.candidate, args.manifest,
                                      max_work=args.max_work, force=args.force, **metadata)
            emit(_json(report))
            return 0
        if args.command == "promote":
            protected_paths = [args.artifact, args.manifest]
            protected_paths.extend(discover_manifest_paths(args.manifest))
            report = promote_artifact(args.artifact, args.manifest, args.out,
                                      max_work=args.max_work, max_recall_drop=args.max_recall_drop,
                                      force=args.force)
            emit(_json(report))
            return 0
        outputs = [path for path in (args.json_path, args.html_path) if path is not None]
        inputs = [args.input] if args.command == "check" else [args.baseline, args.candidate]
        protected_paths = [*inputs, *outputs]
        preflight(outputs, inputs, args.force)
        data, raw = read_snapshot(inputs[0], max_work=args.max_work)
        if args.command == "check":
            report = audit_snapshot(data, max_work=args.max_work)
            report["input_sha256"] = hashlib.sha256(raw).hexdigest()
            renderer = render_html
        else:
            candidate, candidate_raw = read_snapshot(inputs[1], max_work=args.max_work)
            report = compare_snapshots(data, candidate, max_recall_drop=args.max_recall_drop, max_work=args.max_work)
            report["baseline_input_sha256"] = hashlib.sha256(raw).hexdigest()
            report["candidate_input_sha256"] = hashlib.sha256(candidate_raw).hexdigest()
            renderer = render_comparison_html
        if args.json_path:
            atomic_write(args.json_path, _json(report), args.force)
        if args.html_path:
            atomic_write(args.html_path, renderer(report), args.force)
        emit(_json(report))
        return 0 if report["status"] == "PASS" else 1
    except OutputError as exc:
        emit_error_to_stderr(_json({"status": "ERROR", "error": str(exc)}), protected_paths)
        return 2
    except (InputError, OSError, UnicodeError) as exc:
        try:
            protect_stdout(protected_paths)
            emit(_json({"status": "ERROR", "error": str(exc)}))
        except OutputError as output_exc:
            emit_error_to_stderr(_json({"status": "ERROR", "error": str(output_exc)}), protected_paths)
        return 2


if __name__ == "__main__":
    sys.exit(main())
