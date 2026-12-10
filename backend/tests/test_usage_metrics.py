from datetime import datetime, timezone
from types import SimpleNamespace

from app.api.routes.admin import overview
from app.services.usage_metrics import record_usage


def test_recorded_metrics_have_no_prompt_or_reply():
    writes = []

    class Ref:
        def set(self, changes, merge):
            writes.append((changes, merge))

    class DB:
        def collection(self, name):
            assert name == "usage_metrics"
            return self

        def document(self, day):
            assert day == datetime.now(timezone.utc).date().isoformat()
            return Ref()

    record_usage(DB(), source="rag", latency_ms=120)
    fields, merge = writes[0]
    assert merge is True
    assert {"requests", "successful_ai", "latency_sum_ms", "latency_count", "source_rag"} <= fields.keys()
    assert not {"prompt", "reply", "uid", "message"} & fields.keys()


def test_overview_uses_recorded_daily_counts():
    day = datetime.now(timezone.utc).date().isoformat()

    class Query:
        def __init__(self, value):
            self.value = value

        def where(self, *args):
            return Query(1)

        def count(self):
            return self

        def get(self):
            return [[SimpleNamespace(value=self.value)]]

    class DB:
        def collection(self, name):
            return Query(3) if name == "users" else self

        def document(self, value):
            assert value == day
            return value

        def get_all(self, refs):
            assert refs == [day]
            return [SimpleNamespace(id=day, exists=True, to_dict=lambda: {
                "requests": 2, "successful_ai": 1, "failed": 1,
                "latency_sum_ms": 200, "latency_count": 2,
                "verified_positive_feedback": 1, "verified_negative_feedback": 1,
            })]

    result = overview(SimpleNamespace(state=SimpleNamespace(firestore=DB())), days=1, identity={})
    assert result["accounts"] == {"total": 3, "suspended": 1}
    assert result["ai"] == {"requests": 2, "successful": 1, "failed": 1,
                            "positive_feedback_rate": 50.0, "average_latency_ms": 100.0}


def test_legacy_unsigned_feedback_is_not_displayed_as_verified():
    day = datetime.now(timezone.utc).date().isoformat()

    class Query:
        def count(self): return self
        def get(self): return [[SimpleNamespace(value=0)]]
        def where(self, *args): return self

    class DB:
        def collection(self, name): return Query() if name == "users" else self
        def document(self, value): return value
        def get_all(self, refs):
            return [SimpleNamespace(id=day, exists=True,
                                    to_dict=lambda: {"positive_feedback": 100, "negative_feedback": 1})]

    result = overview(SimpleNamespace(state=SimpleNamespace(firestore=DB())), days=1, identity={})
    assert result["ai"]["positive_feedback_rate"] is None
