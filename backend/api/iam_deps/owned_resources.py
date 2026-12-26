"""Declarations over the caller's own data: `authorized`, `visible`, `owned_page`."""

import inspect
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy import and_
from sqlalchemy.orm import Session

from api import deps
from api.admin_errors import refusal
from api.iam_deps.declaration import (
    Declaration,
    _declare,
    _mode,
    _shadow,
    declaration_of,
    request_decider,
    request_principal,
)
from api.iam_deps.key_scope import caller, readable_job, readable_jobs_clause, request_key_scope
from shared.database import get_db
from shared.datalake.errors import datalake_not_found_detail
from shared.iam import catalog, ownership
from shared.iam.decide import Decider, Decision, JobRef
from shared.models import APIKey, DatalakeConnection, Folder, Job, Page, Project, User


# ============================================
# authorized(Model, permission)
# ============================================

@dataclass(frozen=True)
class _Loader:
    """How one model is found by its path parameter, and how legacy decided on it."""

    param: str
    family: Tuple[str, ...]
    # The legacy dependency body: the value the route got, or an HTTPException 404.
    legacy: Callable[[Session, str, User], Any]
    # What `decide()` receives as the resource.
    resource: Callable[[Session, str], Any]
    # The 404 the legacy path raises (same detail, same error_code).
    not_found: Callable[[], HTTPException]
    # The path parameter's type, as the legacy route declared it: a malformed id
    # keeps its 422 instead of becoming a 404 (CA12).
    annotation: Any = str


_LOADERS: Dict[type, _Loader] = {
    Job: _Loader(
        param="job_id",
        # `datalake_exports.retry` acts on the job's export row, keyed by the job.
        family=("jobs", "datalake_exports"),
        legacy=lambda db, job_id, user: deps.resolve_owned_job(db, job_id, user),
        # A JobRef, so child jobs (SPLIT/PAGE/MERGE, no row of their own) resolve.
        resource=lambda db, job_id: JobRef(job_id),
        not_found=lambda: HTTPException(status_code=404, detail=deps.job_not_found_detail()),
    ),
    Project: _Loader(
        param="project_id",
        family=("projects",),
        legacy=lambda db, project_id, user: deps.owned_project_or_404(db, project_id, user),
        resource=lambda db, project_id: db.get(Project, str(project_id)) if project_id else None,
        not_found=lambda: deps.LocationError(404, "PROJECT_NOT_FOUND", deps.project_not_found_detail()),
    ),
    Folder: _Loader(
        param="folder_id",
        family=("folders",),
        legacy=lambda db, folder_id, user: deps.owned_folder_or_404(db, folder_id, user),
        resource=lambda db, folder_id: db.get(Folder, str(folder_id)) if folder_id else None,
        not_found=lambda: deps.LocationError(404, "FOLDER_NOT_FOUND", deps.folder_not_found_detail()),
    ),
    APIKey: _Loader(
        param="key_id",
        family=("api_keys",),
        legacy=lambda db, key_id, user: deps.owned_api_key_or_404(db, key_id, user),
        resource=lambda db, key_id: db.get(APIKey, str(key_id)) if key_id else None,
        not_found=lambda: HTTPException(status_code=404, detail=deps.api_key_not_found_detail()),
        annotation=UUID,
    ),
    DatalakeConnection: _Loader(
        param="connection_id",
        family=("datalakes",),
        legacy=lambda db, connection_id, user: _owned_connection_or_404(db, connection_id, user),
        resource=lambda db, connection_id: ownership.row_by_id(db, DatalakeConnection, connection_id),
        not_found=lambda: HTTPException(status_code=404, detail=datalake_not_found_detail()),
    ),
}


def _owned_connection_or_404(db: Session, connection_id: str, user: User) -> DatalakeConnection:
    """The legacy `connection_or_404`: the caller's own connection, else 404."""
    row = ownership.owned_row(db, DatalakeConnection, connection_id, user.id)
    if row is None:
        raise HTTPException(status_code=404, detail=datalake_not_found_detail())
    return row


def _check_data_permission(model: type, permission: str, families: Tuple[str, ...]) -> catalog.Permission:
    perm = catalog.permission(permission)  # KeyError outside the closed catalog
    if perm.level != catalog.OWNER:
        raise ValueError(f"{permission} is not a data permission: use require()")
    if permission.split(".", 1)[0] not in families:
        raise ValueError(f"{permission} does not apply to {model.__name__}")
    return perm


