from types import SimpleNamespace

import pytest

from scripts.backfill_user_search_fields import backfill_page, normalized_search_fields


class BackfillBatch:
    def __init__(self): self.writes = []
    def update(self, ref, fields): self.writes.append((ref.id, fields))
    def commit(self):
        for uid, fields in self.writes:
            self.db.profiles[uid].update(fields)


class BackfillQuery:
    def __init__(self, db, docs=None, cursor=None, limit=None):
        self.db, self.docs, self.cursor, self.page_limit = db, list(docs or db.docs), cursor, limit
    def order_by(self, _field): return self
    def start_after(self, snapshot):
        self.cursor = snapshot.id
        return self
    def limit(self, value): self.page_limit = value; return self
    def stream(self):
        docs = self.docs
        if self.cursor:
            start = next(i for i, doc in enumerate(docs) if doc.id == self.cursor) + 1
            docs = docs[start:]
        return iter(docs[:self.page_limit])


class BackfillDB:
    def __init__(self, profiles):
        self.profiles = profiles
        self.docs = [SimpleNamespace(id=uid, exists=True, reference=SimpleNamespace(id=uid),
            to_dict=lambda uid=uid: self.profiles[uid]) for uid in sorted(profiles)]
    def collection(self, _name):
        return SimpleNamespace(order_by=lambda _field: BackfillQuery(self),
            document=lambda uid: SimpleNamespace(get=lambda: next((d for d in self.docs if d.id == uid),
                SimpleNamespace(exists=False))))
    def batch(self):
        batch = BackfillBatch()
        batch.db = self
        return batch


def test_search_fields_normalize_name_and_email_without_mutating_profile():
    profile = {"email": "Agent+1@Example.COM ", "full_name": "  Élodie Santos "}
    assert normalized_search_fields(profile) == {
        "email_search": "agent+1@example.com", "full_name_search": "élodie santos"}
    assert "email_search" not in profile


def test_backfill_updates_only_derived_search_fields_and_paginates():
    db = BackfillDB({"u1": {"email": "one@example.com", "full_name": "One User", "status": "active"},
                     "u2": {"email": "two@example.com", "full_name": "Two User", "role": "Admin"},
                     "u3": {"email": "three@example.com", "full_name": "Three User"}})
    first = backfill_page(db, limit=2)
    second = backfill_page(db, limit=2, cursor=first["next_cursor"])
    assert first["updated"] == 2 and first["next_cursor"] == "u2"
    assert second["updated"] == 1 and second["next_cursor"] is None
    assert db.profiles["u2"]["role"] == "Admin"
    assert db.profiles["u2"]["full_name_search"] == "two user"


def test_backfill_requires_bounded_page_size():
    with pytest.raises(ValueError):
        backfill_page(BackfillDB({}), limit=401)
