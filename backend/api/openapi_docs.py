"""Describe authentication from route dependencies and the image workflow contract.

Also holds the API-wide OpenAPI metadata: ``info.description``, ``info.version`` and
the ``tags`` list (order and description of every Swagger group). Every operation
must carry one of these tags and a Portuguese summary (tests/test_openapi_metadata.py).
"""
from fastapi.routing import APIRoute, APIWebSocketRoute

# 1.1.0: first bump since 1.0.0. The contract only grew backward-compatibly
# (projects, IAM, purge_source, image analysis, live...); see docs/CHANGELOG.md.
# 1.2.0: image assets of a document conversion (image_mode, page_images,
# GET /jobs/{job_id}/assets/{name}), backward compatible.
# 1.3.0: figure descriptions / OCR inlined in the markdown (describe_images,
# ocr_images; figures_* counts and assets[].description / ocr_text in the result),
# docling_preset on /convert, backward compatible.
# 1.4.0: output_format=json|markdown on the eight /images/* routes and
# ?format=json|markdown on GET /jobs/{job_id}/result of image jobs; JSON stays the
# default. Behaviour change: ?format=markdown on an image job used to return the
# JSON envelope and now returns text/markdown (use ?format=json); an invalid
# ?format= returns the error-catalog object (RESULT_FORMAT_INVALID), not a string.
# 1.5.0: every refusal of /upload, /convert and /transcribe carries a machine code
# (INVALID_FILE_FORMAT, FOLDER_LIMIT, FILE_TOO_LARGE...). Behaviour change: those
# details used to be text and are now {"code", "message"}; FastAPI's 422 keeps
# `detail` as the list and gains a top-level `code` (FILE_MISSING / VALIDATION_ERROR).
# 1.6.0: GET /transcribe/live/sessions/availability (would a live session be admitted
# now, without reserving), and the live 503s gain a `message`; backward compatible.
# 1.6.1: GET /search answers 503 SEARCH_UNAVAILABLE when Elasticsearch fails (it used to
# answer 200 with no results), and a worker without Docling fails the job (it used to
# complete it with placeholder Markdown).
# 1.7.0: completion webhook (`callback_url` on /upload, /convert and /transcribe,
# GET /webhooks/signing-secret, `webhook` in GET /jobs/{job_id}); backward compatible,
# new 422 code INVALID_CALLBACK_URL.
# 1.8.0: the API is bilingual, English by default. Human text (`message`) follows
# Accept-Language (en, pt-BR); `code` never changes. Behaviour change: clients that
# sent no Accept-Language used to get Portuguese and now get English; responses
# carry Content-Language and Vary: Accept-Language. Part 1 covers the job-creating
# routes, upload locations, tags and live sessions.
# 1.9.0: part 2 of the bilingual API. The remaining job routes (result, pages, assets
# errors, retry, delete, list, search), authentication (register, login, session, 401,
# inactive user), the 429 rate limits and API-key creation answer in the request language;
# every text `detail` of those routes became `{"code", "message"}`, except the 404 that
# does not reveal what exists (job, project, folder, API key), which stays text.
# 1.10.0: bilingual API, part 3: the datalake routes (/datalakes, /jobs/{id}/datalake*)
# and the image routes (/images/*, /images/faces/*) answer in the request language.
# Text `detail`s of the datalake and Full Analysis refusals become {"code", "message"}
# objects; the /images envelope {"error_code", "message", "job_id"} is unchanged.
# 1.11.0: bilingual API, part 4 (admin, engines, routing, IAM, access): their text refusals
# become {"code", "message", "next_steps"} objects in the requested language, every engine,
# IAM and root message has an English text, and the admin UI asks for pt-BR.
# 1.11.1: fix only. /health and /admin/health/monitoring stop freezing the API event loop
# (they ran a blocking Celery inspect inside async def), which dropped live sessions.
# 1.12.0: minor (new client-visible job code AUDIO_SAMPLE_RATE_UNSUPPORTED; local audio
# transcription now enforces MAX_AUDIO_DURATION_SECONDS). Otherwise fixes: Security: python-multipart/Starlette/FastAPI upgraded
# (login ReDoS and form DoS), Drive/Dropbox downloads and decoded audio are size-bounded,
# datalake responses are capped. Unknown docling_preset on /upload is a 422; CORS allows
# Idempotency-Key; the event loop no longer blocks on auth/polling/uploads; page retry,
# expired page results and provider retries complete documents correctly.
# 1.13.0: minor (new admin endpoint GET /admin/docling/cold-starts). Otherwise fixes:
# Docling child recycling and converter cache are configurable and measured; worker-audio
# honours WHISPER_MODEL/WHISPER_DEVICE; worker-vision follows VISION_QUEUE and gets
# REDIS_PASSWORD; Elasticsearch credentials reach the services; the upload form always
# sends the selected docling_preset; the job page shows converted pages while a PDF runs.
# 1.14.0: minor (GET /admin/docling/cold-starts rows gain optional conversion, recycle,
# cgroup and pipeline-init fields; DOCLING_INIT_PIPELINE preloads the PDF pipeline).
# Otherwise fixes: POST/GET /api-keys answer without the trailing slash (the 307 lost the
# proxy root_path); the converter cache evicts before building; Docling versions pinned.
# 1.15.0: minor (engine admin routes answer a control-guard refusal with its own 409 code:
# RUNTIME_OPERATION_REQUIRED, CLEANUP_CREDENTIAL_REQUIRED, OPERATION_CONFLICT; optional
# idle_cooldown on the local runtime profile with IDLE_COOLDOWN_NOT_SUPPORTED,
# IDLE_COOLDOWN_PERMISSION_REQUIRED, AUTOMATIC_EFFECT_NOT_APPLIED, IDLE_POLICY_NOT_OPTED_IN).
# Otherwise fixes: drains release tickets of dead task processes; admission tickets indexed;
# deploy and host registration honour compose profiles; host token created 0600.
# 1.16.0: minor (GET /admin/users and /admin/users/{id}, permission platform.users.read;
# per-user remote spend limit: GET/PUT /admin/users/{id}/remote-spend, GET /auth/me/remote-spend,
# permission platform.users.update, users.remote_spend_limit_usd, INVALID_REMOTE_SPEND_LIMIT;
# new job code AUDIO_STREAM_MISSING for a file without an audio stream).
# Otherwise fixes: host agent reports the API's refusal code; a local feature without a profile
# is admitted on its own services only; tunnel overlay versioned.
# 1.17.0: minor (GET /admin/engines/usage-stats, /admin/engines/usage, /admin/engines/workers;
# GET /jobs gains admin-only engine, worker and owner=all filters, ran_on and owner fields, codes
# JOB_FILTER_FORBIDDEN and JOB_OWNER_INVALID; feature_routes.max_wait_seconds; job codes
# QUEUE_WAIT_EXCEEDED and JOB_PENDING_ORPHANED). Also: Docling 2.156.0, no silent pause after a
# paid Modal deploy, engine actions in the admin UI.
# 1.17.1: patch (worker-vision loads the Florence model once per process: a preload racing the
# first task broke every load in that process).
# 1.18.0: minor (/images/describe and /images/ocr gain wait=false (202 + job_id to poll); vision
# routes accept Modal steps that overflow at min_backlog; standalone faces on its own queue).
# 1.18.1: patch (dispatcher ticks no longer scan Redis for seconds; routed local engines keep
# their workers fed with a per-feature queue-ahead).
# 1.19.0: minor (document_conversion becomes remote-routable: PDF pages overflow to the Modal
# app ingestify-docling at min_backlog; per-feature pricing specs; worker-remote 24 threads / 4g).
# 1.20.0: minor (standalone faces becomes remote-routable: overflow to the CPU-only Modal app
# ingestify-faces; routing admin accepts the faces feature; engine-control test checks the
# requested feature's app).
# 1.20.1: patch (every engine process receives FACE_ANALYSIS_ENABLED, so a faces Modal deploy
# no longer fails with MODEL_METADATA_CHANGED).
# 1.20.2: patch (local faces execution profile on the managed local engine: catalog faces-local,
# seed, readiness, worker-faces as a host service).
# 1.21.0: minor (service_tier auto|standard|priority|flex on images, faces, upload, convert and
#   transcribe; new SERVICE_TIER_* error codes; api_keys.default_service_tier; flag-gated; spec 0025)
# 1.21.1: patch (API no longer subscribes the Celery result pubsub on every send_task: the event
#   loop froze for 120 s ~10x/day; #170)
# 1.22.0: minor (optional Idempotency-Key on /images/describe, /images/ocr and /images/analyze
#   mode=single: a same-key retry returns the existing job instead of redoing the work; #171)
# 1.23.0: minor (optional callback_url on every job-creating route: images describe/ocr/analyze/faces
#   and live transcription sessions; event body gains data.source_type; #175)
# 1.23.1: patch (internal: colab engine for flex vision in blocks, spec 0026; flex-only route
#   steps; no client-facing contract change; #174 #176 #177)
# 1.24.0: minor (GET /admin/users/{id}/stats, POST/GET /admin/users/{id}/stats/refresh: per-user
#   statistics from daily aggregates recomputed every 30 min by the beat; new code INVALID_STATS_RANGE; #180)
# 1.24.1: patch (GET /jobs/{id}/result answers from the database and Elasticsearch after the
#   24 h Redis status expired, instead of 404 JOB_NOT_FOUND_OR_EXPIRED; #183)
# 1.24.2: patch (web app only: the API Keys page sends the expiry typed by the user; the API
#   contract does not change; #185)
# 1.25.0: minor (new codes AUDIO_LANGUAGE_INVALID, 422 on /transcribe, /upload and /convert, and
#   AUDIO_CONTAINER_UNSUPPORTED, a job error; a language name or region is refused for audio and
#   video; engine errors classified by type; #187 #188 #190 #191 #192)
# 1.25.1: patch (a lost connection while waiting for a remote engine asks the same call again; internal
#   groundwork for API keys with a scope, which cannot be created yet; #189 #194)
# 1.26.0: minor (API keys with a scope: `scope` on /api-keys, GET /api-keys/current, API_KEY_SCOPE_DENIED,
#   API_KEY_REQUIRED and a request limit per scoped key; URLs without query in logs; #196 #197 #198 #200)
API_VERSION = "1.26.0"