def authorized(model: type, permission: str, *, param: Optional[str] = None,
               not_found: Optional[Callable[[], HTTPException]] = None):
    """
    Loads `model` by its path parameter and decides `permission` on it (§4.4 step 4).

    Drop-in for the legacy dependency: returns what `get_owned_job` /
    `get_owned_project` / `get_owned_folder` (and the inline API key lookup)
    returned, and denies with the same 404 (identical for missing and someone
    else's).

    `not_found` replaces that 404 for a route whose legacy inline check answered
    with its own detail (e.g. `POST /images/{job_id}/cancel`); every mode raises it.
    """
    if model not in _LOADERS:
        raise ValueError(f"authorized() does not know how to load {model.__name__}")
    loader = _LOADERS[model]
    _check_data_permission(model, permission, loader.family)
    name = param or loader.param

    # Plain `def` (threadpool): the ownership lookup is blocking DB/Redis I/O.
    def decided(
        request: Request,
        resource_id: str,
        user: User,
        decider: Decider,
    ):
        db = decider.db
        mode = _mode()

        if mode == "enforce":
            principal = request_principal(request, user)
            decision = decider.decide(principal, permission, loader.resource(db, resource_id))
            if decision.allow:
                return decision.target
            if decision.status == 404:
                raise loader.not_found()
            raise refusal(decision.status, "ACCESS_DENIED")

        if mode == "off":
            return loader.legacy(db, resource_id, user)

        # shadow (§4.11 step 2): legacy runs first and answers; the new decision is
        # evaluated after it and can neither change nor break that answer. This
        # resolves ownership twice per request, a cost of the rollout window only.
        principal = request_principal(request, user)

        def evaluate() -> Decision:
            return decider.decide(principal, permission, loader.resource(db, resource_id))

        try:
            value = loader.legacy(db, resource_id, user)
        except HTTPException:
            _shadow(request, principal, permission, False, evaluate)
            raise
        _shadow(request, principal, permission, True, evaluate)
        return value

    def dependency(
        request: Request,
        resource_id: str,
        user: User = Depends(caller),
        decider: Decider = Depends(request_decider),
    ):
        value = decided(request, resource_id, user, decider)
        # In every mode: the legacy rule answers in `off` and `shadow` (spec 0028).
        if request_key_scope(request) is not None and not (model is Job and readable_job(decider.db, value)):
            raise loader.not_found()
        return value

    # The path parameter keeps its name in the route (`/jobs/{job_id}`), so the
    # signature is rewritten: FastAPI reads `inspect.signature`.
    sig = inspect.signature(dependency)
    params = [
        p.replace(name=name, annotation=loader.annotation) if p.name == "resource_id" else p
        for p in sig.parameters.values()
    ]
    inner = dependency

    def bound(**kwargs):
        kwargs["resource_id"] = kwargs.pop(name)
        if not_found is None:
            return inner(**kwargs)
        try:
            return inner(**kwargs)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise not_found() from None
            raise

    bound.__signature__ = sig.replace(parameters=params)
    return _declare(bound, Declaration("authorized", permission, model), f"authorized[{model.__name__}:{permission}]")


# ============================================
# visible(Model, permission)
# ============================================

@dataclass(frozen=True)
class Scope:
    """
    What a listing may show. `predicate` is literally `Model.user_id == me`, so SQL,
    indexes and plans do not change (CA4); 0016 adds `org_id` and 0017 the sharing
    branches here, without reopening the queries. Only a scoped API key (spec 0028)
    adds a condition: its jobs are the transcriptions.
    """

    predicate: Any
    user: User
    permission: str
    jobs_clause: Any = None  # what a scoped key adds to its view of Job

    def of(self, model: type) -> Any:
        """
        The same principal's view of a related model, for a listing that also
        counts or joins it (`GET /projects` counts jobs, folders and keys, `GET
        /api-keys` names the bound projects). The route still declares one
        `visible(...)`; the related predicate is today the same owner filter,
        `Model.user_id == me`, and is where 0016/0017 widen it per model.
        """
        if model not in _VISIBLE_FAMILIES:
            raise ValueError(f"visible() has no scope for {model.__name__}")
        return _narrowed(model, model.user_id == self.user.id, self.jobs_clause)


_VISIBLE_FAMILIES: Dict[type, Tuple[str, ...]] = {
    Job: ("jobs", "search"),
    Project: ("projects",),
    Folder: ("folders",),
    APIKey: ("api_keys",),
    DatalakeConnection: ("datalakes",),
}


def _narrowed(model: type, owner: Any, jobs_clause: Any) -> Any:
    return owner if jobs_clause is None or model is not Job else and_(owner, jobs_clause)


def visible(model: type, permission: str):
    """A `Scope` for listing `model` under `permission`. No shadow: see the package doc."""
    if model not in _VISIBLE_FAMILIES:
        raise ValueError(f"visible() has no scope for {model.__name__}")
    _check_data_permission(model, permission, _VISIBLE_FAMILIES[model])
    column = model.user_id

    async def dependency(request: Request, user: User = Depends(caller), db: Session = Depends(get_db)) -> Scope:
        clause = readable_jobs_clause(db) if request_key_scope(request) is not None else None
        return Scope(_narrowed(model, column == user.id, clause), user, permission, clause)

    return _declare(dependency, Declaration("visible", permission, model), f"visible[{model.__name__}:{permission}]")


def owned_page(job_dependency: Callable):
    """
    The page `page_number` of the job authorized by `job_dependency` (an
    `authorized(Job, ...)`), or None when MySQL has no such page: page routes keep
    their Redis fallback, as `api.deps.get_owned_page_or_none` did.

    It declares nothing of its own: the route's one declaration is the job
    dependency, so a route that takes both the job and the page passes the *same*
    `authorized(...)` object to each and FastAPI resolves it once.
    """
    if not (declaration_of(job_dependency) and declaration_of(job_dependency).model is Job):
        raise ValueError("owned_page() needs an authorized(Job, ...) dependency")

    def dependency(
        job_id: str,
        page_number: int,
        owned_job: Optional[Job] = Depends(job_dependency),
        db: Session = Depends(get_db),
    ) -> Optional[Page]:
        return (
            db.query(Page)
            .filter(Page.job_id == job_id, Page.page_number == page_number)
            .first()
        )

    dependency.__name__ = dependency.__qualname__ = "owned_page"
    return dependency
