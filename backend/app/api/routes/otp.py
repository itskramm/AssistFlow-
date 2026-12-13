"""UID-bound EmailJS OTP flow for registration verification."""

import hashlib
import hmac
import os
import re
import secrets
from datetime import date, datetime, timedelta, timezone

import httpx
from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.auth import _firebase_clients
from app.services.rate_limits import client_ip, enforce_limits

router = APIRouter(prefix="/api/auth/otp", tags=["registration"])
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
OTP_TTL = timedelta(minutes=15)
COMPLETION_TTL = timedelta(days=1)
RESEND_COOLDOWN = timedelta(seconds=60)
MAX_ATTEMPTS = int(os.getenv("OTP_MAX_ATTEMPTS", "5"))
DAILY_SEND_LIMIT = int(os.getenv("OTP_DAILY_SEND_LIMIT", "5"))
DAILY_ATTEMPT_LIMIT = int(os.getenv("OTP_DAILY_ATTEMPT_LIMIT", "20"))


class Challenge(BaseModel):
    email: str | None = None  # accepted for older clients; identity is always taken from the ID token
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    phone_number: str | None = Field(default=None, max_length=16)
    birthday: date | None = None
    address: str | None = Field(default=None, max_length=500)
    requested_access_type: str = "User"


class Verification(BaseModel):
    challenge_id: str = Field(min_length=32, max_length=64)
    code: str = Field(pattern=r"^\d{6}$")


class SignupCompletion(BaseModel):
    challenge_id: str = Field(min_length=32, max_length=64)
    requested_access_type: str = "User"


def _configuration():
    values = [os.getenv(name) for name in ("OTP_HMAC_KEY", "EMAILJS_SERVICE_ID", "EMAILJS_TEMPLATE_ID", "EMAILJS_PUBLIC_KEY")]
    if not all(values) or len(values[0]) < 32:
        raise HTTPException(status_code=503, detail="Email verification is not configured")
    return values


def _email(value):
    email = str(value or "").strip().lower()
    if len(email) > 254 or not EMAIL_RE.fullmatch(email):
        raise HTTPException(status_code=422, detail="Invalid email address")
    return email


def _digest(key, value):
    return hmac.new(key.encode(), value.encode(), hashlib.sha256).hexdigest()


def _identity(authorization, require_pending=True, allow_missing_profile=False):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")
    auth, db = _firebase_clients()
    try:
        claims = auth.verify_id_token(authorization[7:], check_revoked=True)
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid ID token") from exc
    uid = claims.get("uid")
    email = _email(claims.get("email"))
    if not uid:
        raise HTTPException(status_code=401, detail="Invalid account identity")
    account = auth.get_user(uid)
    if account.disabled or (account.email or "").strip().lower() != email:
        raise HTTPException(status_code=403, detail="Account is not eligible for verification")
    profile_ref = db.collection("users").document(uid)
    profile_snap = profile_ref.get()
    profile = profile_snap.to_dict() if profile_snap.exists else None
    if not profile and allow_missing_profile:
        return auth, db, claims, account, profile_ref, None
    if not profile or profile.get("email", "").strip().lower() != email:
        raise HTTPException(status_code=403, detail="Registration profile is unavailable")
    if (profile.get("role") != "User" or profile.get("status") != "active"
            or profile.get("disabled") is True
            or (require_pending and profile.get("otp_verified") is not False)):
        raise HTTPException(status_code=403, detail="Account is not awaiting registration verification")
    return auth, db, claims, account, profile_ref, profile


async def _send_email(service, template, public_key, email, full_name, code):
    payload = {
        "service_id": service,
        "template_id": template,
        "user_id": public_key,
        "template_params": {
            "to_email": email,
            "to_name": full_name or "AssistFlow user",
            "passcode": code,
            "time": "15 minutes",
            "app_name": "AssistFlow",
            # Keep compatibility with currently configured EmailJS templates.
            "email": email, "otp": code, "otp_code": code, "code": code,
        },
    }
    private_key = os.getenv("EMAILJS_PRIVATE_KEY")
    if private_key:
        payload["accessToken"] = private_key
    last_error = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0, connect=4.0)) as client:
                response = await client.post("https://api.emailjs.com/api/v1.0/email/send", json=payload)
            response.raise_for_status()
            return
        except httpx.HTTPError as exc:
            last_error = exc
            if attempt == 0:
                # Retry the same active code only; never invalidate it between attempts.
                continue
    raise HTTPException(status_code=502, detail="Unable to send verification code") from last_error