API_DESCRIPTION = """
API assíncrona que converte documentos (PDF, DOCX, HTML, PPTX, XLSX...) em Markdown,
transcreve áudio e vídeo e analisa imagens. Todo pedido vira um **job**: a resposta
traz o `job_id` na hora e o trabalho segue em workers Celery. Guias completos no
portal de documentação (`/pt/docs`); referência gerada em `/redoc` e `/openapi.json`.

## Autenticação

- **JWT** (`bearerAuth`): `POST /auth/login` devolve `access_token`; envie
  `Authorization: Bearer <token>`. `POST /auth/refresh` renova a sessão.
- **API key** (`apiKeyAuth`): crie em `POST /api-keys/` (com JWT) e envie
  `X-API-Key: <chave>`. Uma key pode ser vinculada a um projeto
  (`PATCH /api-keys/{key_id}`).
- Com os dois no mesmo request, vale o JWT. Rotas marcadas como sessão de
  administrador (`x-access: admin-session`) ou só JWT (`x-access: jwt`) recusam API key.
- No Swagger, clique em **Authorize** e preencha `bearerAuth` (só o token, sem o
  prefixo `Bearer`) e/ou `apiKeyAuth`. A autorização persiste entre recargas.
- **Primeira instalação**: `GET /auth/setup` (público) diz se a instalação ainda não tem
  usuário (`root_pending`) e se o registro exige token. O primeiro `POST /auth/register`
  de uma instalação vazia cria o **root**, a identidade de bootstrap do IAM. Em produção
  isso exige `setup_token` igual ao `ROOT_SETUP_TOKEN` do servidor (fora de produção,
  só quando ele está configurado).

## Permissões (IAM)

Cada usuário é dono dos próprios jobs, projetos, tags, API keys e conexões de datalake:
recurso de outro usuário responde 404. Rotas `/admin/*` exigem permissões de plataforma
concedidas por papéis IAM (`platform_admin`, `platform_operator`, `platform_auditor`,
`remote_engine_user`), e as rotas de engines usam os papéis de engines (`observer`,
`engine_operator`, `access_admin`...), hoje guardados como vínculos IAM em
`/admin/iam/bindings`. Root e os administradores de bootstrap equivalem a
`platform_admin`. `POST /iam/check` diz o que o chamador pode fazer; `GET /iam/permissions`
lista o catálogo. O campo `x-access` de cada operação diz a credencial exigida. Guia:
[Acesso e IAM](/pt/docs/engine-access).

## Projetos e pastas

Todo job pertence a um **projeto** (obrigatório) e, opcionalmente, a uma **pasta** do
projeto (um nível). Os endpoints que criam jobs (`/upload`, `/convert`, `/transcribe`,
`/images/*`) aceitam:

- `project`: nome do projeto. É criado se não existir (*get-or-add*). Caixa, espaços e
  acentos sobre letras latinas não contam: `Reunião` e ` reuniao ` são o mesmo projeto;
- `project_id`: ID de um projeto existente (nunca cria);
- `folder` / `folder_id`: a pasta dentro do projeto (o nome não pode ter `/`).

Sem `project`/`project_id`, o job vai para o projeto **vinculado à API key** (veja
`PATCH /api-keys/{key_id}`). Isso só vale para requests autenticados apenas pela key: com
JWT, o vínculo é ignorado. Sem projeto no request e sem vínculo, a resposta é **422**.
Um arquivo repetido só é reaproveitado dentro do mesmo projeto (`duplicate: true`).

```bash
curl -H "X-API-Key: ..." -F "file=@aula.mp3" -F "project=Aulas" -F "folder=Setembro" .../transcribe
```

## Ciclo de vida do job

`POST` devolve `job_id`; acompanhe com `GET /jobs/{job_id}` (`status`, `progress`) e
busque o resultado em `GET /jobs/{job_id}/result`. Estados (`status`):

- `pending` / `queued`: aceito, aguardando worker;
- `processing`: em execução (PDF de várias páginas: split → páginas em paralelo → merge;
  `GET /jobs/{job_id}/pages` mostra cada página);
- `completed`: concluído;
- `partial`: terminou com lacunas (ex.: algumas páginas falharam); o resultado
  preservado fica disponível e as páginas com falha podem ser refeitas
  (`POST /jobs/{job_id}/pages/{n}/retry`);
- `failed`: falhou depois das tentativas automáticas; `error` explica;
- `cancelled`: cancelado (sessões ao vivo, análise composta de imagem).

## Arquivos de origem (`purge_source`)

`/upload`, `/convert`, `/transcribe` e as oito rotas `/images/*` aceitam
`purge_source` (padrão `false`). Com `true`, os arquivos de origem (o arquivo enviado,
os PDFs por página, as cópias da imagem) são apagados quando o job termina, depois das
tentativas automáticas; o resultado fica. Para apagar depois, use
`DELETE /jobs/{job_id}/source` (200; 404 sem origem; 409 `JOB_STILL_PROCESSING`;
503 `SOURCE_DELETE_FAILED`). `GET /jobs/{job_id}` informa `source_available`,
`source_deleted_at` e `source_deletable`. Sem origem, o PDF de página responde 410
`SOURCE_PURGED` e o retry de página 409 `SOURCE_NOT_AVAILABLE`.

## Webhooks (`callback_url`)

Toda rota que cria job aceita `callback_url` (https): `/upload`, `/convert`,
`/transcribe`, `/images/describe`, `/images/ocr`, `/images/analyze` (single e full),
`/images/faces` (e as variantes `/upload`) e `/transcribe/live/sessions`. Quando o job
principal termina, a plataforma envia um POST assinado a essa URL com o evento
`job.completed`, `job.failed` ou `job.partial` (este só em documentos, `mode=full` e
análise facial). O corpo só traz metadados (`data.source_type` diz o tipo do job); o
resultado se busca em `GET /jobs/{job_id}/result`. Cabeçalhos: `X-Ingestify-Event`, `X-Ingestify-Delivery`
(id para deduplicar) e `X-Ingestify-Signature: t=<unix>,v1=<hex>`, o HMAC-SHA256 de
`{t}.{corpo}` com o segredo de `GET /webhooks/signing-secret` (um por usuário). 2xx
confirma; 5xx, 408, 429 e falha de rede são repetidos até 6 vezes (30 s a 2 h); outros
4xx e redirecionamentos não. A mesma conversão pode gerar mais de um evento (uma
página refeita depois de `job.partial` gera `job.completed`): deduplique por
`X-Ingestify-Delivery`. `GET /jobs/{job_id}` traz o bloco `webhook` (estado da
entrega). URL local, privada ou com credenciais: 422 `INVALID_CALLBACK_URL` (nas rotas
de imagem, em `detail.error_code`). A URL não entra na `Idempotency-Key`: um arquivo
repetido ou uma repetição da chave passa a notificar a URL do último pedido (na hora, se
o job já terminou; a mesma URL não recebe duas vezes); sem URL, nada muda.
Guia: docs/features/webhooks.md.

## Imagens da conversão (`image_mode`, `page_images`)

`/upload` e `/convert` aceitam `image_mode` (`none`, padrão: o markdown mantém
`<!-- image -->`; `referenced`: cada figura vira um PNG referenciado no markdown como
`![Image](/jobs/{job_id}/assets/{name})`) e `page_images` (`true`: cada página do PDF
renderizada como PNG). `GET /jobs/{job_id}/result` lista `assets` (`name`, `kind`
`picture`|`page`, `page`, `bbox`, `sha256`, `mime`, `width`, `height`, `size_bytes`,
`url`) e `assets_skipped`; cada imagem sai em `GET /jobs/{job_id}/assets/{name}` (sempre
o job principal, também num PDF dividido). Com `purge_source=true` as imagens ficam
`ASSET_RETENTION_SECONDS` depois do fim do job (`assets_expire_at` em
`GET /jobs/{job_id}`) e então são apagadas; `DELETE /jobs/{job_id}/source` apaga na hora.
Depois disso a rota responde 410 `SOURCE_PURGED`.

## Idempotência (Full Analysis e rostos)

`/images/analyze` com `mode=full` e `/images/faces` exigem o header `Idempotency-Key`
(1..128 caracteres). A mesma chave com o mesmo pedido devolve o mesmo job enquanto a
tentativa está na fila, rodando ou concluída; depois que ela falha de vez, a mesma chave
abre a tentativa seguinte (`attempt` + 1, job novo). Chave usada com outro pedido: 409;
job da chave excluído: 410 (use outra chave). `purge_source` não entra na comparação.

## Erros

Erros HTTP vêm em `{"detail": ...}`: texto, lista de validação (422) ou objeto.

**Criação de jobs** (`/upload`, `/convert`, `/transcribe`): toda recusa traz
`{"detail": {"code": "...", "message": "..."}}`; o `code` diz o que fazer, sem casar texto.
A seção *Responses* de cada rota lista os códigos. Os principais:

| Código | Status | O que fazer |
|---|---|---|
| `INVALID_FILE_FORMAT` | 422 | o conteúdo contradiz a extensão; reenviar o mesmo arquivo não adianta |
| `FILE_MISSING` | 422 | o campo `file` não chegou (em geral upload cortado); reenvie |
| `FILE_EMPTY` / `FILE_TOO_LARGE` | 400 / 413 | arquivo vazio / acima do limite |
| `FOLDER_LIMIT` / `PROJECT_LIMIT` | 422 | teto de pastas por projeto / projetos por usuário |
| `PROJECT_REQUIRED`, `PROJECT_ARCHIVED`, `INVALID_LOCATION` | 422 | corrija `project`/`folder` |
| `INVALID_TAGS` | 422 | corrija `tags` |
| `QUEUE_UNAVAILABLE`, `DATABASE_UNAVAILABLE` | 503 | temporário; tente de novo |

O 422 de validação do FastAPI mantém `detail` como lista e ganha `code` no topo:
`{"detail": [...], "code": "FILE_MISSING" | "VALIDATION_ERROR"}`. Os 404 de projeto/pasta
(`project_id`/`folder_id` de outro usuário ou inexistente) seguem em texto, iguais ao 404
de job; em `POST /transcribe/url` trazem `code`.

Outras recusas com código (jobs, engines, perfis de execução, acesso, IAM, root) trazem
`{"detail": {"code": "...", "message": "...", "next_steps": [...]}}`, com `cause`
(o gate interno quando um código genérico embrulha outro) e `technical` (texto original)
quando houver. Use `code` para decidir; `message` é para pessoas. Falhas não tratadas
respondem 500 com `{"error": {"code": "INTERNAL_ERROR", "message": "..."}}`.

## Limites de taxa

Login: `RATE_LIMIT_PER_MINUTE` tentativas por IP por minuto (padrão 10) e bloqueio temporário da conta após
`LOGIN_MAX_FAILED_ATTEMPTS` falhas (padrão 5, por `LOGIN_LOCKOUT_SECONDS`, padrão 900 s). Registro: `REGISTER_LIMIT_PER_HOUR`
por IP (padrão 5). Cada API key com `scope`: `API_KEY_REQUESTS_PER_MINUTE` pedidos por minuto (padrão 120) e `API_KEY_JOBS_PER_HOUR`
criações de job por hora (padrão 60). Excedido, a resposta é **429** com `Retry-After`. Uploads respeitam `MAX_FILE_SIZE_MB` (413).
"""

