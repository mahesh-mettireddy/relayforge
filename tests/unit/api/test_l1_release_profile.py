"""The demo release profile stops direct mutations before storage or execution."""
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from relayforge.application.release_profile import ReleaseProfile
from relayforge.entrypoints.api import ApiConfigError, ApiSettings
from relayforge.infrastructure.db.activation_api_store import ActivationApiStore
from relayforge.infrastructure.db.mutations import Caller, StoreError
from relayforge.infrastructure.db.run_store import RunError, RunStore


def test_unknown_release_profile_refuses_api_startup() -> None:
    with pytest.raises(ApiConfigError, match="RELAYFORGE_RELEASE_PROFILE"):
        ApiSettings.from_env({"RELAYFORGE_API_DSN": "fixture", "RELAYFORGE_RELEASE_PROFILE": "invalid"})


def test_l1_stops_live_admission_and_activation_without_storage() -> None:
    settings = ApiSettings.from_env({
        "RELAYFORGE_API_DSN": "fixture", "RELAYFORGE_RELEASE_PROFILE": "l1-shadow",
    })
    assert settings.release_profile is ReleaseProfile.L1_SHADOW
    connect = MagicMock()
    runs = RunStore(connect, release_profile=settings.release_profile)
    activations = ActivationApiStore(connect, release_profile=settings.release_profile)
    caller = Caller(uuid4(), uuid4(), "test-l1")
    with pytest.raises(RunError) as admission:
        runs.admit_run(caller, str(uuid4()), {"mode": "live"})
    with pytest.raises(StoreError) as publication:
        activations.publish(caller, str(uuid4()), {})
    assert admission.value.code == publication.value.code == "MODE_FORBIDS_WRITE"
    connect.assert_not_called()
