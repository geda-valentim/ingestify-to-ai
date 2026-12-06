# Monitoramento, health check e rotas de admin

> Verificado contra o código em 2026-10-07. Fonte da verdade:
> [backend/api/admin_routes.py](../../backend/api/admin_routes.py),
> [backend/workers/monitoring.py](../../backend/workers/monitoring.py),
> [backend/workers/celery_app.py](../../backend/workers/celery_app.py),
> [backend/shared/queries.py](../../backend/shared/queries.py),
> [backend/api/routes.py](../../backend/api/routes.py) (`GET /health`),
> [backend/shared/iam/catalog.py](../../backend/shared/iam/catalog.py) (papéis e permissões).

## Health check (público)

`GET /health` — sem autenticação.

```bash
curl http://localhost:8000/health
# {"status":"healthy","version":"1.0.0","redis":true,
#  "workers":{"active":7,"available":7,"elasticsearch":true},"timestamp":"..."}
```

| `status` | Condição | HTTP |
|---|---|---|
| `healthy` | Redis ok, Elasticsearch ok, ≥ 1 worker Celery respondendo | 200 |
| `degraded` | Redis ok, ≥ 1 worker, Elasticsearch fora | 200 |
| `unhealthy` | Redis fora ou nenhum worker | 503 |

`workers.active` conta **todos** os workers Celery (documentos, áudio e visão), via
`inspect().stats()`; não diz qual fila tem consumidor. MySQL e MinIO não são verificados.
Para visão, use `GET /images/capabilities` ([vision.md](vision.md)).

`GET /` devolve nome, versão e status da API (também público).

## Rotas de admin (`/admin`)

