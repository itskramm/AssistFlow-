"""Run only with a local Firestore emulator and demo project."""

import asyncio
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from google.cloud import firestore

from app.api.routes import recovery
from app.api.routes.otp import _digest


@pytest.mark.skipif(not os.getenv("FIRESTORE_EMULATOR_HOST"), reason="Firestore emulator required")
def test_recovery_challenge_is_consumed_once_in_firestore(monkeypatch):
    db = firestore.Client(project="demo-assistflow")
    key = "r" * 40
    email = f"recovery-{uuid4().hex}@example.com"
    sent = []
    monkeypatch.setattr(recovery, "_settings", lambda: (key, "service", "code-template", "link-template", "public"))
    monkeypatch.setattr(recovery, "_firebase_clients", lambda: (
        SimpleNamespace(generate_password_reset_link=lambda address: "https://firebase.example/reset?code=secret"), db))

    async def eligible(auth, database, address):
        return SimpleNamespace(uid="user-1")

    async def send(*args):
        sent.append(args)

    monkeypatch.setattr(recovery, "_eligible_account", eligible)
    monkeypatch.setattr(recovery, "_send", send)
    assert asyncio.run(recovery.start_recovery(recovery.RecoveryStart(email=email)))["status"] == "sent"
    code = sent[0][3]["code"]
    request = SimpleNamespace(state=SimpleNamespace(request_id="emulator-request"))
    assert asyncio.run(recovery.complete_recovery(recovery.RecoveryComplete(email=email, code=code), request))["status"] == "sent"
    ref = db.collection("otp_challenges").document(_digest(key, f"password_recovery:{email}"))
    assert ref.get().to_dict()["consumed"] is True
    with pytest.raises(HTTPException) as replay:
        asyncio.run(recovery.complete_recovery(recovery.RecoveryComplete(email=email, code=code), request))
    assert replay.value.status_code == 400
    assert len(sent) == 2
