from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from uuid import UUID

from api.deps import owned_project_or_404
from api.iam_deps import Scope, authenticated, authorized, require, visible
from api.iam_deps.key_scope import request_key_scope
from shared.database import get_db
from shared.i18n import api_error
from shared.models import User, APIKey, Project
from shared.projects import InvalidNameError, get_or_create_project
from shared import api_key_scope, service_tiers
from shared.api_key_schemas import APIKeyCreate, APIKeyInfo, APIKeyProjectUpdate, APIKeyResponse, CurrentAPIKey
from shared.iam.decide import principal_for_user
from shared.schemas import ProjectRef
from shared.auth import (
    generate_api_key,
    hash_api_key,
    get_current_active_user,
)

router = APIRouter()


def _project_ref(project: Optional[Project]) -> Optional[ProjectRef]:
    return ProjectRef(id=project.id, name=project.name) if project is not None else None


def _bound_project(db: Session, key: APIKey, projects: Optional[Dict[str, Project]] = None) -> Optional[Project]:
    """The key's project if the binding is valid (exists, same owner); else None."""
    if not key.project_id:
        return None
    project = projects.get(key.project_id) if projects is not None else db.get(Project, key.project_id)
    if project is None or project.user_id != key.user_id:
        return None
    return project


def _checked_default_tier(db: Session, user: User, value, scope: Optional[str] = None) -> Optional[str]:
    """
    A `default_service_tier` to store (spec 0025 §4.1): null, standard, priority or
    flex (422 SERVICE_TIER_INVALID otherwise). Storing priority needs the owner's
    engines.service_tier.priority (403 SERVICE_TIER_NOT_ALLOWED), whatever
    ENGINE_SERVICE_TIERS_ENABLED says: the key must not carry a tier its owner could
    not ask for once tiers are on. Every use checks the permission again.
    `scope` is the key's: no scope holds that permission, so not even an
    administrator stores priority in a scoped key (spec 0028).
    """
    try:
        tier = service_tiers.validate_stored(value)
    except service_tiers.ServiceTierError as exc:
        raise api_error(exc.status_code, exc.code) from None
    if tier == service_tiers.PRIORITY and not service_tiers.can_request_priority(
            db, user if scope is None else principal_for_user(user, credential="api_key", key_scope=scope)):
        raise api_error(403, service_tiers.NOT_ALLOWED)
    return tier


def _key_info(key: APIKey, project: Optional[Project], scope: Optional[str]) -> APIKeyInfo:
    return APIKeyInfo(
        id=UUID(key.id),
        name=key.name,
        last_used_at=key.last_used_at,
        expires_at=key.expires_at,
        is_active=key.is_active,
        created_at=key.created_at,
        project=_project_ref(project),
        default_service_tier=key.default_service_tier,
        scope=scope,
    )


# The bare collection path is served as well: redirect_slashes would answer 307 with a
# Location that drops the proxy root_path. Hidden, so the OpenAPI keeps one operation.
@router.post("", summary="Criar API key", response_model=APIKeyResponse, status_code=status.HTTP_201_CREATED,
             include_in_schema=False)
