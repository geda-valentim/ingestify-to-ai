"""
User management view for platform administrators: every user, what each one uses,
its remote engine spend and which API keys each one holds.

The reads declare `platform.users.read`, held by `platform_admin` (and so by the
bootstrap admin and the root user) and by no other managed role. The only write,
PUT /admin/users/{user_id}/remote-spend (the user's monthly remote spend limit),
declares `platform.users.update` and a login session, and is audited. The queries
live in `shared.admin_users`, `shared.admin_user_stats` (the per-user statistics
of GET /admin/users/{user_id}/stats) and `shared.engines.user_limits`.
"""

import logging
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from api.admin_errors import refusal
from api.iam_deps import is_login_session, request_principal, require
from shared import admin_user_stats, admin_users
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


# --- GET /admin/users/{user_id}/stats -------------------------------------------------


class StatsDuration(BaseModel):
    n: int = Field(description="Jobs concluídos com as duas datas, base da média e dos percentis.")
    avg_seconds: Optional[float] = None
    p50_seconds: Optional[float] = Field(None, description="Mediana (nearest rank).")
    p90_seconds: Optional[float] = Field(None, description="Percentil 90 (nearest rank).")


class StatsDurations(BaseModel):
    total: StatsDuration = Field(description="Da criação à conclusão (fila incluída).")
    execution: StatsDuration = Field(description="Do início à conclusão; um retry zera o início, então mede a "
                                                 "última tentativa.")


class StatsTotals(BaseModel):
    jobs: int
    by_status: Dict[str, int]
    success_rate: Optional[float] = Field(
        None, description="completed / (completed + failed + cancelled + partial); null sem job encerrado.")
    bytes: int
    bytes_known_jobs: int = Field(description="Jobs com tamanho conhecido (URL e nuvem não têm).")
    pages: int = Field(description="Só PDFs têm páginas.")
    media_seconds: float = Field(description="Duração da mídia das transcrições roteadas (fila de engines).")
    media_seconds_known_jobs: int
    transcription_jobs: int
    live_seconds: float = Field(description="Áudio recebido pelas sessões ao vivo.")
    duration: StatsDurations


class StatsKind(BaseModel):
    kind: Literal["document", "transcription", "image"]
    jobs: int
    by_status: Dict[str, int]
    bytes: int
    pages: int
    media_seconds: float = Field(description="Mídia roteada mais o áudio ao vivo (em `totals` eles vêm separados).")
    duration: StatsDurations


class StatsOperation(BaseModel):
    kind: Literal["document", "transcription", "image"]
    operation: str = Field(description="document: plain | describe_images | ocr_images | describe_ocr_images; "
                                       "transcription: file | live; image: describe | ocr | analyze | full | faces.")
    jobs: int
    completed: int
    failed: int


class StatsProject(BaseModel):
    project_id: Optional[str] = Field(None, description="null: jobs sem projeto.")
    jobs: int


class StatsSeriesPoint(BaseModel):
    bucket: str = Field(description="Dia local (YYYY-MM-DD) ou mês (YYYY-MM).")
    jobs: int
    completed: int
    failed: int
    by_kind: Dict[str, int]
    bytes: int
    pages: int
    remote_usd: float = Field(description="Gasto liquidado das tentativas criadas no balde.")


class StatsRemoteFeature(BaseModel):
    feature: str
    settled_usd: float
    attempts: int = Field(description="Tentativas liquidadas.")


class StatsRemoteEngine(BaseModel):
    engine: str
    adapter_type: str
    settled_usd: float
    attempts: int = Field(description="Tentativas liquidadas.")


class StatsRemote(BaseModel):
    settled_usd: float
    in_flight_usd: float = Field(description="Reservado das tentativas ainda em andamento.")
    attempts: int = Field(description="Tentativas encerradas (liquidadas), como na página Execuções; "
                                      "reservas liberadas, que nunca rodaram, ficam de fora.")
    in_flight: int = Field(description="Tentativas reservadas ou em execução.")
    succeeded: int
    failed: int
    failed_by_code: Dict[str, int] = Field(description="Falhas por `error_code` do ledger.")
    by_feature: List[StatsRemoteFeature]
    by_engine: List[StatsRemoteEngine]
    by_service_tier: Dict[str, float]


class StatsLifetime(BaseModel):
    jobs_total: int = Field(description="Mesmo número que `jobs_total` de GET /admin/users/{user_id}.")
    first_job_at: Optional[str] = None
    last_job_at: Optional[str] = None


class StatsApiKeys(BaseModel):
    used_in_period: int = Field(description="Chaves cujo último uso cai no período: o job não registra a chave.")


class AdminUserStats(BaseModel):
    """
    Agregados de um usuário no período: só jobs de nível superior (MAIN), nunca uma linha por job.
    Gasto, duração de mídia e tentativas vêm do ledger de engines, que só cobre o trabalho roteado.
    """
    model_config = ConfigDict(populate_by_name=True)

    user_id: str
    from_: str = Field(alias="from", description="Primeiro dia local do período (YYYY-MM-DD).")
    to: str = Field(description="Último dia local do período, inclusive.")
    granularity: Literal["day", "month"]
    tz: str
    utc_offset_minutes: int = Field(description="Deslocamento fixo aplicado aos limites e aos baldes.")
    generated_at: str
    lifetime: StatsLifetime
    totals: StatsTotals
    by_kind: List[StatsKind]
    by_operation: List[StatsOperation]
    by_source_type: Dict[str, int]
    by_service_tier: Dict[str, int]
    by_project: List[StatsProject]
    series: List[StatsSeriesPoint]
    remote: StatsRemote
    api_keys: StatsApiKeys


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


@router.get("/users/{user_id}/stats", summary="Estatísticas do usuário no período", response_model=AdminUserStats)
def get_user_stats(
    user_id: str,
    start: Optional[date] = Query(None, alias="from", description="Primeiro dia local (YYYY-MM-DD). "
                                                                   "Padrão: `to` − 29 dias."),
    end: Optional[date] = Query(None, alias="to", description="Último dia local, inclusive. Padrão: hoje em `tz`."),
    granularity: Literal["day", "month"] = Query("day"),
    tz: str = Query(admin_user_stats.DEFAULT_TZ, max_length=64, description="Fuso IANA dos dias e dos baldes."),
    admin_user=Depends(require("platform.users.read")),
    db: Session = Depends(get_db),
):
    """
    Agregados dos jobs de nível superior do usuário criados no período: por tipo de trabalho (conversão de
    documento, transcrição, imagem) e operação, status, origem, nível de serviço e projeto; volume (bytes,
    páginas, duração de mídia); tempos de processamento dos concluídos (média, p50, p90); a série por dia ou
    mês; o gasto em engines no período (por funcionalidade, engine e nível) e quantas chaves foram usadas.
    O período tem no máximo 366 dias; os limites e os baldes usam o deslocamento do fuso no dia `to`.
    Somente leitura; nenhum nome de arquivo, URL ou texto de erro sai daqui. 422 `INVALID_STATS_RANGE`
    para `from` depois de `to`, período longo demais ou fuso desconhecido.
    """
    if db.get(User, user_id) is None:
        raise refusal(404, "USER_NOT_FOUND", params={"user_id": user_id})
    try:
        return admin_user_stats.stats(db, user_id, start=start, end=end, granularity=granularity, tz=tz)
    except admin_user_stats.InvalidStatsRange as e:
        raise refusal(422, "INVALID_STATS_RANGE", e, params={"max_days": admin_user_stats.MAX_DAYS})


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
