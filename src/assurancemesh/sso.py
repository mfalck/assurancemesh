"""
Single sign-on for people, with the identity provider RiskMesh and ContractMesh use: CoreMesh's `coremesh.sso`,
with AssuranceMesh's names. A person is the same `issuer|subject` in all three.

AssuranceMesh has no user register: the role comes from the person's claims at each sign-in, through a map from
claim values (e.g. a group or an app role) to AssuranceMesh's roles. Someone the map gives no role is refused, unless
a default role is configured. A sign-in gives a session token (ams_...) that lasts a few hours, so someone closed at
the identity provider loses access when it runs out. Each sign-in is in the audit log with the caller's address.

Settings come from the environment:
  ASSURANCEMESH_OIDC_ISSUER          the provider, e.g. https://login.microsoftonline.com/<tenant>/v2.0
  ASSURANCEMESH_OIDC_CLIENT_ID       AssuranceMesh's client id there
  ASSURANCEMESH_OIDC_CLIENT_SECRET   its secret, if the provider gives one
  ASSURANCEMESH_OIDC_REDIRECT_URI    .../api/v1/auth/oidc/callback, registered at the provider
  ASSURANCEMESH_OIDC_ROLE_CLAIM      the claim with groups or roles (default: roles)
  ASSURANCEMESH_OIDC_ROLE_MAP        claim value=role, comma-separated, e.g. AssuranceMesh.Editors=editor
  ASSURANCEMESH_OIDC_DEFAULT_ROLE    the role of someone the map does not name (default: none, refused)
  ASSURANCEMESH_OIDC_SESSION_HOURS   how long a session lasts (default 8, at most 24)
"""

from typing import Mapping, Optional

from coremesh import sso
from coremesh.authorization import Roles
from coremesh.sso import SsoSettings

NAMING = sso.Naming(app="AssuranceMesh", env_prefix="ASSURANCEMESH_OIDC_", token_prefix="ams_",
                    cookie_name="assurancemesh_login")
SESSION_TOKEN = NAMING.token_prefix

__all__ = ["NAMING", "SESSION_TOKEN", "SsoSettings", "from_environment"]


def from_environment(env: Mapping[str, str], roles: Roles) -> Optional[SsoSettings]:
    """The settings, or None when no issuer is set. A setting that cannot be used is refused, with why."""
    return sso.from_environment(env, roles, NAMING)