@router.post("/start")
async def start(body: Challenge, request: Request, authorization: str | None = Header(default=None)):
    key, service, template, public_key = _configuration()
    auth, db, claims, account, profile_ref, profile = await run_in_threadpool(
        _identity, authorization, True, True)
    email = _email(claims.get("email"))
    if body.email and _email(body.email) != email:
        raise HTTPException(status_code=403, detail="Account identity does not match")
    await enforce_limits(db, [
        (f"otp-send-ip:{client_ip(request)}", int(os.getenv("OTP_IP_DAILY_LIMIT", "10")), 86400),
        (f"otp-send-email:{email}", DAILY_SEND_LIMIT, 86400),
        ("otp-send-global", int(os.getenv("OTP_GLOBAL_DAILY_LIMIT", "1000")), 86400),
    ])
    requested = str((profile or {}).get("requested_access_type") or body.requested_access_type).strip().lower().replace(" ", "")
    if requested not in {"user", "admin", "superadmin"}:
        raise HTTPException(status_code=422, detail="Invalid requested access type")
    now = datetime.now(timezone.utc)
    if profile is None:
        name_pattern = r"^[^\W\d_]+(?:[ '\u2019-][^\W\d_]+)*$"
        if not body.full_name or not re.fullmatch(name_pattern, body.full_name.strip(), flags=re.UNICODE):
            raise HTTPException(status_code=422, detail="A valid full name is required")
        if not body.phone_number or not re.fullmatch(r"(?:09\d{9}|\+639\d{9})", body.phone_number.strip()):
            raise HTTPException(status_code=422, detail="A valid Philippine mobile number is required")
        if not body.birthday:
            raise HTTPException(status_code=422, detail="Birthday is required")
        today = date.today()
        try:
            minimum_birthday = today.replace(year=today.year - 18)
        except ValueError:
            minimum_birthday = today.replace(year=today.year - 18, day=28)
        if body.birthday > minimum_birthday:
            raise HTTPException(status_code=422, detail="Account holder must be at least 18 years old")
        if not body.address or not body.address.strip():
            raise HTTPException(status_code=422, detail="Address is required")
        from firebase_admin import firestore
        profile_data = {
            "email": email, "username": email, "email_search": email,
            "full_name": body.full_name.strip(), "full_name_search": body.full_name.strip().casefold(),
            "phone_number": body.phone_number.strip(),
            "birthday": datetime.combine(body.birthday, datetime.min.time(), tzinfo=timezone.utc),
            "address": body.address.strip(), "access_type": "User", "role": "User",
            "requested_access_type": requested,
            "access_request_status": "pending" if requested != "user" else "none",
            "avatar_url": None, "otp_verified": False, "email_verified": False,
            "registration_state": "awaiting_otp", "status": "active",
            "created_at": now, "updated_at": now,
        }
        transaction = db.transaction()

        @firestore.transactional
        def create_profile(tx):
            existing = profile_ref.get(transaction=tx)
            if existing.exists:
                data = existing.to_dict() or {}
                if (data.get("email", "").strip().lower() != email or data.get("role") != "User"
                        or data.get("otp_verified") is not False or data.get("status", "active") != "active"):
                    raise HTTPException(status_code=409, detail="Registration profile is already finalized")
                return data
            tx.create(profile_ref, profile_data)
            return profile_data

        profile = await run_in_threadpool(create_profile, transaction)
    if profile.get("status", "active") != "active" or profile.get("disabled") is True:
        raise HTTPException(status_code=403, detail="Account is suspended or disabled")
    requested = str(profile.get("requested_access_type", requested)).lower().replace(" ", "")
    ref = db.collection("otp_challenges").document(_digest(key, f"signup:{claims['uid']}"))
    code = f"{secrets.randbelow(1_000_000):06d}"
    nonce = secrets.token_hex(32)
    challenge_id = secrets.token_urlsafe(32)
    from firebase_admin import firestore

    transaction = db.transaction()

    @firestore.transactional
    def reserve(tx):
        snap = ref.get(transaction=tx)
        old = snap.to_dict() if snap.exists else {}
        window = old.get("window_started_at")
        if window and window.tzinfo is None:
            window = window.replace(tzinfo=timezone.utc)
        same_day = bool(window and now - window < timedelta(days=1))
        sent_count = old.get("send_count", 0) if same_day else 0
        attempts_total = old.get("attempts_total", 0) if same_day else 0
        sent_at = old.get("sent_at")
        if sent_at and sent_at.tzinfo is None:
            sent_at = sent_at.replace(tzinfo=timezone.utc)
        if sent_at and now - sent_at < RESEND_COOLDOWN:
            raise HTTPException(status_code=429, detail="Wait before requesting another code")
        if sent_count >= DAILY_SEND_LIMIT:
            raise HTTPException(status_code=429, detail="Daily verification email limit reached")
        if attempts_total >= DAILY_ATTEMPT_LIMIT:
            raise HTTPException(status_code=429, detail="Daily verification attempt limit reached")
        tx.set(ref, {
            "uid": claims["uid"], "email": email, "purpose": "signup",
            "challenge_id": challenge_id,
            "code_hash": _digest(key, f"signup:{claims['uid']}:{email}:{challenge_id}:{nonce}:{code}"),
            "nonce": nonce, "sent_at": now, "expires_at": now + OTP_TTL,
            "completion_expires_at": now + COMPLETION_TTL,
            "window_started_at": window if same_day else now,
            "send_count": sent_count + 1, "attempts_total": attempts_total,
            "attempts": 0, "verified_at": None, "consumed": False,
            "request_id": getattr(request.state, "request_id", ""),
        })

    await run_in_threadpool(reserve, transaction)
    try:
        await _send_email(service, template, public_key, email, profile.get("full_name"), code)
    except HTTPException:
        # The old code is already invalidated. Mark the current challenge expired so it cannot be used.
        await run_in_threadpool(ref.update, {"code_hash": "", "expires_at": now})
        raise
    return {"status": "accepted", "challenge_id": challenge_id,
            "requested_access_type": requested,
            "expires_in_seconds": int(OTP_TTL.total_seconds())}


