"""Server-side EmailJS signup challenges. Firebase email verification remains required."""

import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.api.auth import _firebase_clients

router = APIRouter(prefix="/api/auth/otp", tags=["registration"])
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class Challenge(BaseModel):
    email: str


class Verification(Challenge):
    code: str


class SignupCompletion(BaseModel):
    requested_access_type: str = "User"


def _configuration():
    values = [os.getenv(name) for name in ("OTP_HMAC_KEY", "EMAILJS_SERVICE_ID", "EMAILJS_TEMPLATE_ID", "EMAILJS_PUBLIC_KEY")]
    if not all(values) or len(values[0]) < 32:
        raise HTTPException(status_code=503, detail="Email verification is not configured")
    return values


def _email(value):
    email = value.strip().lower()
    if len(email) > 254 or not EMAIL_RE.fullmatch(email):
        raise HTTPException(status_code=422, detail="Invalid email address")
    return email


def _digest(key, value):
    return hmac.new(key.encode(), value.encode(), hashlib.sha256).hexdigest()


@router.post("/start")
async def start(body: Challenge):
    key, service, template, public_key = _configuration()
    email = _email(body.email)
    _, db = _firebase_clients()
    ref = db.collection("otp_challenges").document(_digest(key, email))
    now = datetime.now(timezone.utc)
    code = f"{secrets.randbelow(1_000_000):06d}"
    nonce = secrets.token_hex(16)
    from firebase_admin import firestore

    transaction = db.transaction()

    @firestore.transactional
    def reserve(tx):
        snap = ref.get(transaction=tx)
        old = snap.to_dict() if snap.exists else {}
        sent = old.get("sent_at")
        if sent and (now - sent).total_seconds() < 60:
            raise HTTPException(status_code=429, detail="Wait before requesting another code")
        tx.set(ref, {"email": email, "code_hash": _digest(key, f"{email}:{nonce}:{code}"),
                     "nonce": nonce, "sent_at": now, "expires_at": now + timedelta(minutes=10),
                     "attempts": 0, "verified_at": None, "consumed": False})

    await run_in_threadpool(reserve, transaction)
    try:
        payload = {"service_id": service, "template_id": template, "user_id": public_key,
                   "template_params": {"to_email": email, "email": email, "passcode": code,
                                       "otp": code, "otp_code": code, "code": code}}
        if os.getenv("EMAILJS_PRIVATE_KEY"):
            payload["accessToken"] = os.environ["EMAILJS_PRIVATE_KEY"]
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post("https://api.emailjs.com/api/v1.0/email/send", json=payload)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        await run_in_threadpool(ref.update, {"code_hash": "", "expires_at": now})
        raise HTTPException(status_code=502, detail="Unable to send verification code") from exc
    return {"status": "sent", "expires_in_seconds": 600}


@router.post("/verify")
async def verify(body: Verification):
    key = _configuration()[0]
    email = _email(body.email)
    if not re.fullmatch(r"\d{6}", body.code):
        raise HTTPException(status_code=422, detail="Enter the six-digit code")
    _, db = _firebase_clients()
    ref = db.collection("otp_challenges").document(_digest(key, email))
    existing = await run_in_threadpool(ref.get)
    if existing.exists:
        old = existing.to_dict() or {}
        if old.get("purpose") == "password_recovery":
            raise HTTPException(status_code=400, detail="Code expired or unavailable")
    now = datetime.now(timezone.utc)
    from firebase_admin import firestore

    transaction = db.transaction()

    @firestore.transactional
    def check(tx):
        snap = ref.get(transaction=tx)
        data = snap.to_dict() if snap.exists else {}
        if (not data or data.get("consumed") or data.get("verified_at") or
                data.get("expires_at") <= now or data.get("attempts", 0) >= 5):
            raise HTTPException(status_code=400, detail="Code expired or unavailable")
        expected = _digest(key, f"{email}:{data['nonce']}:{body.code}")
        if not hmac.compare_digest(expected, data.get("code_hash", "")):
            tx.update(ref, {"attempts": data.get("attempts", 0) + 1})
            return False
        tx.update(ref, {"verified_at": now})
        return True

    if not await run_in_threadpool(check, transaction):
        raise HTTPException(status_code=400, detail="Incorrect verification code")
    return {"status": "verified"}


@router.post("/complete")
async def complete(body: SignupCompletion, authorization: str | None = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")
    key = _configuration()[0]
    auth, db = _firebase_clients()
    try:
        claims = await run_in_threadpool(auth.verify_id_token, authorization[7:], check_revoked=True)
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid ID token") from exc
    email = _email(claims.get("email", ""))
    ref = db.collection("otp_challenges").document(_digest(key, email))
    profile = db.collection("users").document(claims["uid"])
    requested = body.requested_access_type.strip().lower().replace(" ", "")
    if requested not in {"user", "admin", "superadmin"}:
        raise HTTPException(status_code=422, detail="Invalid requested access type")
    from firebase_admin import firestore

    transaction = db.transaction()

    @firestore.transactional
    def bind(tx):
        challenge = ref.get(transaction=tx)
        account = profile.get(transaction=tx)
        data = challenge.to_dict() if challenge.exists else {}
        user = account.to_dict() if account.exists else {}
        if (not data or data.get("consumed") or not data.get("verified_at") or
                data.get("expires_at") <= datetime.now(timezone.utc) or
                user.get("email", "").lower() != email or user.get("role") != "User" or
                user.get("otp_verified") is not False):
            raise HTTPException(status_code=403, detail="Registration verification failed")
        tx.update(profile, {"otp_verified": True,
                            "requested_access_type": requested,
                            "access_request_status": "pending" if requested != "user" else "none"})
        tx.update(ref, {"consumed": True, "code_hash": ""})

    await run_in_threadpool(bind, transaction)
    return {"status": "complete"}