@router.post("/", summary="Criar API key", response_model=APIKeyResponse, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    key_data: APIKeyCreate,
    current_user: User = Depends(require("api_keys.manage")),
    db: Session = Depends(get_db)
):
    """
    Create a new API key for the authenticated user

    ## Request Body:
    ```json
    {
      "name": "Production Server",
      "expires_in_days": 30,  // optional, null = never expires
      "project": "Transcrições automáticas",  // optional: name (get-or-add) or "project_id"
      "default_service_tier": "flex",  // optional: standard | priority | flex (what service_tier=auto means)
      "scope": "transcription"  // optional: a key that only creates and reads transcriptions
    }
    ```

    Uploads made with a key bound to a project, that do not name a project,
    go to that project. A request that also sends a JWT is a JWT request and
    does not use the binding.

    ## Returns:
    ```json
    {
      "id": "uuid",
      "name": "Production Server",
      "api_key": "doc2md_sk_...",  // ONLY SHOWN ONCE!
      "expires_at": "2025-11-01T00:00:00",
      "created_at": "2025-10-02T00:00:00"
    }
    ```

    ## Scope:
    Without `scope` the key can do everything you can. With `scope=transcription` it only
    calls `POST /transcribe`, `POST /transcribe/url`, `GET /jobs`, `GET /jobs/{job_id}` (and `/result`,
    `/transcript/partial`), `GET /tags` and `GET /api-keys/current`, and reads every
    transcription of the account, nothing else (403 `API_KEY_SCOPE_DENIED`). Audio sent through
    `POST /upload` or `POST /convert` before 1.25.0 may answer 404. It uses only
    projects and folders that exist, and its requests are limited (429, `Retry-After`).
    The scope cannot be changed later.

    ## Important:
    - The `api_key` is shown ONLY ONCE during creation
    - Save it immediately - you won't be able to see it again
    - Use it in requests with header: `X-API-Key: doc2md_sk_...`

    ## Errors:
    - 401: Not authenticated
    - 403 `SERVICE_TIER_NOT_ALLOWED`: `default_service_tier=priority` without the
      `engines.service_tier.priority` permission, or in a key with a scope
    - 422 `SERVICE_TIER_INVALID`: `default_service_tier` is not standard, priority or flex
    - 422: `scope` is not `transcription`, or came as `scopes` or in another case
    - 503 `DATABASE_UNAVAILABLE`: scopes are not available on this server yet
    """
    # Checked before anything is written (the project get-or-add below commits)
    default_service_tier = _checked_default_tier(db, current_user, key_data.default_service_tier, key_data.scope)
    if key_data.scope is not None and not api_key_scope.available(db):
        raise api_error(503, "DATABASE_UNAVAILABLE")
    # Bound project, resolved before anything else is written (get-or-add commits)
    project = None
    project_name = (key_data.project or "").strip() or None
    project_id = (key_data.project_id or "").strip() or None
    if project_name and project_id:
        raise api_error(422, "LOCATION_PROJECT_AND_ID")
    if project_id:
        project = owned_project_or_404(db, project_id, current_user)
    elif project_name:
        try:
            project, _created = get_or_create_project(db, current_user.id, project_name, origin="api_key_create")
        except InvalidNameError as e:
            raise HTTPException(status_code=422, detail={"code": e.code, "message": str(e)})

    # Generate API key
    plain_key = generate_api_key()
    key_hash = hash_api_key(plain_key)
    if key_data.scope is not None:
        key_hash = api_key_scope.scoped_hash(key_hash)

    # Calculate expiration
    expires_at = None
    if key_data.expires_in_days:
        expires_at = datetime.utcnow() + timedelta(days=key_data.expires_in_days)

    # Create API key record
    new_key = APIKey(
        user_id=current_user.id,
        key_hash=key_hash,
        name=key_data.name,
        expires_at=expires_at,
        is_active=True,
        project_id=project.id if project is not None else None,
        default_service_tier=default_service_tier,
    )

    db.add(new_key)
    if key_data.scope is not None:
        api_key_scope.write(db, new_key, key_data.scope)
    db.commit()
    db.refresh(new_key)

    # Return response with plain key (only time it's visible)
    return APIKeyResponse(
        id=UUID(new_key.id),
        name=new_key.name,
        api_key=plain_key,  # Plain key - only shown once!
        expires_at=new_key.expires_at,
        created_at=new_key.created_at,
        project=_project_ref(_bound_project(db, new_key)),
        default_service_tier=new_key.default_service_tier,
        scope=key_data.scope,
    )


