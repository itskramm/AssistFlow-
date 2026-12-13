import asyncio
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
import httpx
from fastapi import HTTPException
from google.api_core.exceptions import AlreadyExists

from app.api.routes.admin import list_feedback
from app.api.routes.admin import export_feedback
from app.api.routes.chat import ChatRequest, FeedbackRequest, chat, feedback
from app.api.routes import chat as chat_module
from app.api import auth as authz
from app.main import app
from app.services import feedback as ratings


class Ref:
    def __init__(self, db, collection, key):
        self.db, self.collection, self.id = db, collection, key

    def get(self):
        data = self.db.records.get((self.collection, self.id))
        return SimpleNamespace(exists=data is not None, get=lambda field: data.get(field) if data else None)


class Batch:
    def __init__(self, db):
        self.db = db
        self.pending = []

    def create(self, ref, data):
        self.pending.append(("create", ref, data))

    def set(self, ref, data, merge=False):
        self.pending.append(("set", ref, data))

    def commit(self):
        if any((ref.collection, ref.id) in self.db.records for action, ref, _ in self.pending if action == "create"):
            raise AlreadyExists("duplicate")
        for action, ref, data in self.pending:
            self.db.records[(ref.collection, ref.id)] = data
        self.db.commits += 1


class DB:
    def __init__(self):
        self.records = {}
        self.commits = 0

    def collection(self, name):
        return SimpleNamespace(document=lambda key: Ref(self, name, key))

    def batch(self):
        return Batch(self)


def test_feedback_token_is_bound_to_account_and_expires(monkeypatch):
    monkeypatch.setenv("FEEDBACK_HMAC_KEY", "f" * 40)
    token = ratings.issue_feedback_token("user-1", "rag")
    assert ratings.verify_feedback_token(token, "user-1")["source"] == "rag"
    assert ratings.verify_feedback_token(token, "user-2") is None
    assert ratings.verify_feedback_token(token[:-1] + ("0" if token[-1] != "0" else "1"), "user-1") is None
    monkeypatch.setattr(ratings.time, "time", lambda: 10**12)
    assert ratings.verify_feedback_token(token, "user-1") is None


def test_chat_preserves_reply_and_issues_feedback_token_when_configured(monkeypatch):
    monkeypatch.setenv("FEEDBACK_HMAC_KEY", "f" * 40)
    async def no_limits(*args, **kwargs): return None
    monkeypatch.setattr(chat_module, "enforce_limits", no_limits)

    class ChatService:
        async def process_message(self, message, page_context, conversation):
            assert message == "How?"
            return {"reply": "Follow the approved SOP.", "status": "ok", "source": "rag", "latency_ms": 12}

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(chat_service=ChatService())),
                              state=SimpleNamespace(firestore=DB(), request_id="chat-request-1"))
    result = asyncio.run(chat(ChatRequest(message="How?"), request, {"uid": "user-1"}))
    assert result["reply"] == "Follow the approved SOP."
    assert ratings.verify_feedback_token(result["feedback_token"], "user-1")["source"] == "rag"
    assert ("usage_events", "chat-request-1") in request.state.firestore.records
    monkeypatch.delenv("FEEDBACK_HMAC_KEY")
    request.state.request_id = "chat-request-2"
    unconfigured = asyncio.run(chat(ChatRequest(message="How?"), request, {"uid": "user-1"}))
    assert unconfigured["reply"] == result["reply"]
    assert "feedback_token" not in unconfigured
    monkeypatch.setenv("FEEDBACK_HMAC_KEY", "f" * 40)

    class ErrorService:
        async def process_message(self, message, page_context, conversation):
            return {"reply": "Please provide a request.", "status": "error"}

    request.app.state.chat_service = ErrorService()
    request.state.request_id = "chat-request-3"
    error_result = asyncio.run(chat(ChatRequest(message=" "), request, {"uid": "user-1"}))
    assert "feedback_token" not in error_result


