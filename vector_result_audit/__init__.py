"""Independent, offline acceptance checks for dense-vector retrieval results."""
from .audit import VERSION as __version__, audit_snapshot
from .schema import InputError
from .compare import compare_snapshots
from .capture import capture_manifest, create_capture_manifest, promote_artifact, promote

__all__ = ["__version__", "audit_snapshot", "compare_snapshots", "capture_manifest",
           "create_capture_manifest", "promote_artifact", "promote", "InputError"]