@router.get("", summary="Listar API keys", response_model=List[APIKeyInfo], include_in_schema=False)
@router.get("/", summary="Listar API keys", response_model=List[APIKeyInfo])
async def list_api_keys(
    scope: Scope = Depends(visible(APIKey, "api_keys.read")),
    db: Session = Depends(get_db)
):
    """
    List all API keys for the authenticated user

    ## Returns:
    Array of API key info (without the actual key):
    ```json
    [
      {
        "id": "uuid",
        "name": "Production Server",
        "last_used_at": "2025-10-02T12:00:00",
        "expires_at": "2025-11-01T00:00:00",
        "is_active": true,
        "created_at": "2025-10-02T00:00:00"
      }
    ]
    ```

    ## Note:
    The actual API key is NOT returned (for security).
    It's only shown once during creation.

    ## Errors:
    - 401: Not authenticated
    """
    keys = db.query(APIKey).filter(scope.predicate).all()
    projects = {p.id: p for p in db.query(Project).filter(scope.of(Project))}

    scopes = api_key_scope.scopes_of(db, keys)

    return [_key_info(key, _bound_project(db, key, projects), scopes.get(key.id)) for key in keys]


@router.get("/current", summary="A API key deste pedido", response_model=CurrentAPIKey, responses={
    400: {"description": "`API_KEY_REQUIRED`: the request used a login session, not an API key"},
    403: {"description": "`API_KEY_SCOPE_DENIED`: this server does not know the scope of the key"},
    429: {"description": "`REQUEST_RATE_LIMITED`: the key has a scope and is past its limit; see `Retry-After`"},
})
def current_api_key(
    request: Request,
    _user: User = Depends(authenticated()),
    db: Session = Depends(get_db),
):
    """
    The API key that made this request: its scope, its project and when it expires.
    The key itself is not returned.

    ## Errors:
    - 401: Not authenticated
    """
    key = request.state.api_key
    if key is None:
        raise api_error(400, "API_KEY_REQUIRED")
    return CurrentAPIKey(id=UUID(key.id), name=key.name, scope=request_key_scope(request),
                         project=_project_ref(_bound_project(db, key)), expires_at=key.expires_at)


@router.patch("/{key_id}", summary="Vincular API key a um projeto ou mudar seu nível de serviço",
              response_model=APIKeyInfo)
async def update_api_key_project(
    key_id: UUID,
    body: APIKeyProjectUpdate,
    key: APIKey = Depends(authorized(APIKey, "api_keys.manage")),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """
    Bind the key to a project, or unbind it (`{"project_id": null}`), and/or set
    its default service tier (`{"default_service_tier": "flex"}`; null clears it).
    A field left out is not changed; send at least one.

    Uploads made with this key that name no project go to the bound project.
    A key without a project must send `project` on every upload (422 otherwise).
    Re-binding changes where new uploads go; a file already processed in another
    project is processed again in the new one.

    `default_service_tier` is what `service_tier=auto` (or no `service_tier`) means
    for requests made with this key: `standard`, `priority` or `flex`.

    ## Errors:
    - 403 `SERVICE_TIER_NOT_ALLOWED`: `priority` without the
      `engines.service_tier.priority` permission, or in a key with a scope
    - 404: API key or project not found (or not yours)
    - 422 `SERVICE_TIER_INVALID`: not standard, priority or flex
    - 422: `scope` was sent (it cannot be changed)
    """
    changes = body.model_fields_set
    scope = api_key_scope.scopes_of(db, [key]).get(key.id)
    if "default_service_tier" in changes:
        # The permission is the key owner's: the requests made with it run as the owner
        key.default_service_tier = _checked_default_tier(db, db.get(User, key.user_id), body.default_service_tier, scope)
    if "project_id" in changes:
        project_id = (body.project_id or "").strip() or None
        project = owned_project_or_404(db, project_id, current_user) if project_id else None
        key.project_id = project.id if project is not None else None
    else:
        project = _bound_project(db, key)
    db.commit()
    db.refresh(key)
    return _key_info(key, project, scope)


@router.delete("/{key_id}", summary="Revogar API key", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(
    key_id: UUID,
    key: APIKey = Depends(authorized(APIKey, "api_keys.manage")),
    db: Session = Depends(get_db)
):
    """
    Revoke (delete) an API key

    ## Path Parameters:
    - `key_id`: UUID of the API key to revoke

    ## Returns:
    204 No Content on success

    ## Errors:
    - 401: Not authenticated
    - 404: API key not found or doesn't belong to user
    """
    db.delete(key)
    db.commit()

    return None
