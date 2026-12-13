"""Authenticated administrative read and account-control endpoints."""

from datetime import datetime, timedelta, timezone
import logging
import os
from uuid import uuid4

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from google.cloud import firestore
from pydantic import BaseModel, Field

from app.api.auth import _firebase_clients, admin_only, superadmin_only, user_or_admin
from app.services.privacy import redact_sensitive

router = APIRouter(prefix="/api", tags=["authorization", "administration"])
logger = logging.getLogger("assistflow.admin")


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
            "requests_by_day": [{"date": day,
                                 "requests": (rows[day].get("requests", 0) if day in rows else None),
                                 "available": day in rows} for day in dates],
            "unavailable": ["verified_users", "active_users"]}


@router.get("/admin/users")
def list_users(request: Request, limit: int = 25, page_token: str | None = None,
                     q: str | None = None, identity: dict = Depends(admin_only)):
    if not 1 <= limit <= 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    db = request.state.firestore
    collection = db.collection("users")
    needle = (q or "").strip()
    field = None
    if needle:
        # Email is normalized by registration. Name prefixes preserve stored
        # casing until normalized search fields have been backfilled.
        field = "email" if "@" in needle else "full_name"
        prefix = needle.lower() if field == "email" else needle
        query = (collection.where(field, ">=", prefix).where(field, "<=", prefix + "\uf8ff")
                 .order_by(field))
    else:
        query = collection.order_by("created_at")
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
                       "created_at": str(d.get("created_at", ""))} for d in docs],
            "next_page_token": docs[-1].id if has_more and docs else None}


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
    services = {"fastapi": {"status": "operational", "source": "authenticated health request"},
                "firestore": {"status": "unavailable", "source": "bounded read probe"}}
    try:
        request.state.firestore.collection("system_metrics").document("health_probe").get(timeout=2)
        services["firestore"] = {"status": "operational", "source": "bounded Firestore document read"}
    except Exception as exc:
        services["firestore"] = {"status": "unavailable", "source": "bounded Firestore document read",
                                  "failure_type": type(exc).__name__}
    for key in ("firebase_auth", "gemini", "chromadb", "sqlite", "emailjs"):
        services[key] = {"status": "unverified", "source": "no low-cost health signal configured"}
    return {"services": services, "measured_at": measured_at}
