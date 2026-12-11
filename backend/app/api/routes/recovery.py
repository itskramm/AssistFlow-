"""Enumeration-resistant EmailJS OTP recovery with single-use password grants."""

import hashlib
import hmac
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.auth import _firebase_clients
from app.api.routes.otp import _configuration, _digest, _email
from app.services.rate_limits import client_ip, enforce_limits

router = APIRouter(prefix="/api/auth/recovery", tags=["password recovery"])
logger = logging.getLogger("assistflow.recovery")
RECOVERY_TTL = timedelta(minutes=15)
RESET_GRANT_TTL = timedelta(minutes=10)


class RecoveryStart(BaseModel):
    email: str


class RecoveryComplete(RecoveryStart):
    challenge_id: str = Field(min_length=32, max_length=64)
    code: str = Field(pattern=r"^\d{6}$")


class PasswordUpdate(BaseModel):
    reset_token: str = Field(min_length=32, max_length=128)
    new_password: str = Field(min_length=8, max_length=16)


def _settings():
    key, service, signup_template, public_key = _configuration()
    code_template = os.getenv("EMAILJS_RECOVERY_CODE_TEMPLATE_ID") or signup_template
    return key, service, code_template, public_key


def _password_is_strong(value):
    return (len(value) >= 8 and len(value) <= 16 and re.search(r"[A-Z]", value)
            and re.search(r"[a-z]", value) and re.search(r"\d", value)
            and re.search(r"[^A-Za-z0-9]", value))


async def _send(service, template, public_key, params):
    payload = {"service_id": service, "template_id": template, "user_id": public_key,
               "template_params": params}
    private_key = os.getenv("EMAILJS_PRIVATE_KEY")
    if private_key:
        payload["accessToken"] = private_key
    last_error = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=4.0)) as client:
                response = await client.post("https://api.emailjs.com/api/v1.0/email/send", json=payload)
            response.raise_for_status()
            return True
        except httpx.HTTPError as exc:
            last_error = exc
            if attempt == 0:
                continue
    logger.warning("recovery email provider failed error=%s", type(last_error).__name__)
    return False


async def _eligible_account(auth, db, email):
    from firebase_admin.auth import EmailNotFoundError, UserNotFoundError

    try:
        account = await run_in_threadpool(auth.get_user_by_email, email)
    except (EmailNotFoundError, UserNotFoundError):
        return None, None
    profile = await run_in_threadpool(lambda: db.collection("users").document(account.uid).get())
    data = profile.to_dict() if profile.exists else {}
    if (account.disabled or not account.email_verified or not data
            or data.get("email", "").lower() != email
            or data.get("status") != "active" or data.get("disabled") is True
            or data.get("otp_verified") is not True
            or data.get("authorization_state", "active") != "active"):
        return None, None
    return account, data


@router.post("/start", status_code=202)
async def start_recovery(body: RecoveryStart, request: Request):
    key, service, code_template, public_key = _settings()
    email = _email(body.email)
    _, db = _firebase_clients()
    await enforce_limits(db, [
        (f"recovery-ip:{client_ip(request)}", int(os.getenv("RECOVERY_IP_HOURLY_LIMIT", "10")), 3600),
        (f"recovery-email:{email}", int(os.getenv("RECOVERY_EMAIL_DAILY_LIMIT", "5")), 86400),
        ("recovery-global", int(os.getenv("RECOVERY_GLOBAL_DAILY_LIMIT", "1000")), 86400),
    ])
    auth, _ = _firebase_clients()
    account, profile = await _eligible_account(auth, db, email)
    now = datetime.now(timezone.utc)
    ref = db.collection("otp_challenges").document(_digest(key, f"password_recovery:{email}"))
    challenge_id = secrets.token_urlsafe(32)
    code = f"{secrets.randbelow(1_000_000):06d}"
    nonce = secrets.token_hex(32)
    from firebase_admin import firestore

    @firestore.transactional
    def reserve(tx):
        snap = ref.get(transaction=tx)
        old = snap.to_dict() if snap.exists else {}
        sent_at = old.get("sent_at")
        if sent_at and sent_at.tzinfo is None:
            sent_at = sent_at.replace(tzinfo=timezone.utc)
        window = old.get("window_started_at")
        if window and window.tzinfo is None:
            window = window.replace(tzinfo=timezone.utc)
        same_day = bool(window and now - window < timedelta(days=1))
        sent_count = old.get("send_count", 0) if same_day else 0
        attempts_total = old.get("attempts_total", 0) if same_day else 0
        if sent_at and now - sent_at < timedelta(seconds=60):
            raise HTTPException(status_code=429, detail="Wait before requesting another code",
                                headers={"Retry-After": "60"})
        if sent_count >= int(os.getenv("RECOVERY_EMAIL_DAILY_LIMIT", "5")):
            raise HTTPException(status_code=429, detail="Daily recovery limit reached")
        tx.set(ref, {
            "uid": account.uid if account else None,
            "email": email, "purpose": "password_recovery", "challenge_id": challenge_id,
            "code_hash": _digest(key, f"password_recovery:{email}:{account.uid if account else ''}:{challenge_id}:{nonce}:{code}"),
            "nonce": nonce, "sent_at": now, "expires_at": now + RECOVERY_TTL,
            "window_started_at": window if same_day else now, "send_count": sent_count + 1,
            "attempts": 0, "attempts_total": attempts_total, "consumed": not bool(account),
        })

    await run_in_threadpool(reserve, db.transaction())
    if account:
        params = {"to_email": email, "to_name": profile.get("full_name") or "AssistFlow user",
                  "passcode": code, "time": "15 minutes", "app_name": "AssistFlow",
                  "email": email, "otp": code, "otp_code": code, "code": code}
        delivered = await _send(service, code_template, public_key, params)
        if not delivered:
            await run_in_threadpool(ref.update, {"consumed": True, "code_hash": ""})
    # Account absence and provider failure have the same public response.
    return {"status": "accepted", "challenge_id": challenge_id,
            "expires_in_seconds": int(RECOVERY_TTL.total_seconds())}


