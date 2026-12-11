import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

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
        self.id = key

    def get(self, transaction=None):
        return Snapshot(self.db.data.get((self.name, self.key)))

    def update(self, values):
        self.db.data[(self.name, self.key)].update(values)


class Transaction:
    def __init__(self, db): self.db = db
    def set(self, ref, values): self.db.data[(ref.name, ref.key)] = values
    def update(self, ref, values): self.db.data[(ref.name, ref.key)].update(values)
    def delete(self, ref): self.db.data.pop((ref.name, ref.key), None)


class DB:
    def __init__(self): self.data, self.sequence = {}, 0
    def collection(self, name):
        def document(key=None):
            if key is None:
                self.sequence += 1
                key = f"event-{self.sequence}"
            return Ref(self, name, key)
        return SimpleNamespace(document=document)
    def transaction(self): return Transaction(self)


def request():
    return Request({"type": "http", "method": "POST", "path": "/api/auth/recovery",
                    "headers": [], "query_string": b"", "client": ("127.0.0.1", 1234)})


def setup(monkeypatch, db, auth=None):
    key = "r" * 40
    monkeypatch.setattr(recovery, "_settings", lambda: (key, "service", "code-template", "public"))
    monkeypatch.setattr(recovery, "_firebase_clients", lambda: (auth or SimpleNamespace(), db))
    async def no_limits(*args, **kwargs): return None
    monkeypatch.setattr(recovery, "enforce_limits", no_limits)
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
    async def unknown(*args): return None, None
    monkeypatch.setattr(recovery, "_eligible_account", unknown)
    with pytest.raises(HTTPException) as cooldown:
        asyncio.run(recovery.start_recovery(recovery.RecoveryStart(email=email), request()))
    assert cooldown.value.status_code == 429
    db.data[doc] = {"sent_at": now - timedelta(seconds=61), "window_started_at": now, "send_count": 5}
    with pytest.raises(HTTPException) as daily:
        asyncio.run(recovery.start_recovery(recovery.RecoveryStart(email=email), request()))
    assert daily.value.status_code == 429


def test_unknown_account_gets_enumeration_resistant_response(monkeypatch):
    db = DB()
    setup(monkeypatch, db)
    async def unknown(*args): return None, None
    async def must_not_send(*args): raise AssertionError("unknown account email sent")
    monkeypatch.setattr(recovery, "_eligible_account", unknown)
    monkeypatch.setattr(recovery, "_send", must_not_send)
    result = asyncio.run(recovery.start_recovery(recovery.RecoveryStart(email="missing@example.com"), request()))
    assert result["status"] == "accepted"
    stored = next(iter(db.data.values()))
    assert stored["consumed"] is True
    assert "code" not in stored


def test_recovery_code_issues_single_use_authorization_and_updates_password(monkeypatch):
    email, uid, code = "user@example.com", "user-1", "123456"
    account = SimpleNamespace(uid=uid, disabled=False, email_verified=True)
    profile = {"email": email, "status": "active", "otp_verified": True}
    auth = SimpleNamespace(user=account, password_updates=[], revoked=0)
    auth.get_user = lambda target: account
    auth.update_user = lambda target, **kw: auth.password_updates.append((target, kw["password"]))
    auth.revoke_refresh_tokens = lambda target: setattr(auth, "revoked", auth.revoked + 1)
    db = DB()
    key = setup(monkeypatch, db, auth)
    challenge_id = "C" * 43
    challenge_ref = ("otp_challenges", _digest(key, f"password_recovery:{email}"))
    db.data[challenge_ref] = {
        "uid": uid, "email": email, "purpose": "password_recovery", "challenge_id": challenge_id,
        "nonce": "nonce", "code_hash": _digest(key, f"password_recovery:{email}:{uid}:{challenge_id}:nonce:{code}"),
        "expires_at": datetime.now(timezone.utc) + timedelta(minutes=10),
        "attempts": 0, "attempts_total": 0, "consumed": False,
    }
    db.data[("users", uid)] = profile
    async def eligible(*args): return account, profile
    monkeypatch.setattr(recovery, "_eligible_account", eligible)
    wrong = recovery.RecoveryComplete(email=email, challenge_id=challenge_id, code="000000")
    with pytest.raises(HTTPException) as incorrect:
        asyncio.run(recovery.complete_recovery(wrong, request()))
    assert incorrect.value.status_code == 400
    assert db.data[challenge_ref]["attempts"] == 1

    result = asyncio.run(recovery.complete_recovery(
        recovery.RecoveryComplete(email=email, challenge_id=challenge_id, code=code), request()))
    assert result["status"] == "verified"
    reset_token = result["reset_token"]
    first_grant_ref = ("password_reset_authorizations", _digest(key, f"grant:{reset_token}"))
    assert db.data[first_grant_ref]["state"] == "pending"

    # A newly verified recovery code supersedes every previously issued reset grant.
    challenge_id = "D" * 43
    code = "654321"
    db.data[challenge_ref] = {
        "uid": uid, "email": email, "purpose": "password_recovery", "challenge_id": challenge_id,
        "nonce": "nonce-2", "code_hash": _digest(key, f"password_recovery:{email}:{uid}:{challenge_id}:nonce-2:{code}"),
        "expires_at": datetime.now(timezone.utc) + timedelta(minutes=10),
        "attempts": 0, "attempts_total": 1, "consumed": False,
    }
    second = asyncio.run(recovery.complete_recovery(
        recovery.RecoveryComplete(email=email, challenge_id=challenge_id, code=code), request()))
    assert db.data[first_grant_ref]["state"] == "revoked"
    with pytest.raises(HTTPException):
        asyncio.run(recovery.set_recovered_password(
            recovery.PasswordUpdate(reset_token=reset_token, new_password="SecurePass9!"), request()))
    reset_token = second["reset_token"]
    grant_ref = ("password_reset_authorizations", _digest(key, f"grant:{reset_token}"))
    assert db.data[grant_ref]["state"] == "pending"

    changed = asyncio.run(recovery.set_recovered_password(
        recovery.PasswordUpdate(reset_token=reset_token, new_password="SecurePass9!"), request()))
    assert changed == {"status": "password_updated"}
    assert auth.password_updates == [(uid, "SecurePass9!")]
    assert auth.revoked == 1
    assert db.data[grant_ref]["state"] == "consumed"
    with pytest.raises(HTTPException) as replay:
        asyncio.run(recovery.set_recovered_password(
            recovery.PasswordUpdate(reset_token=reset_token, new_password="SecurePass9!"), request()))
    assert replay.value.status_code == 400


def test_recovery_rejects_disabled_or_unverified_records(monkeypatch):
    email = "user@example.com"

    class Auth:
        user = SimpleNamespace(uid="user-1", disabled=True, email_verified=True)
        def get_user_by_email(self, address): return self.user

    class Profile:
        exists = True
        def to_dict(self): return {"email": email, "status": "active", "otp_verified": True}

    class ProfileDB:
        def collection(self, name): return self
        def document(self, uid): return self
        def get(self): return Profile()

    auth = Auth()
    assert asyncio.run(recovery._eligible_account(auth, ProfileDB(), email)) == (None, None)
    auth.user.disabled = False
    assert asyncio.run(recovery._eligible_account(auth, ProfileDB(), email)) == (auth.user, Profile().to_dict())
