"""Who may run provisioning, and for which issuers (SEC-02, SEC-06).

Three independent gates: the command line profile must equal RELAYFORGE_PROVISIONING_PROFILE (set by the
operator of the deployment, not derivable from the request), RELAYFORGE_ENV must be set to a named
non-production environment (an unset or unknown value refuses), and the issuer must be in an explicit
allowlist. Nothing here has a default that allows.
"""

from collections.abc import Iterable, Mapping

from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.application.provisioning.model import PROFILES

PROFILE_ENV = "RELAYFORGE_PROVISIONING_PROFILE"
ENVIRONMENT_ENV = "RELAYFORGE_ENV"
ISSUERS_ENV = "RELAYFORGE_PROVISIONING_ISSUERS"
ISSUERS_FILE_ENV = "RELAYFORGE_PROVISIONING_ISSUERS_FILE"
_PRODUCTION = frozenset({"production", "prod"})
ALLOWED_ENVIRONMENTS = frozenset({"dev", "ci", "demo"})


def require_profile(profile: str, environ: Mapping[str, str]) -> None:
    if profile not in PROFILES:
        raise ProvisioningRefused("PROFILE_INVALID", f"profile must be one of {list(PROFILES)}")
    environment = environ.get(ENVIRONMENT_ENV, "").strip().lower()
    if environment in _PRODUCTION:
        raise ProvisioningRefused("PRODUCTION_REFUSED", "provisioning never runs in a production environment")
    if environment not in ALLOWED_ENVIRONMENTS:
        raise ProvisioningRefused(
            "ENV_NOT_ALLOWED", f"{ENVIRONMENT_ENV} must be set to one of {sorted(ALLOWED_ENVIRONMENTS)}"
        )
    if environ.get(PROFILE_ENV, "") != profile:
        raise ProvisioningRefused("PROFILE_NOT_ENABLED", f"{PROFILE_ENV} must equal the requested profile")


def parse_allowlist(*sources: str) -> frozenset[str]:
    """Comma or newline separated exact issuer strings. Lines starting with # are comments."""
    items: set[str] = set()
    for source in sources:
        for line in source.splitlines():
            if line.strip().startswith("#"):
                continue
            items.update(part.strip() for part in line.split(",") if part.strip())
    return frozenset(items)


def require_issuer(issuer: str, allowed: Iterable[str]) -> None:
    allowlist = frozenset(allowed)
    if not allowlist:
        raise ProvisioningRefused("ISSUER_ALLOWLIST_EMPTY", f"set {ISSUERS_ENV} or {ISSUERS_FILE_ENV}")
    if issuer not in allowlist:
        raise ProvisioningRefused("ISSUER_NOT_ALLOWED", "the issuer is not in the allowlist")


CI_FIXTURE_WORKSPACE = "ci-workspace"
CI_FIXTURE_ISSUER = "http://localhost:8080/dex"


def require_ci_fixture(profile: str, workspace: str, issuer: str, environ: Mapping[str, str]) -> None:
    """Only the exact disposable CI deployment can provision fixture resources."""
    require_profile(profile, environ)
    if profile != "ci" or environ.get(ENVIRONMENT_ENV) != "ci":
        raise ProvisioningRefused("CI_ENV_REQUIRED", "fixture registration requires the exact CI environment")
    if workspace != CI_FIXTURE_WORKSPACE or issuer != CI_FIXTURE_ISSUER:
        raise ProvisioningRefused(
            "CI_SCOPE_REQUIRED", "fixture registration requires the synthetic workspace and issuer"
        )
