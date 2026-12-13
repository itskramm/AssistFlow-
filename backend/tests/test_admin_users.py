from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.routes.admin import list_users


class Snapshot:
    def __init__(self, uid, data):
        self.id, self.data, self.exists = uid, data, data is not None

    def get(self, key, default=None):
        return self.data.get(key, default)


class Query:
    def __init__(self, db, rows=None, field=None, prefix=None, cursor=None, limit=None):
        self.db, self.rows = db, list(db.rows if rows is None else rows)
        self.field, self.prefix, self.cursor, self.page_size = field, prefix, cursor, limit

    def where(self, field, op, value):
        if op == "==":
            rows = [row for row in self.rows if row.get(field) == value]
            return Query(self.db, rows, self.field, self.prefix, self.cursor, self.page_size)
        if op == ">=":
            return Query(self.db, self.rows, field, value, self.cursor, self.page_size)
        if op == "<=":
            return Query(self.db, [r for r in self.rows if r.get(self.field, "") <= value],
                         self.field, self.prefix, self.cursor, self.page_size)

    def order_by(self, field):
        self.rows.sort(key=lambda row: row.get(field, ""))
        return self

    def limit(self, value):
        self.page_size = value
        return self

    def start_after(self, snapshot):
        self.cursor = snapshot.id
        return self

    def stream(self):
        if self.db.fail:
            raise RuntimeError("Firestore unavailable")
        rows = self.rows
        if self.field:
            rows = [r for r in rows if r.get(self.field, "") >= self.prefix]
        if self.cursor:
            indices = [i for i, row in enumerate(rows) if row.id == self.cursor]
            if indices:
                rows = rows[indices[0] + 1:]
        return iter(rows[:self.page_size])


class Collection:
    def __init__(self, db):
        self.db = db

    def where(self, *args):
        return Query(self.db).where(*args)

    def order_by(self, field):
        return Query(self.db).order_by(field)

    def document(self, uid):
        row = next((row for row in self.db.rows if row.id == uid), None)
        return SimpleNamespace(get=lambda: row or Snapshot(uid, None))


class DB:
    def __init__(self, rows=(), fail=False):
        self.rows = [Snapshot(uid, data) for uid, data in rows]
        self.fail = fail

    def collection(self, _name):
        return Collection(self)


def call(db, limit=2, page_token=None, q=None, role=None, status=None):
    request = SimpleNamespace(state=SimpleNamespace(firestore=db))
    return list_users(request, limit=limit, page_token=page_token, q=q, role=role, status=status, identity={})


def rows(count):
    return [(f"u{i}", {"email": f"u{i}@example.com", "email_search": f"u{i}@example.com",
                      "full_name": f"User {i}", "full_name_search": f"user {i}", "created_at": i})
            for i in range(count)]


def test_users_empty_collection():
    assert call(DB()) == {"items": [], "next_page_token": None}


def test_users_fewer_than_page_limit():
    result = call(DB(rows(1)))
    assert [row["uid"] for row in result["items"]] == ["u0"]
    assert result["next_page_token"] is None


def test_users_exact_page_limit_has_no_false_next_page():
    result = call(DB(rows(2)))
    assert len(result["items"]) == 2
    assert result["next_page_token"] is None


def test_users_multiple_pages_use_last_returned_document_as_cursor():
    db = DB(rows(5))
    first = call(db)
    second = call(db, page_token=first["next_page_token"])
    third = call(db, page_token=second["next_page_token"])
    assert [r["uid"] for r in first["items"]] == ["u0", "u1"]
    assert first["next_page_token"] == "u1"
    assert [r["uid"] for r in second["items"]] == ["u2", "u3"]
    assert [r["uid"] for r in third["items"]] == ["u4"]
    assert third["next_page_token"] is None


def test_users_invalid_cursor_is_rejected():
    with pytest.raises(HTTPException) as error:
        call(DB(rows(1)), page_token="missing")
    assert error.value.status_code == 422


def test_users_email_prefix_search():
    result = call(DB(rows(4)), q="U2@EXAMPLE.COM")
    assert [row["uid"] for row in result["items"]] == ["u2"]


def test_users_full_name_prefix_search():
    result = call(DB(rows(4)), q="USER 3")
    assert [row["uid"] for row in result["items"]] == ["u3"]


def test_users_role_and_status_filters():
    data = rows(3)
    data[0][1].update(role="User", status="active")
    data[1][1].update(role="Admin", status="active")
    data[2][1].update(role="Admin", status="suspended")
    result = call(DB(data), role="admin", status="active")
    assert [row["uid"] for row in result["items"]] == ["u1"]


def test_users_invalid_filter_is_rejected():
    with pytest.raises(HTTPException) as error:
        call(DB(rows(1)), role="owner")
    assert error.value.status_code == 422


def test_regular_administrator_cannot_query_privileged_roles():
    with pytest.raises(HTTPException) as error:
        list_users(SimpleNamespace(state=SimpleNamespace(firestore=DB(rows(1)))),
                   role="admin", identity={"role": "admin"})
    assert error.value.status_code == 403


def test_users_query_failure_is_reported_as_service_unavailable():
    with pytest.raises(HTTPException) as error:
        call(DB(rows(1), fail=True))
    assert error.value.status_code == 503
