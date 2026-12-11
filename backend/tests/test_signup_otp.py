import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api.routes import otp


def test_signup_code_attempts_and_replay(monkeypatch):
    key = "k" * 40
    email = "user@example.com"
    uid = "user-1"
    code = "123456"
    challenge_id = "A" * 43
    data = {"uid": uid, "email": email, "purpose": "signup", "challenge_id": challenge_id,
            "nonce": "nonce", "code_hash": otp._digest(key, f"signup:{uid}:{email}:{challenge_id}:nonce:{code}"),
            "expires_at": datetime.now(timezone.utc) + timedelta(minutes=10),
            "attempts": 0, "attempts_total": 0, "verified_at": None, "consumed": False}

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
            assert name == otp._digest(key, f"signup:{uid}")
            return Ref()

        def transaction(self):
            return Transaction()

    database = DB()
    monkeypatch.setattr(otp, "_configuration", lambda: [key, "s", "t", "p"])
    monkeypatch.setattr(otp, "_identity", lambda authorization: (None, database,
        {"uid": uid, "email": email}, None, None, None))
    async def no_limits(*args, **kwargs): return None
    monkeypatch.setattr(otp, "enforce_limits", no_limits)
    from firebase_admin import firestore
    monkeypatch.setattr(firestore, "transactional", lambda fn: fn)

    with pytest.raises(HTTPException) as incorrect:
        asyncio.run(otp.verify(otp.Verification(challenge_id=challenge_id, code="000000"),
                               Request({"type": "http", "client": ("127.0.0.1", 1234)}), "Bearer token"))
    assert incorrect.value.status_code == 400
    assert data["attempts"] == 1
    assert asyncio.run(otp.verify(otp.Verification(challenge_id=challenge_id, code=code),
                                  Request({"type": "http", "client": ("127.0.0.1", 1234)}), "Bearer token")) == {"status": "verified"}
    with pytest.raises(HTTPException) as replay:
        asyncio.run(otp.verify(otp.Verification(challenge_id=challenge_id, code=code),
                               Request({"type": "http", "client": ("127.0.0.1", 1234)}), "Bearer token"))
    assert replay.value.status_code == 400
