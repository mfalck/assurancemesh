"""
Single sign-on for people, with the identity provider RiskMesh and ContractMesh use (OpenID Connect, through
CoreMesh's client), so that a person is the same `issuer|subject` in all three.

AssuranceMesh has no user register: the role comes from the person's claims at each sign-in, through a map
from claim values (e.g. a group or an app role) to AssuranceMesh's roles. Someone the map gives no role is
refused, unless a default role is configured. A sign-in gives a session token (ams_...) that lasts a few hours,
so someone closed at the identity provider loses access when it runs out.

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

import dataclasses
from typing import Any, Dict, Mapping, Optional

from coremesh.authorization import Roles
from coremesh.oidc import OidcConfig

PREFIX = "ASSURANCEMESH_OIDC_"
SESSION_TOKEN = "ams_"


@dataclasses.dataclass(frozen=True)
class SsoSettings:
    oidc: OidcConfig
    role_claim: str = "roles"
    role_map: Mapping[str, str] = dataclasses.field(default_factory=dict)
    default_role: Optional[str] = None
    session_hours: float = 8

    def role_for(self, claims: Mapping[str, Any], roles: Roles) -> Optional[str]:
        """The highest role the person's claim values map to; else the default; None: refused."""
        values = claims.get(self.role_claim)
        if isinstance(values, str):
            values = [values]
        given = [self.role_map[v] for v in values or [] if isinstance(v, str) and v in self.role_map]
        if given:
            return max(given, key=roles.names.index)
        return self.default_role


def from_environment(env: Mapping[str, str], roles: Roles) -> Optional[SsoSettings]:
    """The settings, or None when no issuer is set. A setting that cannot be used is refused, with why."""
    issuer = (env.get(PREFIX + "ISSUER") or "").strip()
    if not issuer:
        return None
    client_id = (env.get(PREFIX + "CLIENT_ID") or "").strip()
    redirect_uri = (env.get(PREFIX + "REDIRECT_URI") or "").strip()
    if not client_id or not redirect_uri:
        raise ValueError(f"{PREFIX}ISSUER is set: set {PREFIX}CLIENT_ID and {PREFIX}REDIRECT_URI as well.")
    role_map: Dict[str, str] = {}
    for part in (env.get(PREFIX + "ROLE_MAP") or "").split(","):
        if not part.strip():
            continue
        value, sep, role = part.rpartition("=")
        if not sep or not value.strip() or role.strip() not in roles.names:
            raise ValueError(f"{PREFIX}ROLE_MAP: {part.strip()!r} is not <claim value>=<{'|'.join(roles.names)}>.")
        role_map[value.strip()] = role.strip()
    default_role = (env.get(PREFIX + "DEFAULT_ROLE") or "").strip() or None
    if default_role is not None and default_role not in roles.names:
        raise ValueError(f"{PREFIX}DEFAULT_ROLE must be one of {', '.join(roles.names)} (got {default_role!r}).")
    try:
        hours = float(env.get(PREFIX + "SESSION_HOURS") or 8)
    except ValueError:
        raise ValueError(f"{PREFIX}SESSION_HOURS must be a number of hours.") from None
    if not 0 < hours <= 24:
        raise ValueError(f"{PREFIX}SESSION_HOURS must be more than 0 and at most 24 (got {hours:g}).")
    secret = env.get(PREFIX + "CLIENT_SECRET") or None
    oidc = OidcConfig(issuer=issuer, client_id=client_id, redirect_uri=redirect_uri, client_secret=secret,
                      cookie_name="assurancemesh_login")
    return SsoSettings(oidc, (env.get(PREFIX + "ROLE_CLAIM") or "roles").strip(), role_map, default_role, hours)
