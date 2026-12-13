import asyncio
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.routes.admin import export_report


class Query:
    def count(self): return self
    def get(self): return [[SimpleNamespace(value=3)]]
    def where(self, *args): return self
    def limit(self, _limit): return self
    def order_by(self, *args, **kwargs): return self
    def stream(self):
        item = {"uid": "<script>alert(1)</script>", "rating": 1, "source": "rag",
                "created_at": "2026-01-01T00:00:00Z"}
        return [SimpleNamespace(get=item.get)]


class DB:
    def collection(self, _name): return Query()
    def get_all(self, refs): return []


def request(): return SimpleNamespace(state=SimpleNamespace(firestore=DB()))


def test_knowledge_report_marks_missing_metadata_instead_of_inventing_counts():
    response = export_report("knowledge", request(), date(2026, 1, 1), date(2026, 1, 1), identity={"role": "admin"})
    body = "".join(chunk.decode() if isinstance(chunk, bytes) else chunk
                   for chunk in asyncio.run(_collect(response.body_iterator)))
    assert "unavailable_document_metadata_not_configured" in body


def test_print_report_escapes_user_data_and_includes_period():
    response = export_report("feedback", request(), date(2026, 1, 1), date(2026, 1, 1),
                             format="html", identity={"role": "admin"})
    assert "2026-01-01 through 2026-01-01 UTC" in response.body.decode()
    assert "&lt;script&gt;" in response.body.decode()
    assert "<script>alert(1)</script>" not in response.body.decode()


def test_admin_activity_report_is_superadmin_only():
    with pytest.raises(HTTPException) as error:
        export_report("admin_activity", request(), date(2026, 1, 1), date(2026, 1, 1), identity={"role": "admin"})
    assert error.value.status_code == 403


async def _collect(iterator):
    return [chunk async for chunk in iterator]
