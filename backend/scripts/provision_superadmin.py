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


def reconcile_legacy_profile(db, uid: str, user) -> bool:
    """Explicitly migrate a pre-authorization profile backed by verified Firebase identity."""
    if user.disabled or not user.email_verified or not user.email:
        raise SystemExit("Legacy reconciliation requires an enabled, email-verified Firebase account")
    profile_ref = db.collection("users").document(uid)
    audit_ref = db.collection("audit_logs").document()
    now = datetime.now(timezone.utc)

    @firestore.transactional
    def reconcile(tx):
        snapshot = profile_ref.get(transaction=tx)
        data = snapshot.to_dict() if snapshot.exists else {}
        if not snapshot.exists:
            raise SystemExit("Legacy profile does not exist")
        if "status" in data or "otp_verified" in data:
            raise SystemExit("Profile is not a legacy record with both authorization fields absent")
        if (str(data.get("email", "")).strip().lower() != user.email.strip().lower()
                or data.get("role") != "User"
                or data.get("disabled") is True
                or data.get("authorization_state", "active") != "active"
                or not data.get("created_at")):
            raise SystemExit("Legacy profile identity or status is not eligible for reconciliation")
        tx.update(profile_ref, {
            "status": "active", "disabled": False, "otp_verified": True,
            "email_verified": True, "registration_state": "legacy_reconciled",
            "authorization_state": "active", "updated_at": now,
        })
        tx.create(audit_ref, {
            "actor_uid": "server_provisioning", "actor_role": "system",
            "action": "account.legacy_profile_reconciled", "target_uid": uid,
            "outcome": "success", "timestamp": now,
            "metadata": {"verification_basis": "Firebase email verification",
                         "authorization_fields_added": ["status", "otp_verified", "email_verified"]},
        })
        return True

    return reconcile(db.transaction())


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
    current_claims = user.custom_claims or {}
    already_provisioned = profile_data.get("role") == "Super Admin" and current_claims.get("role") == "superadmin"
    if already_provisioned:
        validate_target_profile(profile_data)
        print(f"UID {uid} is already provisioned as Super Admin; no changes made.")
        return

    if "status" not in profile_data and "otp_verified" not in profile_data:
        if os.environ.get("ASSISTFLOW_RECONCILE_LEGACY_PROFILE") != f"CONFIRM:{uid}":
            raise SystemExit("Legacy profile reconciliation requires ASSISTFLOW_RECONCILE_LEGACY_PROFILE=CONFIRM:<uid>")
        reconcile_legacy_profile(db, uid, user)
        profile = profile_ref.get()
        profile_data = profile.to_dict() or {}
    validate_target_profile(profile_data)
    now = datetime.now(timezone.utc)
    claims = dict(current_claims)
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
