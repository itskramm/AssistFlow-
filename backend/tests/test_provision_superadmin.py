import pytest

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
