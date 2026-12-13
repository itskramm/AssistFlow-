"""Authenticated administrative read and account-control endpoints."""

from datetime import date, datetime, timedelta, timezone
import csv
import html
from io import StringIO
import logging
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from google.cloud import firestore
from pydantic import BaseModel, Field

from app.api.auth import _firebase_clients, admin_only, superadmin_only, user_or_admin
from app.services.activity import record_activity
from app.services.usage_metrics import recorder_health, outbox_health
from app.core.config import CHROMA_DB_PATH, OFFLINE_DB_PATH
from app.services.chat_service import COLLECTION_NAME
from app.services.privacy import redact_sensitive

router = APIRouter(prefix="/api", tags=["authorization", "administration"])
logger = logging.getLogger("assistflow.admin")


@router.get("/me")
def me(identity: dict = Depends(user_or_admin)):
    profile = identity["profile"]
    return {"uid": identity["uid"], "role": identity["role"], "email": profile.get("email"),
            "display_name": profile.get("full_name"), "permissions": [identity["role"]]}


class ActivitySignal(BaseModel):
    session_start: bool = False


@router.post("/activity")
def activity(request: Request, body: ActivitySignal,
             identity: dict = Depends(user_or_admin)):
    """Record authenticated session/activity evidence using server timestamps."""
    try:
        recorded = record_activity(request.state.firestore, identity["uid"], identity["profile"],
                                   session_start=body.session_start)
    except Exception as exc:
        logger.warning("activity_record_failed error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Activity could not be synchronized") from exc
    return {"recorded": recorded, "server_time": datetime.now(timezone.utc).isoformat()}


