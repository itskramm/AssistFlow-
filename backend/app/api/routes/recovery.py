"""Purpose-bound EmailJS verification before Firebase password reset email."""

import hmac
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.api.auth import _firebase_clients
from app.api.routes.otp import _configuration, _digest, _email

router = APIRouter(prefix="/api/auth/recovery", tags=["password recovery"])
logger = logging.getLogger("assistflow.recovery")


class RecoveryStart(BaseModel):
    email: str


class RecoveryComplete(RecoveryStart):
    code: str


def _settings():
    key, service, signup_template, public_key = _configuration()
    code_template = os.getenv("EMAILJS_RECOVERY_CODE_TEMPLATE_ID") or signup_template
    link_template = os.getenv("EMAILJS_PASSWORD_RESET_TEMPLATE_ID")
    if not link_template:
        raise HTTPException(status_code=503, detail="Password recovery is not configured")
    return key, service, code_template, link_template, public_key


async def _send(service, template, public_key, params):
    payload = {"service_id": service, "template_id": template, "user_id": public_key,
               "template_params": params}
    if os.getenv("EMAILJS_PRIVATE_KEY"):
        payload["accessToken"] = os.environ["EMAILJS_PRIVATE_KEY"]
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post("https://api.emailjs.com/api/v1.0/email/send", json=payload)
    response.raise_for_status()


async def _eligible_account(auth, db, email):
    from firebase_admin.auth import EmailNotFoundError, UserNotFoundError

    try:
        account = await run_in_threadpool(auth.get_user_by_email, email)
    except (EmailNotFoundError, UserNotFoundError):
        return None
    profile = await run_in_threadpool(lambda: db.collection("users").document(account.uid).get())
    data = profile.to_dict() if profile.exists else {}
    if (account.disabled or not account.email_verified or not data or
            data.get("email", "").lower() != email or
            data.get("status", "active") != "active" or data.get("disabled") is True or
            data.get("otp_verified") is False):
        return None
    return account


@router.post("/start")
async def start_recovery(body: RecoveryStart):
    key, service, code_template, _, public_key = _settings()
    email = _email(body.email)
    auth, db = _firebase_clients()
    ref = db.collection("otp_challenges").document(_digest(key, f"password_recovery:{email}"))
    now = datetime.now(timezone.utc)
    code = f"{secrets.randbelow(1_000_000):06d}"
    nonce = secrets.token_hex(16)
    from firebase_admin import firestore

    @firestore.transactional
    def reserve(tx):
        snap = ref.get(transaction=tx)
        old = snap.to_dict() if snap.exists else {}
        sent = old.get("sent_at")
        window = old.get("window_started_at")
        if sent and (now - sent).total_seconds() < 60:
            raise HTTPException(status_code=429, detail="Wait before requesting another code")
        count = old.get("send_count", 0) if window and now - window < timedelta(days=1) else 0
        if count >= 5:
            raise HTTPException(status_code=429, detail="Too many recovery requests")
        tx.set(ref, {"purpose": "password_recovery", "code_hash": _digest(key, f"password_recovery:{email}:{nonce}:{code}"),
                     "nonce": nonce, "sent_at": now, "expires_at": now + timedelta(minutes=10),
                     "window_started_at": window if count else now, "send_count": count + 1,
                     "attempts": 0, "consumed": False})

    await run_in_threadpool(reserve, db.transaction())
    account = await _eligible_account(auth, db, email)
    if not account:
        await run_in_threadpool(ref.update, {"consumed": True, "code_hash": ""})
        return {"status": "sent", "expires_in_seconds": 600}
    try:
        await _send(service, code_template, public_key, {"to_email": email, "email": email,
                    "passcode": code, "otp": code, "otp_code": code, "code": code,
                    "purpose": "password_recovery"})
    except httpx.HTTPError as exc:
        await run_in_threadpool(ref.update, {"consumed": True, "code_hash": ""})
        raise HTTPException(status_code=502, detail="Unable to send recovery code") from exc
    return {"status": "sent", "expires_in_seconds": 600}


@router.post("/complete")
async def complete_recovery(body: RecoveryComplete, request: Request):
    key, service, _, link_template, public_key = _settings()
    email = _email(body.email)
    if not re.fullmatch(r"\d{6}", body.code):
        raise HTTPException(status_code=422, detail="Enter the six-digit code")
    auth, db = _firebase_clients()
    account = await _eligible_account(auth, db, email)
    if not account:
        raise HTTPException(status_code=400, detail="Code expired or unavailable")
    ref = db.collection("otp_challenges").document(_digest(key, f"password_recovery:{email}"))
    now = datetime.now(timezone.utc)
    event_ref = db.collection("security_events").document()
    from firebase_admin import firestore

    @firestore.transactional
    def consume(tx):
        snap = ref.get(transaction=tx)
        data = snap.to_dict() if snap.exists else {}
        expiry = data.get("expires_at")
        if (data.get("purpose") != "password_recovery" or data.get("consumed") or
                not isinstance(expiry, datetime) or expiry <= now or data.get("attempts", 0) >= 5):
            raise HTTPException(status_code=400, detail="Code expired or unavailable")
        expected = _digest(key, f"password_recovery:{email}:{data['nonce']}:{body.code}")
        if not hmac.compare_digest(expected, data.get("code_hash", "")):
            tx.update(ref, {"attempts": data.get("attempts", 0) + 1})
            return False
        tx.update(ref, {"consumed": True, "code_hash": ""})
        tx.set(event_ref, {"type": "password_recovery.code_verified", "target_uid": account.uid,
                           "timestamp": now, "request_id": getattr(request.state, "request_id", ""),
                           "outcome": "success"})
        return True

    if not await run_in_threadpool(consume, db.transaction()):
        raise HTTPException(status_code=400, detail="Incorrect verification code")
    try:
        link = await run_in_threadpool(auth.generate_password_reset_link, email)
        await _send(service, link_template, public_key, {"to_email": email, "email": email,
                    "reset_link": link, "link": link, "purpose": "password_recovery"})
    except Exception as exc:
        logger.error("password recovery delivery failed uid=%s error=%s", account.uid, type(exc).__name__)
        raise HTTPException(status_code=502, detail="Unable to send reset link; request a new code") from exc
    return {"status": "sent"}
