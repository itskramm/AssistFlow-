"""Firebase ID-token validation and server-managed role enforcement."""

from functools import lru_cache
import json
import os

from fastapi import Depends, Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool


def _service_account_info(raw: str | None = None) -> dict | None:
    """Parse an optional Firebase Admin service-account JSON secret."""
    raw = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON") if raw is None else raw
    if not raw:
        return None
    try:
        info = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("FIREBASE_SERVICE_ACCOUNT_JSON must contain valid service-account JSON") from exc
    if (not isinstance(info, dict) or info.get("type") != "service_account"
            or not info.get("project_id") or not info.get("client_email")
            or not info.get("private_key")):
        raise ValueError("FIREBASE_SERVICE_ACCOUNT_JSON is missing required service-account fields")
    return info


@lru_cache(maxsize=1)
def _firebase_clients():
    try:
        import firebase_admin
        from firebase_admin import auth, credentials, firestore

        if firebase_admin._apps:
            app = firebase_admin.get_app()
        else:
            info = _service_account_info()
            if info:
                app = firebase_admin.initialize_app(
                    credentials.Certificate(info), {"projectId": info["project_id"]})
            else:
                # Supports Application Default Credentials and GOOGLE_APPLICATION_CREDENTIALS.
                app = firebase_admin.initialize_app()
        return auth, firestore.client(app)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Firebase authorization is not configured") from exc


def require_roles(*roles):
    async def authorize(request: Request, authorization: str | None = Header(default=None)):
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Authentication required")
        auth, db = _firebase_clients()
        try:
            claims = await run_in_threadpool(auth.verify_id_token, authorization[7:], check_revoked=True)
        except Exception as exc:
            raise HTTPException(status_code=401, detail="Invalid or revoked ID token") from exc
        if claims.get("email_verified") is not True:
            raise HTTPException(status_code=403, detail="Verified email required")
        profile = await run_in_threadpool(lambda: db.collection("users").document(claims["uid"]).get())
        if not profile.exists:
            raise HTTPException(status_code=403, detail="Account is not authorized")
        data = profile.to_dict() or {}
        if data.get("status") != "active" or data.get("disabled") is True:
            raise HTTPException(status_code=403, detail="Account is suspended or disabled")
        if data.get("otp_verified") is not True:
            raise HTTPException(status_code=403, detail="Registration verification is incomplete")
        if data.get("authorization_state", "active") != "active":
            raise HTTPException(status_code=403, detail="Account authorization is being reconciled")
        profile_role = str(data.get("role", "")).lower().replace(" ", "")
        role = {"user": "user", "admin": "admin", "superadmin": "superadmin"}.get(profile_role)
        token_role = claims.get("role")
        if role is None or (token_role is not None and token_role != role):
            raise HTTPException(status_code=403, detail="Account authorization is inconsistent")
        if role in {"admin", "superadmin"} and token_role != role:
            raise HTTPException(status_code=403, detail="Administrative authorization is not provisioned")
        if role not in roles:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        request.state.identity = {"uid": claims["uid"], "role": role, "profile": data, "claims": claims}
        request.state.firestore = db
        return request.state.identity

    return authorize


user_or_admin = require_roles("user", "admin", "superadmin")
admin_only = require_roles("admin", "superadmin")
superadmin_only = require_roles("superadmin")