@router.get("/admin/overview")
def overview(request: Request, days: int = 30, identity: dict = Depends(admin_only)):
    if not 1 <= days <= 90:
        raise HTTPException(status_code=422, detail="days must be between 1 and 90")
    db = request.state.firestore
    users = db.collection("users")
    def count(query):
        try:
            return query.count().get()[0][0].value
        except Exception as exc:
            logger.warning("Admin overview count failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=503, detail="Account statistics are temporarily unavailable") from exc

    profile_total = count(users)
    suspended = count(users.where("status", "==", "suspended"))
    active = count(users.where("status", "==", "active"))
    completed = (count(users.where("registration_state", "==", "complete"))
                 + count(users.where("registration_state", "==", "legacy_reconciled")))
    verified = count(users.where("email_verified", "==", True).where("otp_verified", "==", True))
    regular = count(users.where("role", "==", "User"))
    administrators = count(users.where("role", "==", "Admin"))
    super_administrators = count(users.where("role", "==", "Super Admin"))
    pending_access = count(db.collection("access_requests").where("status", "==", "pending"))
    activity_now = datetime.now(timezone.utc)
    daily_active = count(users.where("last_activity_at", ">=", activity_now - timedelta(hours=24)))
    weekly_active = count(users.where("last_activity_at", ">=", activity_now - timedelta(days=7)))
    monthly_active = count(users.where("last_activity_at", ">=", activity_now - timedelta(days=30)))
    chatbot_users_monthly = count(users.where("last_chatbot_activity_at", ">=", activity_now - timedelta(days=30)))
    today = datetime.now(timezone.utc).date()
    dates = [(today - timedelta(days=offset)).isoformat() for offset in range(days - 1, -1, -1)]
    period_start = datetime.combine(today - timedelta(days=days - 1), datetime.min.time(), tzinfo=timezone.utc)
    period_end = datetime.combine(today + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    new_registrations = count(users.where("registration_state", "==", "complete")
                              .where("registration_completed_at", ">=", period_start)
                              .where("registration_completed_at", "<", period_end))
    try:
        snapshots = list(db.get_all([db.collection("usage_metrics").document(day) for day in dates]))
    except Exception as exc:
        logger.warning("Admin overview usage read failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Usage statistics are temporarily unavailable") from exc
    rows = {snap.id: snap.to_dict() for snap in snapshots if snap.exists}
    count_metric = lambda field: sum((row or {}).get(field, 0) for row in rows.values())
    feedback_total = count_metric("verified_positive_feedback") + count_metric("verified_negative_feedback")
    latency_count = count_metric("latency_count")
    latency_bucket_edges = [100, 250, 500, 1000, 2000, 5000, 10000]
    latency_buckets = [count_metric(f"latency_le_{edge}ms") for edge in latency_bucket_edges]

    def histogram_percentile(percentile):
        if not latency_count:
            return None
        target = max(1, int((latency_count * percentile) + 0.999999))
        cumulative = 0
        for edge, amount in zip(latency_bucket_edges, latency_buckets):
            cumulative += amount
            if cumulative >= target:
                return edge
        return None

    accepted_requests = sum(row.get("accepted_requests", row.get("requests", 0)) for row in rows.values())
    ai = ({"requests": count_metric("requests"), "successful": count_metric("successful_ai"),
           "accepted_requests": accepted_requests,
           "failed": count_metric("failed"), "offline_cache": count_metric("outcome_offline_cache"),
           "offline_fallback": count_metric("outcome_offline_fallback"),
           "positive_feedback_rate": round(100 * count_metric("verified_positive_feedback") / feedback_total, 1) if feedback_total else None,
           "average_latency_ms": round(count_metric("latency_sum_ms") / latency_count, 1) if latency_count else None,
           "median_latency_upper_bound_ms": histogram_percentile(0.5),
           "p95_latency_upper_bound_ms": histogram_percentile(0.95),
           "latency_sample_count": latency_count,
           "latency_percentile_sample_count": latency_count,
           "latency_percentiles_available": bool(latency_count and latency_buckets[-1] == latency_count)}
          if rows else {})
    for phase in ("retrieval", "generation"):
        sample_count = count_metric(f"{phase}_latency_count")
        buckets = [count_metric(f"{phase}_latency_le_{edge}ms") for edge in latency_bucket_edges]
        def phase_percentile(fraction):
            if not sample_count: return None
            target = max(1, int(sample_count * fraction + 0.999999))
            cumulative = 0
            for edge, amount in zip(latency_bucket_edges, buckets):
                cumulative += amount
                if cumulative >= target: return edge
            return None
        ai[f"{phase}_latency"] = {
            "average_ms": round(count_metric(f"{phase}_latency_sum_ms") / sample_count, 1) if sample_count else None,
            "median_bucket_upper_bound_ms": phase_percentile(0.5),
            "p95_bucket_upper_bound_ms": phase_percentile(0.95),
            "sample_count": sample_count,
        }
    return {"accounts": {"total": profile_total, "firestore_profiles": profile_total,
                          "firebase_auth_accounts": None, "completed_profiles": completed,
                          "verified": verified, "unverified": max(completed - verified, 0),
                          "active": active, "suspended": suspended, "regular": regular,
                          "administrators": administrators, "super_administrators": super_administrators,
                          "pending_access_requests": pending_access,
                          "new_registrations": new_registrations,
                          "daily_active_users": daily_active, "weekly_active_users": weekly_active,
                          "monthly_active_users": monthly_active,
                          "monthly_chatbot_users": chatbot_users_monthly},
            "ai": ai, "window": {"start": dates[0], "end": dates[-1], "days": days},
            "requests_by_day": [{"date": day,
                                 "requests": ((rows[day].get("accepted_requests", rows[day].get("requests", 0))) if day in rows else None),
                                 "available": day in rows,
                                 "complete": bool(rows.get(day, {}).get("metric_schema_version", 0) >= 2)} for day in dates],
            "metric_completeness": {"recorded_days": len(rows),
                                    "schema_v2_days": sum(1 for row in rows.values() if row.get("metric_schema_version", 0) >= 2),
                                    "missing_days": days - len(rows), "reporting_timezone": "UTC",
                                    "coverage": "schema_v2_atomic_events; exhausted writes are queued locally and recovered on later usage writes",
                                    "outbox": outbox_health()},
            "availability": {"firebase_auth_accounts": "unavailable_without_bounded_auth_aggregate",
                             "active_users": "server_throttled_last_activity_at_24h_7d_30d",
                             "daily_metric_completeness": "record_exists_does_not_prove_full_day_coverage"}}


@router.get("/admin/analytics")
def ai_analytics(request: Request, days: int = 30, source: str | None = None,
                 outcome: str | None = None, identity: dict = Depends(admin_only)):
    """Aggregate-only, bounded AI analytics. No prompts or conversation data are read."""
    if not 1 <= days <= 90:
        raise HTTPException(status_code=422, detail="days must be between 1 and 90")
    allowed_sources = {"rag", "general", "offline-cache", "fallback", "help", "scope", "other"}
    outcome_fields = {
        "success_rag": "outcome_success_rag", "success_general": "outcome_success_general",
        "offline_cache": "outcome_offline_cache", "offline_fallback": "outcome_offline_fallback",
        "internal_error": "outcome_internal_error", "provider_error": "provider_failures",
        "retrieval_error": "retrieval_failures", "rate_limited": "outcome_rate_limited",
        "capacity_rejected": "outcome_capacity_rejected", "timeout": "outcome_timeout",
        "cancelled": "outcome_cancelled", "non_ai_response": "outcome_non_ai_response",
    }
    if source and source not in allowed_sources:
        raise HTTPException(status_code=422, detail="Unsupported response source filter")
    if outcome and outcome not in outcome_fields:
        raise HTTPException(status_code=422, detail="Unsupported request outcome filter")
    if source and outcome:
        raise HTTPException(status_code=422, detail="Choose either a response source or an outcome filter")
    today = datetime.now(timezone.utc).date()
    dates = [(today - timedelta(days=offset)).isoformat() for offset in range(days - 1, -1, -1)]
    db = request.state.firestore
    try:
        snaps = list(db.get_all([db.collection("usage_metrics").document(day) for day in dates]))
    except Exception as exc:
        logger.warning("AI analytics usage read failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="AI analytics are temporarily unavailable") from exc
    rows = {snap.id: snap.to_dict() or {} for snap in snaps if snap.exists}
    source_names = {"rag": "source_rag", "general": "source_general", "offline-cache": "source_offline_cache",
                    "fallback": "source_fallback", "help": "source_help", "scope": "source_scope", "other": "source_other"}
    source_counts = {name: sum(row.get(field, 0) for row in rows.values()) for name, field in source_names.items()}
    outcome_counts = {name: sum(row.get(field, 0) for row in rows.values()) for name, field in outcome_fields.items()}
    latency_edges = [100, 250, 500, 1000, 2000, 5000, 10000]
    latency_count = sum(row.get("latency_count", 0) for row in rows.values())
    latency_buckets = [sum(row.get(f"latency_le_{edge}ms", 0) for row in rows.values()) for edge in latency_edges]

    def latency_percentile(percentile):
        if not latency_count:
            return None
        target = max(1, int(latency_count * percentile + 0.999999))
        cumulative = 0
        for edge, count_in_bucket in zip(latency_edges, latency_buckets):
            cumulative += count_in_bucket
            if cumulative >= target:
                return edge
        return None

    def day_value(row):
        if source:
            return row.get(source_names[source], 0)
        if outcome:
            return row.get(outcome_fields[outcome], 0)
        return row.get("requests", 0)

    series = [{"date": day, "requests": day_value(rows[day]) if day in rows else None,
               "successful_ai": rows[day].get("successful_ai", 0) if day in rows else None,
               "failed": rows[day].get("failed", 0) if day in rows else None,
               "offline": ((rows[day].get("outcome_offline_cache", 0) + rows[day].get("outcome_offline_fallback", 0)) if day in rows else None),
               "positive_feedback": rows[day].get("verified_positive_feedback", 0) if day in rows else None,
               "negative_feedback": rows[day].get("verified_negative_feedback", 0) if day in rows else None,
               "average_latency_ms": (round(rows[day].get("latency_sum_ms", 0) / rows[day].get("latency_count", 0), 1)
                                      if day in rows and rows[day].get("latency_count", 0) else None),
               "available": day in rows,
               "schema_v2": bool(rows.get(day, {}).get("metric_schema_version", 0) >= 2)} for day in dates]
    total_requests = sum(value for value in (day_value(row) for row in rows.values()) if isinstance(value, (int, float)))
    successful_ai = sum(row.get("successful_ai", 0) for row in rows.values())
    accepted = sum(row.get("accepted_requests", row.get("requests", 0)) for row in rows.values())
    period_accepted = accepted
    failures = sum(row.get("failed", 0) for row in rows.values())
    if source:
        total_requests = source_counts[source]
        accepted = total_requests
        successful_ai = total_requests if source in {"rag", "general"} else 0
        failures = 0  # Failure causes are not currently partitioned by final response source.
    elif outcome:
        total_requests = outcome_counts[outcome]
        accepted = 0 if outcome in {"rate_limited", "capacity_rejected"} else total_requests
        successful_ai = total_requests if outcome in {"success_rag", "success_general"} else 0
        failures = total_requests if outcome in {"internal_error", "timeout", "cancelled"} else 0
    positive = sum(row.get("verified_positive_feedback", 0) for row in rows.values())
    negative = sum(row.get("verified_negative_feedback", 0) for row in rows.values())
    feedback_count = positive + negative
    latency_sum = sum(row.get("latency_sum_ms", 0) for row in rows.values())
    phase_latency = {}
    for phase in ("retrieval", "generation"):
        count_phase = sum(row.get(f"{phase}_latency_count", 0) for row in rows.values())
        buckets = [sum(row.get(f"{phase}_latency_le_{edge}ms", 0) for row in rows.values()) for edge in latency_edges]
        def phase_percentile(fraction):
            if not count_phase: return None
            target = max(1, int(count_phase * fraction + 0.999999))
            cumulative = 0
            for edge, amount in zip(latency_edges, buckets):
                cumulative += amount
                if cumulative >= target: return edge
            return None
        phase_latency[phase] = {"average_ms": round(sum(row.get(f"{phase}_latency_sum_ms", 0) for row in rows.values()) / count_phase, 1) if count_phase else None,
                                "median_bucket_upper_bound_ms": phase_percentile(0.5),
                                "p95_bucket_upper_bound_ms": phase_percentile(0.95), "sample_count": count_phase}
    return {"window": {"start": dates[0], "end": dates[-1], "days": days, "timezone": "UTC"},
            "filter": {"source": source, "outcome": outcome}, "requests_by_day": series,
            "response_sources": source_counts, "outcomes": outcome_counts,
            "totals": {"requests": total_requests, "accepted": accepted,
                       "successful_ai": successful_ai, "failed": failures,
                       "ai_success_rate": round(100 * successful_ai / accepted, 1) if accepted else None,
                       "offline_fallback_rate": round(100 * (source_counts["offline-cache"] + source_counts["fallback"]) / period_accepted, 1) if period_accepted else None,
                       "average_latency_ms": round(latency_sum / latency_count, 1) if latency_count else None,
                       "median_latency_upper_bound_ms": latency_percentile(0.5),
                       "p95_latency_upper_bound_ms": latency_percentile(0.95),
                       "positive_feedback_rate": round(100 * positive / feedback_count, 1) if feedback_count else None,
                       "positive_feedback": positive, "negative_feedback": negative,
                       "feedback_count": feedback_count,
                       "chat_service_end_to_end": {"average_ms": round(latency_sum / latency_count, 1) if latency_count else None,
                           "median_bucket_upper_bound_ms": latency_percentile(0.5),
                           "p95_bucket_upper_bound_ms": latency_percentile(0.95), "sample_count": latency_count},
                       "retrieval": phase_latency["retrieval"], "generation": phase_latency["generation"]},
            "availability": {"metric_days_schema_v2": sum(1 for row in series if row["schema_v2"]),
                             "metric_days_missing": sum(1 for row in series if not row["available"]),
                             "note": "Only schema-version 2 days are complete for request events; historical counters may be partial."}}


@router.get("/admin/users")
def list_users(request: Request, limit: int = 25, page_token: str | None = None,
                     q: str | None = None, role: str | None = None, status: str | None = None,
                     identity: dict = Depends(admin_only)):
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    db = request.state.firestore
    collection = db.collection("users")
    role_values = {"user": "User", "admin": "Admin", "superadmin": "Super Admin"}
    if identity.get("role") == "admin":
        if role not in {None, "user"}:
            raise HTTPException(status_code=403, detail="Administrators can only list regular user accounts")
        role = "user"
    if role is not None and role not in role_values:
        raise HTTPException(status_code=422, detail="Invalid role filter")
    if status is not None and status not in {"active", "suspended"}:
        raise HTTPException(status_code=422, detail="Invalid status filter")
    needle = (q or "").strip()
    field = None
    query = collection
    if role:
        query = query.where("role", "==", role_values[role])
    if status:
        query = query.where("status", "==", status)
    if needle:
        field = "email_search" if "@" in needle else "full_name_search"
        prefix = needle.casefold()
        query = (query.where(field, ">=", prefix).where(field, "<=", prefix + "\uf8ff")
                 .order_by(field))
    else:
        query = query.order_by("created_at")
    if page_token:
        try:
            cursor = collection.document(page_token).get()
        except Exception as exc:
            logger.warning("Admin user cursor lookup failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=503, detail="User list is temporarily unavailable") from exc
        if not cursor.exists:
            raise HTTPException(status_code=422, detail="Invalid page token")
        query = query.start_after(cursor)
    try:
        # Fetch one extra result so a full final page does not advertise a
        # nonexistent next page. The token points to the last returned record.
        fetched = list(query.limit(limit + 1).stream())
    except Exception as exc:
        logger.warning("Admin user query failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="User list is temporarily unavailable") from exc
    has_more = len(fetched) > limit
    docs = fetched[:limit]
    return {"items": [{"uid": d.id, "email": d.get("email"), "full_name": d.get("full_name"),
                       "role": d.get("role", "User"), "status": d.get("status", "active"),
                       "email_verified": d.get("email_verified") is True,
                       "otp_verified": d.get("otp_verified") is True,
                       "admin_appointed_at": d.get("admin_appointed_at"),
                       "last_login_at": d.get("last_login_at"),
                       "last_activity_at": d.get("last_activity_at"),
                       "created_at": str(d.get("created_at", ""))} for d in docs],
            "next_page_token": docs[-1].id if has_more and docs else None}


@router.get("/admin/feedback")
def list_feedback(request: Request, page_token: str | None = None, limit: int = 25,
                  start_date: date | None = None, end_date: date | None = None,
                  rating: int | None = None, source: str | None = None, uid: str | None = None,
                  identity: dict = Depends(admin_only)):
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    _validate_feedback_filters(start_date, end_date, rating)
    collection = request.state.firestore.collection("feedback")
    query = collection.order_by("created_at", direction=firestore.Query.DESCENDING)
    query = _apply_feedback_filters(query, start_date, end_date, rating, source, uid)
    if page_token:
        try:
            cursor = collection.document(page_token).get()
        except Exception as exc:
            logger.warning("Admin feedback cursor lookup failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=503, detail="Feedback list is temporarily unavailable") from exc
        if not cursor.exists:
            raise HTTPException(status_code=422, detail="Invalid page token")
        query = query.start_after(cursor)
    try:
        fetched = list(query.limit(limit + 1).stream())
    except Exception as exc:
        logger.warning("Admin feedback query failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Feedback list is temporarily unavailable") from exc
    has_more = len(fetched) > limit
    docs = fetched[:limit]
    return {"items": [{"id": doc.id, "uid": doc.get("uid"), "rating": doc.get("rating"),
                       "source": doc.get("source"), "created_at": doc.get("created_at")} for doc in docs],
            "next_page_token": docs[-1].id if has_more and docs else None}


def _validate_feedback_filters(start_date, end_date, rating):
    if rating not in (None, 1, 2):
        raise HTTPException(status_code=422, detail="rating must be 1 or 2")
    if start_date and end_date and (end_date < start_date or (end_date - start_date).days > 89):
        raise HTTPException(status_code=422, detail="feedback date range must be ordered and no longer than 90 days")


def _apply_feedback_filters(query, start_date, end_date, rating, source, uid):
    if sum(value is not None for value in (rating, source, uid)) > 1:
        raise HTTPException(status_code=422, detail="Use one feedback attribute filter at a time")
    if start_date:
        query = query.where("created_at", ">=", datetime.combine(start_date, datetime.min.time(), tzinfo=timezone.utc))
    if end_date:
        query = query.where("created_at", "<", datetime.combine(end_date + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc))
    if rating:
        query = query.where("rating", "==", rating)
    if source:
        if source not in {"rag", "general", "offline-cache", "fallback", "help", "scope"}:
            raise HTTPException(status_code=422, detail="Unsupported feedback source")
        query = query.where("source", "==", source)
    if uid:
        query = query.where("uid", "==", uid)
    return query


def _csv_safe(value):
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


@router.get("/admin/feedback/export")
def export_feedback(request: Request, start_date: date, end_date: date,
                    rating: int | None = None, source: str | None = None, uid: str | None = None,
                    identity: dict = Depends(admin_only)):
    """Export a bounded page of response-bound ratings, never private conversations."""
    _validate_feedback_filters(start_date, end_date, rating)
    if (end_date - start_date).days > 89:
        raise HTTPException(status_code=422, detail="feedback export is limited to 90 days")
    query = request.state.firestore.collection("feedback").order_by(
        "created_at", direction=firestore.Query.ASCENDING)
    query = _apply_feedback_filters(query, start_date, end_date, rating, source, uid).limit(5001)
    try:
        docs = list(query.stream())
    except Exception as exc:
        logger.warning("Admin feedback export failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Feedback export is temporarily unavailable") from exc
    truncated = len(docs) > 5000
    docs = docs[:5000]
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(["created_at_utc", "rating", "source", "uid"])
    for doc in docs:
        created = doc.get("created_at")
        export_uid = str(doc.get("uid") or "")
        if export_uid.startswith(("=", "+", "-", "@", "\t", "\r")):
            export_uid = "'" + export_uid
        writer.writerow([_csv_safe(value) for value in [created.isoformat() if hasattr(created, "isoformat") else "",
                         doc.get("rating"), doc.get("source"), export_uid]])
    headers = {"Content-Disposition": "attachment; filename=assistflow-feedback.csv",
               "X-Export-Truncated": "true" if truncated else "false"}
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv; charset=utf-8", headers=headers)


@router.get("/admin/feedback/summary")
def feedback_summary(request: Request, start_date: date, end_date: date,
                     identity: dict = Depends(admin_only)):
    if end_date < start_date or (end_date - start_date).days > 89:
        raise HTTPException(status_code=422, detail="Feedback summary range must be ordered and no longer than 90 days")
    days = [(start_date + timedelta(days=offset)).isoformat()
            for offset in range((end_date - start_date).days + 1)]
    db = request.state.firestore
    try:
        docs = db.get_all([db.collection("usage_metrics").document(day) for day in days])
        rows = [doc.to_dict() or {} for doc in docs if doc.exists]
    except Exception as exc:
        logger.warning("Feedback summary failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Feedback summary is temporarily unavailable") from exc
    positive = sum(row.get("verified_positive_feedback", 0) for row in rows)
    negative = sum(row.get("verified_negative_feedback", 0) for row in rows)
    total = positive + negative
    feedback_sources = {}
    for source in ("rag", "general", "offline_cache", "fallback", "help", "scope", "other"):
        feedback_sources[source] = {
            "positive": sum(row.get(f"feedback_source_{source}_positive", 0) for row in rows),
            "negative": sum(row.get(f"feedback_source_{source}_negative", 0) for row in rows),
        }
    return {"start": days[0], "end": days[-1], "positive": positive, "negative": negative,
            "total_verified_ratings": total,
            "positive_rate": round(100 * positive / total, 1) if total else None,
            "response_source_breakdown": feedback_sources,
            "availability": {"recorded_days": len(rows), "missing_days": len(days) - len(rows),
                             "source_breakdown": "available_for_ratings_recorded_after_source_counter_deployment; legacy ratings are unclassified"}}


@router.get("/admin/reports/{report_type}")
def export_report(report_type: str, request: Request, start_date: date, end_date: date,
                  format: str = "csv",
                  identity: dict = Depends(admin_only)):
    """Generate bounded aggregate CSV reports without exporting prompts or conversations."""
    if report_type not in {"users", "ai_usage", "latency", "feedback", "offline_usage", "admin_activity", "knowledge"}:
        raise HTTPException(status_code=404, detail="Unknown report type")
    if format not in {"csv", "html"}:
        raise HTTPException(status_code=422, detail="Report format must be csv or html")
    if end_date < start_date or (end_date - start_date).days > 89:
        raise HTTPException(status_code=422, detail="Report range must be ordered and no longer than 90 days")
    if report_type == "admin_activity" and identity.get("role") != "superadmin":
        raise HTTPException(status_code=403, detail="Administrative activity exports require Super Admin access")
    period_start = datetime.combine(start_date, datetime.min.time(), tzinfo=timezone.utc)
    period_end = datetime.combine(end_date + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    generated_at = datetime.now(timezone.utc).isoformat()
    rows = []
    columns = ["report_type", "start_date_utc", "end_date_utc", "generated_at_utc", "metric", "value", "availability"]
    db = request.state.firestore
    try:
        if report_type == "users":
            users = db.collection("users")
            metrics = {
                "firestore_profiles": users.count(),
                "completed_registrations_in_period": users.where("registration_state", "==", "complete")
                    .where("registration_completed_at", ">=", period_start).where("registration_completed_at", "<", period_end).count(),
                "verified_profiles": users.where("email_verified", "==", True).where("otp_verified", "==", True).count(),
                "suspended_profiles": users.where("status", "==", "suspended").count(),
            }
            for name, query in metrics.items():
                value = query.get()[0][0].value
                rows.append([report_type, start_date.isoformat(), end_date.isoformat(), generated_at,
                             name, value, "available"])
        elif report_type == "feedback":
            query = db.collection("feedback").where("created_at", ">=", period_start).where("created_at", "<", period_end)
            docs = list(query.limit(5001).stream())
            truncated = len(docs) > 5000
            columns = ["report_type", "start_date_utc", "end_date_utc", "generated_at_utc", "created_at_utc", "rating", "source", "uid", "availability"]
            for doc in docs[:5000]:
                created = doc.get("created_at")
                uid_value = str(doc.get("uid") or "")
                if uid_value.startswith(("=", "+", "-", "@", "\t", "\r")):
                    uid_value = "'" + uid_value
                rows.append([report_type, start_date.isoformat(), end_date.isoformat(), generated_at,
                    created.isoformat() if hasattr(created, "isoformat") else "", doc.get("rating"),
                    doc.get("source"), uid_value, "truncated" if truncated else "available"])
        elif report_type == "admin_activity":
            query = (db.collection("audit_logs").where("timestamp", ">=", period_start)
                     .where("timestamp", "<", period_end).order_by("timestamp", direction=firestore.Query.DESCENDING))
            docs = list(query.limit(5001).stream())
            truncated = len(docs) > 5000
            columns = ["report_type", "start_date_utc", "end_date_utc", "generated_at_utc", "timestamp_utc", "action", "actor_uid", "actor_role", "target_uid", "outcome", "request_id", "availability"]
            for doc in docs[:5000]:
                timestamp = doc.get("timestamp")
                rows.append([report_type, start_date.isoformat(), end_date.isoformat(), generated_at,
                    timestamp.isoformat() if hasattr(timestamp, "isoformat") else "", doc.get("action"),
                    doc.get("actor_uid"), doc.get("actor_role"), doc.get("target_uid"), doc.get("outcome"),
                    doc.get("request_id"), "truncated" if truncated else "available"])
        elif report_type == "knowledge":
            rows.append([report_type, start_date.isoformat(), end_date.isoformat(), generated_at,
                         "knowledge_document_metrics", "", "unavailable_document_metadata_not_configured"])
        else:
            dates = [(start_date + timedelta(days=offset)).isoformat()
                     for offset in range((end_date - start_date).days + 1)]
            snaps = list(db.get_all([db.collection("usage_metrics").document(day) for day in dates]))
            usage = {snap.id: snap.to_dict() or {} for snap in snaps if snap.exists}
            if report_type == "ai_usage":
                columns = ["report_type", "date_utc", "generated_at_utc", "accepted_requests", "successful_ai", "failed", "offline_cache", "offline_fallback", "availability"]
                for day in dates:
                    data = usage.get(day)
                    rows.append([report_type, day, generated_at,
                        (data.get("accepted_requests", data.get("requests", 0)) if data else ""),
                        (data.get("successful_ai", 0) if data else ""), (data.get("failed", 0) if data else ""),
                        (data.get("outcome_offline_cache", 0) if data else ""),
                        (data.get("outcome_offline_fallback", 0) if data else ""),
                        ("schema_v2" if data and data.get("metric_schema_version", 0) >= 2 else "legacy_incomplete" if data else "no_record")])
            elif report_type == "offline_usage":
                columns = ["report_type", "date_utc", "generated_at_utc", "backend_offline_cache", "fallback", "availability"]
                for day in dates:
                    data = usage.get(day)
                    rows.append([report_type, day, generated_at,
                        data.get("outcome_offline_cache", data.get("source_offline_cache", 0)) if data else "",
                        data.get("outcome_offline_fallback", data.get("source_fallback", 0)) if data else "",
                        "schema_v2" if data and data.get("metric_schema_version", 0) >= 2 else "legacy_incomplete" if data else "no_record"])
            else:
                columns = ["report_type", "date_utc", "generated_at_utc", "latency_sample_count", "average_chat_service_latency_ms", "median_latency_upper_bound_ms", "p95_latency_upper_bound_ms", "availability"]
                edges = [100, 250, 500, 1000, 2000, 5000, 10000]
                for day in dates:
                    data = usage.get(day)
                    count = data.get("latency_count", 0) if data else 0
                    def percentile(p):
                        if not count: return ""
                        target = max(1, int(count * p + 0.999999))
                        for edge in edges:
                            if data.get(f"latency_le_{edge}ms", 0) >= target: return edge
                        return ""
                    rows.append([report_type, day, generated_at, count,
                        round(data.get("latency_sum_ms", 0) / count, 1) if count else "",
                        percentile(0.5), percentile(0.95),
                        "schema_v2" if data and data.get("metric_schema_version", 0) >= 2 else "legacy_incomplete" if data else "no_record"])
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Admin report query failed type=%s error_type=%s", report_type, type(exc).__name__)
        raise HTTPException(status_code=503, detail="Report data is temporarily unavailable") from exc
    if format == "html":
        table_head = "".join(f"<th>{html.escape(str(column))}</th>" for column in columns)
        table_rows = "".join("<tr>" + "".join(f"<td>{html.escape(str(value if value is not None else ''))}</td>" for value in row) + "</tr>" for row in rows)
        empty_note = "<p>No records for this report and period.</p>" if not rows else ""
        title = html.escape(report_type.replace("_", " ").title())
        content = f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AssistFlow {title} report</title><style>body{{font:14px system-ui,sans-serif;color:#183027;margin:28px}}h1{{font-size:24px}}.meta{{color:#52635a}}button{{padding:8px 14px;margin:12px 0}}table{{border-collapse:collapse;width:100%;font-size:12px}}th,td{{border:1px solid #cbd5ce;padding:7px;text-align:left;overflow-wrap:anywhere}}th{{background:#edf3ef}}@media print{{body{{margin:8mm}}button{{display:none}}thead{{display:table-header-group}}tr{{break-inside:avoid}}}}</style></head>
<body><h1>AssistFlow {title} report</h1><p class="meta">Reporting window: {start_date.isoformat()} through {end_date.isoformat()} UTC · Generated: {html.escape(generated_at)} UTC</p>
<button onclick="window.print()">Print report</button>{empty_note}<table><thead><tr>{table_head}</tr></thead><tbody>{table_rows}</tbody></table></body></html>"""
        return HTMLResponse(content=content, headers={"Content-Disposition": "inline"})
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(columns)
    writer.writerows([_csv_safe(value) for value in row] for row in rows)
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=assistflow-{report_type}-report.csv"})


class AccountStatus(BaseModel):
    status: str = Field(pattern="^(active|suspended)$")


@router.patch("/admin/users/{uid}/status")
def set_user_status(uid: str, body: AccountStatus, request: Request,
                          identity: dict = Depends(admin_only)):
    db = request.state.firestore
    ref = db.collection("users").document(uid)
    if uid == identity["uid"]:
        raise HTTPException(status_code=403, detail="Cannot change your own account status")
    is_superadmin = identity["role"] == "superadmin"
    auth, _ = _firebase_clients()
    try:
        firebase_user = auth.get_user(uid)
    except Exception as exc:
        raise HTTPException(status_code=404, detail="Account not found") from exc
    if firebase_user.custom_claims and firebase_user.custom_claims.get("role") == "superadmin":
        raise HTTPException(status_code=403, detail="Superadministrator accounts require offline governance")
    if body.status == "active":
        # Enabling Firebase first is safe because Firestore remains suspended until
        # the transaction below commits.
        auth.update_user(uid, disabled=False)
    now = datetime.now(timezone.utc)
    from firebase_admin import firestore
    transaction = db.transaction()
    audit_ref = db.collection("audit_logs").document()

    @firestore.transactional
    def change(tx):
        snapshot = ref.get(transaction=tx)
        if not snapshot.exists:
            raise HTTPException(status_code=404, detail="Account not found")
        data = snapshot.to_dict() or {}
        target_role = str(data.get("role", "")).lower().replace(" ", "")
        allowed = {"user", "admin"} if is_superadmin else {"user"}
        if target_role not in allowed:
            raise HTTPException(status_code=403, detail="Insufficient permission for this account role")
        if data.get("authorization_state", "active") != "active":
            raise HTTPException(status_code=409, detail="Account authorization change is in progress")
        if data.get("status") == body.status:
            return False
        tx.update(ref, {"status": body.status, "disabled": body.status == "suspended", "updated_at": now})
        tx.set(audit_ref, {"actor_uid": identity["uid"], "actor_role": identity["role"],
            "action": "account.status_changed", "target_uid": uid, "outcome": "success",
            "request_id": getattr(request.state, "request_id", str(uuid4())), "timestamp": now,
            "metadata": {"status": body.status}})
        return True

    changed = change(transaction)
    if changed or body.status == "suspended":
        try:
            if body.status == "suspended":
                auth.update_user(uid, disabled=True)
            auth.revoke_refresh_tokens(uid)
        except Exception as exc:
            # Firestore status is already authoritative and fail-closed. Log the
            # incomplete cross-service operation without exposing provider detail.
            db.collection("security_events").add({
                "type": "account.status_sync_failed", "target_uid": uid,
                "request_id": getattr(request.state, "request_id", str(uuid4())),
                "timestamp": datetime.now(timezone.utc), "outcome": "failed",
                "metadata": {"error_type": type(exc).__name__},
            })
            raise HTTPException(status_code=503, detail="Account status saved; identity provider sync is pending") from exc
    return {"uid": uid, "status": body.status}


class RoleChange(BaseModel):
    role: str = Field(pattern="^(user|admin)$")


@router.patch("/superadmin/users/{uid}/role")
def set_role(uid: str, body: RoleChange, request: Request,
                   identity: dict = Depends(superadmin_only)):
    auth_time = identity["claims"].get("auth_time", 0)
    authentication_age = datetime.now(timezone.utc).timestamp() - auth_time
    if authentication_age > 300 or authentication_age < -60:
        raise HTTPException(status_code=403, detail="Recent authentication required")
    if uid == identity["uid"]:
        raise HTTPException(status_code=403, detail="Cannot change your own role")
    auth, db = _firebase_clients()
    now = datetime.now(timezone.utc)
    target = db.collection("users").document(uid)
    operations = db.collection("role_transitions")
    try:
        firebase_user = auth.get_user(uid)
    except Exception as exc:
        raise HTTPException(status_code=404, detail="Account not found") from exc
    if firebase_user.disabled or not firebase_user.email_verified:
        raise HTTPException(status_code=403, detail="Target account must be enabled and verified")
    operation_id = str(uuid4())
    operation_ref = operations.document(operation_id)
    audit_ref = db.collection("audit_logs").document()
    transaction = db.transaction()

    @firestore.transactional
    def begin(tx):
        snapshot = target.get(transaction=tx)
        if not snapshot.exists:
            raise HTTPException(status_code=404, detail="Account not found")
        data = snapshot.to_dict() or {}
        if str(data.get("role", "")).lower().replace(" ", "") == "superadmin":
            raise HTTPException(status_code=403, detail="Superadministrator roles require offline provisioning")
        if data.get("status") != "active" or data.get("disabled") is True or data.get("otp_verified") is not True:
            raise HTTPException(status_code=403, detail="Target account must be active and verified")
        if data.get("authorization_state", "active") == "transitioning":
            if data.get("pending_role") != body.role:
                raise HTTPException(status_code=409, detail="A different role transition is already in progress")
            return data.get("role_transition_id"), False
        if data.get("authorization_state", "active") != "active":
            raise HTTPException(status_code=409, detail="Account authorization is not stable")
        current = str(data.get("role", "")).lower().replace(" ", "")
        if current == body.role:
            return None, False
        tx.update(target, {"authorization_state": "transitioning", "pending_role": body.role,
                           "role_transition_id": operation_id, "updated_at": now})
        tx.create(operation_ref, {"operation_id": operation_id, "target_uid": uid,
            "actor_uid": identity["uid"], "actor_role": identity["role"],
            "from_role": current, "to_role": body.role, "state": "pending",
            "created_at": now, "request_id": getattr(request.state, "request_id", str(uuid4()))})
        tx.set(audit_ref, {"actor_uid": identity["uid"], "actor_role": identity["role"],
            "action": "account.role_transition_started", "target_uid": uid,
            "outcome": "pending", "request_id": getattr(request.state, "request_id", str(uuid4())),
            "timestamp": now, "metadata": {"to_role": body.role, "operation_id": operation_id}})
        return operation_id, True

    transition_id, started = begin(transaction)
    if not transition_id:
        return {"uid": uid, "role": body.role, "status": "unchanged"}
    operation_ref = operations.document(transition_id)
    try:
        claims = dict(firebase_user.custom_claims or {})
        claims["role"] = body.role
        auth.set_custom_user_claims(uid, claims)
        auth.revoke_refresh_tokens(uid)
        final_time = datetime.now(timezone.utc)
        final_audit = db.collection("audit_logs").document()
        access_request_ref = db.collection("access_requests").document(uid)

        @firestore.transactional
        def finalize(tx):
            snapshot = target.get(transaction=tx)
            operation = operation_ref.get(transaction=tx)
            access_snapshot = access_request_ref.get(transaction=tx)
            data = snapshot.to_dict() if snapshot.exists else {}
            op_data = operation.to_dict() if operation.exists else {}
            access_data = access_snapshot.to_dict() if access_snapshot.exists else {}
            if (data.get("authorization_state") != "transitioning"
                    or data.get("role_transition_id") != transition_id
                    or data.get("pending_role") != body.role
                    or op_data.get("target_uid") != uid):
                raise HTTPException(status_code=409, detail="Role transition state changed")
            updates = {"role": "Admin" if body.role == "admin" else "User",
                       "authorization_state": "active", "updated_at": final_time,
                       "pending_role": firestore.DELETE_FIELD,
                       "role_transition_id": firestore.DELETE_FIELD}
            if body.role == "admin":
                updates["admin_appointed_at"] = final_time
            elif current == "admin":
                updates["admin_appointed_at"] = firestore.DELETE_FIELD
            if data.get("access_request_status") == "pending":
                requested = str(data.get("requested_access_type", "")).lower().replace(" ", "")
                updates["access_request_status"] = "approved" if requested == body.role else "declined"
            if access_data.get("status") == "pending":
                requested = str(access_data.get("requested_access_type", "")).lower().replace(" ", "")
                decision = "approved" if requested == body.role else "declined"
                tx.update(access_request_ref, {"status": decision, "decision": decision,
                    "decided_by": identity["uid"], "decided_at": final_time,
                    "reason": "Role assigned by Super Administrator." if decision == "approved"
                    else "Requested access type was not granted."})
            tx.update(target, updates)
            tx.update(operation_ref, {"state": "completed", "completed_at": final_time})
            tx.set(final_audit, {"actor_uid": identity["uid"], "actor_role": identity["role"],
                "action": "account.role_transition_completed", "target_uid": uid,
                "outcome": "success", "request_id": getattr(request.state, "request_id", str(uuid4())),
                "timestamp": final_time, "metadata": {"role": body.role, "operation_id": transition_id}})

        finalize(db.transaction())
    except HTTPException:
        raise
    except Exception as exc:
        operation_ref.update({"state": "pending", "last_failure_type": type(exc).__name__,
                              "last_attempt_at": datetime.now(timezone.utc)})
        db.collection("security_events").add({"type": "role_transition.incomplete", "target_uid": uid,
            "operation_id": transition_id, "timestamp": datetime.now(timezone.utc), "outcome": "pending",
            "request_id": getattr(request.state, "request_id", str(uuid4()))})
        raise HTTPException(status_code=503, detail="Role transition is pending reconciliation") from exc
    return {"uid": uid, "role": body.role, "status": "completed", "operation_id": transition_id}


class AccessRequestDecision(BaseModel):
    decision: str = Field(pattern="^(approved|declined)$")
    reason: str | None = Field(default=None, max_length=500)


@router.get("/superadmin/role-transitions")
def list_role_transitions(request: Request, limit: int = 25,
                          identity: dict = Depends(superadmin_only)):
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    query = (request.state.firestore.collection("role_transitions")
             .where("state", "==", "pending")
             .order_by("created_at", direction=firestore.Query.DESCENDING).limit(limit))
    return {"items": [{"operation_id": doc.id, "target_uid": doc.get("target_uid"),
                       "from_role": doc.get("from_role"), "to_role": doc.get("to_role"),
                       "state": doc.get("state"), "created_at": doc.get("created_at"),
                       "last_attempt_at": doc.get("last_attempt_at"),
                       "last_failure_type": doc.get("last_failure_type")}
                      for doc in query.stream()]}


def _audit_page(request: Request, collection_name: str, page_token: str | None, limit: int):
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    collection = request.state.firestore.collection(collection_name)
    query = collection.order_by("timestamp", direction=firestore.Query.DESCENDING).limit(limit)
    if page_token:
        cursor = collection.document(page_token).get()
        if not cursor.exists:
            raise HTTPException(status_code=422, detail="Invalid page token")
        query = query.start_after(cursor)
    docs = list(query.stream())
    allowed = ("actor_uid", "actor_role", "action", "target_uid", "type", "outcome",
               "request_id", "timestamp", "metadata")
    items = []
    for doc in docs:
        row = doc.to_dict() or {}
        metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        safe_metadata = {str(key): value for key, value in metadata.items()
                         if key in {"status", "role", "to_role", "operation_id",
                                    "requested_access_type", "reason", "error_type"}}
        items.append({"id": doc.id, **{key: row[key] for key in allowed if key in row and key != "metadata"}})
        items[-1]["metadata"] = safe_metadata
    return {"items": items, "next_page_token": docs[-1].id if len(docs) == limit else None}


@router.get("/superadmin/audit-logs")
def list_audit_logs(request: Request, limit: int = 25, page_token: str | None = None,
                    identity: dict = Depends(superadmin_only)):
    return _audit_page(request, "audit_logs", page_token, limit)


@router.get("/superadmin/security-events")
def list_security_events(request: Request, limit: int = 25, page_token: str | None = None,
                         identity: dict = Depends(superadmin_only)):
    return _audit_page(request, "security_events", page_token, limit)


@router.post("/superadmin/role-transitions/{uid}/reconcile")
def reconcile_role_transition(uid: str, request: Request,
                              identity: dict = Depends(superadmin_only)):
    profile = request.state.firestore.collection("users").document(uid).get()
    data = profile.to_dict() if profile.exists else {}
    role = data.get("pending_role")
    if data.get("authorization_state") != "transitioning" or role not in {"user", "admin"}:
        raise HTTPException(status_code=409, detail="No retryable role transition exists")
    return set_role(uid, RoleChange(role=role), request, identity)


@router.get("/superadmin/access-requests")
def list_access_requests(request: Request, status: str = "pending", limit: int = 25,
                         page_token: str | None = None,
                         identity: dict = Depends(superadmin_only)):
    if status not in {"pending", "approved", "declined", "cancelled", "expired"}:
        raise HTTPException(status_code=422, detail="Invalid access-request status")
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    collection = request.state.firestore.collection("access_requests")
    query = collection.where("status", "==", status).order_by(
        "created_at", direction=firestore.Query.DESCENDING).limit(limit)
    if page_token:
        cursor = collection.document(page_token).get()
        if not cursor.exists:
            raise HTTPException(status_code=422, detail="Invalid page token")
        query = query.start_after(cursor)
    docs = list(query.stream())
    items = [{"uid": doc.id, "email": doc.get("email"),
              "requested_access_type": doc.get("requested_access_type"),
              "status": doc.get("status"), "created_at": doc.get("created_at"),
              "decided_at": doc.get("decided_at"), "reason": doc.get("reason")}
             for doc in docs]
    return {"items": items, "next_page_token": docs[-1].id if len(docs) == limit else None}


async def _send_access_decision(email, name, decision, reason):
    template = os.getenv("EMAILJS_ACCESS_DECISION_TEMPLATE_ID")
    service = os.getenv("EMAILJS_SERVICE_ID")
    public_key = os.getenv("EMAILJS_PUBLIC_KEY")
    if not template or not service or not public_key:
        logger.info("access decision email not configured")
        return
    payload = {"service_id": service, "template_id": template, "user_id": public_key,
               "template_params": {"to_email": email, "to_name": name or "AssistFlow user",
                   "decision": decision, "reason": reason or "", "app_name": "AssistFlow"}}
    if os.getenv("EMAILJS_PRIVATE_KEY"):
        payload["accessToken"] = os.environ["EMAILJS_PRIVATE_KEY"]
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=4)) as client:
            response = await client.post("https://api.emailjs.com/api/v1.0/email/send", json=payload)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("access decision email failed type=%s", type(exc).__name__)


@router.patch("/superadmin/access-requests/{uid}")
def decide_access_request(uid: str, body: AccessRequestDecision, request: Request,
                          background_tasks: BackgroundTasks,
                          identity: dict = Depends(superadmin_only)):
    if body.decision == "declined" and not (body.reason or "").strip():
        raise HTTPException(status_code=422, detail="A reason is required when declining a request")
    db = request.state.firestore
    access_ref = db.collection("access_requests").document(uid)
    access_snapshot = access_ref.get()
    if not access_snapshot.exists:
        raise HTTPException(status_code=404, detail="Access request not found")
    access_data = access_snapshot.to_dict() or {}
    if access_data.get("status") != "pending":
        raise HTTPException(status_code=409, detail="Access request is no longer pending")
    if body.decision == "approved":
        if access_data.get("requested_access_type") != "admin":
            raise HTTPException(status_code=403, detail="Super Admin requests require trusted server provisioning")
        result = set_role(uid, RoleChange(role="admin"), request, identity)
        background_tasks.add_task(_send_access_decision, access_data.get("email", ""),
                                  "AssistFlow user", "approved", "")
        return {**result, "notification": "queued" if os.getenv("EMAILJS_ACCESS_DECISION_TEMPLATE_ID") else "not_configured"}

    profile_ref = db.collection("users").document(uid)
    audit_ref = db.collection("audit_logs").document()
    now = datetime.now(timezone.utc)
    transaction = db.transaction()

    @firestore.transactional
    def decline(tx):
        access = access_ref.get(transaction=tx)
        profile = profile_ref.get(transaction=tx)
        access_data_tx = access.to_dict() if access.exists else {}
        profile_data = profile.to_dict() if profile.exists else {}
        if access_data_tx.get("status") != "pending" or profile_data.get("role") != "User":
            raise HTTPException(status_code=409, detail="Access request is no longer pending")
        reason = redact_sensitive(body.reason.strip())[:500]
        tx.update(access_ref, {"status": "declined", "decision": "declined", "reason": reason,
                               "decided_by": identity["uid"], "decided_at": now, "updated_at": now})
        tx.update(profile_ref, {"access_request_status": "declined", "access_request_reason": reason,
                                "access_request_decided_at": now, "updated_at": now})
        tx.set(audit_ref, {"actor_uid": identity["uid"], "actor_role": identity["role"],
            "action": "access_request.declined", "target_uid": uid, "outcome": "success",
            "timestamp": now, "request_id": getattr(request.state, "request_id", str(uuid4())),
            "metadata": {"requested_access_type": access_data_tx.get("requested_access_type"),
                         "reason": reason[:500]}})

    decline(transaction)
    background_tasks.add_task(_send_access_decision, access_data.get("email", ""),
                              "AssistFlow user", "declined", redact_sensitive(body.reason.strip())[:500])
    return {"uid": uid, "status": "declined",
            "notification": "queued" if os.getenv("EMAILJS_ACCESS_DECISION_TEMPLATE_ID") else "not_configured"}


@router.post("/me/access-request/cancel")
def cancel_access_request(request: Request, identity: dict = Depends(user_or_admin)):
    uid = identity["uid"]
    db = request.state.firestore
    profile_ref = db.collection("users").document(uid)
    access_ref = db.collection("access_requests").document(uid)
    audit_ref = db.collection("audit_logs").document()
    now = datetime.now(timezone.utc)
    transaction = db.transaction()

    @firestore.transactional
    def cancel(tx):
        profile = profile_ref.get(transaction=tx)
        access = access_ref.get(transaction=tx)
        profile_data = profile.to_dict() if profile.exists else {}
        access_data = access.to_dict() if access.exists else {}
        if access_data.get("status") != "pending" or profile_data.get("role") != "User":
            raise HTTPException(status_code=409, detail="No pending access request to cancel")
        tx.update(access_ref, {"status": "cancelled", "updated_at": now, "cancelled_at": now})
        tx.update(profile_ref, {"access_request_status": "cancelled", "updated_at": now})
        tx.set(audit_ref, {"actor_uid": uid, "actor_role": "user", "action": "access_request.cancelled",
            "target_uid": uid, "outcome": "success", "timestamp": now,
            "request_id": getattr(request.state, "request_id", str(uuid4()))})

    cancel(transaction)
    return {"status": "cancelled"}


@router.get("/superadmin/health")
def system_health(request: Request, identity: dict = Depends(superadmin_only)):
    measured_at = datetime.now(timezone.utc).isoformat()
    def state(status, source, failure_category=None, evidence_at=None):
        result = {"status": status, "measured_at": measured_at, "source": source}
        if failure_category:
            result["failure_category"] = failure_category
        if evidence_at:
            result["evidence_at"] = evidence_at.isoformat() if hasattr(evidence_at, "isoformat") else str(evidence_at)
        return result

    services = {
        "fastapi": state("operational", "authenticated health endpoint completed"),
        "firebase_auth": state("operational", "Firebase ID token verified for this request"),
        "firestore": state("unavailable", "bounded document read"),
        "gemini": state("unverified", "no recent successful or failed provider outcome recorded"),
        "chromadb": state("unverified", "active collection has not been checked"),
        "sqlite": state("unverified", "offline cache has not been checked"),
        "emailjs": state("unverified" if all(os.getenv(key) for key in
            ("EMAILJS_SERVICE_ID", "EMAILJS_PUBLIC_KEY", "EMAILJS_TEMPLATE_ID"))
            else "not_configured", "EmailJS signup configuration presence only; no email sent"),
        "vercel_api_proxy": state("unverified", "Vercel request identifier not observed"),
        "knowledge_indexing": state("unverified", "no indexing-job health signal configured"),
    }
    try:
        request.state.firestore.collection("system_metrics").document("health_probe").get(timeout=2)
        services["firestore"] = state("operational", "bounded Firestore document read completed")
    except Exception as exc:
        services["firestore"] = state("unavailable", "bounded Firestore document read failed", type(exc).__name__)

    today = datetime.now(timezone.utc).date()
    metric_refs = [request.state.firestore.collection("usage_metrics").document((today - timedelta(days=i)).isoformat())
                   for i in range(2)]
    try:
        recent_metrics = [snap.to_dict() or {} for snap in request.state.firestore.get_all(metric_refs) if snap.exists]
        recent_success = max((row.get("last_successful_ai_at") for row in recent_metrics
                              if row.get("last_successful_ai_at")), default=None)
        recent_failure = max((row.get("last_provider_failure_at") for row in recent_metrics
                              if row.get("last_provider_failure_at")), default=None)
        now = datetime.now(timezone.utc)
        if isinstance(recent_success, datetime) and recent_success.tzinfo is None:
            recent_success = recent_success.replace(tzinfo=timezone.utc)
        if isinstance(recent_failure, datetime) and recent_failure.tzinfo is None:
            recent_failure = recent_failure.replace(tzinfo=timezone.utc)
        if recent_success and recent_success >= now - timedelta(hours=24) and (not recent_failure or recent_success >= recent_failure):
            services["gemini"] = state("operational", "recorded successful Gemini-backed response within 24 hours", evidence_at=recent_success)
        elif recent_failure and recent_failure >= now - timedelta(hours=24):
            services["gemini"] = state("degraded", "provider failure recorded within 24 hours", evidence_at=recent_failure)
        elif recent_success:
            services["gemini"] = state("stale", "last successful Gemini-backed response is older than 24 hours", evidence_at=recent_success)
    except Exception as exc:
        services["gemini"] = state("unverified", "recent aggregate health evidence unavailable", type(exc).__name__)

    try:
        chat_service = request.app.state.chat_service
        pointer = Path(CHROMA_DB_PATH) / "active_knowledge_collection"
        collection_name = pointer.read_text(encoding="utf-8").strip() if pointer.exists() else COLLECTION_NAME
        collection = chat_service._chroma.get_collection(collection_name)
        services["chromadb"] = state("operational" if collection.count() > 0 else "degraded",
                                     "active Chroma collection lookup and count")
    except Exception as exc:
        services["chromadb"] = state("unavailable", "active collection lookup failed", type(exc).__name__)
    try:
        with sqlite3.connect(f"file:{Path(OFFLINE_DB_PATH)}?mode=ro", uri=True, timeout=1) as connection:
            row = connection.execute("SELECT COUNT(*) FROM offline_protocols").fetchone()
        services["sqlite"] = state("operational" if row and row[0] > 0 else "degraded",
                                    "read-only offline protocol count")
    except FileNotFoundError:
        services["sqlite"] = state("unavailable", "offline database file is missing")
    except Exception as exc:
        services["sqlite"] = state("unavailable", "read-only offline cache probe failed", type(exc).__name__)

    if request.headers.get("x-vercel-id"):
        services["vercel_api_proxy"] = state("operational", "Vercel request identifier observed on this request")
    metrics_state = {**recorder_health(), "outbox": outbox_health()}
    if metrics_state["outbox"].get("pending_events", 0) or metrics_state["outbox"].get("status") == "unavailable":
        metrics_state["status"] = "degraded"
        metrics_state["source"] += "; outbox contains unreconciled events or is unavailable"
    services["metrics_recorder"] = {**metrics_state, "measured_at": measured_at}
    return {"services": services, "measured_at": measured_at}


@router.get("/admin/knowledge-stats")
def knowledge_stats(request: Request, identity: dict = Depends(admin_only)):
    """Return measured active Chroma chunk count; document counts require indexed metadata."""
    pointer = Path(CHROMA_DB_PATH) / "active_knowledge_collection"
    collection_name = pointer.read_text(encoding="utf-8").strip() if pointer.exists() else COLLECTION_NAME
    try:
        collection = request.app.state.chat_service._chroma.get_collection(collection_name)
        chunks = int(collection.count())
        return {"active_collection": collection_name, "indexed_chunks": chunks,
                "documents": None, "document_count_reason": "Document-level metadata is not maintained by the current ingestion pipeline.",
                "availability": "available", "measured_at": datetime.now(timezone.utc).isoformat(),
                "source": "active Chroma collection count"}
    except Exception as exc:
        logger.warning("knowledge_stats_failed error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Knowledge collection statistics are unavailable") from exc
