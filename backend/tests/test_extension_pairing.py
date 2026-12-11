import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api.routes import extension_pairing as pairing


def test_pairing_is_single_use_and_bound_to_existing_uid(monkeypatch):
    monkeypatch.setenv("EXTENSION_PAIRING_HMAC_KEY", "k" * 40)
    async def no_limits(*args, **kwargs): return None
    monkeypatch.setattr(pairing, "enforce_limits", no_limits)
    from firebase_admin import firestore
    monkeypatch.setattr(firestore, "transactional", lambda fn: fn)
    stored = {}

    class Snapshot:
        def __init__(self, data, ref=None):
            self.data = data
            self.exists = bool(data)
            self.reference = ref
            self.id = "user-1"

        def to_dict(self):
            return self.data

    class Ref:
        def __init__(self, data):
            self.data = data

        def get(self, transaction=None):
            return Snapshot(self.data, self)

    pair_ref = Ref(stored)
    user_ref = Ref({"status": "active", "otp_verified": True, "role": "User",
                    "authorization_state": "active"})

    class Query:
        def where(self, key, op, digest):
            assert key == "code_hash" and op == "=="
            self.digest = digest
            return self

        def limit(self, value):
            assert value == 1
            return self

        def stream(self):
            return [pair_ref.get()] if stored.get("code_hash") == self.digest else []

    class DB:
        def collection(self, name):
            return self if name == "users" else QueryCollection()

        def document(self, uid):
            assert uid == "user-1"
            return user_ref

        def transaction(self):
            return Transaction()

    class QueryCollection(Query):
        def document(self, uid):
            assert uid == "user-1"
            return pair_ref

    class Transaction:
        def set(self, ref, values):
            ref.data.update(values)

        def update(self, ref, values):
            ref.data.update(values)

    auth = SimpleNamespace(get_user=lambda uid: SimpleNamespace(disabled=False, email_verified=True),
                           create_custom_token=lambda uid: b"firebase-custom-token")
    db = DB()
    monkeypatch.setattr(pairing, "_firebase_clients", lambda: (auth, db))
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": [],
                       "query_string": b"", "server": ("test", 80), "client": ("test", 1),
                       "scheme": "http", "http_version": "1.1"})
    request.state.firestore = db

    issued = asyncio.run(pairing.create_pairing(request, {"uid": "user-1"}))
    assert len(issued["code"]) == 16
    assert stored["code_hash"] != issued["code"]
    redeemed = asyncio.run(pairing.redeem_pairing(pairing.PairCode(code=issued["code"]), request))
    assert redeemed["custom_token"] == "firebase-custom-token"
    with pytest.raises(HTTPException) as replay:
        asyncio.run(pairing.redeem_pairing(pairing.PairCode(code=issued["code"]), request))
    assert replay.value.status_code == 400


def test_widget_requires_firebase_web_key_before_consuming_code(monkeypatch):
    monkeypatch.setenv("EXTENSION_PAIRING_HMAC_KEY", "k" * 40)
    monkeypatch.delenv("FIREBASE_WEB_API_KEY", raising=False)
    async def no_limits(*args, **kwargs): return None
    monkeypatch.setattr(pairing, "enforce_limits", no_limits)
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": [],
                       "query_string": b"", "server": ("test", 80), "client": ("test", 1),
                       "scheme": "http", "http_version": "1.1"})
    with pytest.raises(HTTPException) as error:
        asyncio.run(pairing.redeem_pairing(pairing.PairCode(code="A" * 16, client="widget"), request))
    assert error.value.status_code == 503
