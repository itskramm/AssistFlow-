"""Safe publication pointer for complete, verified Chroma index generations."""

import os
import tempfile
from pathlib import Path

ACTIVE_COLLECTION_FILE = "active_knowledge_collection"


def activate_collection(chroma_path: str | Path, collection_name: str) -> None:
    """Atomically publish a staged collection while retaining prior generations."""
    if not collection_name.startswith("assistflow_") or len(collection_name) > 63:
        raise ValueError("Invalid knowledge collection name")
    pointer_path = Path(chroma_path) / ACTIVE_COLLECTION_FILE
    pointer_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_path = tempfile.mkstemp(prefix=".active-knowledge-", dir=pointer_path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as pointer:
            pointer.write(collection_name)
            pointer.flush()
            os.fsync(pointer.fileno())
        os.replace(temporary_path, pointer_path)
    finally:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)
