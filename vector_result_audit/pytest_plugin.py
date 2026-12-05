"""Explicit pytest gate for hash-bound retrieval capture manifests.

Load with ``pytest -p vector_result_audit.pytest_plugin``. The plugin is not
imported by the runtime package and pytest remains an optional test dependency.
"""
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

import pytest

from .audit import VERSION
from .capture import (
    ARTIFACT_HTML,
    ARTIFACT_JSON,
    MAX_BYTES,  # noqa: F401  (read as plugin.MAX_BYTES by tests/test_pytest_gate.py)
    _bound_comparison,
    capture_metadata,
    discover_manifest_paths,
    load_manifest,
    verified_snapshot,
)
from .output import preflight
from .report import _text, document
from .report_compare import render_comparison_html
from .schema import DEFAULT_MAX_WORK, InputError

# Compatibility for the original single-manifest pytest API and its tests.
_capture = capture_metadata
_verified_snapshot = verified_snapshot


def _error_html(artifact):
    parts = ['<header><div class="eyebrow">Pytest retrieval capture gate</div>',
             '<h1>Retrieval gate error</h1>',
             f'<span class="status fail">{_text(artifact["status"])}</span></header>',
             '<section class="scope"><h2>Capture provenance</h2>',
             f'<p class="mono">Manifest SHA256: {_text(artifact["manifest_sha256"])}</p>',
             f'<p>{_text(artifact["error"])}</p><ul>']
    for side in ("baseline", "candidate"):
        capture = artifact["provenance"].get(side)
        source = artifact["inputs"].get(side)
        if capture:
            parts.append(f'<li>{side}: capture {_text(capture["capture_id"])} · {_text(capture["captured_at"])} · producer {_text(capture["producer"])}</li>')
        if source:
            parts.append(f'<li class="mono">{side} SHA256: {_text(source["sha256"])}</li>')
    parts.append('</ul></section><footer>Vector Result Audit · pytest retrieval gate · no remote assets or scripts</footer>')
    return document("Vector Result Audit — retrieval gate error", ''.join(parts))


def _stage_text(directory, text):
    fd, name = tempfile.mkstemp(prefix='.vector-retrieval-stage-', dir=directory)
    path = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def _backup(path):
    fd, name = tempfile.mkstemp(prefix=f'.{path.name}.retrieval-backup-', dir=path.parent)
    os.close(fd)
    backup = Path(name)
    try:
        shutil.copy2(path, backup)
    except BaseException:
        backup.unlink(missing_ok=True)
        raise
    return backup


def _discard(path):
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _identity(path):
    try:
        info = path.lstat()
    except OSError:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _write_artifact(artifact, directory, protected_paths):
    directory.mkdir(parents=True, exist_ok=True)
    json_path, html_path = directory / ARTIFACT_JSON, directory / ARTIFACT_HTML
    preflight([json_path, html_path], protected_paths, force=True)
    if artifact["status"] == "ERROR":
        html = _error_html(artifact)
    else:
        html = render_comparison_html(artifact["comparison"])
    outputs = [(json_path, json.dumps(artifact, indent=2, ensure_ascii=True, allow_nan=False) + "\n"),
               (html_path, html)]
    staged = []
    backups = {}
    published = []
    try:
        for path, text in outputs:
            staged.append((path, _stage_text(directory, text)))
        for path, _ in outputs:
            if path.exists():
                backups[path] = _backup(path)
        for path, temporary in staged:
            os.replace(temporary, path)
            published.append((path, backups.get(path), _identity(path)))
    except BaseException:
        recovery = []
        for path, backup, published_identity in reversed(published):
            if _identity(path) != published_identity:
                if backup is not None:
                    recovery.append(backup)
                continue
            try:
                if backup is None:
                    path.unlink(missing_ok=True)
                else:
                    os.replace(backup, path)
            except OSError:
                recovery.append(backup if backup is not None else path)
        for _, temporary in staged:
            _discard(temporary)
        retained = set(recovery)
        for backup in backups.values():
            if backup not in retained:
                _discard(backup)
        if recovery:
            raise OSError('retrieval artifact rollback failed; recovery files: ' +
                          ', '.join(str(path) for path in recovery)) from None
        raise
    else:
        for _, temporary in staged:
            _discard(temporary)
        for backup in backups.values():
            _discard(backup)


def run_retrieval_gate(manifest_path, artifact_dir, *, max_work=DEFAULT_MAX_WORK,
                       max_recall_drop=0.0):
    """Run the gate and always persist JSON/HTML evidence for the outcome."""
    artifact: dict[str, Any] = {"schema_version": 1, "artifact_type": "pytest_retrieval_gate",
                "tool_version": VERSION, "status": "ERROR", "manifest_sha256": None,
                "provenance": {}, "inputs": {}, "comparison": None, "error": None}
    protected = [Path(manifest_path), *discover_manifest_paths(manifest_path)]
    try:
        manifest, manifest_hash = load_manifest(manifest_path)
        artifact["manifest_sha256"] = manifest_hash
        for side in ("baseline", "candidate"):
            entry = manifest[side]
            protected.append(Path(entry["path"]))
            artifact["inputs"][side] = {"path": entry["path"], "sha256": entry["sha256"]}
            artifact["provenance"][side] = entry["capture"]
        comparison = _bound_comparison(manifest, manifest_hash, max_work, max_recall_drop)
        artifact["comparison"] = comparison
        artifact["status"] = comparison["status"]
    except (InputError, OSError, UnicodeError, ValueError) as exc:
        artifact["error"] = str(exc)
    try:
        _write_artifact(artifact, Path(artifact_dir), protected)
    except (InputError, OSError, UnicodeError) as exc:
        artifact["status"] = "ERROR"
        artifact["error"] = "cannot write retrieval gate artifact: " + str(exc)
    return artifact


def pytest_addoption(parser):
    group = parser.getgroup("retrieval audit")
    group.addoption("--retrieval-manifest", action="store", default=None,
                    help="hash-bound baseline/candidate capture manifest")
    group.addoption("--retrieval-artifact-dir", action="store", default=".pytest-retrieval-audit",
                    help="directory for retrieval-regression.json and .html")
    group.addoption("--retrieval-max-work", action="store", type=int, default=DEFAULT_MAX_WORK,
                    help="scalar work budget for each snapshot")
    group.addoption("--retrieval-max-recall-drop", action="store", type=float, default=0.0,
                    help="allowed per-query recall decrease")


@pytest.hookimpl(tryfirst=True)
def pytest_runtestloop(session):
    manifest = session.config.getoption("retrieval_manifest")
    if not manifest:
        return None
    artifact = run_retrieval_gate(
        manifest, session.config.getoption("retrieval_artifact_dir"),
        max_work=session.config.getoption("retrieval_max_work"),
        max_recall_drop=session.config.getoption("retrieval_max_recall_drop"),
    )
    reporter = session.config.pluginmanager.getplugin("terminalreporter")
    artifact_dir = Path(session.config.getoption("retrieval_artifact_dir"))
    if reporter:
        reporter.write_line(f"retrieval gate: {artifact['status']} | {artifact_dir / ARTIFACT_JSON}")
    if artifact["status"] == "PASS":
        return None
    session.testsfailed += 1
    session.config._vector_result_audit_exitstatus = (
        pytest.ExitCode.TESTS_FAILED if artifact["status"] == "FAIL" else pytest.ExitCode.INTERRUPTED
    )
    return True


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    desired = getattr(session.config, "_vector_result_audit_exitstatus", None)
    if desired is not None:
        session.exitstatus = desired