# Swagger order: user workflows first, then administration, then machine routes.
OPENAPI_TAGS = [
    {"name": "Authentication", "description": "Registro, login, renovação do JWT, usuário atual e o estado de primeira instalação (root)."},
    {"name": "Projects", "description": "Projetos e pastas que organizam os jobs; resolução de nomes para *get-or-add*."},
    {"name": "Conversion", "description": "Criar jobs (upload, conversão por URL/Drive/Dropbox, transcrição), acompanhar estado, páginas e resultado, buscar, excluir jobs e apagar os arquivos de origem."},
    {"name": "Vision", "description": "Análise de imagens: descrição, OCR, tarefas de visão, Full Analysis e detecção facial; capacidades e cancelamento."},
    {"name": "Live transcription", "description": "Sessões de transcrição ao vivo: criar (ticket do WebSocket), consultar e cancelar."},
    {"name": "Tags", "description": "Tags do usuário e tags de cada job."},
    {"name": "Datalakes", "description": "Conexões S3/MinIO de destino, buckets, prévia de particionamento e entrega do resultado de um job."},
    {"name": "API Keys", "description": "Criar, listar, vincular a um projeto e revogar API keys, e descrever a key do pedido."},
    {"name": "IAM", "description": "Catálogo de permissões, verificação das permissões do chamador e vínculos (bindings) de papéis de plataforma e de engines."},
    {"name": "Admin & Monitoring", "description": "Administração da plataforma: estatísticas, jobs travados, retry em massa, limpeza e saúde do broker e do monitoramento."},
    {"name": "Admin - Users", "description": "Visão dos usuários para o administrador da plataforma (`platform.users.read`): uso, gasto remoto do período, projetos, API keys e bindings de cada um. A única escrita é o teto mensal de gasto remoto do usuário (`platform.users.update`, auditada)."},
    {"name": "Admin - Engines", "description": "Engines de processamento: cadastro, funcionalidades, GPUs, orçamento, credenciais, testes, benchmarks e rotas por funcionalidade."},
    {"name": "Admin - Engine control", "description": "Controle de runtime das engines: adaptadores, capacidades, perfis de runtime, planos e operações (com eventos e stream SSE)."},
    {"name": "Admin - Execution profiles and access", "description": "Perfis de execução (revisões, publicação, vínculo) e acesso às engines: políticas, papéis, concessões, atributos de ambiente e principais."},
    {"name": "Engine hosts", "description": "Rotas internas de máquina para o agente de host das engines (`X-Engine-Host-Token`); não são para usuários."},
    {"name": "Status", "description": "Identificação e saúde da API (públicas)."},
]