Com `IAM_MODE=off` (padrão) ou `shadow`, exigem um usuário admin: `users.is_admin = true` (via
`python scripts/make_admin.py --email …`;
ver [auth-and-api-keys.md](auth-and-api-keys.md#autorização-de-recursos)) ou
id listado em `ADMIN_USER_IDS`. Outros usuários recebem `403`. Com `IAM_MODE=enforce`
(spec 0014), cada rota exige a
permissão de plataforma indicada abaixo, concedida por um binding de plataforma
(`platform_admin`, `platform_operator`, `platform_auditor`) em **Admin → Acesso**
(`/admin/access`, aba Concessões); o admin de bootstrap continua com todas. Papéis de
engines, administrados na mesma tela desde a
spec 0018, não dão acesso a
estas rotas. As rotas de monitoramento abaixo não têm UI no frontend; as de usuários têm (Admin → Usuários).

| Método e caminho | O que faz |
|---|---|
| `GET /admin/stats` (`platform.stats.read`) | Contagem de jobs/páginas por status, travados, info do Redis e a configuração de monitoramento. |
| `GET /admin/jobs/stuck?threshold_minutes=&limit=100` (`platform.jobs.read`) | Lista jobs e páginas travados em `PROCESSING`. |
| `POST /admin/jobs/recover-stuck` (`platform.jobs.recover`) | Executa `detect_stuck_jobs` na hora (síncrono). |
| `POST /admin/jobs/{job_id}/retry-all-failed` (`platform.jobs.recover`) | Reenfileira as páginas `failed` do job com `retry_count < MONITORING_MAX_RETRY_COUNT`, pelo mesmo caminho do retry manual (`POST /jobs/{id}/pages/{n}/retry`), sob o lock da linha do job; job vai a `processing`. `404` job inexistente; `409 SOURCE_NOT_AVAILABLE` (nada muda) se o original foi apagado. Resposta: `pages_retried`, `page_job_ids`, `errors`. |
| `POST /admin/cleanup` (`platform.jobs.cleanup`) | Executa `cleanup_old_jobs` na hora. |
| `GET /admin/health/monitoring` (`platform.monitoring.read`) | Tasks agendadas e registradas no Celery. |
| `GET /admin/broker/unacked` (`platform.monitoring.read`) | Mensagens que o broker guarda como entregues e não confirmadas, mais o resultado da última checagem de órfãs. |
| `GET /admin/docling/cold-starts` (`platform.monitoring.read`) | Últimas 24 h (UTC) por hora e por worker: cold starts do Docling por motivo (`process_start`, `new_options`, `evicted`), segundos, processos filhos iniciados/encerrados, RSS e cold starts por 100 conversões. Contadores em Redis com TTL de 48 h; o WARNING de `check_docling_cold_starts` usa `DOCLING_COLD_START_WARN_PER_HOUR`. Ver `docs/GPU.md`. |
| `POST /admin/broker/unacked/{delivery_tag}/requeue` (`platform.broker.requeue`) | Devolve uma mensagem órfã para o início da fila dela. `409` se a última checagem não a marcou como órfã ou se algum worker a está segurando agora. |

```bash
curl -H "Authorization: Bearer $ADMIN_TOKEN" http://localhost:8000/admin/stats
```

### Usuários (`platform.users.read`, `platform.users.update`)

Visão de todos os usuários. `platform.users.read` é concedida só pelo papel
`platform_admin` (e, portanto, ao admin de bootstrap e ao root); o `platform_auditor` e o
`platform_operator` não a têm, porque a resposta traz e-mails e as API keys de todos. A única
escrita é o teto mensal de gasto remoto do usuário, com `platform.users.update` (também só do
`platform_admin`) e sessão de login (JWT; API key ⇒ `403 LOGIN_SESSION_REQUIRED`).

| Método e caminho | O que faz |
|---|---|
| `GET /admin/users?q=&sort=&order=&limit=50&offset=0` | Todos os usuários (ativos e inativos) com o resumo de uso: jobs por status, bytes enviados, páginas, último job, chaves utilizáveis (ativas e não expiradas), projetos e último uso de chave. `q` filtra por e-mail ou username; `sort` = `created_at`, `last_job_at` (padrão), `jobs_total` ou `bytes_uploaded`; quem não tem o campo vai para o fim. `orphan_jobs` conta jobs cujo dono foi apagado. |
| `GET /admin/users/{user_id}` | O resumo mais as API keys (metadados; nunca o segredo nem o hash), os projetos com pastas e jobs, o uso por tipo de fonte e nos últimos 30 dias, os bindings de IAM ativos e `remote_spend` (abaixo). `404 USER_NOT_FOUND`. |
| `GET /admin/users/{user_id}/remote-spend` | Gasto do usuário em engines remotas no período atual e o teto efetivo por funcionalidade (ver [Teto de gasto remoto por usuário](engines.md#teto-de-gasto-remoto-por-usuário)). `404 USER_NOT_FOUND`. |
| `PUT /admin/users/{user_id}/remote-spend` | `{"remote_spend_limit_usd": <número ≥ 0 \| null>}`: define ou limpa o teto do usuário (`platform.users.update` + JWT). Cada chamada grava `admin_audit` (`action=user.set_remote_spend_limit`, `target_type=user`, `before`/`after`). Valor negativo ⇒ `422 INVALID_REMOTE_SPEND_LIMIT`. |

O uso conta só jobs `MAIN`, os mesmos que o usuário vê em `GET /jobs`, e `jobs_by_status` usa os
nomes de status da API (`queued`, `processing`, `completed`, `failed`, `partial`, `cancelled`). Com `q`,
`orphan_jobs` vale 0. Bindings de engines só aparecem no detalhe para uma sessão de login com autoridade
de engines, e só os que a decisão 0009 mantém ativos, como em `GET /admin/iam/bindings`. As leituras não
gravam nada. A lista também traz `remote_spend_usd` (liquidado + reservado no período) e
`remote_spend_limit_usd` (o teto do usuário; `null` = vale o de cada rota), numa consulta agrupada a mais.

## Tarefas periódicas

Agenda do Celery Beat (serviço `beat`), ativa só com `MONITORING_ENABLED=true`. Lista
completa e horários em [storage-and-retention.md](storage-and-retention.md#tarefas-agendadas-celery-beat).

- **Jobs travados:** um job MAIN é considerado travado quando está em `PROCESSING` com
  `started_at` mais antigo que o limite; uma página, quando está em `PROCESSING` com
  `created_at` mais antigo que o limite. Ambos viram `FAILED` no MySQL e no Redis (relidos
  sob o lock da linha do job, só se ainda `PROCESSING`). Uma página travada recalcula o
  job pai (que vira `partial` quando todas as páginas terminaram); nos dois casos
  `purge_source` é aplicado se o job assentou de vez.

- **Mensagens órfãs no broker** (`check_broker_unacked`, a cada
  `MONITORING_CHECK_INTERVAL_MINUTES`): com `acks_late`, a mensagem de uma task fica no hash
  `unacked` do Redis enquanto ela roda. Se o worker morre (container recriado, OOM), ela só
  volta para a fila depois de `CELERY_VISIBILITY_TIMEOUT_SECONDS` (4 h). A checagem pergunta aos
  workers o que estão rodando, reservando ou reagendando; uma mensagem que nenhum deles segura,
  vista em **duas checagens seguidas** e mais velha que `MONITORING_UNACKED_GRACE_SECONDS`, é
  logada como erro e listada em `GET /admin/broker/unacked`. A checagem **nunca** reenfileira
  sozinha (um worker que só não respondeu a tempo rodaria a task duas vezes): o admin decide com
  `POST /admin/broker/unacked/{delivery_tag}/requeue`. Se nenhum worker responde, a checagem é
  pulada.

## Configuração

| Variável | Default | Efeito |
|---|---|---|
| `MONITORING_ENABLED` | `true` | Liga a agenda do beat e as tasks de monitoramento. |
| `MONITORING_STUCK_JOB_THRESHOLD_MINUTES` | `30` | Limite para "travado". |
| `MONITORING_CHECK_INTERVAL_MINUTES` | `5` | Período de `detect_stuck_jobs` e `auto_retry_failed_pages`. |
| `MONITORING_CLEANUP_DAYS` | `7` | Idade mínima para `cleanup_old_jobs` limpar o Redis. |
| `MONITORING_AUTO_RETRY_ENABLED` | `true` | |
| `MONITORING_MAX_RETRY_COUNT` | `3` | |
| `MONITORING_BATCH_SIZE` | `100` | Máximo de itens por ciclo. |
| `ADMIN_USER_IDS` | vazio | |
| `CELERY_VISIBILITY_TIMEOUT_SECONDS` | `14400` | Tempo até o broker entregar a outro worker uma mensagem não confirmada. Precisa ser maior que o maior limite de tempo de task (o `worker-audio` aceita 10.800 s) e igual em todos os serviços; com valor menor, os serviços não sobem. O default do kombu (3.600 s) reentregava transcrições longas **enquanto ainda rodavam**. |
| `MONITORING_UNACKED_GRACE_SECONDS` | `600` | Idade mínima para uma mensagem sem worker ser considerada órfã. |

## Limites e lacunas conhecidas

- `auto_retry_failed_pages` e `POST /admin/jobs/{id}/retry-all-failed` reenfileiram pelo
  mesmo caminho do retry manual (`shared/page_retry.py`); um job cujo original foi apagado
  (`purge_source`) é pulado pelo auto-retry e suas páginas ficam `failed`.
- O limite de "travado" conta desde o início do job, não desde o último progresso: um PDF
  grande que leve mais de 30 min no total é marcado `FAILED` mesmo progredindo.
- Não há métricas Prometheus nem endpoint `/metrics`.
