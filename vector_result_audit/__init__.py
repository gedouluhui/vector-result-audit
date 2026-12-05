"""Independent, offline acceptance checks for dense-vector retrieval results."""
from .audit import VERSION as __version__
from .audit import audit_snapshot
from .capture import capture_manifest, create_capture_manifest, promote, promote_artifact
from .compare import compare_snapshots
from .schema import InputError

__all__ = ["__version__", "audit_snapshot", "compare_snapshots", "capture_manifest",
           "create_capture_manifest", "promote_artifact", "promote", "InputError"]