def dependency_names(dependant):
    names = {getattr(dependant.call, '__name__', '')}
    for child in dependant.dependencies:
        names.update(dependency_names(child))
    return names


def platform_declaration(dependant):
    """
    The spec 0014 `require(...)` of a platform/IAM permission in the route's tree,
    if any: what `require_admin` / `require_admin_session` were before, so the
    published access labels stay the same (CA12).
    """
    from api.iam_deps import declaration_of
    from shared.iam import catalog

    stack = [dependant]
    while stack:
        current = stack.pop()
        decl = declaration_of(current.call)
        if decl is not None and decl.kind == 'require' and catalog.permission(decl.permission).level != catalog.OWNER:
            return decl
        # Spec 0018: /admin/iam/bindings* are administrative routes of either family.
        if decl is not None and decl.kind == 'iam_or_engine_access':
            return decl
        stack.extend(current.dependencies)
    return None


def annotate_openapi(schema, routes):
    from shared.schemas import ImageAnalyzeOptions, VisionGenerationOptions
    for model in (ImageAnalyzeOptions, VisionGenerationOptions):
        definition = model.model_json_schema(ref_template='#/components/schemas/{model}')
        schema['components']['schemas'].update(definition.pop('$defs', {}))
        schema['components']['schemas'][model.__name__] = definition
    schema['components']['securitySchemes']['engineHostAuth'] = {
        'type': 'apiKey', 'in': 'header', 'name': 'X-Engine-Host-Token',
        'description': 'Identidade privada do host; tokens de usuário não a substituem.',
    }
    for route in routes:
        if not isinstance(route, APIRoute):
            continue
        names = dependency_names(route.dependant)
        platform = platform_declaration(route.dependant)
        for method in route.methods:
            operation = schema['paths'].get(route.path, {}).get(method.lower())
            if operation is None:
                continue
            if route.path.startswith('/internal/engine-hosts/'):
                operation.update(security=[{'engineHostAuth': []}], **{'x-access': 'engine-host'})
            elif 'require_admin_session' in names or (platform is not None and platform.session):
                operation.update(security=[{'bearerAuth': []}], **{'x-access': 'admin-session'})
            elif 'access_session' in names:
                operation.update(security=[{'bearerAuth': []}], **{'x-access': 'jwt'})
            elif 'require_admin' in names or platform is not None:
                operation['x-access'] = 'admin'
            else:
                operation['x-access'] = ('jwt' if operation['security'] == [{'bearerAuth': []}] else 'user') if operation.get('security') else 'public'
    for path in ('/images/analyze', '/images/analyze/upload', '/images/faces', '/images/faces/upload'):
        operation = schema['paths'][path]['post']
        operation['x-contract-notes'] = ['Operações compostas exigem Idempotency-Key. Mesma chave e payload retornam o mesmo job; payload divergente retorna 409 e job excluído retorna 410. wait=false retorna 202; wait=true pode retornar 504 mantendo o job. Full sem perfil conserva v1; v2 inclui rostos e expressões.']
        operation['responses'].update({'409': {'description': 'Chave utilizada com outra solicitação.'}, '410': {'description': 'Job da chave excluído; envie uma chave nova.'}})
    # service_tier (spec 0025) on the image and face routes, in their envelope (`error_code`)
    for path in ('/images/describe', '/images/describe/upload', '/images/ocr', '/images/ocr/upload',
                 '/images/analyze', '/images/analyze/upload', '/images/faces', '/images/faces/upload'):
        responses = schema['paths'][path]['post']['responses']
        responses['403'] = {'description': '`{"detail": {"error_code": "SERVICE_TIER_NOT_ALLOWED", "message", "job_id"}}`: '
                                           '`service_tier=priority` (ou o padrão `priority` da API key) sem a permissão '
                                           '`engines.service_tier.priority`.'}
        responses['422']['description'] = (
            responses['422'].get('description', 'Validation Error') + '. Também `{"detail": {"error_code", "message", '
            '"job_id"}}` com `error_code` `SERVICE_TIER_INVALID` (valor fora de auto|standard|priority|flex) ou '
            '`SERVICE_TIER_REQUIRES_ASYNC` (`flex` com `wait=true`; numa Idempotency-Key repetida, o job dela é '
            '`flex` e `job_id` traz o job a consultar).')
    # default_service_tier of an API key (spec 0025), in the `detail.code` envelope
    for path, method in (('/api-keys/', 'post'), ('/api-keys/{key_id}', 'patch')):
        responses = schema['paths'][path][method]['responses']
        responses['403'] = {'description': '`{"detail": {"code": "SERVICE_TIER_NOT_ALLOWED", "message"}}`: '
                                           '`default_service_tier=priority` sem a permissão `engines.service_tier.priority`, ou numa key com `scope`.'}
        responses['422']['description'] = (
            responses['422'].get('description', 'Validation Error') + '. Também `{"detail": {"code": '
            '"SERVICE_TIER_INVALID", "message"}}`: `default_service_tier` fora de standard|priority|flex.')
    # Public status routes: their own group instead of Conversion / "default"
    for path in ('/', '/health'):
        schema['paths'][path]['get']['tags'] = ['Status']
    schema['paths']['/jobs/{job_id}/result']['get']['responses']['202'] = {'description': 'Análise composta em andamento; consulte poll_url/result_url.'}
    schema['paths']['/images/{job_id}/cancel']['post']['x-contract-notes'] = ['Cancela Full Analysis ou análise facial do próprio usuário, preservando checkpoints concluídos. Não cancela tarefas de visão single.']
    schema['x-websockets'] = [{
        'path': route.path,
        'authentication': 'Ticket descartável obtido em POST /transcribe/live/sessions; primeiro frame JSON '
            '{"type":"authenticate","protocol":1,"ticket":"..."}. A versão deve corresponder à sessão; não envie credenciais na URL.',
        'protocol': 'Protocolos 1 e 2 usam PCM s16le, 16 kHz, mono e cabeçalho little-endian '
            'seq:uint32/offset_samples:uint64. Protocolo 2 exige diarize=true e os gates de qualificação '
            'de diarização; consulte o guia de live. Controle finish/cancel em JSON.',
    } for route in routes if isinstance(route, APIWebSocketRoute)]
    return schema


