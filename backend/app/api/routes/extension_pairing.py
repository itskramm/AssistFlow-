"""Single-use pairing with the existing Firebase account for the Chrome side panel."""

import base64
import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from app.services.rate_limits import client_ip, enforce_limits

from app.api.auth import _firebase_clients, user_or_admin

router = APIRouter(prefix="/api/extension", tags=["extension"])


def _code_hash(code):
    key = os.getenv("EXTENSION_PAIRING_HMAC_KEY", "")
    if len(key) < 32:
        raise HTTPException(status_code=503, detail="Extension pairing is not configured")
    return hmac.new(key.encode(), code.encode(), hashlib.sha256).hexdigest()


class PairCode(BaseModel):
    code: str = Field(min_length=16, max_length=16, pattern=r"^[A-Z2-7]{16}$")
    client: Literal["primary", "widget"] = "primary"


@router.post("/pairings")
async def create_pairing(request: Request, identity: dict = Depends(user_or_admin)):
    await enforce_limits(request.state.firestore, [
        (f"pair-create-ip:{client_ip(request)}", 20, 3600),
        (f"pair-create-uid:{identity['uid']}", 5, 3600),
    ])
    code = base64.b32encode(secrets.token_bytes(10)).decode().rstrip("=")
    digest = _code_hash(code)
    db = request.state.firestore
    now = datetime.now(timezone.utc)
    from firebase_admin import firestore

    def reserve():
        ref = db.collection("extension_pairings").document(identity["uid"])
        transaction = db.transaction()

        @firestore.transactional
        def update(tx):
            old = ref.get(transaction=tx)
            data = old.to_dict() if old.exists else {}
            if data.get("created_at") and (now - data["created_at"]).total_seconds() < 60:
                raise HTTPException(status_code=429, detail="Wait before creating another pairing code")
            tx.set(ref, {"uid": identity["uid"], "code_hash": digest,
                         "created_at": now, "expires_at": now + timedelta(minutes=5),
                         "consumed": False})

        update(transaction)

    await run_in_threadpool(reserve)
    return {"code": code, "expires_in_seconds": 300}


@router.post("/redeem")
async def redeem_pairing(body: PairCode, request: Request):
    _, rate_db = _firebase_clients()
    await enforce_limits(rate_db, [
        (f"pair-redeem-ip:{client_ip(request)}", 30, 900),
        ("pair-redeem-global", 2000, 86400),
    ])
    if body.client == "widget" and not os.getenv("FIREBASE_WEB_API_KEY"):
        raise HTTPException(status_code=503, detail="Widget Firebase configuration is not available")
    digest = _code_hash(body.code)
    auth, db = _firebase_clients()
    from firebase_admin import firestore

    def redeem():
        matches = list(db.collection("extension_pairings").where("code_hash", "==", digest).limit(1).stream())
        if not matches:
            raise HTTPException(status_code=400, detail="Invalid or expired pairing code")
        ref = matches[0].reference
        uid = matches[0].id
        firebase_user = auth.get_user(uid)
        if firebase_user.disabled or not firebase_user.email_verified:
            raise HTTPException(status_code=403, detail="Account is not eligible for pairing")
        profile_ref = db.collection("users").document(uid)
        transaction = db.transaction()

        @firestore.transactional
        def consume(tx):
            challenge = ref.get(transaction=tx)
            profile = profile_ref.get(transaction=tx)
            data = challenge.to_dict() if challenge.exists else {}
            user = profile.to_dict() if profile.exists else {}
            if (not hmac.compare_digest(data.get("code_hash", ""), digest) or
                    data.get("consumed") or data.get("expires_at") <= datetime.now(timezone.utc) or
                    user.get("status") != "active" or user.get("disabled") is True or
                    user.get("otp_verified") is not True or
                    user.get("authorization_state", "active") != "active" or
                    str(user.get("role", "")).lower().replace(" ", "") not in {"user", "admin", "superadmin"}):
                raise HTTPException(status_code=400, detail="Invalid or expired pairing code")
            tx.update(ref, {"consumed": True, "code_hash": ""})

        consume(transaction)
        return auth.create_custom_token(uid).decode()

    token = await run_in_threadpool(redeem)
    return {"custom_token": token, "firebase_api_key": os.getenv("FIREBASE_WEB_API_KEY")}
