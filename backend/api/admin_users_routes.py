"""
User management view for platform administrators: every user, what each one uses,
its remote engine spend and which API keys each one holds.

The reads declare `platform.users.read`, held by `platform_admin` (and so by the
bootstrap admin and the root user) and by no other managed role. The only write,
PUT /admin/users/{user_id}/remote-spend (the user's monthly remote spend limit),
declares `platform.users.update` and a login session, and is audited. The queries
live in `shared.admin_users` and `shared.engines.user_limits`.
"""

import logging
from decimal import Decimal
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.admin_errors import refusal
from api.iam_deps import is_login_session, request_principal, require
from shared import admin_users
from shared.database import get_db
from shared.engines import user_limits
from shared.iam import bindings as iam_bindings
from shared.models import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["Admin - Users"])


class AdminUserSummary(BaseModel):
    id: str
    username: str
    email: str
    is_active: bool
    is_admin: bool
    is_root: bool
    created_at: Optional[str] = None
    api_keys_active: int
    projects_total: int
    jobs_total: int
    jobs_by_status: Dict[str, int]
    bytes_uploaded: int
    pages_total: int
    last_job_at: Optional[str] = None
    last_api_key_used_at: Optional[str] = None
    # Remote engine spend (settled + reserved) in the current budget period
    remote_spend_usd: float = 0
    # The user's override of the routes' per-user limit; None: each route's limit applies
    remote_spend_limit_usd: Optional[float] = None


class AdminUserList(BaseModel):
    total: int
    orphan_jobs: int
    items: List[AdminUserSummary]


class AdminUserApiKey(BaseModel):
    id: str
    name: Optional[str] = None
    is_active: bool
    created_at: Optional[str] = None
    last_used_at: Optional[str] = None
    expires_at: Optional[str] = None
    expired: bool
    project_id: Optional[str] = None


class AdminUserProject(BaseModel):
    id: str
    name: str
    archived: bool
    created_at: Optional[str] = None
    folder_count: int
    jobs_total: int


class AdminUserRecentUsage(BaseModel):
    jobs: int
    bytes: int
    pages: int


class AdminUserUsage(BaseModel):
    by_source_type: Dict[str, int]
    last_30_days: AdminUserRecentUsage


class RemoteSpendFeature(BaseModel):
    feature: str
    route_limit_usd: Optional[float] = None
    limit_usd: Optional[float] = None
    limit_source: Literal["user", "route", "none"]
    remaining_usd: Optional[float] = Field(
        None, description="Quanto ainda cabe no limite: `limit_usd` − `committed_usd`; com os níveis de serviço "
                          "ligados, `limit_usd` − `committed_weighted_usd`, o total que o dispatcher compara.")


class RemoteSpend(BaseModel):
    """
    Remote (paid) engine spend of one user in the current budget period and the limit
    of each route with a remote engine. `override_usd` replaces every route's
    `user_period_limit_usd` for this user when set (0: never remote).
    """
    user_id: str
    override_usd: Optional[float] = None
    period_start: str
    period_end: str
    settled_usd: float
    reserved_usd: float
    committed_usd: float
    # committed_usd with each attempt weighted by its service tier's cap_weight (spec
    # 0025 CA11): what the dispatcher compares with the limit while tiers are on
    committed_weighted_usd: float = Field(
        description="`committed_usd` com cada execução multiplicada pelo `cap_weight` do seu nível de serviço "
                    "(`priority` pesa 2 por padrão). Com os níveis de serviço ligados, é este valor que o "
                    "dispatcher compara com o teto; os demais campos continuam em dólares.")
    features: List[RemoteSpendFeature]


class RemoteSpendUpdate(BaseModel):
    # Required, null included: a body without the field must not clear an override silently.
    remote_spend_limit_usd: Optional[Decimal] = Field(
        ..., max_digits=12, decimal_places=6,
        description="Teto mensal de gasto remoto do usuário em USD, em todas as funcionalidades. "
                    "Obrigatório: null volta ao `user_period_limit_usd` de cada rota; 0: o usuário nunca roda remoto.",
    )


class AdminUserDetail(AdminUserSummary):
    remote_spend: RemoteSpend
    api_keys: List[AdminUserApiKey]
    projects: List[AdminUserProject]
    usage: AdminUserUsage
    iam_bindings: List[Dict[str, Any]]