@router.post("/verify")
async def verify(body: Verification, request: Request, authorization: str | None = Header(default=None)):
    key = _configuration()[0]
    _, db, claims, _, _, _ = await run_in_threadpool(_identity, authorization)
    uid, email = claims["uid"], _email(claims.get("email"))
    await enforce_limits(db, [
        (f"otp-verify-ip:{client_ip(request)}", int(os.getenv("OTP_VERIFY_IP_LIMIT", "30")), 900),
        (f"otp-verify-uid:{uid}", DAILY_ATTEMPT_LIMIT, 86400),
    ])
    ref = db.collection("otp_challenges").document(_digest(key, f"signup:{uid}"))
    now = datetime.now(timezone.utc)
    from firebase_admin import firestore

    transaction = db.transaction()

    @firestore.transactional
    def check(tx):
        snap = ref.get(transaction=tx)
        data = snap.to_dict() if snap.exists else {}
        expiry = data.get("expires_at")
        if isinstance(expiry, datetime) and expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if (data.get("uid") != uid or data.get("email") != email or data.get("purpose") != "signup"
                or not hmac.compare_digest(str(data.get("challenge_id", "")), body.challenge_id)
                or data.get("consumed") or data.get("verified_at")
                or not isinstance(expiry, datetime) or expiry <= now
                or data.get("attempts", 0) >= MAX_ATTEMPTS
                or data.get("attempts_total", 0) >= DAILY_ATTEMPT_LIMIT):
            raise HTTPException(status_code=400, detail="Code expired or unavailable")
        expected = _digest(key, f"signup:{uid}:{email}:{body.challenge_id}:{data['nonce']}:{body.code}")
        if not hmac.compare_digest(expected, data.get("code_hash", "")):
            tx.update(ref, {"attempts": data.get("attempts", 0) + 1,
                            "attempts_total": data.get("attempts_total", 0) + 1})
            return False
        tx.update(ref, {"verified_at": now, "attempts_total": data.get("attempts_total", 0) + 1})
        return True

    if not await run_in_threadpool(check, transaction):
        raise HTTPException(status_code=400, detail="Incorrect verification code")
    return {"status": "verified"}


