import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.routes import recovery
from app.api.routes.otp import _digest


class Snapshot:
    def __init__(self, data):
        self.exists = data is not None
        self.data = data

    def to_dict(self):
        return self.data


class Ref:
    def __init__(self, db, name, key):
        self.db, self.name, self.key = db, name, key

    def get(self, transaction=None):
        return Snapshot(self.db.data.get((self.name, self.key)))

    def update(self, values):
        self.db.data[(self.name, self.key)].update(values)


class Transaction:
    def __init__(self, db): self.db = db

    def set(self, ref, values): self.db.data[(ref.name, ref.key)] = values
    def update(self, ref, values): self.db.data[(ref.name, ref.key)].update(values)


class DB:
    def __init__(self): self.data = {}
    def collection(self, name):
        return SimpleNamespace(document=lambda key=None: Ref(self, name, key or "event"))
    def transaction(self): return Transaction(self)


def setup(monkeypatch, db):
    key = "r" * 40
    monkeypatch.setattr(recovery, "_settings", lambda: (key, "service", "code-template", "link-template", "public"))
    monkeypatch.setattr(recovery, "_firebase_clients", lambda: (SimpleNamespace(), db))
    from firebase_admin import firestore
    monkeypatch.setattr(firestore, "transactional", lambda fn: fn)
    return key


def test_recovery_start_enforces_cooldown_and_daily_limit(monkeypatch):
    db = DB()
    key = setup(monkeypatch, db)
    email = "user@example.com"
    doc = ("otp_challenges", _digest(key, f"password_recovery:{email}"))
    now = datetime.now(timezone.utc)
    db.data[doc] = {"sent_at": now, "window_started_at": now, "send_count": 1}
    with pytest.raises(HTTPException) as cooldown:
        asyncio.run(recovery.start_recovery(recovery.RecoveryStart(email=email)))
    assert cooldown.value.status_code == 429
    db.data[doc] = {"sent_at": now - timedelta(seconds=61), "window_started_at": now, "send_count": 5}
    with pytest.raises(HTTPException) as daily:
        asyncio.run(recovery.start_recovery(recovery.RecoveryStart(email=email)))
    assert daily.value.status_code == 429


def test_unknown_account_gets_generic_response_without_email(monkeypatch):
    db = DB()
    setup(monkeypatch, db)
    async def ineligible(auth, database, email): return None
    async def must_not_send(*args): raise AssertionError("unknown account email sent")
    monkeypatch.setattr(recovery, "_eligible_account", ineligible)
    monkeypatch.setattr(recovery, "_send", must_not_send)
    result = asyncio.run(recovery.start_recovery(recovery.RecoveryStart(email="missing@example.com")))
    assert result["status"] == "sent"
    assert next(iter(db.data.values()))["consumed"] is True


def test_recovery_code_attempts_consumption_and_link_delivery(monkeypatch):
    db = DB()
    key = setup(monkeypatch, db)
    email, code = "user@example.com", "123456"
    challenge = ("otp_challenges", _digest(key, f"password_recovery:{email}"))
    db.data[challenge] = {"purpose": "password_recovery", "nonce": "nonce", "code_hash": _digest(key, f"password_recovery:{email}:nonce:{code}"),
                          "expires_at": datetime.now(timezone.utc) + timedelta(minutes=10),
                          "attempts": 0, "consumed": False}
    account = SimpleNamespace(uid="user-1")
    async def eligible(auth, database, address): return account
    sent = []
    async def send(*args): sent.append(args)
    monkeypatch.setattr(recovery, "_eligible_account", eligible)
    monkeypatch.setattr(recovery, "_send", send)
    monkeypatch.setattr(recovery, "_firebase_clients", lambda: (SimpleNamespace(generate_password_reset_link=lambda address: "https://firebase.example/reset?code=secret"), db))
    request = SimpleNamespace(state=SimpleNamespace(request_id="request-1"))
    with pytest.raises(HTTPException) as incorrect:
        asyncio.run(recovery.complete_recovery(recovery.RecoveryComplete(email=email, code="000000"), request))
    assert incorrect.value.status_code == 400
    assert db.data[challenge]["attempts"] == 1
    assert not sent
    result = asyncio.run(recovery.complete_recovery(recovery.RecoveryComplete(email=email, code=code), request))
    assert result == {"status": "sent"}
    assert db.data[challenge]["consumed"] is True
    assert db.data[challenge]["code_hash"] == ""
    assert sent[0][3]["reset_link"] == "https://firebase.example/reset?code=secret"
    assert db.data[("security_events", "event")]["target_uid"] == "user-1"
    assert "code" not in db.data[("security_events", "event")]
    with pytest.raises(HTTPException) as replay:
        asyncio.run(recovery.complete_recovery(recovery.RecoveryComplete(email=email, code=code), request))
    assert replay.value.status_code == 400
    assert len(sent) == 1


def test_disabled_or_suspended_account_cannot_recover():
    email = "user@example.com"

    class Auth:
        def __init__(self): self.user = SimpleNamespace(uid="user-1", disabled=True, email_verified=True)
        def get_user_by_email(self, address): return self.user

    class Profile:
        exists = True
        def __init__(self, status): self.status = status
        def to_dict(self): return {"email": email, "status": self.status, "otp_verified": True}

    class ProfileDB:
        def __init__(self, status): self.status = status
        def collection(self, name): return self
        def document(self, uid): return self
        def get(self): return Profile(self.status)

    auth = Auth()
    assert asyncio.run(recovery._eligible_account(auth, ProfileDB("active"), email)) is None
    auth.user.disabled = False
    assert asyncio.run(recovery._eligible_account(auth, ProfileDB("suspended"), email)) is None
    assert asyncio.run(recovery._eligible_account(auth, ProfileDB("active"), email)).uid == "user-1"
