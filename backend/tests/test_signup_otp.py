import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app.api.routes import otp


def test_signup_code_attempts_and_replay(monkeypatch):
    key = "k" * 40
    email = "user@example.com"
    code = "123456"
    data = {"nonce": "nonce", "code_hash": otp._digest(key, f"{email}:nonce:{code}"),
            "expires_at": datetime.now(timezone.utc) + timedelta(minutes=10),
            "attempts": 0, "verified_at": None, "consumed": False}

    class Snapshot:
        exists = True

        def to_dict(self):
            return data

    class Ref:
        def get(self, transaction=None):
            return Snapshot()

    class Transaction:
        def update(self, ref, values):
            data.update(values)

    class DB:
        def collection(self, name):
            assert name == "otp_challenges"
            return self

        def document(self, name):
            assert name == otp._digest(key, email)
            return Ref()

        def transaction(self):
            return Transaction()

    monkeypatch.setattr(otp, "_configuration", lambda: [key, "s", "t", "p"])
    monkeypatch.setattr(otp, "_firebase_clients", lambda: (None, DB()))
    from firebase_admin import firestore
    monkeypatch.setattr(firestore, "transactional", lambda fn: fn)

    with pytest.raises(HTTPException) as incorrect:
        asyncio.run(otp.verify(otp.Verification(email=email, code="000000")))
    assert incorrect.value.status_code == 400
    assert data["attempts"] == 1
    assert asyncio.run(otp.verify(otp.Verification(email=email, code=code))) == {"status": "verified"}
    with pytest.raises(HTTPException) as replay:
        asyncio.run(otp.verify(otp.Verification(email=email, code=code)))
    assert replay.value.status_code == 400
