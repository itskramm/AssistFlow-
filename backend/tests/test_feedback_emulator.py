"""Run with: firebase emulators:exec --only firestore --project demo-assistflow 'PYTHONPATH=backend python3 -m pytest backend/tests/test_feedback_emulator.py -q'"""

import os
from datetime import datetime, timezone

import pytest
from google.cloud import firestore

from app.services.feedback import record_feedback


@pytest.mark.skipif(not os.getenv("FIRESTORE_EMULATOR_HOST"), reason="Firestore emulator required")
def test_feedback_replay_is_atomic_in_firestore():
    db = firestore.Client(project="demo-assistflow")
    token_data = {"id": "emulator-feedback-replay", "source": "rag"}
    assert record_feedback(db, "user-1", token_data, 1) == (True, 1)
    assert record_feedback(db, "user-1", token_data, 2) == (False, 1)
    feedback = db.collection("feedback").document(token_data["id"]).get().to_dict()
    metrics = db.collection("usage_metrics").document(datetime.now(timezone.utc).date().isoformat()).get().to_dict()
    assert feedback["rating"] == 1
    assert metrics["verified_positive_feedback"] == 1
    assert metrics.get("verified_negative_feedback", 0) == 0
