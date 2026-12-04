"""Role grant sets and the three provisioning gates (SEC-06, SEC-11, SEC-27)."""
import pytest

from relayforge.application.provisioning import guard
from relayforge.application.provisioning import settlement_workflow as flow
from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.application.provisioning.roles import (
    FORBIDDEN_PERMISSIONS,
    ROLE_GRANTS,
    SEPARATED_ROLES,
    grants_for,
)
from relayforge.entrypoints.provisioning import run


@pytest.mark.parametrize("role", sorted(ROLE_GRANTS))
def test_grants_are_explicit_and_least_privilege(role: str) -> None:
    perms = {g.permission for g in grants_for(role)}
    assert perms and "identity:read" in perms
    assert not any("*" in p for p in perms)
    assert not perms & FORBIDDEN_PERMISSIONS
    assert all(g.resource_type == g.permission.split(":")[0] for g in grants_for(role))


def test_maker_cannot_decide_and_checker_cannot_create_runs() -> None:
    maker = {g.permission for g in grants_for("operator")}
    checker = {g.permission for g in grants_for("reviewer")}
    assert "run:create" in maker and "approval:decide" not in maker
    assert "approval:decide" in checker and not checker & {"run:create", "run:steer", "run:cancel"}
    assert SEPARATED_ROLES["operator"] == {"reviewer"} and SEPARATED_ROLES["reviewer"] == {"operator"}


def test_operator_can_list_evaluations_but_not_start_them() -> None:
    """api_060, api_063 and api_064 need eval:read (contracts/openapi.json). Starting a run (eval:run) is not granted."""
    perms = {g.permission for g in grants_for("operator")}
    assert "eval:read" in perms and "eval:run" not in perms


def test_unknown_or_admin_role_is_refused() -> None:
    for role in (
        "admin", "platform-admin", "ci-publisher", "ci-capability-writer",
        "ci-evaluator", "ci-activator", "*", "",
    ):
        with pytest.raises(ProvisioningRefused) as err:
            grants_for(role)
        assert err.value.code == "ROLE_UNKNOWN"


def _code(profile: str, environ: dict[str, str]) -> str | None:
    try:
        guard.require_profile(profile, environ)
    except ProvisioningRefused as refused:
        return refused.code
    return None


def test_profile_must_match_the_environment_setting() -> None:
    ok = {guard.ENVIRONMENT_ENV: "ci"}
    assert _code("ci", {guard.PROFILE_ENV: "ci", **ok}) is None
    assert _code("ci", ok) == "PROFILE_NOT_ENABLED"
    assert _code("ci", {guard.PROFILE_ENV: "demo", **ok}) == "PROFILE_NOT_ENABLED"
    assert _code("staging", {guard.PROFILE_ENV: "staging", **ok}) == "PROFILE_INVALID"


@pytest.mark.parametrize("environment", [None, "", "staging", "live", "test"])
def test_an_unset_or_unknown_environment_is_refused(environment: str | None) -> None:
    """B2-05: the refusal fails closed."""
    settings = {guard.PROFILE_ENV: "ci"} | ({} if environment is None else {guard.ENVIRONMENT_ENV: environment})
    assert _code("ci", settings) == "ENV_NOT_ALLOWED"


@pytest.mark.parametrize("value", ["production", "Production", " PROD "])
def test_production_is_refused_even_with_a_matching_profile(value: str) -> None:
    assert _code("ci", {guard.PROFILE_ENV: "ci", guard.ENVIRONMENT_ENV: value}) == "PRODUCTION_REFUSED"


def test_allowlist_parsing_and_matching() -> None:
    allowed = guard.parse_allowlist("http://a.test/dex, http://b.test/dex", "# note\nhttp://c.test/dex\n")
    assert allowed == {"http://a.test/dex", "http://b.test/dex", "http://c.test/dex"}
    guard.require_issuer("http://a.test/dex", allowed)
    for bad in ("http://a.test/dex/", "http://A.test/dex", "http://evil.test/dex"):
        with pytest.raises(ProvisioningRefused) as err:
            guard.require_issuer(bad, allowed)
        assert err.value.code == "ISSUER_NOT_ALLOWED"
    with pytest.raises(ProvisioningRefused) as err:
        guard.require_issuer("http://a.test/dex", frozenset())
    assert err.value.code == "ISSUER_ALLOWLIST_EMPTY"


def test_gemini_advisory_has_an_explicit_bounded_profile_and_deterministic_fallback() -> None:
    versions = dict(prompt="prompt", profile="profile", policy="policy", privacy="privacy")
    ordinary = flow.contract_draft(["read"], **versions)
    advisory = flow.contract_draft(["read"], **versions, gemini=True)
    assert ordinary["step_graph"]["deterministic"]["explain"] is False
    assert advisory["step_graph"]["deterministic"]["explain"] is True
    assert advisory["default_mode"] == "shadow"
    assert advisory["budgets"]["MODEL_CALLS"] == 1
    assert advisory["budgets"]["TOKENS"] == 4096
    profile = flow.model_profile_body(gemini=True)
    assert profile["provider"] == "google" and profile["model_id"] == flow.GEMINI_MODEL_ID
    assert profile["max_output_tokens"] == 512 and profile["name"] != flow.model_profile_body()["name"]


def test_gemini_preparation_refuses_admission_and_non_l1_before_connecting() -> None:
    argv = [
        "ensure-demo-workspace", "--profile", "ci", "--workspace", guard.CI_FIXTURE_WORKSPACE,
        "--issuer", guard.CI_FIXTURE_ISSUER, "--operator-subject", "maker", "--operator-email", "m@example.test",
        "--reviewer-subject", "checker", "--reviewer-email", "c@example.test", "--prepare-gemini-shadow",
    ]
    env = {guard.PROFILE_ENV: "ci", guard.ENVIRONMENT_ENV: "ci"}
    with pytest.raises(ProvisioningRefused) as err:
        run(argv, env)
    assert err.value.code == "GEMINI_PREPARATION_ONLY"
    with pytest.raises(ProvisioningRefused) as err:
        run([*argv, "--start-shadow-run"], {**env, "RELAYFORGE_RELEASE_PROFILE": "l1-shadow"})
    assert err.value.code == "GEMINI_PREPARATION_ONLY"
    with pytest.raises(ProvisioningRefused) as err:
        run(argv, {**env, "RELAYFORGE_RELEASE_PROFILE": "l1-shadow"})
    assert err.value.code == "DSN_MISSING"
