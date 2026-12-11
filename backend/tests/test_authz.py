import asyncio
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api import auth as authz
from app.api.routes.admin import RoleChange, set_role


class FakeDoc:
    def __init__(self, data):
        self.exists = data is not None
        self.data = data

    def to_dict(self):
        return self.data


class FakeDB:
    def __init__(self, data):
        self.data = data

    def collection(self, _name):
        return self

    def document(self, _uid):
        return self

    def get(self):
        return FakeDoc(self.data)


class FakeAuth:
    def __init__(self, claims):
        self.claims = claims

    def verify_id_token(self, _token, check_revoked):
        assert check_revoked is True
        return self.claims


def request():
    return Request({"type": "http", "method": "GET", "path": "/api/me", "headers": [], "query_string": b"", "server": ("test", 80), "client": ("test", 1), "scheme": "http", "http_version": "1.1"})


def run_auth(claims, profile, roles, monkeypatch):
    monkeypatch.setattr(authz, "_firebase_clients", lambda: (FakeAuth(claims), FakeDB(profile)))
    dependency = authz.require_roles(*roles)
    return asyncio.run(dependency(request(), "Bearer valid"))


def test_regular_user_authorized_from_server_record(monkeypatch):
    identity = run_auth({"uid": "u1", "email_verified": True},
                        {"role": "User", "status": "active", "otp_verified": True}, ("user",), monkeypatch)
    assert identity["role"] == "user"


def test_missing_security_state_fails_closed(monkeypatch):
    with pytest.raises(HTTPException) as error:
        run_auth({"uid": "u1", "email_verified": True}, {"role": "User"}, ("user",), monkeypatch)
    assert error.value.status_code == 403


def test_firebase_admin_service_account_json_parser(monkeypatch):
    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT_JSON", raising=False)
    assert authz._service_account_info() is None
    valid = ('{"type":"service_account","project_id":"assistflow-test",'
             '"client_email":"test@example.com","private_key":"not-a-real-key"}')
    assert authz._service_account_info(valid)["project_id"] == "assistflow-test"
    with pytest.raises(ValueError):
        authz._service_account_info('{"type":"service_account","project_id":"missing-fields"}')


def test_admin_claim_must_match_authorization_record(monkeypatch):
    with pytest.raises(HTTPException) as error:
        run_auth({"uid": "u1", "email_verified": True, "role": "admin"}, {"role": "User"}, ("admin",), monkeypatch)
    assert error.value.status_code == 403


def test_suspended_user_is_rejected(monkeypatch):
    with pytest.raises(HTTPException) as error:
        run_auth({"uid": "u1", "email_verified": True}, {"role": "User", "status": "suspended"}, ("user",), monkeypatch)
    assert error.value.status_code == 403


def test_unverified_email_is_rejected(monkeypatch):
    with pytest.raises(HTTPException) as error:
        run_auth({"uid": "u1", "email_verified": False}, {"role": "User"}, ("user",), monkeypatch)
    assert error.value.status_code == 403


def test_role_change_requires_recent_authentication_and_disallows_self():
    with pytest.raises(HTTPException) as stale:
        set_role("other", RoleChange(role="admin"), request(),
                 {"uid": "actor", "claims": {"auth_time": 0}})
    assert stale.value.status_code == 403
    with pytest.raises(HTTPException) as self_change:
        set_role("actor", RoleChange(role="admin"), request(),
                 {"uid": "actor", "claims": {"auth_time": time.time()}})
    assert self_change.value.status_code == 403