@router.post("/complete")
async def complete_recovery(body: RecoveryComplete, request: Request):
    key = _settings()[0]
    email = _email(body.email)
    auth, db = _firebase_clients()
    await enforce_limits(db, [
        (f"recovery-verify-ip:{client_ip(request)}", int(os.getenv("RECOVERY_VERIFY_IP_LIMIT", "30")), 900),
        (f"recovery-verify-email:{email}", int(os.getenv("OTP_DAILY_ATTEMPT_LIMIT", "20")), 86400),
    ])
    account, profile = await _eligible_account(auth, db, email)
    if not account:
        raise HTTPException(status_code=400, detail="Code expired or unavailable")
    ref = db.collection("otp_challenges").document(_digest(key, f"password_recovery:{email}"))
    now = datetime.now(timezone.utc)
    raw_token = secrets.token_urlsafe(32)
    grant_ref = db.collection("password_reset_authorizations").document(_digest(key, f"grant:{raw_token}"))
    active_grant_ref = db.collection("password_reset_active").document(_digest(key, f"active:{account.uid}"))
    from firebase_admin import firestore

    @firestore.transactional
    def consume(tx):
        snap = ref.get(transaction=tx)
        active_snapshot = active_grant_ref.get(transaction=tx)
        old_grant_ref = None
        old_grant = {}
        if active_snapshot.exists:
            old_id = (active_snapshot.to_dict() or {}).get("grant_id")
            if old_id:
                old_grant_ref = db.collection("password_reset_authorizations").document(old_id)
                old_snapshot = old_grant_ref.get(transaction=tx)
                old_grant = old_snapshot.to_dict() if old_snapshot.exists else {}
        data = snap.to_dict() if snap.exists else {}
        expiry = data.get("expires_at")
        if isinstance(expiry, datetime) and expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if (data.get("purpose") != "password_recovery" or data.get("uid") != account.uid
                or not hmac.compare_digest(str(data.get("challenge_id", "")), body.challenge_id)
                or data.get("consumed") or not isinstance(expiry, datetime) or expiry <= now
                or data.get("attempts", 0) >= 5
                or data.get("attempts_total", 0) >= int(os.getenv("OTP_DAILY_ATTEMPT_LIMIT", "20"))):
            raise HTTPException(status_code=400, detail="Code expired or unavailable")
        expected = _digest(key, f"password_recovery:{email}:{account.uid}:{body.challenge_id}:{data['nonce']}:{body.code}")
        if not hmac.compare_digest(expected, data.get("code_hash", "")):
            tx.update(ref, {"attempts": data.get("attempts", 0) + 1,
                            "attempts_total": data.get("attempts_total", 0) + 1})
            return False
        tx.update(ref, {"consumed": True, "code_hash": "", "verified_at": now})
        if old_grant_ref and old_grant.get("state") not in {"consumed", "revoked"}:
            tx.update(old_grant_ref, {"state": "revoked", "token_hash": "", "revoked_at": now})
        tx.set(grant_ref, {"uid": account.uid, "email": email,
                           "token_hash": _digest(key, raw_token),
                           "expires_at": now + RESET_GRANT_TTL,
                           "state": "pending", "issued_at": now})
        tx.set(active_grant_ref, {"grant_id": grant_ref.id, "updated_at": now})
        return True

    if not await run_in_threadpool(consume, db.transaction()):
        raise HTTPException(status_code=400, detail="Incorrect verification code")
    return {"status": "verified", "reset_token": raw_token,
            "expires_in_seconds": int(RESET_GRANT_TTL.total_seconds())}


