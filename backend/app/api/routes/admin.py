"""Authenticated administrative read and account-control endpoints."""

from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.auth import admin_only, superadmin_only, user_or_admin

router = APIRouter(prefix="/api", tags=["authorization", "administration"])


@router.get("/me")
async def me(identity: dict = Depends(user_or_admin)):
    profile = identity["profile"]
    return {"uid": identity["uid"], "role": identity["role"], "email": profile.get("email"),
            "display_name": profile.get("full_name"), "permissions": [identity["role"]]}


@router.get("/admin/overview")
async def overview(request: Request, identity: dict = Depends(admin_only)):
    db = request.state.firestore
    users = db.collection("users")
    total = users.count().get()[0][0].value
    suspended = users.where("status", "==", "suspended").count().get()[0][0].value
    metrics = db.collection("usage_metrics").document("current").get()
    data = metrics.to_dict() if metrics.exists else {}
    return {"accounts": {"total": total, "suspended": suspended},
            "ai": data.get("ai", {}), "window": data.get("window"),
            "unavailable": [name for name in ("verified_users", "active_users", "ai_requests", "response_latency", "feedback_rate")
                            if name not in data]}


@router.get("/admin/users")
async def list_users(request: Request, limit: int = 25, page_token: str | None = None,
                     q: str | None = None, identity: dict = Depends(admin_only)):
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    db = request.state.firestore
    query = db.collection("users").order_by("created_at").limit(limit)
    if page_token:
        cursor = db.collection("users").document(page_token).get()
        if cursor.exists:
            query = query.start_after(cursor)
    docs = list(query.stream())
    if q:
        needle = q.casefold()
        docs = [d for d in docs if needle in str((d.to_dict() or {}).get("email", "")).casefold()
                or needle in str((d.to_dict() or {}).get("full_name", "")).casefold()]
    return {"items": [{"uid": d.id, "email": d.get("email"), "full_name": d.get("full_name"),
                       "role": d.get("role", "User"), "status": d.get("status", "active"),
                       "created_at": str(d.get("created_at", ""))} for d in docs],
            "next_page_token": docs[-1].id if len(docs) == limit else None}


class AccountStatus(BaseModel):
    status: str = Field(pattern="^(active|suspended)$")


@router.patch("/admin/users/{uid}/status")
async def set_user_status(uid: str, body: AccountStatus, request: Request,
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


@router.get("/superadmin/health")
async def system_health(request: Request, identity: dict = Depends(superadmin_only)):
    services = {"fastapi": "operational", "firestore": "operational"}
    for key in ("firebase_auth", "gemini", "chromadb", "sqlite", "emailjs"):
        services[key] = "unverified"
    return {"services": services, "measured_at": datetime.now(timezone.utc).isoformat()}
