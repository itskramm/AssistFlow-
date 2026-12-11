import pytest
from types import SimpleNamespace

from scripts import provision_superadmin
from scripts.provision_superadmin import validate_target_profile


def test_provisioning_requires_active_verified_profile():
    validate_target_profile({
        "role": "User", "status": "active", "otp_verified": True,
        "authorization_state": "active", "disabled": False,
    })


@pytest.mark.parametrize("changes", [
    {"status": "suspended"},
    {"otp_verified": False},
    {"authorization_state": "transitioning"},
    {"disabled": True},
    {"role": "unknown"},
])
def test_provisioning_rejects_ineligible_profile(changes):
    profile = {"role": "User", "status": "active", "otp_verified": True,
               "authorization_state": "active", "disabled": False}
    profile.update(changes)
    with pytest.raises(SystemExit):
        validate_target_profile(profile)


def test_explicit_legacy_reconciliation_is_transactional_and_audited(monkeypatch):
    from firebase_admin import firestore

    monkeypatch.setattr(firestore, "transactional", lambda function: function)

    class Snapshot:
        exists = True
        def __init__(self, data): self.data = data
        def to_dict(self): return self.data

    class Ref:
        def __init__(self, db, name, uid): self.db, self.name, self.uid = db, name, uid
        def get(self, transaction=None): return Snapshot(self.db.rows[(self.name, self.uid)])

    class Transaction:
        def __init__(self, db): self.db = db
        def update(self, ref, values): self.db.rows[(ref.name, ref.uid)].update(values)
        def create(self, ref, values): self.db.rows[(ref.name, ref.uid)] = values

    class DB:
        def __init__(self):
            self.rows = {("users", "legacy-user"): {"email": "verified@example.com",
                "role": "User", "created_at": "legacy-created-at"}}
            self.sequence = 0
        def collection(self, name):
            def document(uid=None):
                if uid is None:
                    self.sequence += 1
                    uid = f"audit-{self.sequence}"
                return Ref(self, name, uid)
            return SimpleNamespace(document=document)
        def transaction(self): return Transaction(self)

    db = DB()
    user = SimpleNamespace(disabled=False, email_verified=True, email="verified@example.com")
    assert provision_superadmin.reconcile_legacy_profile(db, "legacy-user", user) is True
    profile = db.rows[("users", "legacy-user")]
    assert profile["status"] == "active"
    assert profile["otp_verified"] is True
    audit = db.rows[("audit_logs", "audit-1")]
    assert audit["action"] == "account.legacy_profile_reconciled"


def test_legacy_reconciliation_refuses_partial_or_mismatched_profiles(monkeypatch):
    from firebase_admin import firestore

    monkeypatch.setattr(firestore, "transactional", lambda function: function)

    class Snapshot:
        exists = True
        def to_dict(self): return {"email": "other@example.com", "role": "User",
                                  "created_at": "present", "status": "active"}
    class Ref:
        def get(self, transaction=None): return Snapshot()
    class DB:
        def collection(self, name): return SimpleNamespace(document=lambda uid=None: Ref())
        def transaction(self): return object()

    user = SimpleNamespace(disabled=False, email_verified=True, email="verified@example.com")
    with pytest.raises(SystemExit):
        provision_superadmin.reconcile_legacy_profile(DB(), "legacy-user", user)
