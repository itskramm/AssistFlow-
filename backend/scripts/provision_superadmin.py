"""Provision the authorized existing Firebase UID as superadmin.

Run with application default credentials and:
ASSISTFLOW_PROVISION_SUPERADMIN=CONFIRM:<uid> python scripts/provision_superadmin.py <uid>
"""

import os
import sys
from datetime import datetime, timezone
from uuid import uuid4

import firebase_admin
from firebase_admin import auth, firestore


def validate_target_profile(profile_data: dict) -> None:
    if (profile_data.get("status") != "active"
            or profile_data.get("disabled") is True
            or profile_data.get("otp_verified") is not True
            or profile_data.get("authorization_state", "active") != "active"):
        raise SystemExit("Target profile must already be active, OTP-verified, enabled, and fully authorized")
    if profile_data.get("role") not in {"User", "Admin", "Super Admin"}:
        raise SystemExit("Target profile has an unsupported role; reconcile it before provisioning")


def main(uid: str) -> None:
    if os.environ.get("ASSISTFLOW_PROVISION_SUPERADMIN") != f"CONFIRM:{uid}":
        raise SystemExit("Set ASSISTFLOW_PROVISION_SUPERADMIN=CONFIRM:<uid> to authorize provisioning")
    firebase_admin.initialize_app()
    user = auth.get_user(uid)
    if user.disabled or not user.email_verified:
        raise SystemExit("Target Firebase account must be enabled and email-verified")
    db = firestore.client()
    profile_ref = db.collection("users").document(uid)
    profile = profile_ref.get()
    if not profile.exists:
        raise SystemExit("Target UID must already have an AssistFlow users/{uid} profile")
    profile_data = profile.to_dict() or {}
    validate_target_profile(profile_data)
    now = datetime.now(timezone.utc)
    claims = dict(user.custom_claims or {})
    claims["role"] = "superadmin"
    auth.set_custom_user_claims(uid, claims)
    updates = {"role": "Super Admin", "updated_at": now}
    if profile_data.get("access_request_status") == "pending":
        requested = str(profile_data.get("requested_access_type", "")).lower().replace(" ", "")
        updates["access_request_status"] = "approved" if requested == "superadmin" else "declined"
    profile_ref.update(updates)
    db.collection("audit_logs").add({
        "actor_uid": "server_provisioning", "actor_role": "system",
        "action": "superadmin.provisioned", "target_uid": uid,
        "outcome": "success", "request_id": str(uuid4()), "timestamp": now,
        "metadata": {"email": user.email},
    })
    print(f"Provisioned existing Firebase UID {uid}. Sign out and back in to refresh claims.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/provision_superadmin.py <existing-firebase-uid>")
    main(sys.argv[1])
