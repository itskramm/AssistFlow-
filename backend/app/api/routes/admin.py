"""Authenticated administrative read and account-control endpoints."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from google.cloud import firestore
from pydantic import BaseModel, Field

from app.api.auth import _firebase_clients, admin_only, superadmin_only, user_or_admin

router = APIRouter(prefix="/api", tags=["authorization", "administration"])


@router.get("/me")
def me(identity: dict = Depends(user_or_admin)):
    profile = identity["profile"]
    return {"uid": identity["uid"], "role": identity["role"], "email": profile.get("email"),
            "display_name": profile.get("full_name"), "permissions": [identity["role"]]}


@router.get("/admin/overview")
def overview(request: Request, days: int = 30, identity: dict = Depends(admin_only)):
    if not 1 <= days <= 90:
        raise HTTPException(status_code=422, detail="days must be between 1 and 90")
    db = request.state.firestore
    users = db.collection("users")
    account_total = users.count().get()[0][0].value
    suspended = users.where("status", "==", "suspended").count().get()[0][0].value
    today = datetime.now(timezone.utc).date()
    dates = [(today - timedelta(days=offset)).isoformat() for offset in range(days - 1, -1, -1)]
    snapshots = list(db.get_all([db.collection("usage_metrics").document(day) for day in dates]))
    rows = {snap.id: snap.to_dict() for snap in snapshots if snap.exists}
    count_metric = lambda field: sum((row or {}).get(field, 0) for row in rows.values())
    feedback_total = count_metric("verified_positive_feedback") + count_metric("verified_negative_feedback")
    latency_count = count_metric("latency_count")
    ai = ({"requests": count_metric("requests"), "successful": count_metric("successful_ai"),
           "failed": count_metric("failed"),
           "positive_feedback_rate": round(100 * count_metric("verified_positive_feedback") / feedback_total, 1) if feedback_total else None,
           "average_latency_ms": round(count_metric("latency_sum_ms") / latency_count, 1) if latency_count else None}
          if rows else {})
    return {"accounts": {"total": account_total, "suspended": suspended},
            "ai": ai, "window": {"start": dates[0], "end": dates[-1], "days": days},
            "requests_by_day": [{"date": day, "requests": (rows.get(day) or {}).get("requests", 0)} for day in dates],
            "unavailable": ["verified_users", "active_users"]}


@router.get("/admin/users")
def list_users(request: Request, limit: int = 25, page_token: str | None = None,
                     q: str | None = None, identity: dict = Depends(admin_only)):
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    db = request.state.firestore
    query = db.collection("users").order_by("created_at").limit(limit)
    if page_token:
        cursor = db.collection("users").document(page_token).get()
        if cursor.exists:
            query = query.start_after(cursor)
    page = list(query.stream())
    docs = page
    if q:
        needle = q.casefold()
        docs = [d for d in docs if needle in str((d.to_dict() or {}).get("email", "")).casefold()
                or needle in str((d.to_dict() or {}).get("full_name", "")).casefold()]
    return {"items": [{"uid": d.id, "email": d.get("email"), "full_name": d.get("full_name"),
                       "role": d.get("role", "User"), "status": d.get("status", "active"),
                       "requested_access_type": d.get("requested_access_type"),
                       "access_request_status": d.get("access_request_status", "none"),
                       "created_at": str(d.get("created_at", ""))} for d in docs],
            "next_page_token": page[-1].id if len(page) == limit else None}


@router.get("/admin/feedback")
def list_feedback(request: Request, page_token: str | None = None,
                  identity: dict = Depends(admin_only)):
    collection = request.state.firestore.collection("feedback")
    query = collection.order_by("created_at", direction=firestore.Query.DESCENDING).limit(25)
    if page_token:
        cursor = collection.document(page_token).get()
        if not cursor.exists:
            raise HTTPException(status_code=422, detail="Invalid page token")
        query = query.start_after(cursor)
    docs = list(query.stream())
    return {"items": [{"id": doc.id, "uid": doc.get("uid"), "rating": doc.get("rating"),
                       "source": doc.get("source"), "created_at": doc.get("created_at")} for doc in docs],
            "next_page_token": docs[-1].id if len(docs) == 25 else None}


class AccountStatus(BaseModel):
    status: str = Field(pattern="^(active|suspended)$")


@router.patch("/admin/users/{uid}/status")
def set_user_status(uid: str, body: AccountStatus, request: Request,
                          identity: dict = Depends(admin_only)):
    db = request.state.firestore
    ref = db.collection("users").document(uid)
    snapshot = ref.get()
    if not snapshot.exists:
        raise HTTPException(status_code=404, detail="Account not found")
    target_role = str((snapshot.to_dict() or {}).get("role", "User")).lower().replace(" ", "")
    if target_role != "user":
        raise HTTPException(status_code=403, detail="Administrators can only manage regular users")
    now = datetime.now(timezone.utc)
    audit_ref = db.collection("audit_logs").document()
    batch = db.batch()
    batch.update(ref, {"status": body.status, "updated_at": now})
    batch.set(audit_ref, {"actor_uid": identity["uid"], "actor_role": identity["role"],
        "action": "account.status_changed", "target_uid": uid, "outcome": "success",
        "request_id": getattr(request.state, "request_id", str(uuid4())), "timestamp": now,
        "metadata": {"status": body.status}})
    batch.commit()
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
    target = db.collection("users").document(uid)
    profile = target.get()
    if not profile.exists:
        raise HTTPException(status_code=404, detail="Account not found")
    data = profile.to_dict() or {}
    if str(data.get("role", "User")).lower().replace(" ", "") == "superadmin":
        raise HTTPException(status_code=403, detail="Superadministrator roles require offline provisioning")
    if data.get("status", "active") != "active":
        raise HTTPException(status_code=403, detail="Target account is not active")
    firebase_user = auth.get_user(uid)
    if firebase_user.disabled or not firebase_user.email_verified:
        raise HTTPException(status_code=403, detail="Target account must be enabled and verified")
    claims = dict(firebase_user.custom_claims or {})
    claims["role"] = body.role
    auth.set_custom_user_claims(uid, claims)
    now = datetime.now(timezone.utc)
    batch = db.batch()
    updates = {"role": "Admin" if body.role == "admin" else "User", "updated_at": now}
    if data.get("access_request_status") == "pending":
        requested = str(data.get("requested_access_type", "")).lower().replace(" ", "")
        updates["access_request_status"] = "approved" if requested == body.role else "declined"
    batch.update(target, updates)
    batch.set(db.collection("audit_logs").document(), {
        "actor_uid": identity["uid"], "actor_role": identity["role"],
        "action": "account.role_changed", "target_uid": uid, "outcome": "success",
        "request_id": getattr(request.state, "request_id", str(uuid4())), "timestamp": now,
        "metadata": {"role": body.role},
    })
    batch.commit()
    auth.revoke_refresh_tokens(uid)
    return {"uid": uid, "role": body.role, "message": "Target must sign in again"}


@router.get("/superadmin/health")
def system_health(request: Request, identity: dict = Depends(superadmin_only)):
    services = {"fastapi": "operational", "firestore": "operational"}
    for key in ("firebase_auth", "gemini", "chromadb", "sqlite", "emailjs"):
        services[key] = "unverified"
    return {"services": services, "measured_at": datetime.now(timezone.utc).isoformat()}