@router.post("/complete")
async def complete(body: SignupCompletion, authorization: str | None = Header(default=None)):
    key = _configuration()[0]
    auth, db, claims, account, profile_ref, profile = await run_in_threadpool(_identity, authorization, False)
    uid, email = claims["uid"], _email(claims.get("email"))
    requested = str((profile or {}).get("requested_access_type") or body.requested_access_type).strip().lower().replace(" ", "")
    if requested not in {"user", "admin", "superadmin"}:
        raise HTTPException(status_code=422, detail="Invalid requested access type")
    challenge_ref = db.collection("otp_challenges").document(_digest(key, f"signup:{uid}"))
    challenge = await run_in_threadpool(challenge_ref.get)
    challenge_data = challenge.to_dict() if challenge.exists else {}
    if (challenge_data.get("uid") != uid or challenge_data.get("email") != email
            or challenge_data.get("purpose") != "signup"
            or not hmac.compare_digest(str(challenge_data.get("challenge_id", "")), body.challenge_id)):
        raise HTTPException(status_code=403, detail="Registration verification failed")
    profile_data = profile or (await run_in_threadpool(profile_ref.get)).to_dict() or {}
    if (challenge_data.get("consumed") and profile_data.get("otp_verified") is True
            and profile_data.get("registration_challenge_id") == body.challenge_id):
        return {"status": "complete", "idempotent": True}
    verified_at = challenge_data.get("verified_at")
    complete_until = challenge_data.get("completion_expires_at")
    now = datetime.now(timezone.utc)
    if isinstance(verified_at, datetime) and verified_at.tzinfo is None:
        verified_at = verified_at.replace(tzinfo=timezone.utc)
    if isinstance(complete_until, datetime) and complete_until.tzinfo is None:
        complete_until = complete_until.replace(tzinfo=timezone.utc)
    if (not isinstance(verified_at, datetime) or verified_at > now
            or not isinstance(complete_until, datetime) or complete_until <= now):
        raise HTTPException(status_code=403, detail="Registration verification expired; request a new code")

    # Firebase Auth and Firestore do not share a transaction. Marking Auth first is
    # safe because backend authorization also requires the Firestore profile flag;
    # retrying this endpoint completes the profile write after a transient failure.
    if not account.email_verified:
        await run_in_threadpool(auth.update_user, uid, email_verified=True)

    from firebase_admin import firestore
    transaction = db.transaction()
    access_request_ref = db.collection("access_requests").document(uid)

    @firestore.transactional
    def finalize(tx):
        challenge_snap = challenge_ref.get(transaction=tx)
        profile_snap = profile_ref.get(transaction=tx)
        data = challenge_snap.to_dict() if challenge_snap.exists else {}
        user = profile_snap.to_dict() if profile_snap.exists else {}
        if (data.get("uid") != uid or data.get("email") != email or data.get("purpose") != "signup"
                or not hmac.compare_digest(str(data.get("challenge_id", "")), body.challenge_id)):
            raise HTTPException(status_code=403, detail="Registration verification failed")
        if data.get("consumed") and user.get("otp_verified") is True and user.get("registration_challenge_id") == body.challenge_id:
            return
        if (not data.get("verified_at") or user.get("email", "").strip().lower() != email
                or user.get("role") != "User" or user.get("otp_verified") is not False
                or user.get("status") not in (None, "active") or user.get("disabled") is True):
            raise HTTPException(status_code=403, detail="Registration verification failed")
        normalized_request = requested
        tx.update(profile_ref, {
            "email_verified": True,
            "otp_verified": True,
            "status": "active",
            "disabled": False,
            "requested_access_type": normalized_request,
            "access_request_status": "pending" if normalized_request != "user" else "none",
            "registration_challenge_id": body.challenge_id,
            "registration_completed_at": now,
            "registration_state": "complete",
            "updated_at": now,
        })
        if normalized_request != "user":
            tx.set(access_request_ref, {
                "uid": uid, "email": email, "requested_access_type": normalized_request,
                "status": "pending", "created_at": now, "updated_at": now,
            })
        tx.update(challenge_ref, {"consumed": True, "code_hash": "", "consumed_at": now})

    await run_in_threadpool(finalize, transaction)
    return {"status": "complete", "idempotent": False}
