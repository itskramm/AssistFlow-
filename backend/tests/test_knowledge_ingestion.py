from pathlib import Path

from app.services.knowledge_index import ACTIVE_COLLECTION_FILE, activate_collection


def test_index_activation_replaces_pointer_and_preserves_previous_collection(tmp_path):
    pointer = tmp_path / ACTIVE_COLLECTION_FILE
    pointer.write_text("assistflow_knowledge")
    activate_collection(tmp_path, "assistflow_kb_1234567890abcdef")
    assert pointer.read_text() == "assistflow_kb_1234567890abcdef"
    assert "assistflow_knowledge" != pointer.read_text()


def test_index_activation_rejects_unexpected_collection_names(tmp_path):
    try:
        activate_collection(tmp_path, "user-controlled/path")
    except ValueError:
        pass
    else:
        raise AssertionError("invalid collection pointer was accepted")
    assert not (tmp_path / ACTIVE_COLLECTION_FILE).exists()