@router.post("/password")
async def set_recovered_password(body: PasswordUpdate, request: Request):
    if not _password_is_strong(body.new_password):
        raise HTTPException(status_code=422, detail="Password must include uppercase, lowercase, number, and special character")
    key = _settings()[0]
    auth, db = _firebase_clients()
    grant_ref = db.collection("password_reset_authorizations").document(
        _digest(key, f"grant:{body.reset_token}"))
    active_grant_collection = db.collection("password_reset_active")
    now = datetime.now(timezone.utc)
    operation_id = str(uuid4())
    from firebase_admin import firestore

    @firestore.transactional
    def reserve(tx):
        snapshot = grant_ref.get(transaction=tx)
        data = snapshot.to_dict() if snapshot.exists else {}
        active_ref = active_grant_collection.document(_digest(key, f"active:{data.get('uid', '')}"))
        active_snapshot = active_ref.get(transaction=tx)
        active = active_snapshot.to_dict() if active_snapshot.exists else {}
        expiry = data.get("expires_at")
        if isinstance(expiry, datetime) and expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if (data.get("state") in {"consumed", "revoked"} or active.get("grant_id") != grant_ref.id
                or not isinstance(expiry, datetime) or expiry <= now
                or not hmac.compare_digest(data.get("token_hash", ""), _digest(key, body.reset_token))):
            raise HTTPException(status_code=400, detail="Reset authorization expired or unavailable")
        lease = data.get("lease_until")
        if lease and lease.tzinfo is None:
            lease = lease.replace(tzinfo=timezone.utc)
        if data.get("state") == "updating" and lease and lease > now:
            raise HTTPException(status_code=409, detail="Password update is already in progress")
        tx.update(grant_ref, {"state": "updating", "operation_id": operation_id,
                              "lease_until": now + timedelta(seconds=60)})
        return data

    grant = await run_in_threadpool(reserve, db.transaction())
    try:
        account = await run_in_threadpool(auth.get_user, grant["uid"])
        if account.disabled or not account.email_verified:
            raise HTTPException(status_code=403, detail="Account is not eligible for recovery")
        profile = await run_in_threadpool(lambda: db.collection("users").document(grant["uid"]).get())
        pdata = profile.to_dict() if profile.exists else {}
        if (pdata.get("status") != "active" or pdata.get("otp_verified") is not True
                or pdata.get("authorization_state", "active") != "active"):
            raise HTTPException(status_code=403, detail="Account is not eligible for recovery")
        await run_in_threadpool(auth.update_user, grant["uid"], password=body.new_password)
        await run_in_threadpool(auth.revoke_refresh_tokens, grant["uid"])
        final_now = datetime.now(timezone.utc)
        @firestore.transactional
        def finish(tx):
            snapshot = grant_ref.get(transaction=tx)
            data = snapshot.to_dict() if snapshot.exists else {}
            if data.get("operation_id") != operation_id or data.get("state") != "updating":
                raise HTTPException(status_code=409, detail="Password update state changed")
            active_ref = active_grant_collection.document(_digest(key, f"active:{data.get('uid', '')}"))
            active_snapshot = active_ref.get(transaction=tx)
            active = active_snapshot.to_dict() if active_snapshot.exists else {}
            if active.get("grant_id") != grant_ref.id:
                raise HTTPException(status_code=409, detail="Reset authorization has been superseded")
            tx.update(grant_ref, {"state": "consumed", "consumed_at": final_now,
                                  "token_hash": "", "lease_until": None})
            tx.delete(active_ref)
            tx.set(db.collection("security_events").document(), {
                "type": "password_recovery.completed", "target_uid": grant["uid"],
                "timestamp": final_now, "outcome": "success",
                "request_id": getattr(request.state, "request_id", ""),
            })
        await run_in_threadpool(finish, db.transaction())
    except HTTPException:
        raise
    except Exception as exc:
        # A crash after Firebase updates is recoverable: the token remains claimable
        # after the lease expires and applying the same password is idempotent.
        logger.warning("password recovery update failed type=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Unable to update password; retry shortly") from exc
    return {"status": "password_updated"}