# ---------------------------------------------------------------------------
# Refusals of the job-creating routes (Swagger "Responses")
# ---------------------------------------------------------------------------

_LOCATION_422 = ["FOLDER_LIMIT", "PROJECT_LIMIT", "PROJECT_REQUIRED", "PROJECT_ARCHIVED",
                 "INVALID_LOCATION", "INVALID_TAGS"]
_TIER_403 = {403: ["SERVICE_TIER_NOT_ALLOWED"]}  # spec 0025; no `wait` here, so never SERVICE_TIER_REQUIRES_ASYNC
_VALIDATION_422 = "FastAPI: `{\"detail\": [...], \"code\": \"FILE_MISSING\" | \"VALIDATION_ERROR\"}`"
_JOB_CREATION_ERRORS = {
    "upload": {
        400: ["FILE_EMPTY"],
        422: ["INVALID_FILE_FORMAT", *_LOCATION_422, "INVALID_TRANSCRIPTION_OPTIONS", "INVALID_CALLBACK_URL",
              "AUDIO_LANGUAGE_INVALID", "SERVICE_TIER_INVALID"],
        503: ["QUEUE_UNAVAILABLE", "DATABASE_UNAVAILABLE", "DIARIZATION_NOT_READY"],
        **_TIER_403,
    },
    "convert": {
        400: ["FILE_EMPTY", "INVALID_SOURCE_TYPE", "FILE_REQUIRED", "SOURCE_REQUIRED", "SOURCE_TOKEN_REQUIRED"],
        422: ["INVALID_FILE_FORMAT", *_LOCATION_422, "INVALID_TRANSCRIPTION_OPTIONS", "INVALID_CALLBACK_URL",
              "AUDIO_LANGUAGE_INVALID", "SERVICE_TIER_INVALID"],
        503: ["QUEUE_UNAVAILABLE", "DATABASE_UNAVAILABLE", "DIARIZATION_NOT_READY"],
        **_TIER_403,
    },
    "transcribe": {
        400: ["FILE_EMPTY"],
        422: ["UNSUPPORTED_MEDIA_FORMAT", "INVALID_OUTPUT_FORMAT", *_LOCATION_422, "INVALID_TRANSCRIPTION_OPTIONS",
              "INVALID_CALLBACK_URL", "AUDIO_LANGUAGE_INVALID", "SERVICE_TIER_INVALID"],
        503: ["TRANSCRIPTION_DISABLED", "QUEUE_UNAVAILABLE", "DATABASE_UNAVAILABLE", "DIARIZATION_NOT_READY"],
        **_TIER_403, 429: ["REQUEST_RATE_LIMITED"],
    },
}
_EXAMPLES = {
    400: ("FILE_EMPTY", "Arquivo enviado está vazio"),
    403: ("SERVICE_TIER_NOT_ALLOWED", "service_tier=priority exige a permissão engines.service_tier.priority."),
    413: ("FILE_TOO_LARGE", "Arquivo muito grande. Máximo: 50MB"),
    422: ("FOLDER_LIMIT", "Limite de 10000 pastas atingido neste projeto"),
    429: ("REQUEST_RATE_LIMITED", "Muitas tentativas. Tente novamente mais tarde."),
    500: ("JOB_CREATE_FAILED", "Erro ao criar job"),
    503: ("QUEUE_UNAVAILABLE", "Sistema de processamento indisponível"),
}


def job_creation_responses(route: str) -> dict:
    """`responses=` of /upload, /convert or /transcribe: the codes each status can carry."""
    codes = {**_JOB_CREATION_ERRORS[route], 413: ["FILE_TOO_LARGE"], 500: ["JOB_CREATE_FAILED"]}
    if route == "transcribe":
        example_422 = ("UNSUPPORTED_MEDIA_FORMAT", "Formato não suportado. MIME type: application/pdf, Extensão: .pdf. ...")
    else:
        example_422 = ("INVALID_FILE_FORMAT", "O conteúdo do arquivo não é PDF (assinatura ausente no início do arquivo)")
    out = {}
    for status in sorted(codes):
        description = "`{\"detail\": {\"code\", \"message\"}}`. `code`: " + ", ".join(f"`{c}`" for c in codes[status])
        if status == 422:
            description += ". Ou o 422 de validação do " + _VALIDATION_422
        code, message = example_422 if status == 422 else _EXAMPLES[status]
        out[status] = {"description": description,
                       "content": {"application/json": {"example": {"detail": {"code": code, "message": message}}}}}
    out[404] = {"description": "`project_id` / `folder_id` inexistente ou de outro usuário (texto, igual ao 404 de job)"}
    return out
