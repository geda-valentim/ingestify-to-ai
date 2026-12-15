"""
User management view for platform administrators: every user, what each one uses,
its remote engine spend and which API keys each one holds.

The reads declare `platform.users.read`, held by `platform_admin` (and so by the
bootstrap admin and the root user) and by no other managed role. The only write,
PUT /admin/users/{user_id}/remote-spend (the user's monthly remote spend limit),
declares `platform.users.update` and a login session, and is audited.
POST /admin/users/{user_id}/stats/refresh declares `platform.users.read` too: it
changes no user data, only recomputes derived aggregates, and a second request
while one is queued enqueues nothing. The queries live in `shared.admin_users`,
`shared.user_stats_read` (GET /admin/users/{user_id}/stats, from the rollup that
`shared.user_stats_rollup` keeps), `shared.user_stats_refresh` and
`shared.engines.user_limits`.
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
from shared import admin_user_stats, admin_users, user_stats_read, user_stats_refresh
from shared.config import get_settings
from shared.database import get_db
from shared.engines import user_limits
from shared.iam import bindings as iam_bindings
from shared.models import User
from shared.redis_client import get_redis_client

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
    avg_seconds: Optional[float] = Field(None, description="Média exata.")
    p50_seconds: Optional[float] = Field(None, description="Mediana aproximada (nearest rank sobre um histograma "
                                                         "de baldes fixos; exata até 10 s, erro abaixo da "
                                                         "largura do balde acima disso: ≤ 25% entre 10 e 100 s, "
                                                         "≤ 20% acima).")
    p90_seconds: Optional[float] = Field(None, description="Percentil 90 aproximado (mesma precisão da mediana).")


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
    in_flight_usd: float = Field(description="Reservado das tentativas em andamento no momento do cálculo.")
    attempts: int = Field(description="Tentativas encerradas (liquidadas), como na página Execuções; "
                                      "reservas liberadas, que nunca rodaram, ficam de fora.")
    in_flight: int = Field(description="Tentativas reservadas ou em execução no momento do cálculo.")
    succeeded: int
    failed: int
    failed_by_code: Dict[str, int] = Field(description="Falhas por `error_code` do ledger.")
    by_feature: List[StatsRemoteFeature]
    by_engine: List[StatsRemoteEngine]
    by_service_tier: Dict[str, float]


class StatsLifetime(BaseModel):
    jobs_total: int = Field(description="Agregado, atualizado a cada 30 min: o mesmo número que `jobs_total` de "
                                        "GET /admin/users/{user_id} quando o histórico está completo.")
    first_job_at: Optional[str] = None
    last_job_at: Optional[str] = None


class StatsApiKeys(BaseModel):
    used_in_period: int = Field(description="Chaves cujo último uso cai no período: o job não registra a chave.")


class StatsRefreshState(BaseModel):
    """Recálculo forçado dos agregados de um usuário (POST /admin/users/{user_id}/stats/refresh)."""
    state: Literal["idle", "queued", "running", "failed"] = Field(
        description="idle: nenhum pedido em andamento; queued: na fila (ou esperando outra rodada do mesmo usuário "
                    "terminar); running: recalculando; failed: o último pedido falhou (some em 5 min).")
    requested_at: Optional[str] = None
    started_at: Optional[str] = None
    error_code: Optional[Literal["STATS_REFRESH_FAILED", "STATS_REFRESH_TIMEOUT"]] = None
    computed_at: Optional[str] = Field(None, description="Instante até o qual os agregados estão completos.")


class StatsRefreshRequested(StatsRefreshState):
    already_queued: bool = Field(description="true: já havia um recálculo na fila ou em andamento; nada foi "
                                             "enfileirado de novo.")


class AdminUserStats(BaseModel):
    """
    Agregados de um usuário no período: só jobs de nível superior (MAIN), nunca uma linha por job.
    Lidos de agregados diários calculados a cada 30 minutos (e por "Forçar atualização"), nunca dos jobs.
    Gasto, duração de mídia e tentativas vêm do ledger de engines, que só cobre o trabalho roteado.
    """
    model_config = ConfigDict(populate_by_name=True)

    user_id: str
    from_: str = Field(alias="from", description="Primeiro dia local do período (YYYY-MM-DD).")
    to: str = Field(description="Último dia local do período, inclusive.")
    granularity: Literal["day", "month"]
    tz: Literal["America/Sao_Paulo"] = Field(description="Fuso dos dias: sempre America/Sao_Paulo.")
    computed_at: Optional[str] = Field(
        None, description="Instante (UTC) até o qual os agregados incluem todos os jobs. null: ainda não calculado "
                          "para este usuário (os números vêm zerados).")
    history_complete: bool = Field(description="false: o histórico antigo do usuário ainda está sendo calculado; "
                                               "dias antigos podem faltar.")
    interval_minutes: int = Field(description="Intervalo do recálculo automático, em minutos.")
    refresh: StatsRefreshState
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


def _refresh_view(user_id: str, computed_at: Optional[str]) -> Dict[str, Any]:
    """The refresh state from Redis; idle when Redis cannot be read (the page still renders)"""
    try:
        value = user_stats_refresh.read(get_redis_client().client, user_id)
    except Exception as e:
        logger.warning(f"[ADMIN] user stats refresh state unreadable: {type(e).__name__}")
        value = None
    return user_stats_refresh.view(value, computed_at)


@router.get("/users/{user_id}/stats", summary="Estatísticas do usuário no período", response_model=AdminUserStats)
def get_user_stats(
    user_id: str,
    start: Optional[date] = Query(None, alias="from", description="Primeiro dia local (YYYY-MM-DD). "
                                                                   "Padrão: `to` − 29 dias."),
    end: Optional[date] = Query(None, alias="to", description="Último dia local, inclusive. Padrão: hoje em "
                                                              "America/Sao_Paulo."),
    granularity: Literal["day", "month"] = Query("day"),
    admin_user=Depends(require("platform.users.read")),
    db: Session = Depends(get_db),
):
    """
    Agregados dos jobs de nível superior do usuário criados no período: por tipo de trabalho (conversão de
    documento, transcrição, imagem) e operação, status, origem, nível de serviço e projeto; volume (bytes,
    páginas, duração de mídia); tempos de processamento dos concluídos (média exata, p50 e p90 aproximados);
    a série por dia ou mês; o gasto em engines no período (por funcionalidade, engine e nível) e quantas chaves
    foram usadas. Os dias são do fuso America/Sao_Paulo e o período tem no máximo 366 dias.

    Os números vêm de agregados diários recalculados a cada 30 minutos, nunca dos jobs: `computed_at` diz até
    quando eles estão completos e `refresh` traz o estado de um recálculo forçado
    (`POST /admin/users/{user_id}/stats/refresh`). Somente leitura; nenhum nome de arquivo, URL ou texto de
    erro sai daqui. 422 `INVALID_STATS_RANGE` para `from` depois de `to` ou período longo demais.
    """
    if db.get(User, user_id) is None:
        raise refusal(404, "USER_NOT_FOUND", params={"user_id": user_id})
    try:
        stats = user_stats_read.read_stats(db, user_id, start=start, end=end, granularity=granularity)
    except admin_user_stats.InvalidStatsRange as e:
        raise refusal(422, "INVALID_STATS_RANGE", e, params={"max_days": admin_user_stats.MAX_DAYS})
    stats["interval_minutes"] = get_settings().user_stats_interval_minutes
    stats["refresh"] = _refresh_view(user_id, stats["computed_at"])
    return stats


@router.post("/users/{user_id}/stats/refresh", status_code=202, response_model=StatsRefreshRequested,
             summary="Forçar o recálculo das estatísticas do usuário")
def refresh_user_stats(
    user_id: str,
    admin_user=Depends(require("platform.users.read")),
    db: Session = Depends(get_db),
):
    """
    Enfileira o recálculo dos agregados do usuário agora (os dias de hoje e ontem, os que têm jobs ou tentativas
    em andamento e os marcados por um retry ou uma exclusão), sem esperar a rodada de 30 minutos. Responde 202
    com o estado; acompanhe por `GET /admin/users/{user_id}/stats/refresh`. Um segundo pedido enquanto há um
    na fila ou em andamento não enfileira nada (`already_queued: true`). Não recalcula o histórico inteiro.
    503 `QUEUE_UNAVAILABLE` quando a fila não pode ser usada agora.
    """
    if db.get(User, user_id) is None:
        raise refusal(404, "USER_NOT_FOUND", params={"user_id": user_id})
    computed_at = user_stats_read.state_view(db, user_id)["computed_at"]
    db.rollback()  # no transaction stays open while the broker is called
    settings = get_settings()

    def send(task_id: str):
        from workers.celery_app import celery_app

        return celery_app.send_task(user_stats_refresh.TASK, args=[user_id], task_id=task_id,
                                    queue=settings.user_stats_queue or settings.celery_task_default_queue,
                                    expires=user_stats_refresh.TASK_EXPIRES)

    try:
        value, already = user_stats_refresh.request(get_redis_client().client, user_id, send)
    except Exception as e:
        logger.warning(f"[ADMIN] user stats refresh of {user_id} not queued: {type(e).__name__}")
        raise refusal(503, "QUEUE_UNAVAILABLE")
    if not already:
        logger.info(f"[ADMIN] {admin_user.id} queued a stats refresh of user {user_id}")
    return {**user_stats_refresh.view(value, computed_at), "already_queued": already}


@router.get("/users/{user_id}/stats/refresh", response_model=StatsRefreshState,
            summary="Estado do recálculo forçado das estatísticas do usuário")
def get_user_stats_refresh(
    user_id: str,
    admin_user=Depends(require("platform.users.read")),
    db: Session = Depends(get_db),
):
    """
    Estado do último recálculo forçado: `idle` (nenhum em andamento: terminou ou nunca foi pedido), `queued`,
    `running` ou `failed` (com `error_code`; some em 5 minutos). Um pedido que esperou na fila mais que o prazo
    da mensagem (10 minutos) ou que passou do tempo máximo de execução aparece como `failed` com
    `STATS_REFRESH_TIMEOUT` e pode ser pedido de novo. `computed_at` é o instante até o qual os
    agregados estão completos: quando muda, recarregue as estatísticas.
    """
    if db.get(User, user_id) is None:
        raise refusal(404, "USER_NOT_FOUND", params={"user_id": user_id})
    return _refresh_view(user_id, user_stats_read.state_view(db, user_id)["computed_at"])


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
