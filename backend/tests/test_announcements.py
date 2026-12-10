from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.routes.announcements import AnnouncementInput, AnnouncementStatus, create_announcement, change_announcement_status, published_announcements


class Snapshot:
    id = "notice-1"
    exists = True

    def __init__(self, data):
        self.data = data

    def to_dict(self):
        return self.data


class Collection:
    def __init__(self, name, writes):
        self.name = name
        self.writes = writes

    def document(self, key=None):
        return SimpleNamespace(id=key or "notice-1", get=lambda: Snapshot(self.writes.get("announcement", {})))

    def where(self, key, operator, value):
        assert self.name == "announcements"
        assert (key, operator, value) == ("status", "==", "published")
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def limit(self, count):
        assert count == 20
        return self

    def stream(self):
        return [Snapshot(self.writes["announcement"])] if self.writes.get("announcement", {}).get("status") == "published" else []


class Batch:
    def __init__(self, writes):
        self.writes = writes

    def set(self, ref, data):
        self.writes["announcement" if "title" in data else "audit"] = data

    def update(self, ref, data):
        self.writes["announcement"].update(data)

    def commit(self):
        self.writes["commits"] = self.writes.get("commits", 0) + 1


class DB:
    def __init__(self):
        self.writes = {}

    def collection(self, name):
        return Collection(name, self.writes)

    def batch(self):
        return Batch(self.writes)


def test_draft_is_hidden_until_published_and_actions_are_audited():
    db = DB()
    request = SimpleNamespace(state=SimpleNamespace(firestore=db, request_id="req-1"))
    identity = {"uid": "admin-1", "role": "admin"}
    created = create_announcement(AnnouncementInput(title=" Update ", body=" New guidance ", status="draft"), request, identity)
    assert created == {"id": "notice-1", "status": "draft"}
    assert db.writes["announcement"]["title"] == "Update"
    assert published_announcements(request, identity)["items"] == []
    change_announcement_status("notice-1", AnnouncementStatus(status="published"), request, identity)
    assert published_announcements(request, identity)["items"][0]["body"] == "New guidance"
    assert db.writes["audit"]["actor_uid"] == "admin-1"
    assert db.writes["audit"]["request_id"] == "req-1"
    assert db.writes["commits"] == 2


def test_blank_announcement_is_rejected_without_writes():
    db = DB()
    request = SimpleNamespace(state=SimpleNamespace(firestore=db))
    with pytest.raises(HTTPException) as error:
        create_announcement(AnnouncementInput(title=" ", body="body", status="published"), request, {"uid": "admin-1"})
    assert error.value.status_code == 422
    assert db.writes == {}
