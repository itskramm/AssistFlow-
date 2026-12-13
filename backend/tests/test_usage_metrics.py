from datetime import datetime, timezone
from types import SimpleNamespace

from app.api.routes.admin import ai_analytics, overview
from app.services.usage_metrics import record_usage


class MetricsDB:
    def __init__(self, failures=0):
        self.events = {}
        self.metrics = {}
        self.failures = failures

    def collection(self, name):
        return MetricsCollection(self, name)

    def batch(self):
        return MetricsBatch(self)


class MetricsCollection:
    def __init__(self, db, name): self.db, self.name = db, name
    def document(self, key): return MetricsRef(self.db, self.name, key)


class MetricsRef:
    def __init__(self, db, collection, key): self.db, self.collection, self.key = db, collection, key


class MetricsBatch:
    def __init__(self, db): self.db, self.event, self.aggregate = db, None, None
    def create(self, ref, data): self.event = (ref, data)
    def set(self, ref, data, merge): self.aggregate = (ref, data, merge)
    def commit(self):
        if self.db.failures:
            self.db.failures -= 1
            raise RuntimeError("temporary write failure")
        event_ref, event = self.event
        if event_ref.key in self.db.events:
            from google.api_core.exceptions import AlreadyExists
            raise AlreadyExists("duplicate")
        self.db.events[event_ref.key] = event
        ref, changes, _ = self.aggregate
        current = self.db.metrics.setdefault(ref.key, {})
        for field, value in changes.items():
            if hasattr(value, "value") and value.__class__.__name__ == "Increment":
                current[field] = current.get(field, 0) + value.value
            else: current[field] = value


def test_recorded_metrics_have_no_prompt_or_reply():
    db = MetricsDB()
    assert record_usage(db, request_id="req-1", source="rag", latency_ms=120,
                        retrieval_latency_ms=20, generation_latency_ms=90) is True
    day = datetime.now(timezone.utc).date().isoformat()
    fields = db.metrics[day]
    assert {"requests", "accepted_requests", "successful_ai", "latency_sum_ms",
            "retrieval_latency_sum_ms", "generation_latency_sum_ms",
            "latency_count", "latency_le_250ms", "source_rag"} <= fields.keys()
    assert db.events["req-1"]["retrieval_latency_ms"] == 20
    assert not {"prompt", "reply", "uid", "message"} & db.events["req-1"].keys()


def test_usage_event_is_idempotent_and_does_not_double_increment():
    db = MetricsDB()
    assert record_usage(db, request_id="req-duplicate", source="general", latency_ms=80)
    assert not record_usage(db, request_id="req-duplicate", source="general", latency_ms=80)
    metric = db.metrics[datetime.now(timezone.utc).date().isoformat()]
    assert metric["requests"] == 1
    assert metric["successful_ai"] == 1


def test_usage_write_retries_transient_failure(monkeypatch):
    db = MetricsDB(failures=1)
    monkeypatch.setattr("app.services.usage_metrics.time.sleep", lambda _seconds: None)
    assert record_usage(db, request_id="req-retry", source="offline-cache")
    assert len(db.events) == 1


def test_usage_write_returns_incomplete_after_bounded_failures(monkeypatch, caplog, tmp_path):
    import app.services.usage_metrics as metrics
    monkeypatch.setattr(metrics, "OUTBOX_PATH", str(tmp_path / "usage.sqlite3"))
    db = MetricsDB(failures=10)
    monkeypatch.setattr("app.services.usage_metrics.time.sleep", lambda _seconds: None)
    assert not record_usage(db, request_id="req-outage", source="rag")
    assert db.events == {}
    assert metrics.outbox_health()["pending_events"] == 1
    assert "usage_event_write_failed" in caplog.text