@router.get("/users", summary="Listar usuários com uso", response_model=AdminUserList)
def list_users(
    q: Optional[str] = Query(None, max_length=255, description="Filtra por e-mail ou username (contém, sem caixa)"),
    sort: Literal["created_at", "last_job_at", "jobs_total", "bytes_uploaded"] = Query("last_job_at"),
    order: Literal["asc", "desc"] = Query("desc"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    admin_user=Depends(require("platform.users.read")),
    db: Session = Depends(get_db),
):
    """
    Todos os usuários (ativos e inativos) com um resumo de uso: jobs por status, bytes enviados, páginas,
    último job, chaves utilizáveis, projetos e último uso de chave. O uso conta só jobs de nível superior.
    Usuários sem o campo de ordenação vão para o fim. `orphan_jobs` conta jobs cujo dono foi apagado.
    """
    return admin_users.list_users(db, q=q, sort=sort, descending=order == "desc", limit=limit, offset=offset)


@router.get("/users/{user_id}", summary="Detalhar usuário", response_model=AdminUserDetail)
def get_user(
    user_id: str,
    request: Request,
    admin_user=Depends(require("platform.users.read")),
    db: Session = Depends(get_db),
):
    """
    O resumo do usuário mais as API keys (metadados, nunca o segredo nem o hash), os projetos com pastas e
    jobs, o uso por tipo de fonte e nos últimos 30 dias, e os bindings de IAM ativos dele. Bindings de engines
    aparecem só para quem os veria em `GET /admin/iam/bindings` (autoridade de engines e sessão de login).
    """
    # Same rule as GET /admin/iam/bindings: engines rows need engines authority and a login session.
    principal = request_principal(request, admin_user)
    viewer = principal.subject_id if (
        is_login_session(request) and iam_bindings.engines_authority(db, principal)
    ) else None
    detail = admin_users.get_user(db, user_id, engines_viewer=viewer)
    if detail is None:
        raise refusal(404, "USER_NOT_FOUND", params={"user_id": user_id})
    return detail


@router.get("/users/{user_id}/remote-spend", summary="Gasto remoto do usuário no período", response_model=RemoteSpend)
def get_user_remote_spend(
    user_id: str,
    admin_user=Depends(require("platform.users.read")),
    db: Session = Depends(get_db),
):
    """
    Gasto do usuário em engines remotas (pagas) no período de orçamento atual: liquidado (`settled_usd`),
    reservado em andamento (`reserved_usd`) e a soma (`committed_usd`), que é o valor que o dispatcher compara
    com o teto (com os níveis de serviço ligados, compara `committed_weighted_usd`, a mesma soma ponderada pelo
    `cap_weight` de cada nível). `features` lista cada rota ativa com engine remota: o teto da rota, o teto efetivo para este
    usuário (o `override_usd` quando definido, senão o da rota) e quanto ainda cabe. O período é o da engine
    remota (dia de corte e fuso dela; com corte no dia 1, o mês do calendário).
    """
    user = db.get(User, user_id)
    if user is None:
        raise refusal(404, "USER_NOT_FOUND", params={"user_id": user_id})
    return user_limits.view(db, user)


@router.put("/users/{user_id}/remote-spend", summary="Definir teto mensal de gasto remoto do usuário",
            response_model=RemoteSpend)
def put_user_remote_spend(
    user_id: str,
    body: RemoteSpendUpdate,
    request: Request,
    admin_user=Depends(require("platform.users.update", session=True)),
    db: Session = Depends(get_db),
):
    """
    Substitui, para este usuário e em todas as funcionalidades, o `user_period_limit_usd` das rotas.
    `null` volta ao teto de cada rota; `0` impede o usuário de rodar em engines remotas (o item roda local
    ou espera/falha conforme `on_no_engine`). Não concede uso remoto: `remote_allowed_for` e
    `engines.remote.use` continuam decidindo quem pode ir para a nuvem, e o teto vale também para admins.
    Exige sessão de login (JWT) e fica na auditoria (`user.set_remote_spend_limit`).
    """
    user = db.get(User, user_id)
    if user is None:
        raise refusal(404, "USER_NOT_FOUND", params={"user_id": user_id})
    try:
        user_limits.set_override(db, user, body.remote_spend_limit_usd, actor_user_id=str(admin_user.id),
                                 auth_method="jwt", ip=request.client.host if request.client else None)
    except ValueError as e:
        db.rollback()
        raise refusal(422, "INVALID_REMOTE_SPEND_LIMIT", e)
    db.commit()
    logger.warning(f"[ADMIN] {admin_user.id} set the remote spend limit of user {user.id} "
                   f"to {body.remote_spend_limit_usd}")
    db.refresh(user)
    return user_limits.view(db, user)
