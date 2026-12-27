"""Who is asking: the principal every IAM decision is made for (spec 0014 §4.4)."""

from dataclasses import dataclass, field
from typing import Optional

from sqlalchemy.orm import Session

from shared.admin import is_effective_admin
from shared.models import User


@dataclass(frozen=True)
class Principal:
    subject_type: str  # "user" | "service_principal"
    subject_id: str
    active: bool
    bootstrap: bool = False
    # "session" (JWT), "api_key" or "cli": recorded when bootstrap is audited.
    credential: str = "session"
    user: Optional[User] = field(default=None, compare=False, repr=False)
    # The scope of the API key that made the request (spec 0028); None narrows nothing.
    key_scope: Optional[str] = None


def is_bootstrap_admin(user, settings=None) -> bool:
    """
    The bootstrap rule itself (`users.is_admin` or ADMIN_USER_IDS), for the guards
    that still decide by it outside this module: `api.admin_routes.require_admin`,
    which only the 0009 engine routes use (0014 §2). Keeping it here means no API
    module reads the admin flag on its own (CA2). The caller has already refused
    an inactive user (`get_current_active_user`).
    """
    return is_effective_admin(user, settings)


def principal_for_user(user: Optional[User], credential: str = "session",
                       key_scope: Optional[str] = None) -> Optional[Principal]:
    """The principal of an authenticated user (the key's owner for an API key)."""
    if user is None or getattr(user, "id", None) is None:
        return None
    active = getattr(user, "is_active", False) is True
    return Principal(
        subject_type="user",
        subject_id=str(user.id),
        active=active,
        # Bootstrap only for an active user: deactivating an admin disables it.
        bootstrap=active and is_effective_admin(user),
        credential=credential,
        user=user,
        key_scope=key_scope,
    )


def principal_for_service(db: Session, service_principal_id: Optional[str]) -> Optional[Principal]:
    """A 0009 service principal; never bootstrap, never a data owner."""
    from shared.access.models import ServicePrincipal

    if not service_principal_id:
        return None
    row = db.get(ServicePrincipal, str(service_principal_id))
    if row is None:
        return None
    return Principal("service_principal", row.id, active=row.active is True, credential="cli")


def as_principal(principal) -> Optional[Principal]:
    if principal is None or isinstance(principal, Principal):
        return principal
    return principal_for_user(principal)
