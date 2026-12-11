"""Firebase ID-token validation and server-managed role enforcement."""

from functools import lru_cache

from fastapi import Depends, Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool


@lru_cache(maxsize=1)
def _firebase_clients():
    try:
        import firebase_admin
        from firebase_admin import auth, firestore

        app = firebase_admin.get_app() if firebase_admin._apps else firebase_admin.initialize_app()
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