def test_duplicate_feedback_does_not_increment_count_or_change_rating(monkeypatch):
    monkeypatch.setenv("FEEDBACK_HMAC_KEY", "f" * 40)
    payload = ratings.verify_feedback_token(ratings.issue_feedback_token("user-1", "rag"), "user-1")
    db = DB()
    assert ratings.record_feedback(db, "user-1", payload, 1) == (True, 1)
    assert ratings.record_feedback(db, "user-1", payload, 2) == (False, 1)
    assert db.commits == 1
    assert db.records[("feedback", payload["id"])]["rating"] == 1
    assert ("usage_metrics", datetime.now(timezone.utc).date().isoformat()) in db.records
    assert "verified_positive_feedback" in db.records[("usage_metrics", datetime.now(timezone.utc).date().isoformat())]
    assert "feedback_source_rag_positive" in db.records[("usage_metrics", datetime.now(timezone.utc).date().isoformat())]
    assert not {"prompt", "reply", "message"} & db.records[("feedback", payload["id"])].keys()


def test_feedback_endpoint_rejects_legacy_unverified_rating(monkeypatch):
    monkeypatch.setenv("FEEDBACK_HMAC_KEY", "f" * 40)
    with pytest.raises(HTTPException) as error:
        asyncio.run(feedback(FeedbackRequest(feedback_token="invalid", rating=1),
                             SimpleNamespace(state=SimpleNamespace(firestore=DB())), {"uid": "user-1"}))
    assert error.value.status_code == 422


def test_admin_feedback_list_exposes_no_conversation_text():
    item = {"uid": "user-1", "rating": 1, "source": "rag", "created_at": datetime.now(timezone.utc),
            "prompt": "private customer text", "reply": "private response"}

    class Query:
        def order_by(self, *args, **kwargs): return self
        def limit(self, limit): return self
        def stream(self): return [SimpleNamespace(id="feedback-1", get=item.get)]

    db = SimpleNamespace(collection=lambda name: Query())
    result = list_feedback(SimpleNamespace(state=SimpleNamespace(firestore=db)), identity={"role": "admin"})
    assert result["items"][0]["rating"] == 1
    assert not {"prompt", "reply"} & result["items"][0].keys()


def test_feedback_filters_are_bounded_and_database_applied():
    applied = []
    class Query:
        def order_by(self, *args, **kwargs): return self
        def where(self, *args): applied.append(args); return self
        def limit(self, limit): return self
        def stream(self): return []
    db = SimpleNamespace(collection=lambda name: Query())
    list_feedback(SimpleNamespace(state=SimpleNamespace(firestore=db)), start_date=date(2026, 1, 1),
                  end_date=date(2026, 1, 7), rating=1, identity={"role": "admin"})
    assert any(row[0] == "created_at" and row[1] == ">=" for row in applied)
    assert any(row == ("rating", "==", 1) for row in applied)
    with pytest.raises(HTTPException) as error:
        list_feedback(SimpleNamespace(state=SimpleNamespace(firestore=db)), start_date=date(2026, 1, 1),
                      end_date=date(2026, 4, 10), identity={"role": "admin"})
    assert error.value.status_code == 422


def test_feedback_export_is_bounded_and_excludes_private_text():
    item = {"uid": "user-1", "rating": 1, "source": "rag", "created_at": datetime.now(timezone.utc),
            "prompt": "private prompt", "reply": "private reply"}
    class Query:
        def order_by(self, *args, **kwargs): return self
        def where(self, *args): return self
        def limit(self, amount): assert amount == 5001; return self
        def stream(self): return [SimpleNamespace(get=item.get)]
    db = SimpleNamespace(collection=lambda _name: Query())
    response = export_feedback(SimpleNamespace(state=SimpleNamespace(firestore=db)),
        start_date=date(2026, 1, 1), end_date=date(2026, 1, 2), identity={"role": "admin"})
    chunks = asyncio.run(_collect(response.body_iterator))
    csv_data = "".join(chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in chunks)
    assert "user-1" in csv_data and "rag" in csv_data
    assert "private prompt" not in csv_data and "private reply" not in csv_data
    assert response.headers["x-export-truncated"] == "false"


async def _collect(iterator):
    return [chunk async for chunk in iterator]


def test_regular_user_cannot_call_admin_feedback_api(monkeypatch):
    class Auth:
        def verify_id_token(self, token, check_revoked):
            return {"uid": "user-1", "email_verified": True}

    class UserDB:
        def collection(self, name):
            assert name == "users"
            return self

        def document(self, uid): return self
        def get(self): return SimpleNamespace(exists=True, to_dict=lambda: {"role": "User", "status": "active"})

    monkeypatch.setattr(authz, "_firebase_clients", lambda: (Auth(), UserDB()))

    async def request():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            return await client.get("/api/admin/feedback", headers={"Authorization": "Bearer valid"})

    assert asyncio.run(request()).status_code == 403