def test_outbox_recovers_durably_and_replay_is_idempotent(monkeypatch, tmp_path):
    import app.services.usage_metrics as metrics
    monkeypatch.setattr(metrics, "OUTBOX_PATH", str(tmp_path / "usage.sqlite3"))
    monkeypatch.setattr("app.services.usage_metrics.time.sleep", lambda _seconds: None)
    unavailable = MetricsDB(failures=3)
    assert not record_usage(unavailable, request_id="req-recover", source="general", latency_ms=55)
    assert metrics.outbox_health()["pending_events"] == 1
    recovered = MetricsDB()
    metrics.flush_pending(recovered, limit=1)
    assert metrics.outbox_health()["pending_events"] == 0
    metrics.flush_pending(recovered, limit=1)
    assert recovered.metrics[datetime.now(timezone.utc).date().isoformat()]["requests"] == 1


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
            return Query(3) if name == "users" else (Query(0) if name == "access_requests" else self)

        def document(self, value):
            assert value == day
            return value

        def get_all(self, refs):
            assert refs == [day]
            return [SimpleNamespace(id=day, exists=True, to_dict=lambda: {
                "requests": 2, "successful_ai": 1, "failed": 1,
                "latency_sum_ms": 200, "latency_count": 2,
                "latency_le_100ms": 1, "latency_le_250ms": 1,
                "verified_positive_feedback": 1, "verified_negative_feedback": 1,
            })]

    result = overview(SimpleNamespace(state=SimpleNamespace(firestore=DB())), days=1, identity={})
    assert result["accounts"]["total"] == 3
    assert result["accounts"]["suspended"] == 1
    assert result["accounts"]["verified"] == 1
    assert result["ai"]["requests"] == 2
    assert result["ai"]["accepted_requests"] == 2
    assert result["ai"]["successful"] == 1
    assert result["ai"]["failed"] == 1
    assert result["ai"]["positive_feedback_rate"] == 50.0
    assert result["ai"]["average_latency_ms"] == 100.0
    assert result["ai"]["median_latency_upper_bound_ms"] == 100
    assert result["ai"]["p95_latency_upper_bound_ms"] == 250


def test_legacy_unsigned_feedback_is_not_displayed_as_verified():
    day = datetime.now(timezone.utc).date().isoformat()

    class Query:
        def count(self): return self
        def get(self): return [[SimpleNamespace(value=0)]]
        def where(self, *args): return self

    class DB:
        def collection(self, name): return Query() if name in {"users", "access_requests"} else self
        def document(self, value): return value
        def get_all(self, refs):
            return [SimpleNamespace(id=day, exists=True,
                                    to_dict=lambda: {"positive_feedback": 100, "negative_feedback": 1})]

    result = overview(SimpleNamespace(state=SimpleNamespace(firestore=DB())), days=1, identity={})
    assert result["ai"]["positive_feedback_rate"] is None


def test_ai_analytics_uses_aggregates_and_separates_sources():
    day = datetime.now(timezone.utc).date().isoformat()

    class DB:
        def collection(self, _name): return self
        def document(self, value): return value
        def get_all(self, refs):
            assert refs == [day]
            data = {"metric_schema_version": 2, "requests": 5, "accepted_requests": 5,
                    "successful_ai": 3, "failed": 1, "source_rag": 3,
                    "source_offline_cache": 1, "outcome_offline_cache": 1,
                    "source_other": 1, "outcome_internal_error": 1,
                    "verified_positive_feedback": 1, "verified_negative_feedback": 1,
                    "latency_count": 3, "latency_sum_ms": 300}
            return [SimpleNamespace(id=day, exists=True, to_dict=lambda: data)]

    request = SimpleNamespace(state=SimpleNamespace(firestore=DB()))
    result = ai_analytics(request, days=1, identity={})
    assert result["totals"]["requests"] == 5
    assert result["totals"]["successful_ai"] == 3
    assert result["totals"]["ai_success_rate"] == 60.0
    assert result["totals"]["offline_fallback_rate"] == 20.0
    assert result["totals"]["positive_feedback_rate"] == 50.0
    assert result["response_sources"]["offline-cache"] == 1
    assert result["requests_by_day"][0]["schema_v2"] is True


def test_ai_analytics_rejects_unbounded_or_ambiguous_filters():
    request = SimpleNamespace(state=SimpleNamespace(firestore=None))
    for args in ({"days": 91}, {"source": "unsupported"}, {"source": "rag", "outcome": "success_rag"}):
        try:
            ai_analytics(request, identity={}, **args)
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 422
        else:
            raise AssertionError("invalid analytics filters must be rejected")
