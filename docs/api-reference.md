# Referência completa dos endpoints

Gerado do OpenAPI da aplicação por `scripts/generate_api_docs.py`. Não edite este arquivo à mão.

API `1.26.0`: **155 operações HTTP** e **1 WebSocket(s)**.

Base pública de desenvolvimento: `https://dev.ingestify.ai/api`. Os caminhos abaixo são relativos à base.

Guias de imagem: [PT](https://dev.ingestify.ai/pt/docs/images) / [EN](https://dev.ingestify.ai/docs/images). [Swagger](https://dev.ingestify.ai/api/docs), [OpenAPI JSON](https://dev.ingestify.ai/api/openapi.json).

## Convenções

- JWT: `Authorization: Bearer <token>`; API key: `X-API-Key: <chave>`. Com ambos, vale o JWT nas rotas de usuário.
- Rotas que exigem sessão de administrador recusam API key, inclusive junto com JWT. Hosts internos usam a identidade própria.
- Jobs exigem projeto: `project` ou `project_id`, salvo API key vinculada. `folder`/`folder_id` são opcionais e mutuamente exclusivos.
- “Obrigatório” nas tabelas representa validação estrutural; regras condicionais estão nas notas e guias.
- As respostas listadas são as declaradas no contrato. Erros de autenticação, propriedade e infraestrutura podem acrescentar 401/403/404/409/413/429/503.
- Um esquema livre `{}` não promete campos fixos; consulte a descrição e o guia da funcionalidade para respostas dinâmicas.
- Erros HTTP geralmente usam `detail` (texto, objeto ou lista de validação). Falhas globais usam `error`, `detail` e `timestamp`.
- DELETE com 204 não tem corpo. Formatos TXT/VTT/SRT/PDF e SSE não devem ser interpretados como envelopes JSON.

## Índice

| Método | Caminho | Autorização | Resumo |
| --- | --- | --- | --- |
| POST | `/auth/register` | Público | Registrar usuário |
| GET | `/auth/setup` | Público | Estado da instalação (root pendente) |
| POST | `/auth/login` | Público | Fazer login |
| POST | `/auth/refresh` | JWT | Renovar token JWT |
| GET | `/auth/me` | JWT ou API key | Usuário autenticado |
| GET | `/auth/me/remote-spend` | JWT ou API key | Meu gasto remoto no período |
| GET | `/api-keys/` | JWT ou API key | Listar API keys |
| POST | `/api-keys/` | JWT ou API key | Criar API key |
| GET | `/api-keys/current` | JWT ou API key | A API key deste pedido |
| PATCH | `/api-keys/{key_id}` | JWT ou API key | Vincular API key a um projeto ou mudar seu nível de serviço |
| DELETE | `/api-keys/{key_id}` | JWT ou API key | Revogar API key |
| GET | `/admin/stats` | Administrador (JWT ou API key) | Estatísticas do sistema |
| GET | `/admin/jobs/stuck` | Administrador (JWT ou API key) | Listar jobs travados |
| POST | `/admin/jobs/recover-stuck` | Administrador (JWT ou API key) | Recuperar jobs travados |
| POST | `/admin/jobs/{job_id}/retry-all-failed` | Administrador (JWT ou API key) | Refazer todas as páginas com falha de um job |
| POST | `/admin/cleanup` | Administrador (JWT ou API key) | Limpar jobs antigos |
| GET | `/admin/health/monitoring` | Administrador (JWT ou API key) | Saúde do monitoramento |
| GET | `/admin/broker/unacked` | Administrador (JWT ou API key) | Listar mensagens não confirmadas do broker |
| GET | `/admin/docling/cold-starts` | Administrador (JWT ou API key) | Cold starts do Docling por hora e por worker |
| POST | `/admin/broker/unacked/{delivery_tag}/requeue` | Administrador (JWT ou API key) | Reenfileirar mensagem órfã do broker |
| GET | `/admin/users` | Administrador (JWT ou API key) | Listar usuários com uso |
| GET | `/admin/users/{user_id}` | Administrador (JWT ou API key) | Detalhar usuário |
| GET | `/admin/users/{user_id}/stats` | Administrador (JWT ou API key) | Estatísticas do usuário no período |
| POST | `/admin/users/{user_id}/stats/refresh` | Administrador (JWT ou API key) | Forçar o recálculo das estatísticas do usuário |
| GET | `/admin/users/{user_id}/stats/refresh` | Administrador (JWT ou API key) | Estado do recálculo forçado das estatísticas do usuário |
| GET | `/admin/users/{user_id}/remote-spend` | Administrador (JWT ou API key) | Gasto remoto do usuário no período |
| PUT | `/admin/users/{user_id}/remote-spend` | Administrador (somente JWT) | Definir teto mensal de gasto remoto do usuário |
| GET | `/images/faces/capabilities` | JWT ou API key | Modelos, parâmetros e prontidão da análise facial |
| POST | `/images/faces` | JWT ou API key | Detectar rostos e expressões (JSON base64) |
| POST | `/images/faces/upload` | JWT ou API key | Detectar rostos e expressões (multipart) |
| POST | `/datalakes/discover` | JWT ou API key | Descobrir conexão de datalake |
| POST | `/datalakes/buckets` | JWT ou API key | Criar bucket |
| POST | `/datalakes/partition-preview` | JWT ou API key | Prévia do particionamento |
| GET | `/datalakes` | JWT ou API key | Listar conexões de datalake |
| POST | `/datalakes` | JWT ou API key | Criar conexão de datalake |
| PATCH | `/datalakes/{connection_id}` | JWT ou API key | Atualizar conexão de datalake |
| DELETE | `/datalakes/{connection_id}` | JWT ou API key | Excluir conexão de datalake |
| GET | `/datalakes/{connection_id}/buckets` | JWT ou API key | Listar buckets da conexão |
| POST | `/datalakes/{connection_id}/test` | JWT ou API key | Testar conexão de datalake |
| GET | `/datalakes/{connection_id}/objects` | JWT ou API key | Listar objetos da conexão |
| GET | `/jobs/{job_id}/datalake` | JWT ou API key | Estado da entrega no datalake |
| POST | `/jobs/{job_id}/datalake/retry` | JWT ou API key | Refazer entrega no datalake |
| POST | `/images/describe` | JWT ou API key | Descrever imagem (JSON base64) |
| POST | `/images/analyze` | JWT ou API key | Executar tarefa de visão (JSON base64) |
| POST | `/images/analyze/upload` | JWT ou API key | Executar tarefa de visão (multipart) |
| POST | `/images/describe/upload` | JWT ou API key | Descrever imagem (multipart) |
| POST | `/images/ocr` | JWT ou API key | OCR de imagem (JSON base64) |
| POST | `/images/ocr/upload` | JWT ou API key | OCR de imagem (multipart) |
| GET | `/images/capabilities` | JWT ou API key | Estado do subsistema de visão |
| POST | `/images/{job_id}/cancel` | JWT ou API key | Cancelar análise composta de imagem |
| GET | `/tags` | JWT ou API key | Listar as tags do usuário |
| PUT | `/jobs/{job_id}/tags` | JWT ou API key | Definir as tags de um job |
| GET | `/webhooks/signing-secret` | JWT ou API key | Segredo de assinatura dos webhooks |
| GET | `/admin/routing` | Administrador (JWT ou API key) | Rotas por funcionalidade e backlog |
| PUT | `/admin/routing/{feature}` | Administrador (somente JWT) | Criar ou substituir a rota de uma funcionalidade |
| DELETE | `/admin/routing/{feature}` | Administrador (somente JWT) | Remover rota (volta ao caminho padrão) |
| GET | `/admin/engines/status` | Administrador (JWT ou API key) | Dispatcher, trabalho em andamento e backlog |
| GET | `/admin/engines/usage-stats` | Administrador (JWT ou API key) | Estatísticas de execução por engine ou worker |
| GET | `/admin/engines/workers` | Administrador (JWT ou API key) | Engines e workers que executaram trabalho (filtro da lista de jobs) |
| GET | `/admin/engines/usage` | Administrador (JWT ou API key) | Tentativas de execução de um job |
| GET | `/admin/engine-adapters` | JWT | Adaptadores de engine, GPUs e limites |
| GET | `/admin/engines` | JWT | Listar engines |
| POST | `/admin/engines` | Administrador (somente JWT) | Criar conexão de engine |
| GET | `/admin/engines/{engine_id}` | JWT | Detalhar engine |
| GET | `/admin/gpus` | Administrador (JWT ou API key) | GPUs físicas: declaradas, detectadas e VRAM |
| PUT | `/admin/engines/{engine_id}/features/{feature}` | Administrador (somente JWT) | Configurar funcionalidade em uma engine |
| DELETE | `/admin/engines/{engine_id}/features/{feature}` | Administrador (somente JWT) | Remover funcionalidade de uma engine |
| PUT | `/admin/engines/{engine_id}/gpus` | Administrador (somente JWT) | Declarar as GPUs físicas da engine local |
| POST | `/admin/engines/{engine_id}/test` | Administrador (somente JWT) | Testar credenciais e implantação da engine (sem GPU) |
| POST | `/admin/engines/{engine_id}/activate` | Administrador (somente JWT) | Ativar engine no dispatcher |
| POST | `/admin/engines/{engine_id}/pause` | Administrador (somente JWT) | Pausar engine (o trabalho em andamento termina) |
| POST | `/admin/engines/{engine_id}/reset-health` | Administrador (somente JWT) | Zerar falhas registradas da engine |
| PUT | `/admin/engines/{engine_id}/budget` | Administrador (somente JWT) | Definir teto de gasto da engine por período |
| PUT | `/admin/engines/{engine_id}/credentials` | JWT | Substituir credenciais da engine (somente escrita) |
| DELETE | `/admin/engines/{engine_id}/credentials` | JWT | Apagar credenciais da engine |
| GET | `/admin/engines/{engine_id}/benchmarks` | Administrador (JWT ou API key) | Benchmarks e velocidade aprendida da engine |
| POST | `/admin/engines/{engine_id}/reconcile` | Administrador (somente JWT) | Conciliar gasto da engine com o provedor |
| POST | `/admin/engines/test-all` | Administrador (somente JWT) | Testar todas as engines remotas (sem GPU) |
| GET | `/admin/access/me` | JWT | Meu acesso às engines |
| GET | `/admin/execution-profiles` | JWT | Listar perfis de execução |
| POST | `/admin/execution-profiles` | JWT | Criar perfil de execução |
| GET | `/admin/execution-profiles/{id}` | JWT | Detalhar perfil de execução |
| PUT | `/admin/execution-profiles/{id}` | JWT | Atualizar metadados do perfil de execução |
| POST | `/admin/execution-profiles/{id}/revisions` | JWT | Criar revisão do perfil de execução |
| POST | `/admin/execution-profiles/{id}/publish` | JWT | Publicar revisão do perfil de execução |
| POST | `/admin/execution-profiles/{id}/archive` | JWT | Arquivar perfil de execução |
| POST | `/admin/engines/{id}/runtime-profile/bind` | JWT | Vincular perfil publicado ao runtime da engine |
| POST | `/admin/engines/{id}/runtime-profile/import` | JWT | Importar perfil do runtime da engine |
| GET | `/admin/access/policies` | JWT | Listar políticas de acesso |
| POST | `/admin/access/policies` | JWT | Criar política de acesso |
| POST | `/admin/access/policies/{id}/revisions` | JWT | Revisar política de acesso |
| GET | `/admin/access/roles` | JWT | Listar papéis de engines |
| GET | `/admin/access/subjects` | JWT | Listar sujeitos de acesso |
| GET | `/admin/access/grants` | JWT | Listar concessões de engines |
| POST | `/admin/access/grants` | JWT | Conceder papel de engines |
| POST | `/admin/access/grants/{id}/revoke` | JWT | Revogar concessão de engines |
| GET | `/admin/access/engine-attributes` | JWT | Listar atributos de ambiente das engines |
| PUT | `/admin/access/engine-attributes/{id}` | JWT | Classificar ambiente da engine |
| GET | `/admin/access/resources` | JWT | Listar recursos qualificados |
| PUT | `/admin/access/resources` | JWT | Qualificar recurso |
| GET | `/admin/execution-profile-hosts` | JWT | Listar hosts de perfis de execução |
| GET | `/admin/access/installation-principals` | JWT | Listar principais da instalação |
| POST | `/admin/access/installation-principals` | JWT | Criar principal da instalação |
| PUT | `/admin/access/installation-principals/{id}` | JWT | Alterar estado de principal da instalação |
| PUT | `/admin/access/subjects/{id}/state` | JWT | Alterar estado de sujeito de acesso |
| POST | `/transcribe/url` | JWT ou API key | Transcrever áudio ou vídeo de uma URL |
| GET | `/iam/permissions` | JWT ou API key | Catálogo de permissões e papéis gerenciados |
| POST | `/iam/check` | JWT ou API key | Verificar permissões de plataforma do chamador |
| GET | `/admin/iam/bindings` | Administrador (JWT ou API key) | Listar vínculos de plataforma e de engines |
| POST | `/admin/iam/bindings` | Administrador (somente JWT) | Conceder papel de plataforma ou de engines |
| POST | `/admin/iam/bindings/{binding_id}/revoke` | Administrador (somente JWT) | Revogar vínculo de plataforma ou de engines |
| GET | `/admin/engine-control-adapters` | JWT | Listar adaptadores de controle de engine |
| GET | `/admin/engines/{engine_id}/capabilities` | JWT | Capacidades da engine |
| GET | `/admin/model-profiles` | JWT | Listar perfis de modelo |
| GET | `/admin/engines/{engine_id}/runtime-profile` | JWT | Ler perfil de runtime da engine |
| PUT | `/admin/engines/{engine_id}/runtime-profile` | Administrador (somente JWT) | Gravar perfil de runtime da engine |
| GET | `/admin/engines/{engine_id}/runtime-status` | JWT | Estado do runtime da engine |
| POST | `/admin/engines/{engine_id}/operation-plans` | JWT | Planejar operação na engine |
| POST | `/admin/engines/{engine_id}/operations` | JWT | Executar operação na engine |
| GET | `/admin/engine-operations` | JWT | Histórico de operações de engine |
| GET | `/admin/engine-operations/{operation_id}` | JWT | Detalhar operação de engine |
| GET | `/admin/engine-operations/{operation_id}/events` | JWT | Eventos da operação de engine |
| POST | `/admin/engine-operations/{operation_id}/cancel` | JWT | Cancelar operação de engine |
| GET | `/admin/engine-operations/{operation_id}/stream` | JWT | Acompanhar operação de engine (SSE) |
| POST | `/admin/engine-operations/{operation_id}/recover` | JWT | Recuperar operação de engine |
| POST | `/internal/engine-hosts/{host_id}/heartbeat` | X-Engine-Host-Token do host | Heartbeat do host de engine |
| GET | `/internal/engine-hosts/{host_id}/next` | X-Engine-Host-Token do host | Próxima operação para o host |
| GET | `/internal/engine-hosts/{host_id}/operations/{op_id}/check` | X-Engine-Host-Token do host | Verificar se a operação ainda vale |
| POST | `/internal/engine-hosts/{host_id}/operations/{op_id}/events` | X-Engine-Host-Token do host | Enviar evento da operação |
| POST | `/internal/engine-hosts/{host_id}/operations/{op_id}/result` | X-Engine-Host-Token do host | Enviar resultado da operação |
| GET | `/projects` | JWT ou API key | Listar projetos com contagens |
| GET | `/projects/resolve` | JWT ou API key | Resolver nome de projeto |
| GET | `/projects/{project_id}/folders/resolve` | JWT ou API key | Resolver nome de pasta do projeto |
| GET | `/transcribe/live/sessions/availability` | JWT ou API key | Disponibilidade da transcrição ao vivo |
| POST | `/transcribe/live/sessions` | JWT ou API key | Criar sessão de transcrição ao vivo |
| GET | `/transcribe/live/sessions/{job_id}` | JWT ou API key | Estado da sessão ao vivo |
| DELETE | `/transcribe/live/sessions/{job_id}` | JWT ou API key | Cancelar sessão ao vivo |
| POST | `/upload` | JWT ou API key | Enviar e converter arquivo |
| POST | `/transcribe` | JWT ou API key | Transcrever áudio ou vídeo (STT, legendas VTT/SRT) |
| POST | `/convert` | JWT ou API key | Converter documento (arquivo, URL, Drive ou Dropbox) |
| GET | `/jobs/{job_id}` | JWT ou API key | Estado do job |
| DELETE | `/jobs/{job_id}` | JWT ou API key | Excluir job |
| DELETE | `/jobs/{job_id}/source` | JWT ou API key | Apagar o arquivo original do job |
| GET | `/jobs/{job_id}/result` | JWT ou API key | Resultado do job |
| GET | `/jobs/{job_id}/assets/{name}` | JWT ou API key | Baixar imagem extraída ou página renderizada |
| GET | `/jobs/{job_id}/transcript/partial` | JWT ou API key | Transcrição parcial em andamento |
| GET | `/jobs/{job_id}/pages` | JWT ou API key | Listar páginas do job |
| GET | `/jobs/{job_id}/pages/{page_number}/status` | JWT ou API key | Estado de uma página |
| GET | `/jobs/{job_id}/pages/{page_number}/result` | JWT ou API key | Resultado de uma página |
| GET | `/jobs` | JWT ou API key | Listar jobs do usuário (ou de todos, para administradores) |
| GET | `/search` | JWT ou API key | Buscar jobs por conteúdo |
| POST | `/jobs/{job_id}/pages/{page_number}/retry` | JWT ou API key | Refazer página com falha |
| GET | `/jobs/{job_id}/pages/{page_number}/pdf` | JWT ou API key | URL temporária do PDF de uma página |
| GET | `/health` | Público | Verificar saúde da API |
| GET | `/` | Público | Identificação da API |

## Authentication

Registro, login, renovação do JWT, usuário atual e o estado de primeira instalação (root).

### POST /auth/register

Registrar usuário

Autorização: **Público**. Operation ID: `register_auth_register_post`.

Register a new user

## Request Body:
```json
{
  "email": "user@example.com",
  "username": "testuser",
  "password": "Test123"
}
```

## Returns:
User object with id, email, username, is_active, created_at, is_admin

The first account of an installation without root becomes its root user
(spec 0019); see GET /auth/setup. `setup_token` is only read for that account.

## Errors:
- 400: Email or username already exists
- 403: ROOT_SETUP_TOKEN_REQUIRED / ROOT_SETUP_TOKEN_INVALID (root account only)
- 429: Too many registrations from this IP

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [UserCreate](#model-usercreate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `email` | sim | string |  |  |
| `username` | sim | string | minLength=3; maxLength=50 |  |
| `password` | sim | string | minLength=8; maxLength=20 |  |
| `setup_token` | não | string / null |  | Installation setup token; only read when creating the root user |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | [UserResponse](#model-userresponse) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /auth/setup

Estado da instalação (root pendente)

Autorização: **Público**. Operation ID: `setup_status_auth_setup_get`.

Whether this installation still needs its root user (spec 0019).

`root_pending` is true only for a brand-new installation (no users): the next
registration becomes root. An installation with users but no root keeps plain
registrations; an operator designates root with `make_admin.py --root`.
Public on purpose: the registration screen uses it to explain that the account
becomes root and whether a setup token is needed. Reveals nothing else.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [SetupStatus](#model-setupstatus) | Successful Response |

### POST /auth/login

Fazer login

Autorização: **Público**. Operation ID: `login_auth_login_post`.

Login with username/email and password (OAuth2 compatible)

## Request Body (form-urlencoded):
- username: testuser (or email)
- password: Test123

## Returns:
```json
{
  "access_token": "eyJ...",
  "token_type": "bearer"
}
```

## Usage:
Use the access_token in subsequent requests:
```
Authorization: Bearer eyJ...
```

## Errors:
- 401: Invalid credentials
- 429: Too many attempts (per IP, or too many failures for this account)

Corpo obrigatório: sim.

Content-Type: `application/x-www-form-urlencoded`. Esquema: [Body_login_auth_login_post](#model-body_login_auth_login_post).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `username` | sim | string |  |  |
| `password` | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [Token](#model-token) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /auth/refresh

Renovar token JWT

Autorização: **JWT**. Operation ID: `refresh_token_auth_refresh_post`.

Troca um JWT ainda válido por um novo, com validade renovada.

É o "heartbeat" do frontend: enquanto a pessoa usa o app, a sessão é
renovada antes de expirar; parada por mais que `JWT_EXPIRATION_MINUTES`,
ela expira e o login é pedido de novo.

Só aceita `Authorization: Bearer <jwt>`. Uma API key não vira sessão.

## Erros:
- 401: token ausente, expirado ou inválido, ou usuário inativo

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [Token](#model-token) | Successful Response |

### GET /auth/me

Usuário autenticado

Autorização: **JWT ou API key**. Operation ID: `get_current_user_info_auth_me_get`.

Get information about the currently authenticated user

## Headers Required:
```
Authorization: Bearer <token>
```
or
```
X-API-Key: <api_key>
```

## Returns:
User object with id, email, username, is_active, created_at, is_admin, and:
- `permissions`: flat list, the 0009 engine permissions plus the platform/IAM
  permissions the caller holds under the current IAM_MODE (spec 0014 CA12)
- `bootstrap`: emergency access (the is_admin column or ADMIN_USER_IDS)
- `platform_roles`: managed roles held through active bindings

## Errors:
- 401: Not authenticated or invalid token/API key

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [UserResponse](#model-userresponse) | Successful Response |

### GET /auth/me/remote-spend

Meu gasto remoto no período

Autorização: **JWT ou API key**. Operation ID: `get_my_remote_spend_auth_me_remote_spend_get`.

O gasto do próprio usuário em engines remotas (pagas) no período de orçamento atual e o teto que vale
para ele em cada funcionalidade com engine remota. Mesmo formato de
`GET /admin/users/{user_id}/remote-spend`; só lê os dados de quem chama.

- `committed_usd` = `settled_usd` (liquidado) + `reserved_usd` (reservado em andamento): é o valor
  comparado com o teto antes de cada execução remota.
- `committed_weighted_usd`: a mesma soma com cada execução multiplicada pelo `cap_weight` do seu nível de
  serviço (`priority` pesa 2 por padrão). Com os níveis de serviço ligados, é este o valor comparado com o
  teto.
- `features[].limit_usd`: o teto efetivo (`override_usd` definido por um admin, senão o
  `user_period_limit_usd` da rota; `null` = sem teto por usuário; `0` = não roda remoto).
- O período é o da engine remota (dia de corte e fuso dela); com corte no dia 1, o mês do calendário.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [RemoteSpend](#model-remotespend) | Successful Response |

## Projects

Projetos e pastas que organizam os jobs; resolução de nomes para *get-or-add*.

### GET /projects

Listar projetos com contagens

Autorização: **JWT ou API key**. Operation ID: `list_projects_projects_get`.

Os projetos do usuário, com contagens de jobs MAIN, os mais recentes primeiro
(`last_job_at` desc, depois nome). `?include=folders` traz as pastas de cada
projeto, com contagem.

As contagens vêm de um único `GROUP BY project_id, folder_id, status`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `include` | query | não | string / null |  | `folders` inclui as pastas de cada projeto |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [ProjectListResponse](#model-projectlistresponse) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /projects/resolve

Resolver nome de projeto

Autorização: **JWT ou API key**. Operation ID: `resolve_project_name_projects_resolve_get`.

Diz, sem criar nada, se `name` é um projeto existente (pela regra de
normalização do backend: `reuniao` casa com "Reunião") ou se seria criado.

`{"valid": true, "match": {"id", "name"}}`, `{"valid": true, "match": null}`
ou `{"valid": false, "error": "..."}`. Sempre 200.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `name` | query | sim | string |  | O texto digitado |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [NameResolveResponse](#model-nameresolveresponse) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /projects/{project_id}/folders/resolve

Resolver nome de pasta do projeto

Autorização: **JWT ou API key**. Operation ID: `resolve_folder_name_projects__project_id__folders_resolve_get`.

Igual a `GET /projects/resolve`, para uma pasta do projeto. Projeto alheio: 404.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `project_id` | path | sim | string |  |  |
| `name` | query | sim | string |  | O texto digitado |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [NameResolveResponse](#model-nameresolveresponse) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## Conversion

Criar jobs (upload, conversão por URL/Drive/Dropbox, transcrição), acompanhar estado, páginas e resultado, buscar, excluir jobs e apagar os arquivos de origem.

### GET /webhooks/signing-secret

Segredo de assinatura dos webhooks

Autorização: **JWT ou API key**. Operation ID: `get_signing_secret_webhooks_signing_secret_get`.

Segredo com que o receptor verifica o cabeçalho `X-Ingestify-Signature` dos
webhooks de conclusão (`callback_url`). Um por usuário, estável: não há como
gerar outro nem como lê-lo de volta pelos eventos. Trate como senha.

A assinatura é `HMAC-SHA256(secret, "{t}.{corpo}")` em hexadecimal, com `t` o
timestamp (segundos) do cabeçalho `t=<t>,v1=<hex>`. Recuse eventos com `t`
muito antigo (ex.: mais de 5 minutos). Exemplos em Python e Node:
docs/features/webhooks.md.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [SigningSecretResponse](#model-signingsecretresponse) | Successful Response |

### POST /transcribe/url

Transcrever áudio ou vídeo de uma URL

Autorização: **JWT ou API key**. Operation ID: `transcribe_media_url_transcribe_url_post`.

Transcrever o áudio ou vídeo que uma URL pública entrega.

A resposta traz o `job_id` na hora; o servidor baixa o arquivo depois. Acompanhe em
`GET /jobs/{job_id}` e leia o texto em `GET /jobs/{job_id}/result`, como num job do
`POST /transcribe`. Um arquivo que não pôde ser baixado, que passa do limite de tamanho
ou que não é áudio nem vídeo faz o job terminar `failed`, com o motivo em `error`.

## URL
Tem de entregar o arquivo de mídia. Páginas com player (YouTube, Drive, Dropbox) não
funcionam, nem endereços que não são públicos. Uma URL assinada é aceita: a query não é
gravada com o job nem aparece nas respostas.

## Pedido repetido
O mesmo pedido (URL, projeto e opções) devolve o job que já existe, sem mudá-lo, com
`duplicate: true`, enquanto ele não termina ou se foi criado há menos de 10 minutos. Um
job que falhou ou foi cancelado não conta: o reenvio cria outro.

## Erros
Toda recusa traz um `code`. Um campo desconhecido responde 422.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [TranscribeUrlRequest](#model-transcribeurlrequest).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `url` | sim | string |  | URL http(s) pública do arquivo de áudio ou vídeo, até 2048 caracteres. Tem de entregar o próprio arquivo, não uma página com player |
| `name` | não | string / null |  | Nome de identificação (padrão: nome do arquivo na URL) |
| `tags` | não | array de string / null |  | Tags do job. Viram minúsculas |
| `language` | não | string / null |  | Código do idioma (ex.: 'pt'). Omitido: detecta |
| `include_timestamps` | não | boolean | default=true | Incluir marcadores de tempo na transcrição |
| `include_word_timestamps` | não | boolean | default=false | Incluir o tempo de cada palavra |
| `output_format` | não | string | default="markdown" | Formato padrão do resultado: markdown, vtt, srt, txt ou json |
| `purge_source` | não | boolean | default=false | Apagar o arquivo baixado quando a transcrição terminar |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina, só com metadados. Hosts locais, redes privadas e credenciais na URL são recusados. Um pedido repetido com outra URL cria outro job. Detalhes: docs/features/webhooks.md |
| `diarize` | não | boolean / null |  | Identificar falantes; omitido usa o padrão do servidor |
| `min_speakers` | não | integer / null |  |  |
| `max_speakers` | não | integer / null |  |  |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [JobCreatedResponse](#model-jobcreatedresponse) | Successful Response |
| 400 | — | objeto livre | `{"detail": {"code", "message"}}`. `code`: `USER_INACTIVE`, `VALIDATION_ERROR` |
| 401 | — | objeto livre | `{"detail": {"code", "message"}}`. `code`: `NOT_AUTHENTICATED` |
| 403 | — | objeto livre | `{"detail": {"code", "message"}}`. `code`: `SERVICE_TIER_NOT_ALLOWED`, `API_KEY_SCOPE_DENIED` |
| 404 | — | objeto livre | `{"detail": {"code", "message"}}`. `code`: `PROJECT_NOT_FOUND`, `FOLDER_NOT_FOUND` |
| 422 | — | objeto livre | `{"detail": {"code", "message"}}`. `code`: `INVALID_MEDIA_URL`, `INVALID_OUTPUT_FORMAT`, `INVALID_TAGS`, `PROJECT_REQUIRED`, `PROJECT_ARCHIVED`, `PROJECT_LIMIT`, `FOLDER_LIMIT`, `INVALID_LOCATION`, `AUDIO_LANGUAGE_INVALID`, `INVALID_TRANSCRIPTION_OPTIONS`, `INVALID_CALLBACK_URL`, `SERVICE_TIER_INVALID`. Corpo inválido: `{"detail": [...], "code": "VALIDATION_ERROR"}` |
| 429 | — | objeto livre | `{"detail": {"code", "message"}}`. `code`: `REQUEST_RATE_LIMITED` |
| 503 | — | objeto livre | `{"detail": {"code", "message"}}`. `code`: `TRANSCRIPTION_DISABLED`, `DIARIZATION_NOT_READY`, `QUEUE_UNAVAILABLE`, `DATABASE_UNAVAILABLE` |

### POST /upload

Enviar e converter arquivo

Autorização: **JWT ou API key**. Operation ID: `upload_and_convert_upload_post`.

Upload direto de arquivo para conversão

Este endpoint é dedicado exclusivamente para upload de arquivos.
Use os outros endpoints para converter de URL, Google Drive ou Dropbox.

## Parâmetros:
- `file`: Arquivo para upload
- `name`: Nome de identificação opcional (se não fornecido, usa o nome do arquivo)
- `docling_preset`: Quality/speed preset (apenas para PDFs):
  - **fast** (padrão): Conversão rápida, apenas texto (~35s/MB)
    - OCR: Desligado | Images: Desligadas | Tables: Ligadas
  - **balanced**: Velocidade moderada, extrai imagens (~70-105s/MB)
    - OCR: Desligado | Images: Ligadas | Tables: Ligadas
  - **quality**: Máxima qualidade, inclui OCR para documentos escaneados (~350s/MB)
    - OCR: Ligado | Images: Ligadas | Tables: Ligadas
- `purge_source`: Se `true`, apaga os arquivos de origem (o arquivo enviado e os
  PDFs por página) quando o job termina — `completed`, ou `failed`/`partial` depois
  das tentativas automáticas — e fica só o resultado. Veja "Arquivos de origem".
- `image_mode`: `none` (padrão) ou `referenced` (figuras viram PNGs referenciados
  no markdown). Veja "Imagens".
- `page_images`: `true` renderiza cada página do PDF como PNG. Veja "Imagens".

## Imagens (`image_mode`, `page_images`)
- `image_mode=referenced`: cada figura encontrada pelo Docling vira um PNG e o
  markdown troca o placeholder `<!-- image -->` por
  `![Image](/jobs/{job_id}/assets/p0001-img01-<sha12>.png)` (caminho relativo na API).
- `page_images=true`: cada página do PDF vira um PNG (kind `page`), fora do markdown.
- `GET /jobs/{job_id}/result` traz `assets` (`name`, `kind`, `page`, `bbox`, `sha256`,
  `mime`, `width`, `height`, `size_bytes`, `url`), em ordem de página, e
  `assets_skipped` (figuras pequenas demais ou além dos limites do job).
- Baixe cada uma com `GET /jobs/{job_id}/assets/{name}` (mesma autenticação).
- PDF de várias páginas: as imagens de todas as páginas ficam no job principal.
- Com `purge_source=true` as imagens não são apagadas no fim do job: ficam
  `ASSET_RETENTION_SECONDS` (padrão 1 h; `GET /jobs/{job_id}` informa
  `assets_expire_at`) e então são apagadas; `DELETE /jobs/{job_id}/source` apaga na hora.
- O mesmo arquivo com outro `image_mode`/`page_images` é outro job (não é duplicata).

```bash
curl -X POST http://localhost:8000/upload \
  -H "X-API-Key: your-api-key" \
  -F "file=@apostila.pdf" -F "project=Cursos" \
  -F "image_mode=referenced" -F "page_images=true" -F "purge_source=true"
```

## Descrição e OCR das figuras (`describe_images`, `ocr_images`)
- `describe_images=true`: cada figura (PictureItem do Docling; nunca as páginas
  renderizadas) é descrita pelo Florence-2 no worker de visão. **As descrições saem
  em inglês** por enquanto. `ocr_images=true`: o texto dentro da figura é lido (`<OCR>`).
- No markdown, na posição de cada figura (ordem do documento):
  ```
  ![Image](/jobs/{job_id}/assets/p0001-img01-<sha12>.png)   (só com image_mode=referenced)

  > **Figure (description, English):** A bar chart comparing ...
  > **Text in figure (OCR):** Revenue 2024
  ```
  Com `image_mode=none` o placeholder `<!-- image -->` é trocado pelo blockquote.
  Linha sem texto é omitida; figura sem nenhum texto fica como estava.
- Imagens idênticas (mesmo sha256, no documento inteiro) vão ao modelo uma vez só.
  Figuras menores que `CONVERSION_ASSET_MIN_PX`, além de `CONVERSION_FIGURE_MAX_COUNT`
  (padrão 50 imagens únicas) ou cuja análise falhou ficam sem texto e são contadas
  em `figures_skipped`; nunca derrubam o job.
- O job fica `processing` (progresso acima de 90%) até o texto entrar no markdown.
  `GET /jobs/{job_id}/result` traz `figures_described`, `figures_ocr`,
  `figures_skipped` e, em cada item de `assets`, `description` / `ocr_text`.
- `purge_source` só roda depois disso. Outra combinação dessas opções é outro job
  (não é duplicata).

```bash
curl -X POST http://localhost:8000/upload \
  -H "X-API-Key: your-api-key" \
  -F "file=@relatorio.pdf" -F "project=Relatórios" \
  -F "image_mode=referenced" -F "describe_images=true" -F "ocr_images=true"
```

## Arquivos de origem (`purge_source`)
- O que é apagado: o arquivo enviado (MinIO `uploads/...` e cópia local) e, num
  PDF de várias páginas, os PDFs por página (`/jobs/{job_id}/pages/{n}/pdf`
  passa a responder 410 `SOURCE_PURGED`). O markdown (inteiro e por página) fica.
- Quando: ao terminar `completed`, ou `failed`/`partial` depois de esgotados os
  retries automáticos; nunca enquanto houver retry ou página na fila. Depois
  disso o retry manual de página responde 409 `SOURCE_NOT_AVAILABLE`.
- `GET /jobs/{job_id}` informa `source_available`, `source_deleted_at` e
  `source_deletable`. Para apagar depois: `DELETE /jobs/{job_id}/source`.
- Arquivo repetido no mesmo projeto: com `purge_source=true` a resposta traz o
  job existente com `duplicate: true` e ele passa a apagar a origem (na hora, se
  já terminou; `source_available` diz o resultado). Com `false`, um job existente
  cuja origem foi (ou será) apagada não é reaproveitado: um job novo é criado.

```bash
curl -X POST http://localhost:8000/upload \
  -H "X-API-Key: your-api-key" \
  -F "file=@contrato.pdf" \
  -F "project=Cliente X" \
  -F "purge_source=true"
```

## Formatos suportados
PDF, DOCX, DOC, HTML, PPTX, XLSX, RTF, ODT

## Retorno
Retorna imediatamente um `job_id` para consultar o progresso via `/jobs/{job_id}`,
e onde o job ficou (`project`, `folder`)

## Erros
Toda recusa traz `{"detail": {"code", "message"}}`; decida pelo `code` (lista
completa por status em *Responses*, abaixo). Só `QUEUE_UNAVAILABLE` e
`JOB_CREATE_FAILED` vêm depois de o job existir; ele fica `failed`.
- 422 `INVALID_FILE_FORMAT`: o conteúdo contradiz a extensão (PDF sem `%PDF-` no
  primeiro 1 KB; DOCX/PPTX/XLSX/ODT/ODS/ODP que não é ZIP; DOC/PPT/XLS que não é
  OLE; RTF sem `{\rtf`). Reenviar o mesmo arquivo não adianta.
- 422 `FILE_MISSING` (validação do FastAPI: `{"detail": [...], "code": "FILE_MISSING"}`):
  o campo `file` não chegou, em geral um upload cortado no meio. Reenvie.
- 422 `FOLDER_LIMIT` / `PROJECT_LIMIT`: teto de `MAX_FOLDERS_PER_PROJECT` (padrão
  10000) / `MAX_PROJECTS_PER_USER` atingido.
- 400 `FILE_EMPTY`, 413 `FILE_TOO_LARGE` (`MAX_FILE_SIZE_MB`).
- 503 `QUEUE_UNAVAILABLE` / `DATABASE_UNAVAILABLE`: temporário, tente de novo.

## Exemplos:
```bash
# Fast mode (default)
curl -X POST http://localhost:8000/upload       -H "X-API-Key: your-api-key"       -F "file=@documento.pdf"       -F "project=Cliente X"

# Quality mode with OCR
curl -X POST http://localhost:8000/upload       -H "X-API-Key: your-api-key"       -F "file=@documento_escaneado.pdf"       -F "docling_preset=quality"
```

Corpo obrigatório: sim.

Content-Type: `multipart/form-data`. Esquema: [Body_upload_and_convert_upload_post](#model-body_upload_and_convert_upload_post).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `file` | sim | string (binary) |  | Arquivo para conversão (PDF, DOCX, HTML, etc.) |
| `name` | não | string / null |  | Nome de identificação (opcional, padrão: nome do arquivo) |
| `tags` | não | string / null |  | Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente. |
| `docling_preset` | não | string / null | default="fast" | Quality/speed preset for PDF conversion: 'fast' (~35s/MB, text-only), 'balanced' (~70-105s/MB, with images), 'quality' (~350s/MB, with OCR) |
| `diarize` | não | boolean / null |  | Identificar falantes; omitido usa o padrão do provider |
| `min_speakers` | não | integer / null |  |  |
| `max_speakers` | não | integer / null |  |  |
| `language` | não | string / null |  | Idioma para áudio/vídeo; omitido detecta automaticamente |
| `include_word_timestamps` | não | boolean / null |  |  |
| `purge_source` | não | boolean | default=false | Se true, apaga os arquivos de origem do job — o arquivo enviado (MinIO e cópia local) e, num PDF dividido, os PDFs por página — quando o job termina: `completed`, ou `failed`/`partial` depois de esgotadas as tentativas automáticas (nunca enquanto houver retry ou página na fila). O resultado (markdown, markdown por página) fica. Depois disso o retry manual de página não é mais possível. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Arquivo repetido no mesmo projeto: com true o job existente é devolvido (`duplicate: true`) e passa a apagar a origem (na hora, se já terminou); com false um job existente cuja origem foi (ou será) apagada não é reaproveitado e um job novo é criado. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job principal termina (`job.completed`, `job.failed` ou `job.partial`): só metadados, nunca o markdown (busque-o em GET /jobs/{job_id}/result). A assinatura está em `X-Ingestify-Signature` e o segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Arquivo repetido: o job existente passa a notificar esta URL (na hora, se já terminou). Detalhes: docs/features/webhooks.md |
| `image_mode` | não | string | default="none"; enum=["none", "referenced"] | Imagens do documento (PDF, DOCX...). `none` (padrão): como sempre, o markdown traz `<!-- image -->` no lugar de cada figura e nenhuma imagem é guardada. `referenced`: cada figura vira um PNG (`assets` em GET /jobs/{job_id}/result, kind `picture`, com página, bbox, sha256 e tamanho) e o markdown a referencia: `![Image](/jobs/{job_id}/assets/{name})`. Baixe com GET /jobs/{job_id}/assets/{name}. Figuras menores que CONVERSION_ASSET_MIN_PX ou além dos limites do job (CONVERSION_ASSET_MAX_COUNT, CONVERSION_ASSET_MAX_TOTAL_MB) ficam como placeholder e são contadas em `assets_skipped`. Com purge_source=true as imagens ficam ASSET_RETENTION_SECONDS (padrão 3600) depois do fim do job e então são apagadas |
| `page_images` | não | boolean | default=false | Se true (só PDF), cada página é renderizada como PNG (CONVERSION_PAGE_IMAGE_DPI, padrão 150) e entra em `assets` com kind `page`; não aparece no markdown. Funciona com ou sem image_mode. Mesmas regras de retenção de image_mode. Padrão false |
| `describe_images` | não | boolean | default=false | Se true, cada figura do documento (PictureItem do Docling; nunca as páginas renderizadas) é descrita pelo modelo de visão Florence-2 e a descrição entra no markdown logo depois da figura, num blockquote `> **Figure (description, English):** ...`. As descrições saem em INGLÊS por enquanto. Funciona com image_mode `none` (o placeholder `<!-- image -->` é trocado pelo blockquote) ou `referenced` (a referência à imagem fica e o blockquote vem em seguida). Imagens iguais (mesmo sha256) são descritas uma vez; figuras menores que CONVERSION_ASSET_MIN_PX ou além de CONVERSION_FIGURE_MAX_COUNT por documento são puladas. O job fica `processing` até o texto entrar no markdown. Contagens em `figures_described` / `figures_skipped` de GET /jobs/{job_id}/result. Padrão false |
| `ocr_images` | não | boolean | default=false | Se true, o texto dentro de cada figura é lido (Florence-2 `<OCR>`) e entra no markdown depois da figura: `> **Text in figure (OCR):** ...`. Mesmas regras de describe_images (pode ser usado junto ou sozinho). Contagem em `figures_ocr`. Padrão false |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [JobCreatedResponse](#model-jobcreatedresponse) | Successful Response |
| 400 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `FILE_EMPTY` |
| 403 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `SERVICE_TIER_NOT_ALLOWED` |
| 413 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `FILE_TOO_LARGE` |
| 422 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `INVALID_FILE_FORMAT`, `FOLDER_LIMIT`, `PROJECT_LIMIT`, `PROJECT_REQUIRED`, `PROJECT_ARCHIVED`, `INVALID_LOCATION`, `INVALID_TAGS`, `INVALID_TRANSCRIPTION_OPTIONS`, `INVALID_CALLBACK_URL`, `AUDIO_LANGUAGE_INVALID`, `SERVICE_TIER_INVALID`. Ou o 422 de validação do FastAPI: `{"detail": [...], "code": "FILE_MISSING" &#124; "VALIDATION_ERROR"}` |
| 500 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `JOB_CREATE_FAILED` |
| 503 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `QUEUE_UNAVAILABLE`, `DATABASE_UNAVAILABLE`, `DIARIZATION_NOT_READY` |
| 404 | — | objeto livre | `project_id` / `folder_id` inexistente ou de outro usuário (texto, igual ao 404 de job) |

### POST /transcribe

Transcrever áudio ou vídeo (STT, legendas VTT/SRT)

Autorização: **JWT ou API key**. Operation ID: `transcribe_audio_transcribe_post`.

Transcrever áudio ou vídeo para texto usando Whisper (STT)

Aceita áudio ou vídeo (só a faixa de áudio do vídeo é transcrita).
O job entra na fila própria de transcrição (`ingestify-audio`), consumida por
workers dedicados, e não disputa vaga com a conversão de documentos.

## Autenticação
Obrigatória: header `X-API-Key: <chave>` ou `Authorization: Bearer <token JWT>`.
Sem ele a resposta é 401.

Todos os formatos são gerados: Markdown, legendas WebVTT e SRT, texto puro e
JSON com segmentos. Escolha o formato em `GET /jobs/{job_id}/result?format=vtt`
(ou defina o padrão com `output_format`).

## Parâmetros:
- `file`: Arquivo de áudio ou vídeo para transcrição
- `name`: Nome de identificação opcional
- `tags`: Tags do job, separadas por vírgula (ex: `focus,aula`)
- `language`: Código de idioma (ex: 'en', 'pt', 'es'); outro valor: 422 `AUDIO_LANGUAGE_INVALID`. Auto-detecta se não fornecido
- `include_timestamps`: Adicionar marcadores de tempo [MM:SS] na transcrição
- `include_word_timestamps`: Adicionar timestamps em cada palavra (mais detalhado)
- `output_format`: Formato padrão do resultado (`markdown`, `vtt`, `srt`, `txt`, `json`)
- `purge_source`: Se `true`, apaga o arquivo enviado (disco e MinIO) quando o job
  termina (com sucesso, ou com falha depois das tentativas automáticas); ficam só
  as transcrições. `GET /jobs/{job_id}` informa `source_deleted_at`. `DELETE /jobs/{job_id}` também
  apaga o arquivo de origem e as transcrições

## Projeto
Todo job pertence a um projeto: envie `project` (nome; criado se não existir) ou
`project_id`, e opcionalmente `folder`/`folder_id`. Uma API key vinculada a um
projeto dispensa o campo. Sem projeto: 422.

## Arquivo repetido
Reenviar um arquivo idêntico (mesmo SHA-256) que já tem job **não falho** no mesmo
projeto devolve esse job em vez de criar outro: as tags novas são somadas às dele e o
`output_format` enviado passa a ser o padrão do resultado. Se o job anterior
falhou, o reenvio cria um job novo; é assim que se tenta de novo.

## Formatos suportados
- Áudio: MP3, WAV, M4A, FLAC, OGG, OPUS, WEBM, WMA, AAC
- Vídeo: MP4, M4V, MKV, MOV, AVI, WEBM, WMV, FLV, MPEG, TS, 3GP

## Limite de tamanho
- Áudio: até 50MB (MAX_AUDIO_FILE_SIZE_MB)
- Vídeo: até 500MB (MAX_VIDEO_FILE_SIZE_MB)

## Tempo limite
Definido pelo worker de transcrição (`TRANSCRIPTION_TIMEOUT_SECONDS`, padrão 3h),
independente do `CONVERSION_TIMEOUT_SECONDS` dos documentos. Um job que estoura o
tempo falha sem novas tentativas automáticas.

## Retorno
Retorna imediatamente um `job_id` para consultar o progresso via `/jobs/{job_id}`

## Erros
Toda recusa traz `{"detail": {"code", "message"}}` (lista por status em *Responses*):
- 401: sem autenticação
- 413 `FILE_TOO_LARGE`: arquivo acima do limite
- 422 `UNSUPPORTED_MEDIA_FORMAT`, `INVALID_OUTPUT_FORMAT`, `INVALID_TAGS`,
  `FOLDER_LIMIT`, `PROJECT_REQUIRED`...; `FILE_MISSING` quando o `file` não chegou
- 503 `TRANSCRIPTION_DISABLED` (transcrição desligada) ou `QUEUE_UNAVAILABLE`

## Exemplos:
```bash
curl -X POST http://localhost:8080/transcribe \
  -H "X-API-Key: $INGESTIFY_API_KEY" \
  -F "file=@meeting.mp3" \
  -F "project=Reuniões" \
  -F "language=pt" \
  -F "include_timestamps=true"
```

Vídeo com legenda SRT como padrão, tags e descarte do arquivo ao terminar:
```bash
curl -X POST http://localhost:8080/transcribe \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@aula.mp4" \
  -F "language=pt" \
  -F "output_format=srt" \
  -F "tags=focus,aula" \
  -F "purge_source=true"
```

## Resultado
Consulte o status em `/jobs/{job_id}` até `completed` e busque o resultado:
- `GET /jobs/{job_id}/result`: JSON com markdown e metadados (idioma, duração, device)
- `GET /jobs/{job_id}/result?format=vtt`: legenda WebVTT (`text/vtt`)
- `?format=srt`, `?format=txt`, `?format=json`: SRT, texto puro, segmentos

Corpo obrigatório: sim.

Content-Type: `multipart/form-data`. Esquema: [Body_transcribe_audio_transcribe_post](#model-body_transcribe_audio_transcribe_post).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `file` | sim | string (binary) |  | Arquivo de áudio (MP3, WAV, M4A, FLAC, OGG...) ou vídeo (MP4, MKV, MOV, WEBM, AVI...) |
| `name` | não | string / null |  | Nome de identificação (opcional, padrão: nome do arquivo) |
| `tags` | não | string / null |  | Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente. |
| `language` | não | string / null |  | Código do idioma (ex: 'en', 'pt'). Auto-detectar se não fornecido |
| `include_timestamps` | não | boolean | default=true | Incluir marcadores de tempo na transcrição |
| `include_word_timestamps` | não | boolean | default=false | Incluir timestamps em nível de palavra (mais detalhado) |
| `output_format` | não | string | default="markdown" | Formato padrão do resultado em /jobs/{job_id}/result: markdown, vtt, srt, txt ou json |
| `purge_source` | não | boolean | default=false | Apagar o áudio/vídeo enviado quando a transcrição terminar (com sucesso, ou com falha depois das tentativas automáticas); guarda só o texto |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job principal termina (`job.completed`, `job.failed` ou `job.partial`): só metadados, nunca o markdown (busque-o em GET /jobs/{job_id}/result). A assinatura está em `X-Ingestify-Signature` e o segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Arquivo repetido: o job existente passa a notificar esta URL (na hora, se já terminou). Detalhes: docs/features/webhooks.md |
| `diarize` | não | boolean / null |  | Identificar falantes; omitido usa o padrão do provider |
| `min_speakers` | não | integer / null |  |  |
| `max_speakers` | não | integer / null |  |  |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [JobCreatedResponse](#model-jobcreatedresponse) | Successful Response |
| 400 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `FILE_EMPTY` |
| 403 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `SERVICE_TIER_NOT_ALLOWED` |
| 413 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `FILE_TOO_LARGE` |
| 422 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `UNSUPPORTED_MEDIA_FORMAT`, `INVALID_OUTPUT_FORMAT`, `FOLDER_LIMIT`, `PROJECT_LIMIT`, `PROJECT_REQUIRED`, `PROJECT_ARCHIVED`, `INVALID_LOCATION`, `INVALID_TAGS`, `INVALID_TRANSCRIPTION_OPTIONS`, `INVALID_CALLBACK_URL`, `AUDIO_LANGUAGE_INVALID`, `SERVICE_TIER_INVALID`. Ou o 422 de validação do FastAPI: `{"detail": [...], "code": "FILE_MISSING" &#124; "VALIDATION_ERROR"}` |
| 429 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `REQUEST_RATE_LIMITED` |
| 500 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `JOB_CREATE_FAILED` |
| 503 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `TRANSCRIPTION_DISABLED`, `QUEUE_UNAVAILABLE`, `DATABASE_UNAVAILABLE`, `DIARIZATION_NOT_READY` |
| 404 | — | objeto livre | `project_id` / `folder_id` inexistente ou de outro usuário (texto, igual ao 404 de job) |

### POST /convert

Converter documento (arquivo, URL, Drive ou Dropbox)

Autorização: **JWT ou API key**. Operation ID: `convert_document_convert_post`.

Conversão de documentos para Markdown

## Opções de uso:

### 1. Upload de arquivo (multipart/form-data)
- `source_type`: "file"
- `file`: Selecione o arquivo para upload
- `source`: Deixe vazio

### 2. URL pública
- `source_type`: "url"
- `source`: "https://example.com/document.pdf"
- `file`: Deixe vazio

### 3. Google Drive
- `source_type`: "gdrive"
- `source`: "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms" (file ID)
- header `X-Source-Token`: "ya29.a0AfH6SMB..." (OAuth2 token do Google)
- `file`: Deixe vazio

### 4. Dropbox
- `source_type`: "dropbox"
- `source`: "/documents/report.pdf" (path do arquivo)
- header `X-Source-Token`: "sl.B1a2c3..." (access token do Dropbox)

O header `Authorization` autentica no Ingestify e nunca é repassado ao
provedor nem colocado na mensagem do Celery (S-01).
- `file`: Deixe vazio

## Projeto (obrigatório) e pasta
`project` (nome; criado se não existir) ou `project_id`, e opcionalmente
`folder`/`folder_id`. Uma API key vinculada a um projeto dispensa o campo
(só sem JWT). Sem projeto: 422. Um arquivo repetido só é reaproveitado
dentro do mesmo projeto.

## Arquivos de origem (`purge_source`)
Com `purge_source=true` os arquivos de origem (o enviado, ou o baixado da URL,
e os PDFs por página) são apagados quando o job termina: `completed`, ou
`failed`/`partial` depois das tentativas automáticas. O resultado fica. Mesmas
regras de `/upload` (inclusive para arquivo repetido).
Para apagar depois: `DELETE /jobs/{job_id}/source`

## Imagens (`image_mode`, `page_images`)
`image_mode=referenced` guarda cada figura como PNG e o markdown passa a
referenciá-la (`![Image](/jobs/{job_id}/assets/{name})`); `page_images=true`
renderiza cada página do PDF. A lista sai em `assets` de
`GET /jobs/{job_id}/result` e cada imagem em `GET /jobs/{job_id}/assets/{name}`.
Mesmas regras de `/upload` (retenção com purge_source, deduplicação).

## Descrição e OCR das figuras (`describe_images`, `ocr_images`)
`describe_images=true` descreve cada figura com o Florence-2 (descrições em inglês);
`ocr_images=true` lê o texto dentro dela. O texto entra no markdown, num blockquote
logo depois da figura, e o job só termina depois disso. Mesmas regras de `/upload`.

## Preset (`docling_preset`)
`fast`, `balanced` ou `quality`, como em `/upload`. Omitido: padrões do servidor.

## Formatos suportados
PDF, DOCX, DOC, HTML, PPTX, XLSX, RTF, ODT

## Retorno
Retorna imediatamente um `job_id` para consultar o progresso via `/jobs/{job_id}`

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `authorization` | header | não | string / null |  | Autenticação do Ingestify ('Bearer {jwt}'). Nunca é repassada a provedores externos. |
| `X-Source-Token` | header | não | string / null |  | Token OAuth/acesso do provedor (obrigatório para gdrive e dropbox). Não vai na mensagem do Celery: o worker o lê de uma chave Redis com TTL e a apaga após o download. |

Corpo obrigatório: sim.

Content-Type: `multipart/form-data`. Esquema: [Body_convert_document_convert_post](#model-body_convert_document_convert_post).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `source_type` | sim | string |  | Tipo de fonte: 'file' (upload), 'url' (URL pública), 'gdrive' (Google Drive), 'dropbox' (Dropbox) |
| `source` | não | string / null |  | URL, file_id (Google Drive) ou path (Dropbox). Deixe vazio para upload de arquivo |
| `file` | não | string (binary) / null |  | Arquivo para upload direto (use quando source_type='file') |
| `name` | não | string / null |  | Nome de identificação opcional (padrão: nome do arquivo ou URL) |
| `tags` | não | string / null |  | Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente. |
| `docling_preset` | não | string / null |  | Preset do Docling para PDF: 'fast' (só texto, sem OCR), 'balanced' (com imagens), 'quality' (com OCR, para PDFs escaneados). Omitido: padrões do servidor (DOCLING_ENABLE_*) |
| `diarize` | não | boolean / null |  | Identificar falantes; omitido usa o padrão do provider |
| `min_speakers` | não | integer / null |  |  |
| `max_speakers` | não | integer / null |  |  |
| `language` | não | string / null |  | Idioma para áudio/vídeo; omitido detecta automaticamente |
| `include_word_timestamps` | não | boolean / null |  |  |
| `purge_source` | não | boolean | default=false | Se true, apaga os arquivos de origem do job — o arquivo enviado (MinIO e cópia local) e, num PDF dividido, os PDFs por página — quando o job termina: `completed`, ou `failed`/`partial` depois de esgotadas as tentativas automáticas (nunca enquanto houver retry ou página na fila). O resultado (markdown, markdown por página) fica. Depois disso o retry manual de página não é mais possível. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Arquivo repetido no mesmo projeto: com true o job existente é devolvido (`duplicate: true`) e passa a apagar a origem (na hora, se já terminou); com false um job existente cuja origem foi (ou será) apagada não é reaproveitado e um job novo é criado. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job principal termina (`job.completed`, `job.failed` ou `job.partial`): só metadados, nunca o markdown (busque-o em GET /jobs/{job_id}/result). A assinatura está em `X-Ingestify-Signature` e o segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Arquivo repetido: o job existente passa a notificar esta URL (na hora, se já terminou). Detalhes: docs/features/webhooks.md |
| `image_mode` | não | string | default="none"; enum=["none", "referenced"] | Imagens do documento (PDF, DOCX...). `none` (padrão): como sempre, o markdown traz `<!-- image -->` no lugar de cada figura e nenhuma imagem é guardada. `referenced`: cada figura vira um PNG (`assets` em GET /jobs/{job_id}/result, kind `picture`, com página, bbox, sha256 e tamanho) e o markdown a referencia: `![Image](/jobs/{job_id}/assets/{name})`. Baixe com GET /jobs/{job_id}/assets/{name}. Figuras menores que CONVERSION_ASSET_MIN_PX ou além dos limites do job (CONVERSION_ASSET_MAX_COUNT, CONVERSION_ASSET_MAX_TOTAL_MB) ficam como placeholder e são contadas em `assets_skipped`. Com purge_source=true as imagens ficam ASSET_RETENTION_SECONDS (padrão 3600) depois do fim do job e então são apagadas |
| `page_images` | não | boolean | default=false | Se true (só PDF), cada página é renderizada como PNG (CONVERSION_PAGE_IMAGE_DPI, padrão 150) e entra em `assets` com kind `page`; não aparece no markdown. Funciona com ou sem image_mode. Mesmas regras de retenção de image_mode. Padrão false |
| `describe_images` | não | boolean | default=false | Se true, cada figura do documento (PictureItem do Docling; nunca as páginas renderizadas) é descrita pelo modelo de visão Florence-2 e a descrição entra no markdown logo depois da figura, num blockquote `> **Figure (description, English):** ...`. As descrições saem em INGLÊS por enquanto. Funciona com image_mode `none` (o placeholder `<!-- image -->` é trocado pelo blockquote) ou `referenced` (a referência à imagem fica e o blockquote vem em seguida). Imagens iguais (mesmo sha256) são descritas uma vez; figuras menores que CONVERSION_ASSET_MIN_PX ou além de CONVERSION_FIGURE_MAX_COUNT por documento são puladas. O job fica `processing` até o texto entrar no markdown. Contagens em `figures_described` / `figures_skipped` de GET /jobs/{job_id}/result. Padrão false |
| `ocr_images` | não | boolean | default=false | Se true, o texto dentro de cada figura é lido (Florence-2 `<OCR>`) e entra no markdown depois da figura: `> **Text in figure (OCR):** ...`. Mesmas regras de describe_images (pode ser usado junto ou sozinho). Contagem em `figures_ocr`. Padrão false |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [JobCreatedResponse](#model-jobcreatedresponse) | Successful Response |
| 400 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `FILE_EMPTY`, `INVALID_SOURCE_TYPE`, `FILE_REQUIRED`, `SOURCE_REQUIRED`, `SOURCE_TOKEN_REQUIRED` |
| 403 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `SERVICE_TIER_NOT_ALLOWED` |
| 413 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `FILE_TOO_LARGE` |
| 422 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `INVALID_FILE_FORMAT`, `FOLDER_LIMIT`, `PROJECT_LIMIT`, `PROJECT_REQUIRED`, `PROJECT_ARCHIVED`, `INVALID_LOCATION`, `INVALID_TAGS`, `INVALID_TRANSCRIPTION_OPTIONS`, `INVALID_CALLBACK_URL`, `AUDIO_LANGUAGE_INVALID`, `SERVICE_TIER_INVALID`. Ou o 422 de validação do FastAPI: `{"detail": [...], "code": "FILE_MISSING" &#124; "VALIDATION_ERROR"}` |
| 500 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `JOB_CREATE_FAILED` |
| 503 | application/json | objeto livre | `{"detail": {"code", "message"}}`. `code`: `QUEUE_UNAVAILABLE`, `DATABASE_UNAVAILABLE`, `DIARIZATION_NOT_READY` |
| 404 | — | objeto livre | `project_id` / `folder_id` inexistente ou de outro usuário (texto, igual ao 404 de job) |

### GET /jobs/{job_id}

Estado do job

Autorização: **JWT ou API key**. Operation ID: `get_job_status_jobs__job_id__get`.

Consultar status de qualquer tipo de job (main, split, page, merge)

## Pagination for pages list:
- `page_limit`: Maximum number of pages to return (default: all pages)
- `page_offset`: Number of pages to skip (default: 0)

Example: GET /jobs/{job_id}?page_limit=50&page_offset=0

## Permissões:
- Apenas o dono do job (verificado no MySQL) pode consultá-lo.
  Jobs de outros usuários retornam 404.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |
| `page_limit` | query | não | integer / null |  |  |
| `page_offset` | query | não | integer | default=0 |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [JobStatusResponse](#model-jobstatusresponse) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### DELETE /jobs/{job_id}

Excluir job

Autorização: **JWT ou API key**. Operation ID: `delete_job_jobs__job_id__delete`.

Deletar job e todos os seus dados associados

Remove completamente um job do sistema, incluindo:
- Metadados do MySQL (job e pages)
- Conteúdo do Elasticsearch (markdown)
- Status temporário do Redis
- O arquivo original (documento, áudio ou vídeo) no MinIO e as cópias locais
- Para transcrições: as transcrições guardadas no MinIO

**Atenção:** Esta operação é irreversível!

## Para jobs MAIN com páginas:
- Deleta o job principal
- Deleta todos os jobs filhos (split, pages, merge)
- Deleta todos os registros de páginas
- Remove todo o conteúdo markdown

## Permissões:
- Apenas o dono do job (verificado no MySQL) pode deletá-lo

## Retorno:
- 200: Job deletado com sucesso
- 404: Job não encontrado (também retornado quando o job pertence a outro
  usuário, para não expor a existência do recurso)

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### DELETE /jobs/{job_id}/source

Apagar o arquivo original do job

Autorização: **JWT ou API key**. Operation ID: `delete_job_source_jobs__job_id__source_delete`.

Apaga os arquivos de origem de um job — o arquivo enviado (documento, áudio
ou vídeo) e os PDFs por página de um PDF dividido — mantendo o job e o
resultado (markdown, markdown por página, transcrições).

Remove os objetos no MinIO (`uploads/...` ou `audio/...`, e `pages/{job_id}/`)
e as cópias locais, e grava quando isso aconteceu. Depois disso
`GET /jobs/{job_id}` responde `source_available: false` e `source_deleted_at`,
`GET /jobs/{job_id}/pages/{n}/pdf` responde 410 `SOURCE_PURGED` e o retry de
página responde 409 `SOURCE_NOT_AVAILABLE`.

Job de imagem (`/images/*`): apaga toda cópia guardada da imagem original — a
cópia local de processamento, o original e a prévia normalizada da análise
completa/facial (`images/{job_id}/source` e `images/{job_id}/preview/` no bucket
de resultados) e a imagem embutida no resultado guardado (`image.image_base64`
passa a null); o resultado da inferência fica.

Para apagar automaticamente quando o job terminar, envie `purge_source=true` em
`/upload`, `/convert`, `/transcribe` ou em qualquer rota `/images/*`.

Conversão com imagens (`image_mode=referenced`, `page_images=true`): apaga também
as imagens extraídas e as páginas renderizadas (`assets_deleted: true`); depois
disso `GET /jobs/{job_id}/assets/{name}` responde 410 `SOURCE_PURGED`. Com
`purge_source=true` elas não somem no fim do job (ficam `ASSET_RETENTION_SECONDS`
para o cliente baixar); esta rota as apaga antes do prazo, mesmo que o original já
tenha sido apagado.

## Retorno
- 200: `{"job_id": "...", "source_deleted": true, "source_deleted_at": "...", "assets_deleted": false}`
- 404: job inexistente, de outro usuário, ou sem arquivos de origem nem imagens
- 409: `{"code": "JOB_STILL_PROCESSING"}`: o job ainda está na fila ou em processamento,
  espera um retry automático, ou tem página na fila/em processamento (retry de página)
- 503: `{"code": "SOURCE_DELETE_FAILED"}`: o armazenamento recusou; o que não foi
  apagado continua referenciado (chamar de novo termina)

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [SourceDeletedResponse](#model-sourcedeletedresponse) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /jobs/{job_id}/result

Resultado do job

Autorização: **JWT ou API key**. Operation ID: `get_job_result_jobs__job_id__result_get`.

Recuperar resultado de qualquer tipo de job (main ou page individual)

## Permissões:
- Apenas o dono do job (verificado no MySQL) pode acessar o resultado.
  Jobs de outros usuários retornam 404.

Para jobs de transcrição (/transcribe), `?format=vtt|srt|txt|json` retorna o
arquivo no formato pedido (ex.: legenda WebVTT com `Content-Type: text/vtt`).

Para jobs de imagem (describe, ocr, analyze, full, faces), `?format=markdown`
retorna o resultado renderizado (`text/markdown; charset=utf-8`) e
`?format=json` o JSON (em full/faces, o relatório sem o envelope). Sem
`?format=` vale o `output_format` com que o job foi criado (padrão json).
Outros formatos respondem 422 `IMAGE_RESULT_FORMAT_UNSUPPORTED`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |
| `format` | query | não | string / null |  | Transcrições: markdown (JSON padrão), vtt, srt, txt ou json; sem este parâmetro vale o output_format escolhido no /transcribe. Jobs de imagem (/images/*): json ou markdown; sem este parâmetro vale o output_format da criação (padrão json). |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [JobResultResponse](#model-jobresultresponse) | O resultado. JSON por padrão; `text/markdown` para `format=markdown` de um job de imagem; `text/vtt` (vtt), `application/x-subrip` (srt), `text/plain` (txt) ou `application/json` (json) para os formatos de transcrição. |
| 200 | text/markdown | string | O resultado. JSON por padrão; `text/markdown` para `format=markdown` de um job de imagem; `text/vtt` (vtt), `application/x-subrip` (srt), `text/plain` (txt) ou `application/json` (json) para os formatos de transcrição. |
| 200 | text/vtt | string | O resultado. JSON por padrão; `text/markdown` para `format=markdown` de um job de imagem; `text/vtt` (vtt), `application/x-subrip` (srt), `text/plain` (txt) ou `application/json` (json) para os formatos de transcrição. |
| 200 | application/x-subrip | string | O resultado. JSON por padrão; `text/markdown` para `format=markdown` de um job de imagem; `text/vtt` (vtt), `application/x-subrip` (srt), `text/plain` (txt) ou `application/json` (json) para os formatos de transcrição. |
| 200 | text/plain | string | O resultado. JSON por padrão; `text/markdown` para `format=markdown` de um job de imagem; `text/vtt` (vtt), `application/x-subrip` (srt), `text/plain` (txt) ou `application/json` (json) para os formatos de transcrição. |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |
| 202 | — | objeto livre | Análise composta em andamento; consulte poll_url/result_url. |

### GET /jobs/{job_id}/assets/{name}

Baixar imagem extraída ou página renderizada

Autorização: **JWT ou API key**. Operation ID: `get_job_asset_jobs__job_id__assets__name__get`.

Devolve o PNG de uma imagem extraída (`image_mode=referenced`, kind `picture`) ou
de uma página renderizada (`page_images=true`, kind `page`) de uma conversão.

- `name`: exatamente um dos nomes listados em `assets` de
  `GET /jobs/{job_id}/result` (ex.: `p0001-img01-3f2a9c1b7d4e.png`). Qualquer
  outro nome (inclusive caminhos) responde 404.
- `job_id`: sempre o job principal; num PDF de várias páginas as imagens de
  todas as páginas ficam nele (a `url` de cada asset já aponta para cá).
- Mesma autenticação e permissão de `GET /jobs/{job_id}` (`jobs.read`); job de
  outro usuário responde 404.
- Cabeçalhos: `Content-Type: image/png`, `ETag` = sha256 do PNG,
  `Cache-Control: private`. `If-None-Match` com o mesmo ETag responde 304.
- Depois que as imagens são apagadas (`DELETE /jobs/{job_id}/source`, ou
  `purge_source=true` + `ASSET_RETENTION_SECONDS`): 410 `SOURCE_PURGED`.

```bash
curl -H "X-API-Key: ..." -o figura.png \
  http://localhost:8000/jobs/<job_id>/assets/p0001-img01-3f2a9c1b7d4e.png
```

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |
| `name` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | image/png | objeto livre | O PNG |
| 304 | — | objeto livre | If-None-Match igual ao ETag (sha256) |
| 404 | — | objeto livre | Job inexistente, de outro usuário, ou nome que não está em `assets` do job |
| 410 | — | objeto livre | `SOURCE_PURGED` (cause `ASSETS_PURGED`): as imagens já foram apagadas |
| 503 | — | objeto livre | `ASSET_STORAGE_UNAVAILABLE`: armazenamento indisponível |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /jobs/{job_id}/transcript/partial

Transcrição parcial em andamento

Autorização: **JWT ou API key**. Operation ID: `get_partial_transcript_jobs__job_id__transcript_partial_get`.

Texto de uma transcrição enquanto ela acontece

Retorna os segmentos já transcritos a partir de `since`, e em `next` o valor de
`since` para a próxima consulta - assim cada consulta traz só o texto novo.
Só o provider faster-whisper transcreve em segmentos; com os providers da OpenAI
a lista fica vazia até o fim. Quando o job termina a lista também fica vazia:
o texto completo passa a estar em `GET /jobs/{job_id}/result`.

## Permissões:
- Apenas o dono do job (verificado no MySQL) pode consultá-lo.
  Jobs de outros usuários retornam 404.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |
| `since` | query | não | integer | default=0; minimum=0 | Índice do primeiro segmento a retornar (o `next` da consulta anterior) |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [PartialTranscriptResponse](#model-partialtranscriptresponse) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /jobs/{job_id}/pages

Listar páginas do job

Autorização: **JWT ou API key**. Operation ID: `get_job_pages_jobs__job_id__pages_get`.

Obter progresso detalhado por página com job_id de cada página (para PDFs)

## Permissões:
- Apenas o dono do job (verificado no MySQL) pode consultar as páginas.
  Jobs de outros usuários retornam 404.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [JobPagesResponse](#model-jobpagesresponse) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /jobs/{job_id}/pages/{page_number}/status

Estado de uma página

Autorização: **JWT ou API key**. Operation ID: `get_page_status_by_number_jobs__job_id__pages__page_number__status_get`.

Consulta o status de uma página específica usando o número da página

## Parâmetros:
- `job_id`: ID do job principal
- `page_number`: Número da página (1, 2, 3, ...)

## Retorno:
Status da página específica

## Exemplo:
```
GET /jobs/550e8400-e29b-41d4-a716-446655440000/pages/5/status
```

Retorna o status da página 5 do job especificado.

## Permissões:
- Apenas o dono do job (verificado no MySQL) pode consultar a página.
  Jobs de outros usuários retornam 404.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |
| `page_number` | path | sim | integer |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /jobs/{job_id}/pages/{page_number}/result

Resultado de uma página

Autorização: **JWT ou API key**. Operation ID: `get_page_result_by_number_jobs__job_id__pages__page_number__result_get`.

Recupera o resultado (markdown) de uma página específica usando o número da página

## Parâmetros:
- `job_id`: ID do job principal
- `page_number`: Número da página (1, 2, 3, ...)

## Retorno:
Markdown da página específica

## Exemplo:
```
GET /jobs/550e8400-e29b-41d4-a716-446655440000/pages/5/result
```

Retorna o markdown da página 5 do job especificado.

## Vantagem:
Não precisa conhecer o `page_job_id` - basta usar o job principal + número da página!

## Permissões:
- Apenas o dono do job (verificado no MySQL) pode acessar o resultado.
  Jobs de outros usuários retornam 404.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |
| `page_number` | path | sim | integer |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /jobs

Listar jobs do usuário (ou de todos, para administradores)

Autorização: **JWT ou API key**. Operation ID: `list_jobs_jobs_get`.

Lista os jobs do usuário autenticado (ou, com `owner=all`, de todos os
usuários, só para administradores), do mais recente para o mais antigo.

A lista vem do MySQL (fonte da verdade); o Redis só complementa o status e
o progresso ao vivo dos jobs em andamento.

## Parâmetros:
- `limit`: Máximo de jobs (padrão: 50, máximo: 100)
- `offset`: Quantos pular (paginação)
- `status`: queued, processing, completed, failed ou cancelled
- `tag`: Filtra por tag; `?tag=a&tag=b` exige as duas
- `q`: Texto no nome do job ou do arquivo
- `kind`: `document`, `transcription` ou `image`
- `project_id`: só jobs do projeto (projeto alheio: 404)
- `folder_id`: só jobs da pasta (pasta alheia: 404), ou `root` com `project_id`
  para os jobs sem pasta. Sem `project_id`, o projeto é o da pasta.
- `job_type`: `main` (padrão) ou `all`
- `engine`, `worker`: só para quem tem `platform.routing.read` (administradores):
  jobs com ao menos uma tentativa registrada (`engine_usage`) nessa engine e/ou
  nesse worker; os dois juntos valem para a mesma tentativa. Quem não tem a
  permissão recebe 403 `JOB_FILTER_FORBIDDEN`. O filtro só estreita a lista.
- `owner`: `me` (padrão) lista só os jobs do próprio usuário. `all` lista os
  jobs de todos os usuários e exige `platform.routing.read` (sem ela: 403
  `JOB_FILTER_FORBIDDEN`); os demais filtros continuam valendo. `project_id`
  e `folder_id` seguem sendo um projeto ou pasta do próprio usuário (alheio:
  404). A lista ampla é só de metadados: detalhe, resultado e download de um
  job de outro usuário continuam respondendo 404.

## Retorno:
`{total, limit, offset, jobs, counts}`. `total` é o total filtrado antes da
paginação; `counts` traz quantos jobs há em cada status com os demais
filtros aplicados (para montar os filtros da interface). Cada job traz
`project: {id, name}` e `folder: {id, name} | null`. Para quem tem
`platform.routing.read`, cada job traz também `ran_on`: engine e worker da
última tentativa (`null` se o job não passou pelo roteamento de engines).
Com `owner=all`, cada job traz `owner: {id, email}` (`null` se o dono foi
removido); `total` e `counts` passam a ser da plataforma inteira.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `limit` | query | não | integer | default=50 |  |
| `offset` | query | não | integer | default=0 |  |
| `status` | query | não | string / null |  |  |
| `job_type` | query | não | string | default="main" |  |
| `tag` | query | não | array de string / null |  | Só jobs com esta tag. Repita para exigir várias (E). |
| `q` | query | não | string / null |  | Busca no nome e no nome do arquivo (não no conteúdo; para isso use /search). |
| `kind` | query | não | string / null |  | document, transcription ou image |
| `project_id` | query | não | string / null |  | Só jobs deste projeto. |
| `folder_id` | query | não | string / null |  | Só jobs desta pasta, ou `root` para os jobs do projeto que não estão em pasta nenhuma (`root` exige `project_id`). |
| `engine` | query | não | string / null |  | Só administradores (`platform.routing.read`): jobs com ao menos uma tentativa nesta engine (slug: `local`, `modal_1`...). Sem a permissão: 403 `JOB_FILTER_FORBIDDEN`. |
| `worker` | query | não | string / null |  | Só administradores (`platform.routing.read`): jobs com ao menos uma tentativa neste worker (nó Celery local ou container remoto, como em `GET /admin/engines/workers`). Sem a permissão: 403 `JOB_FILTER_FORBIDDEN`. |
| `owner` | query | não | string / null |  | `me` (padrão): só os seus jobs. `all`: os jobs de todos os usuários, cada um com `owner: {id, email}`; só administradores (`platform.routing.read`), sem a permissão: 403 `JOB_FILTER_FORBIDDEN`. Outro valor: 422 `JOB_OWNER_INVALID`. |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /search

Buscar jobs por conteúdo

Autorização: **JWT ou API key**. Operation ID: `search_jobs_search_get`.

Buscar jobs por conteúdo do markdown usando Elasticsearch

## Parâmetros:
- `query`: Texto a buscar no conteúdo dos documentos
- `limit`: Número máximo de resultados (padrão: 10, máximo: 100)

## Retorno:
Lista de jobs que contêm o texto buscado no conteúdo convertido

## Exemplos:
- `/search?query=relatório financeiro` - Busca jobs contendo "relatório financeiro"
- `/search?query=invoice&limit=20` - Busca jobs contendo "invoice", até 20 resultados

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `query` | query | sim | string |  |  |
| `limit` | query | não | integer | default=10 |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 503 | — | objeto livre | Elasticsearch indisponível: `{"detail": {"code": "SEARCH_UNAVAILABLE", "message"}}`. |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /jobs/{job_id}/pages/{page_number}/retry

Refazer página com falha

Autorização: **JWT ou API key**. Operation ID: `retry_failed_page_jobs__job_id__pages__page_number__retry_post`.

Tenta reprocessar uma página que falhou

## Parâmetros:
- `job_id`: ID do job principal
- `page_number`: Número da página que falhou

## Retorno:
Novo job_id da página em retry

## Exemplo:
```
POST /jobs/550e8400-e29b-41d4-a716-446655440000/pages/5/retry
```

Reprocessa a página 5 do job especificado.

## Permissões:
- Apenas o dono do job (verificado no MySQL) pode reprocessar a página.
  Jobs de outros usuários retornam 404.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |
| `page_number` | path | sim | integer |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /jobs/{job_id}/pages/{page_number}/pdf

URL temporária do PDF de uma página

Autorização: **JWT ou API key**. Operation ID: `get_page_pdf_jobs__job_id__pages__page_number__pdf_get`.

Devolve uma **URL pré-assinada de curta duração** para o PDF de uma página.

## Autenticação
Obrigatória. Só o dono do job (verificado no MySQL) recebe a URL; jobs de
outros usuários retornam 404, igual aos demais endpoints de job.

Este endpoint já foi público e redirecionava (307) para uma URL pública do
MinIO — quem tivesse um UUID de job lia o PDF de qualquer usuário. Agora o
bucket é privado e o acesso é sempre por URL assinada com TTL curto.

## Parâmetros:
- `job_id`: ID do job principal
- `page_number`: Número da página (1-indexed)

## Retorno (JSON, não é mais um redirect):
```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "page_number": 5,
  "url": "http://127.0.0.1:9000/ingestify-pages/pages/<job_id>/page_0005.pdf?X-Amz-...",
  "expires_in": 900,
  "expires_at": "2026-08-26T12:15:00+00:00"
}
```

- `url`: URL assinada, para ser buscada **diretamente** pelo navegador. Não
  aceita header `Authorization` (e não precisa dele).
- `expires_in`: validade em segundos a partir de agora.
- `expires_at`: instante de expiração em UTC (ISO-8601). O cliente deve
  pedir uma URL nova depois disso em vez de reutilizar a antiga.

Um redirect não serviria: o header `Authorization` do chamador não sobrevive
ao salto para o MinIO, e o cliente precisa saber quando a URL expira.

## Atenção
A query string faz parte da assinatura — acrescentar qualquer parâmetro
(`?t=<timestamp>`, por exemplo) invalida a URL e gera 403 no MinIO.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |
| `page_number` | path | sim | integer |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## Vision

Análise de imagens: descrição, OCR, tarefas de visão, Full Analysis e detecção facial; capacidades e cancelamento.

### GET /images/faces/capabilities

Modelos, parâmetros e prontidão da análise facial

Autorização: **JWT ou API key**. Operation ID: `capabilities_images_faces_capabilities_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### POST /images/faces

Detectar rostos e expressões (JSON base64)

Autorização: **JWT ou API key**. Operation ID: `analyze_images_faces_post`.

Operações compostas exigem Idempotency-Key. Mesma chave e payload retornam o mesmo job; payload divergente retorna 409 e job excluído retorna 410. wait=false retorna 202; wait=true pode retornar 504 mantendo o job. Full sem perfil conserva v1; v2 inclui rostos e expressões.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `idempotency-key` | header | sim | string | minLength=1; maxLength=128 |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [FaceAnalyzeRequest](#model-faceanalyzerequest).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `image_base64` | sim | string |  | Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF. |
| `tags` | não | array de string / null |  | Tags do job (ex.: ["cliente-x", "nf"]). Viram minúsculas; até 20 de até 50 caracteres. |
| `filename` | não | string / null |  | Nome de identificação opcional. |
| `project` | não | string / null |  | Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a `project`). |
| `folder` | não | string / null |  | Nome da pasta no projeto (opcional, get-or-add, sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta (wait=true) e o relatório trazem `image.image_base64` null. `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. Não faz parte da Idempotency-Key: repetir a chave com outro `output_format` devolve o mesmo job, apenas renderizado no formato pedido (o padrão gravado no job é o da primeira tentativa). |
| `wait` | não | boolean | default=false |  |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |
| `face_options` | não | [FaceRequestOptions](#model-facerequestoptions) |  |  |
| `datalake` | não | [Destination](#model-destination) / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 202 | application/json | [FaceAnalyzeResponse](#model-faceanalyzeresponse) / [ImageFullQueuedResponse](#model-imagefullqueuedresponse) | Successful Response |
| 200 | text/markdown | string | Relatório facial (wait=true com output_format=markdown). Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error. Também `{"detail": {"error_code", "message", "job_id"}}` com `error_code` `SERVICE_TIER_INVALID` (valor fora de auto&#124;standard&#124;priority&#124;flex) ou `SERVICE_TIER_REQUIRES_ASYNC` (`flex` com `wait=true`; numa Idempotency-Key repetida, o job dela é `flex` e `job_id` traz o job a consultar). |
| 409 | — | objeto livre | Chave utilizada com outra solicitação. |
| 410 | — | objeto livre | Job da chave excluído; envie uma chave nova. |
| 403 | — | objeto livre | `{"detail": {"error_code": "SERVICE_TIER_NOT_ALLOWED", "message", "job_id"}}`: `service_tier=priority` (ou o padrão `priority` da API key) sem a permissão `engines.service_tier.priority`. |

### POST /images/faces/upload

Detectar rostos e expressões (multipart)

Autorização: **JWT ou API key**. Operation ID: `upload_images_faces_upload_post`.

Operações compostas exigem Idempotency-Key. Mesma chave e payload retornam o mesmo job; payload divergente retorna 409 e job excluído retorna 410. wait=false retorna 202; wait=true pode retornar 504 mantendo o job. Full sem perfil conserva v1; v2 inclui rostos e expressões.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `idempotency-key` | header | sim | string | minLength=1; maxLength=128 |  |

Corpo obrigatório: sim.

Content-Type: `multipart/form-data`. Esquema: [Body_upload_images_faces_upload_post](#model-body_upload_images_faces_upload_post).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `file` | sim | string (binary) |  |  |
| `face_options` | não | string / null |  |  |
| `wait` | não | boolean | default=false |  |
| `project` | não | string / null |  |  |
| `project_id` | não | string / null |  |  |
| `folder` | não | string / null |  |  |
| `folder_id` | não | string / null |  |  |
| `tags` | não | string / null |  |  |
| `datalake` | não | string / null |  |  |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta (wait=true) e o relatório trazem `image.image_base64` null. `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. Não faz parte da Idempotency-Key: repetir a chave com outro `output_format` devolve o mesmo job, apenas renderizado no formato pedido (o padrão gravado no job é o da primeira tentativa). |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 202 | application/json | [FaceAnalyzeResponse](#model-faceanalyzeresponse) / [ImageFullQueuedResponse](#model-imagefullqueuedresponse) | Successful Response |
| 200 | text/markdown | string | Relatório facial (wait=true com output_format=markdown). Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error. Também `{"detail": {"error_code", "message", "job_id"}}` com `error_code` `SERVICE_TIER_INVALID` (valor fora de auto&#124;standard&#124;priority&#124;flex) ou `SERVICE_TIER_REQUIRES_ASYNC` (`flex` com `wait=true`; numa Idempotency-Key repetida, o job dela é `flex` e `job_id` traz o job a consultar). |
| 409 | — | objeto livre | Chave utilizada com outra solicitação. |
| 410 | — | objeto livre | Job da chave excluído; envie uma chave nova. |
| 403 | — | objeto livre | `{"detail": {"error_code": "SERVICE_TIER_NOT_ALLOWED", "message", "job_id"}}`: `service_tier=priority` (ou o padrão `priority` da API key) sem a permissão `engines.service_tier.priority`. |

### POST /images/describe

Descrever imagem (JSON base64)

Autorização: **JWT ou API key**. Operation ID: `describe_image_images_describe_post`.

Descreve uma imagem enviada em base64 e devolve a mesma imagem de volta.

## Corpo
- `image_base64`: bytes da imagem em base64 (o prefixo `data:image/...;base64,`
  é aceito e removido)
- `filename`: nome opcional, usado no job e no storage
- `task`: `<MORE_DETAILED_CAPTION>` (padrão), `<DETAILED_CAPTION>` ou `<CAPTION>`
- `project` / `project_id` (obrigatório, salvo API key vinculada a um projeto),
  `folder` / `folder_id` (opcional): onde o job fica
- `output_format`: `json` (padrão) ou `markdown`

## Retorno
A descrição, os metadados da imagem e o eco de `image_base64` — os bytes
exatos que você enviou, re-codificados, nunca uma re-compressão.

Com `output_format=markdown`: `text/markdown; charset=utf-8` com
`# Descrição da imagem`, a descrição e uma lista de metadados (arquivo,
dimensões, modelo, tarefa, job). O formato fica gravado no job e é o padrão
de `GET /jobs/{job_id}/result`.

## Timeout e `wait`
Se a inferência passar de `VISION_REQUEST_TIMEOUT_SECONDS`, a resposta é
504 com `job_id`/`poll_url`: a task continua e o resultado sai em
`/jobs/{job_id}/result`. Com `wait=false` a resposta é 202 com `job_id` na
hora (sempre JSON), e o resultado sai pelo mesmo polling.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `idempotency-key` | header | não | string / null |  | Opcional (1..128 caracteres). Repetir a mesma solicitação com a mesma chave não cria outro job: com wait=false devolve o mesmo 202 com o job_id existente; com wait=true espera pelo job existente (mesmo prazo, mesmo 504 com job_id) ou responde do resultado já gravado. A chave cobre a imagem, o nome do arquivo, a operação, as opções da tarefa, projeto/pasta e tags; a mesma chave com outra solicitação (inclusive outra operação ou mode=full) é 409 IMAGE_IDEMPOTENCY_KEY_REUSED, e a de um job excluído é 410 IMAGE_JOB_DELETED. purge_source, output_format, service_tier e wait não fazem parte da chave: a repetição devolve o job como foi criado, renderizado no output_format pedido. Se a tentativa anterior falhou, a mesma chave cria uma nova tentativa (novo job). Sem o header (ou vazio), nada muda. |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [ImageDescribeRequest](#model-imagedescriberequest).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `image_base64` | sim | string |  | Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF. |
| `tags` | não | array de string / null |  | Tags do job (ex.: ["cliente-x", "nf"]). Viram minúsculas; até 20 de até 50 caracteres. |
| `filename` | não | string / null |  | Nome de identificação opcional (usado no job e no storage). |
| `project` | não | string / null |  | Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a `project`). |
| `folder` | não | string / null |  | Nome da pasta no projeto (opcional, get-or-add, sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta síncrona ainda ecoa `image_base64` no topo: vem dos bytes desta requisição, não de uma cópia guardada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. |
| `wait` | não | boolean | default=true | true (padrão) espera pelo resultado e responde 200, ou 504 com `job_id` quando passa de VISION_REQUEST_TIMEOUT_SECONDS. false cria o job e responde 202 com `job_id` na hora; o resultado sai em GET /jobs/{job_id} e GET /jobs/{job_id}/result. |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |
| `task` | não | string | default="<MORE_DETAILED_CAPTION>"; enum=["<MORE_DETAILED_CAPTION>", "<DETAILED_CAPTION>", "<CAPTION>"] | Prompt de caption do Florence-2. |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [ImageDescribeResponse](#model-imagedescriberesponse) | A descrição. Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 200 | text/markdown | string | A descrição. Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 202 | application/json | [JobCreatedResponse](#model-jobcreatedresponse) | Accepted |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error. Também `{"detail": {"error_code", "message", "job_id"}}` com `error_code` `SERVICE_TIER_INVALID` (valor fora de auto&#124;standard&#124;priority&#124;flex) ou `SERVICE_TIER_REQUIRES_ASYNC` (`flex` com `wait=true`; numa Idempotency-Key repetida, o job dela é `flex` e `job_id` traz o job a consultar). |
| 403 | — | objeto livre | `{"detail": {"error_code": "SERVICE_TIER_NOT_ALLOWED", "message", "job_id"}}`: `service_tier=priority` (ou o padrão `priority` da API key) sem a permissão `engines.service_tier.priority`. |

### POST /images/analyze

Executar tarefa de visão (JSON base64)

Autorização: **JWT ou API key**. Operation ID: `analyze_image_images_analyze_post`.

Todas as tarefas do Florence integrado, descobríveis em GET /images/capabilities.

Captions/OCR/detecção/propostas não recebem entradas adicionais. Grounding,
detecção por vocabulário e segmentação por expressão exigem text_input.
Tarefas REGION_TO_* exigem region=[x_min,y_min,x_max,y_max] normalizada (0..1).
generation controla a decodificação. Parâmetros incompatíveis são rejeitados.

Por padrão retorna 202 com job_id; consulte /jobs/{job_id}/result. wait=true
retorna o resultado completo ou 504 com o mesmo job_id, sem cancelar a tarefa.
A resposta preserva output do modelo e regions em pixels da imagem original.

mode=full executa as 15famílias num único job, com entradas derivadas da
imagem. Idempotency-Key é obrigatória; full_options aceita queries (até 3),
regions (até 4), generation e deadline_seconds (até 900, incluindo fila).
Full rejeita task/text_input/region/generation na raiz. datalake opcional
recebe Destination com partitioning/partition_values. Resultado full possui
coverage/results/resolved_inputs e pode terminar partial/failed/cancelled.

output_format=markdown (com wait=true) devolve o resultado como
text/markdown: a tarefa e o texto, com tabela de regiões quando houver; em
mode=full, descrição, OCR, detecções, rostos (v2) e o estado de cada tarefa.
O formato fica gravado no job (padrão de /jobs/{job_id}/result); 202, 504 e
erros continuam JSON. Não entra na Idempotency-Key.

Operações compostas exigem Idempotency-Key. Mesma chave e payload retornam o mesmo job; payload divergente retorna 409 e job excluído retorna 410. wait=false retorna 202; wait=true pode retornar 504 mantendo o job. Full sem perfil conserva v1; v2 inclui rostos e expressões.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `idempotency-key` | header | não | string / null |  | Obrigatória em mode=full (1..128 caracteres); repetir a mesma solicitação devolve o mesmo job. Em mode=single: Opcional (1..128 caracteres). Repetir a mesma solicitação com a mesma chave não cria outro job: com wait=false devolve o mesmo 202 com o job_id existente; com wait=true espera pelo job existente (mesmo prazo, mesmo 504 com job_id) ou responde do resultado já gravado. A chave cobre a imagem, o nome do arquivo, a operação, as opções da tarefa, projeto/pasta e tags; a mesma chave com outra solicitação (inclusive outra operação ou mode=full) é 409 IMAGE_IDEMPOTENCY_KEY_REUSED, e a de um job excluído é 410 IMAGE_JOB_DELETED. purge_source, output_format, service_tier e wait não fazem parte da chave: a repetição devolve o job como foi criado, renderizado no output_format pedido. Se a tentativa anterior falhou, a mesma chave cria uma nova tentativa (novo job). Sem o header (ou vazio), nada muda. |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [ImageFullAnalyzeRequest](#model-imagefullanalyzerequest) / [ImageAnalyzeRequest](#model-imageanalyzerequest).

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [ImageAnalyzeResponse](#model-imageanalyzeresponse) / [ImageFullAnalyzeResponse](#model-imagefullanalyzeresponse) / [ImageFullQueuedResponse](#model-imagefullqueuedresponse) / [JobCreatedResponse](#model-jobcreatedresponse) | Resultado (wait=true). Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 200 | text/markdown | string | Resultado (wait=true). Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 202 | application/json | [ImageFullQueuedResponse](#model-imagefullqueuedresponse) / [JobCreatedResponse](#model-jobcreatedresponse) | Accepted |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error. Também `{"detail": {"error_code", "message", "job_id"}}` com `error_code` `SERVICE_TIER_INVALID` (valor fora de auto&#124;standard&#124;priority&#124;flex) ou `SERVICE_TIER_REQUIRES_ASYNC` (`flex` com `wait=true`; numa Idempotency-Key repetida, o job dela é `flex` e `job_id` traz o job a consultar). |
| 409 | — | objeto livre | Chave utilizada com outra solicitação. |
| 410 | — | objeto livre | Job da chave excluído; envie uma chave nova. |
| 403 | — | objeto livre | `{"detail": {"error_code": "SERVICE_TIER_NOT_ALLOWED", "message", "job_id"}}`: `service_tier=priority` (ou o padrão `priority` da API key) sem a permissão `engines.service_tier.priority`. |

### POST /images/analyze/upload

Executar tarefa de visão (multipart)

Autorização: **JWT ou API key**. Operation ID: `analyze_image_upload_images_analyze_upload_post`.

Mesmas tarefas/validações do JSON /images/analyze. region e generation são JSON nos campos multipart.

Para regiões, 0 representa esquerda/topo e 1 direita/base. Não aceita regiões
invertidas/vazias nem texto em tarefas que não o utilizam. Nenhum job é criado
quando as opções são inválidas. Front e integração podem consultar o catálogo
de tarefas e o schema de geração em /images/capabilities.

mode=full: header Idempotency-Key obrigatório, full_options e datalake
codificados como JSON. task, text_input, region e generation na raiz são
incompatíveis com full, mesmo quando explicitamente vazios/padrão.

Operações compostas exigem Idempotency-Key. Mesma chave e payload retornam o mesmo job; payload divergente retorna 409 e job excluído retorna 410. wait=false retorna 202; wait=true pode retornar 504 mantendo o job. Full sem perfil conserva v1; v2 inclui rostos e expressões.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `idempotency-key` | header | não | string / null |  | Obrigatória em mode=full (1..128 caracteres); repetir a mesma solicitação devolve o mesmo job. Em mode=single: Opcional (1..128 caracteres). Repetir a mesma solicitação com a mesma chave não cria outro job: com wait=false devolve o mesmo 202 com o job_id existente; com wait=true espera pelo job existente (mesmo prazo, mesmo 504 com job_id) ou responde do resultado já gravado. A chave cobre a imagem, o nome do arquivo, a operação, as opções da tarefa, projeto/pasta e tags; a mesma chave com outra solicitação (inclusive outra operação ou mode=full) é 409 IMAGE_IDEMPOTENCY_KEY_REUSED, e a de um job excluído é 410 IMAGE_JOB_DELETED. purge_source, output_format, service_tier e wait não fazem parte da chave: a repetição devolve o job como foi criado, renderizado no output_format pedido. Se a tentativa anterior falhou, a mesma chave cria uma nova tentativa (novo job). Sem o header (ou vazio), nada muda. |

Corpo obrigatório: sim.

Content-Type: `multipart/form-data`. Esquema: [Body_analyze_image_upload_images_analyze_upload_post](#model-body_analyze_image_upload_images_analyze_upload_post).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `mode` | não | string | default="single"; enum=["single", "full"] |  |
| `full_options` | não | string / null |  | JSON ImageFullOptions para mode=full |
| `datalake` | não | string / null |  | JSON Destination opcional para mode=full |
| `file` | sim | string (binary) |  | Imagem PNG, JPEG, WEBP, BMP, GIF ou TIFF |
| `task` | não | string | default="<MORE_DETAILED_CAPTION>"; enum=["<CAPTION>", "<DETAILED_CAPTION>", "<MORE_DETAILED_CAPTION>", "<OCR>", "<OCR_WITH_REGION>", "<OD>", "<DENSE_REGION_CAPTION>", "<REGION_PROPOSAL>", "<CAPTION_TO_PHRASE_GROUNDING>", "<REFERRING_EXPRESSION_SEGMENTATION>", "<REGION_TO_SEGMENTATION>", "<OPEN_VOCABULARY_DETECTION>", "<REGION_TO_CATEGORY>", "<REGION_TO_DESCRIPTION>", "<REGION_TO_OCR>"] |  |
| `text_input` | não | string / null |  |  |
| `region` | não | string / null |  | Array JSON [x_min,y_min,x_max,y_max], normalizado entre 0 e 1. |
| `generation` | não | string / null |  | Objeto JSON conforme VisionGenerationOptions; omitido usa os padrões do worker. |
| `wait` | não | boolean | default=false | false retorna 202 com job_id; true espera pelo resultado. |
| `tags` | não | string / null |  | Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. mode=single com wait=true: a resposta ainda ecoa `image_base64` no topo (vem dos bytes desta requisição, não de uma cópia guardada). mode=full: a resposta (wait=true) e o relatório trazem `image.image_base64` null, e `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. Não faz parte da Idempotency-Key: repetir a chave com outro `output_format` devolve o mesmo job, apenas renderizado no formato pedido (o padrão gravado no job é o da primeira tentativa). |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [ImageAnalyzeResponse](#model-imageanalyzeresponse) / [ImageFullAnalyzeResponse](#model-imagefullanalyzeresponse) / [ImageFullQueuedResponse](#model-imagefullqueuedresponse) / [JobCreatedResponse](#model-jobcreatedresponse) | Resultado (wait=true). Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 200 | text/markdown | string | Resultado (wait=true). Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 202 | application/json | [ImageFullQueuedResponse](#model-imagefullqueuedresponse) / [JobCreatedResponse](#model-jobcreatedresponse) | Accepted |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error. Também `{"detail": {"error_code", "message", "job_id"}}` com `error_code` `SERVICE_TIER_INVALID` (valor fora de auto&#124;standard&#124;priority&#124;flex) ou `SERVICE_TIER_REQUIRES_ASYNC` (`flex` com `wait=true`; numa Idempotency-Key repetida, o job dela é `flex` e `job_id` traz o job a consultar). |
| 409 | — | objeto livre | Chave utilizada com outra solicitação. |
| 410 | — | objeto livre | Job da chave excluído; envie uma chave nova. |
| 403 | — | objeto livre | `{"detail": {"error_code": "SERVICE_TIER_NOT_ALLOWED", "message", "job_id"}}`: `service_tier=priority` (ou o padrão `priority` da API key) sem a permissão `engines.service_tier.priority`. |

### POST /images/describe/upload

Descrever imagem (multipart)

Autorização: **JWT ou API key**. Operation ID: `describe_image_upload_images_describe_upload_post`.

Igual a `POST /images/describe`, com a imagem em `multipart/form-data`.

Existe como caminho irmão porque o FastAPI não hospeda um corpo JSON e
parâmetros `File`/`Form` na mesma operação — e sniffar o content-type
produziria uma única operação ilegível no OpenAPI.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `idempotency-key` | header | não | string / null |  | Opcional (1..128 caracteres). Repetir a mesma solicitação com a mesma chave não cria outro job: com wait=false devolve o mesmo 202 com o job_id existente; com wait=true espera pelo job existente (mesmo prazo, mesmo 504 com job_id) ou responde do resultado já gravado. A chave cobre a imagem, o nome do arquivo, a operação, as opções da tarefa, projeto/pasta e tags; a mesma chave com outra solicitação (inclusive outra operação ou mode=full) é 409 IMAGE_IDEMPOTENCY_KEY_REUSED, e a de um job excluído é 410 IMAGE_JOB_DELETED. purge_source, output_format, service_tier e wait não fazem parte da chave: a repetição devolve o job como foi criado, renderizado no output_format pedido. Se a tentativa anterior falhou, a mesma chave cria uma nova tentativa (novo job). Sem o header (ou vazio), nada muda. |

Corpo obrigatório: sim.

Content-Type: `multipart/form-data`. Esquema: [Body_describe_image_upload_images_describe_upload_post](#model-body_describe_image_upload_images_describe_upload_post).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `file` | sim | string (binary) |  | Imagem (PNG, JPEG, WEBP, BMP, GIF, TIFF) |
| `task` | não | string | default="<MORE_DETAILED_CAPTION>" | <MORE_DETAILED_CAPTION>, <DETAILED_CAPTION> ou <CAPTION> |
| `tags` | não | string / null |  | Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta síncrona ainda ecoa `image_base64` no topo: vem dos bytes desta requisição, não de uma cópia guardada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. |
| `wait` | não | boolean | default=true | true (padrão) espera pelo resultado e responde 200, ou 504 com `job_id` quando passa de VISION_REQUEST_TIMEOUT_SECONDS. false cria o job e responde 202 com `job_id` na hora; o resultado sai em GET /jobs/{job_id} e GET /jobs/{job_id}/result. |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [ImageDescribeResponse](#model-imagedescriberesponse) | A descrição. Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 200 | text/markdown | string | A descrição. Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 202 | application/json | [JobCreatedResponse](#model-jobcreatedresponse) | Accepted |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error. Também `{"detail": {"error_code", "message", "job_id"}}` com `error_code` `SERVICE_TIER_INVALID` (valor fora de auto&#124;standard&#124;priority&#124;flex) ou `SERVICE_TIER_REQUIRES_ASYNC` (`flex` com `wait=true`; numa Idempotency-Key repetida, o job dela é `flex` e `job_id` traz o job a consultar). |
| 403 | — | objeto livre | `{"detail": {"error_code": "SERVICE_TIER_NOT_ALLOWED", "message", "job_id"}}`: `service_tier=priority` (ou o padrão `priority` da API key) sem a permissão `engines.service_tier.priority`. |

### POST /images/ocr

OCR de imagem (JSON base64)

Autorização: **JWT ou API key**. Operation ID: `ocr_image_images_ocr_post`.

Extrai o texto de uma imagem com `<OCR_WITH_REGION>` do Florence-2.

Devolve o texto completo e, por linha, o quadrilátero detectado
(`quad_box`, 8 valores) e o retângulo derivado (`bbox`, 4 valores), em
pixels absolutos da imagem original.

Uma imagem sem texto detectável é 200 com `text: ""` e `lines: []` — nunca
um 4xx.

Com `output_format=markdown`: `text/markdown; charset=utf-8` com
`# Texto da imagem` e uma linha por linha detectada ("Nenhum texto
detectado." quando vazio), seguido dos metadados.

Com `wait=false`: 202 com `job_id` na hora (sempre JSON); o resultado sai em
`GET /jobs/{job_id}/result`, como depois de um 504.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `idempotency-key` | header | não | string / null |  | Opcional (1..128 caracteres). Repetir a mesma solicitação com a mesma chave não cria outro job: com wait=false devolve o mesmo 202 com o job_id existente; com wait=true espera pelo job existente (mesmo prazo, mesmo 504 com job_id) ou responde do resultado já gravado. A chave cobre a imagem, o nome do arquivo, a operação, as opções da tarefa, projeto/pasta e tags; a mesma chave com outra solicitação (inclusive outra operação ou mode=full) é 409 IMAGE_IDEMPOTENCY_KEY_REUSED, e a de um job excluído é 410 IMAGE_JOB_DELETED. purge_source, output_format, service_tier e wait não fazem parte da chave: a repetição devolve o job como foi criado, renderizado no output_format pedido. Se a tentativa anterior falhou, a mesma chave cria uma nova tentativa (novo job). Sem o header (ou vazio), nada muda. |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [ImageOcrRequest](#model-imageocrrequest).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `image_base64` | sim | string |  | Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF. |
| `tags` | não | array de string / null |  | Tags do job (ex.: ["cliente-x", "nf"]). Viram minúsculas; até 20 de até 50 caracteres. |
| `filename` | não | string / null |  | Nome de identificação opcional. |
| `project` | não | string / null |  | Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a `project`). |
| `folder` | não | string / null |  | Nome da pasta no projeto (opcional, get-or-add, sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta síncrona ainda ecoa `image_base64` no topo: vem dos bytes desta requisição, não de uma cópia guardada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. |
| `wait` | não | boolean | default=true | true (padrão) espera pelo resultado e responde 200, ou 504 com `job_id` quando passa de VISION_REQUEST_TIMEOUT_SECONDS. false cria o job e responde 202 com `job_id` na hora; o resultado sai em GET /jobs/{job_id} e GET /jobs/{job_id}/result. |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [ImageOcrResponse](#model-imageocrresponse) | O texto. Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 200 | text/markdown | string | O texto. Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 202 | application/json | [JobCreatedResponse](#model-jobcreatedresponse) | Accepted |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error. Também `{"detail": {"error_code", "message", "job_id"}}` com `error_code` `SERVICE_TIER_INVALID` (valor fora de auto&#124;standard&#124;priority&#124;flex) ou `SERVICE_TIER_REQUIRES_ASYNC` (`flex` com `wait=true`; numa Idempotency-Key repetida, o job dela é `flex` e `job_id` traz o job a consultar). |
| 403 | — | objeto livre | `{"detail": {"error_code": "SERVICE_TIER_NOT_ALLOWED", "message", "job_id"}}`: `service_tier=priority` (ou o padrão `priority` da API key) sem a permissão `engines.service_tier.priority`. |

### POST /images/ocr/upload

OCR de imagem (multipart)

Autorização: **JWT ou API key**. Operation ID: `ocr_image_upload_images_ocr_upload_post`.

Igual a `POST /images/ocr`, com a imagem em `multipart/form-data`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `idempotency-key` | header | não | string / null |  | Opcional (1..128 caracteres). Repetir a mesma solicitação com a mesma chave não cria outro job: com wait=false devolve o mesmo 202 com o job_id existente; com wait=true espera pelo job existente (mesmo prazo, mesmo 504 com job_id) ou responde do resultado já gravado. A chave cobre a imagem, o nome do arquivo, a operação, as opções da tarefa, projeto/pasta e tags; a mesma chave com outra solicitação (inclusive outra operação ou mode=full) é 409 IMAGE_IDEMPOTENCY_KEY_REUSED, e a de um job excluído é 410 IMAGE_JOB_DELETED. purge_source, output_format, service_tier e wait não fazem parte da chave: a repetição devolve o job como foi criado, renderizado no output_format pedido. Se a tentativa anterior falhou, a mesma chave cria uma nova tentativa (novo job). Sem o header (ou vazio), nada muda. |

Corpo obrigatório: sim.

Content-Type: `multipart/form-data`. Esquema: [Body_ocr_image_upload_images_ocr_upload_post](#model-body_ocr_image_upload_images_ocr_upload_post).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `file` | sim | string (binary) |  | Imagem (PNG, JPEG, WEBP, BMP, GIF, TIFF) |
| `tags` | não | string / null |  | Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta síncrona ainda ecoa `image_base64` no topo: vem dos bytes desta requisição, não de uma cópia guardada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. |
| `wait` | não | boolean | default=true | true (padrão) espera pelo resultado e responde 200, ou 504 com `job_id` quando passa de VISION_REQUEST_TIMEOUT_SECONDS. false cria o job e responde 202 com `job_id` na hora; o resultado sai em GET /jobs/{job_id} e GET /jobs/{job_id}/result. |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [ImageOcrResponse](#model-imageocrresponse) | O texto. Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 200 | text/markdown | string | O texto. Com `output_format=markdown`, o mesmo resultado como `text/markdown; charset=utf-8`. |
| 202 | application/json | [JobCreatedResponse](#model-jobcreatedresponse) | Accepted |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error. Também `{"detail": {"error_code", "message", "job_id"}}` com `error_code` `SERVICE_TIER_INVALID` (valor fora de auto&#124;standard&#124;priority&#124;flex) ou `SERVICE_TIER_REQUIRES_ASYNC` (`flex` com `wait=true`; numa Idempotency-Key repetida, o job dela é `flex` e `job_id` traz o job a consultar). |
| 403 | — | objeto livre | `{"detail": {"error_code": "SERVICE_TIER_NOT_ALLOWED", "message", "job_id"}}`: `service_tier=priority` (ou o padrão `priority` da API key) sem a permissão `engines.service_tier.priority`. |

### GET /images/capabilities

Estado do subsistema de visão

Autorização: **JWT ou API key**. Operation ID: `vision_capabilities_images_capabilities_get`.

O que o worker de visão consegue fazer *neste* deploy.

A resposta vem do worker, não da API: a única resposta que vale alguma
coisa descreve o processo que de fato carrega o modelo, e calcular isso
aqui obrigaria a API a importar torch.

## Lê, não enfileira

A sonda **não** é uma task. Uma task de sonda ia para `settings.vision_queue`
— uma vaga só, `worker_prefetch_multiplier=1` — e portanto ficava atrás de
uma inferência de até `vision_task_timeout_seconds`. Consequência: este
endpoint respondia "nenhum worker de visão" exatamente quando havia um
worker *ocupado*, ou seja, no único momento em que alguém consulta. E, pior,
nada limitava a fila: quem batesse aqui em laço enfileirava sondas mais
rápido do que a vaga única drenava, matando a inferência de verdade com a
própria ferramenta de diagnóstico.

Agora o worker publica um heartbeat com TTL no Redis
(`workers/vision_tasks.publish_vision_heartbeat`, em uma thread daemon que
continua rodando durante a inferência) e esta rota faz um GET. Os quatro
estados ficam distinguíveis:

| estado                                  | resposta                                             |
|-----------------------------------------|------------------------------------------------------|
| nenhum worker rodando                   | `dependencies_installed=false` + `reason` de ausência |
| worker rodando e ocioso                 | o relatório do worker                                 |
| worker rodando e **ocupado**            | o relatório do worker — ocupado não é ausente         |
| worker rodando **sem as dependências**  | `dependencies_installed=false` + o `reason` do worker |

Sempre 200: uma sonda de ops não pode dar 5xx quando aquilo que ela sonda
está fora do ar.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [VisionCapabilitiesResponse](#model-visioncapabilitiesresponse) | Successful Response |

### POST /images/{job_id}/cancel

Cancelar análise composta de imagem

Autorização: **JWT ou API key**. Operation ID: `cancel_full_image_images__job_id__cancel_post`.

Cancela Full Analysis ou análise facial do próprio usuário, preservando checkpoints concluídos. Não cancela tarefas de visão single.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## Live transcription

Sessões de transcrição ao vivo: criar (ticket do WebSocket), consultar e cancelar.

### GET /transcribe/live/sessions/availability

Disponibilidade da transcrição ao vivo

Autorização: **JWT ou API key**. Operation ID: `session_availability_transcribe_live_sessions_availability_get`.

Se uma sessão seria aceita agora, sem reservar vaga. Consulte antes de abrir o
microfone: `available: false` traz o mesmo `code` que `POST` responderia (503).

- `LIVE_DISABLED`: desligada neste servidor (`LIVE_TRANSCRIPTION_ENABLED`)
- `LIVE_NOT_READY`: worker ao vivo fora do ar ou aquecendo
- `LIVE_CAPACITY_FULL`: todas as vagas em uso
- `diarization`: o mesmo para sessões com identificação de falantes
  (`LIVE_DIARIZATION_NOT_READY` quando não qualificada ou sem vaga)

É um retrato: entre esta resposta e o `POST` a vaga pode ser ocupada.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### POST /transcribe/live/sessions

Criar sessão de transcrição ao vivo

Autorização: **JWT ou API key**. Operation ID: `create_session_transcribe_live_sessions_post`.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [CreateSession](#model-createsession).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `project` | não | string / null |  |  |
| `project_id` | não | string / null |  |  |
| `folder` | não | string / null |  |  |
| `folder_id` | não | string / null |  |  |
| `name` | não | string | default="Transcrição ao vivo"; minLength=1; maxLength=1000 |  |
| `tags` | não | array de string |  |  |
| `language` | não | string | default="pt"; const="pt" |  |
| `audio` | não | [AudioFormat](#model-audioformat) |  |  |
| `protocol` | não | integer | default=1; enum=[1, 2] |  |
| `diarize` | não | boolean | default=false |  |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando a sessão termina: `job.completed` quando a transcrição final é publicada, `job.failed` se a sessão falhar (cancelada: sem evento). Só metadados; assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL: 422 `INVALID_CALLBACK_URL`. Detalhes: docs/features/webhooks.md |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /transcribe/live/sessions/{job_id}

Estado da sessão ao vivo

Autorização: **JWT ou API key**. Operation ID: `session_status_transcribe_live_sessions__job_id__get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### DELETE /transcribe/live/sessions/{job_id}

Cancelar sessão ao vivo

Autorização: **JWT ou API key**. Operation ID: `cancel_session_transcribe_live_sessions__job_id__delete`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## Tags

Tags do usuário e tags de cada job.

### GET /tags

Listar as tags do usuário

Autorização: **JWT ou API key**. Operation ID: `list_tags_tags_get`.

Todas as tags usadas nos jobs do usuário, com quantos jobs têm cada uma.

Ordenadas da mais usada para a menos usada. Serve para autocompletar e
para montar filtros; filtre a lista com `GET /jobs?tag=...`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [TagListResponse](#model-taglistresponse) | Successful Response |

### PUT /jobs/{job_id}/tags

Definir as tags de um job

Autorização: **JWT ou API key**. Operation ID: `replace_job_tags_jobs__job_id__tags_put`.

Substitui as tags do job pela lista enviada (`[]` remove todas).

As tags são normalizadas como na criação: minúsculas, sem `#`, sem repetição.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [JobTagsUpdate](#model-jobtagsupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `tags` | sim | array de string |  | A lista completa de tags do job (substitui as atuais). |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [JobTagsResponse](#model-jobtagsresponse) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## Datalakes

Conexões S3/MinIO de destino, buckets, prévia de particionamento e entrega do resultado de um job.

### POST /datalakes/discover

Descobrir conexão de datalake

Autorização: **JWT ou API key**. Operation ID: `discover_connection_datalakes_discover_post`.

Read buckets with draft settings, without creating or updating a connection.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [DiscoverConnection](#model-discoverconnection).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `provider` | sim | string | enum=["s3", "minio", "gcs", "azure"] |  |
| `config` | não | [ConnectionConfig](#model-connectionconfig) |  |  |
| `credentials` | não | object / null |  |  |
| `connection_id` | não | string / null |  |  |
| `bucket` | não | string / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /datalakes/buckets

Criar bucket

Autorização: **JWT ou API key**. Operation ID: `create_bucket_datalakes_buckets_post`.

Create storage now; saving the connection remains a separate operation.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [CreateBucket](#model-createbucket).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `provider` | sim | string | enum=["s3", "minio", "gcs", "azure"] |  |
| `config` | não | [ConnectionConfig](#model-connectionconfig) |  |  |
| `credentials` | não | object / null |  |  |
| `connection_id` | não | string / null |  |  |
| `bucket` | sim | string | minLength=3; maxLength=222 |  |
| `location` | não | string / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /datalakes/partition-preview

Prévia do particionamento

Autorização: **JWT ou API key**. Operation ID: `partition_preview_datalakes_partition_preview_post`.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [PartitionPreview](#model-partitionpreview).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `connection_id` | não | string / null |  |  |
| `partitioning` | não | [PartitionStrategy](#model-partitionstrategy) / null |  |  |
| `partition_values` | não | object | additionalProperties={"type": "string"} |  |
| `prefix` | não | string | default=""; maxLength=700 |  |
| `created_at` | não | string (date-time) / null |  |  |
| `project_id` | não | string / null |  |  |
| `folder_id` | não | string / null |  |  |
| `source_type` | não | string / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /datalakes

Listar conexões de datalake

Autorização: **JWT ou API key**. Operation ID: `list_connections_datalakes_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### POST /datalakes

Criar conexão de datalake

Autorização: **JWT ou API key**. Operation ID: `create_connection_datalakes_post`.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [ConnectionCreate](#model-connectioncreate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `name` | sim | string | minLength=1; maxLength=150 |  |
| `provider` | sim | string | enum=["s3", "minio", "gcs", "azure"] |  |
| `config` | não | [ConnectionConfig](#model-connectionconfig) |  |  |
| `credentials` | sim | object | additionalProperties={"type": "string", "format": "password", "writeOnly": true} |  |
| `enabled` | não | boolean | default=true |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### PATCH /datalakes/{connection_id}

Atualizar conexão de datalake

Autorização: **JWT ou API key**. Operation ID: `update_connection_datalakes__connection_id__patch`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `connection_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [ConnectionUpdate](#model-connectionupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `name` | não | string / null |  |  |
| `config` | não | [ConnectionConfig](#model-connectionconfig) / null |  |  |
| `credentials` | não | object / null |  |  |
| `enabled` | não | boolean / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### DELETE /datalakes/{connection_id}

Excluir conexão de datalake

Autorização: **JWT ou API key**. Operation ID: `delete_connection_datalakes__connection_id__delete`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `connection_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 204 | — | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /datalakes/{connection_id}/buckets

Listar buckets da conexão

Autorização: **JWT ou API key**. Operation ID: `list_buckets_datalakes__connection_id__buckets_get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `connection_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /datalakes/{connection_id}/test

Testar conexão de datalake

Autorização: **JWT ou API key**. Operation ID: `test_connection_datalakes__connection_id__test_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `connection_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [TestConnection](#model-testconnection).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `bucket` | não | string / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /datalakes/{connection_id}/objects

Listar objetos da conexão

Autorização: **JWT ou API key**. Operation ID: `list_objects_datalakes__connection_id__objects_get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `connection_id` | path | sim | string |  |  |
| `bucket` | query | sim | string |  |  |
| `prefix` | query | não | string | default="" |  |
| `limit` | query | não | integer | default=100; minimum=1; maximum=1000 |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /jobs/{job_id}/datalake

Estado da entrega no datalake

Autorização: **JWT ou API key**. Operation ID: `get_delivery_jobs__job_id__datalake_get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /jobs/{job_id}/datalake/retry

Refazer entrega no datalake

Autorização: **JWT ou API key**. Operation ID: `retry_delivery_jobs__job_id__datalake_retry_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 202 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## API Keys

Criar, listar, vincular a um projeto e revogar API keys, e descrever a key do pedido.

### GET /api-keys/

Listar API keys

Autorização: **JWT ou API key**. Operation ID: `list_api_keys_api_keys__get`.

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

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | array de [APIKeyInfo](#model-apikeyinfo) | Successful Response |

### POST /api-keys/

Criar API key

Autorização: **JWT ou API key**. Operation ID: `create_api_key_api_keys__post`.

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

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [APIKeyCreate](#model-apikeycreate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `name` | sim | string | minLength=1; maxLength=100 |  |
| `expires_in_days` | não | integer / null |  |  |
| `project` | não | string / null |  | Projeto vinculado, por nome (criado se não existir). Exclusivo com project_id. |
| `project_id` | não | string / null |  | Projeto vinculado, por ID. Exclusivo com project. |
| `default_service_tier` | não | string / null |  | Nível de serviço dos pedidos feitos com esta key que mandam `service_tier=auto` (ou nada): `standard`, `priority` ou `flex`; null = `standard`. Gravar `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`), conferida de novo a cada uso. Valor fora da lista: 422 `SERVICE_TIER_INVALID`. |
| `scope` | não | string / null |  | What the key may do. Omitted or null: everything its owner can. `transcription`: create transcriptions and read the account's transcription jobs, nothing else; audio sent through `POST /upload` or `POST /convert` before 1.25.0 may answer 404. It cannot be changed later. |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | [APIKeyResponse](#model-apikeyresponse) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error. Também `{"detail": {"code": "SERVICE_TIER_INVALID", "message"}}`: `default_service_tier` fora de standard&#124;priority&#124;flex. |
| 403 | — | objeto livre | `{"detail": {"code": "SERVICE_TIER_NOT_ALLOWED", "message"}}`: `default_service_tier=priority` sem a permissão `engines.service_tier.priority`, ou numa key com `scope`. |

### GET /api-keys/current

A API key deste pedido

Autorização: **JWT ou API key**. Operation ID: `current_api_key_api_keys_current_get`.

The API key that made this request: its scope, its project and when it expires.
The key itself is not returned.

## Errors:
- 401: Not authenticated

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [CurrentAPIKey](#model-currentapikey) | Successful Response |
| 400 | — | objeto livre | `API_KEY_REQUIRED`: the request used a login session, not an API key |
| 403 | — | objeto livre | `API_KEY_SCOPE_DENIED`: this server does not know the scope of the key |
| 429 | — | objeto livre | `REQUEST_RATE_LIMITED`: the key has a scope and is past its limit; see `Retry-After` |

### PATCH /api-keys/{key_id}

Vincular API key a um projeto ou mudar seu nível de serviço

Autorização: **JWT ou API key**. Operation ID: `update_api_key_project_api_keys__key_id__patch`.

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

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `key_id` | path | sim | string (uuid) |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [APIKeyProjectUpdate](#model-apikeyprojectupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `project_id` | não | string / null |  | Projeto para onde vão os uploads desta key que não dizem o projeto; null desvincula. Omitido: o vínculo não muda. |
| `default_service_tier` | não | string / null |  | Nível de serviço dos pedidos feitos com esta key que mandam `service_tier=auto` (ou nada): `standard`, `priority` ou `flex`; null = `standard`. Gravar `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`), conferida de novo a cada uso. Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Omitido: o padrão não muda. |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [APIKeyInfo](#model-apikeyinfo) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error. Também `{"detail": {"code": "SERVICE_TIER_INVALID", "message"}}`: `default_service_tier` fora de standard&#124;priority&#124;flex. |
| 403 | — | objeto livre | `{"detail": {"code": "SERVICE_TIER_NOT_ALLOWED", "message"}}`: `default_service_tier=priority` sem a permissão `engines.service_tier.priority`, ou numa key com `scope`. |

### DELETE /api-keys/{key_id}

Revogar API key

Autorização: **JWT ou API key**. Operation ID: `revoke_api_key_api_keys__key_id__delete`.

Revoke (delete) an API key

## Path Parameters:
- `key_id`: UUID of the API key to revoke

## Returns:
204 No Content on success

## Errors:
- 401: Not authenticated
- 404: API key not found or doesn't belong to user

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `key_id` | path | sim | string (uuid) |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 204 | — | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## IAM

Catálogo de permissões, verificação das permissões do chamador e vínculos (bindings) de papéis de plataforma e de engines.

### GET /iam/permissions

Catálogo de permissões e papéis gerenciados

Autorização: **JWT ou API key**. Operation ID: `list_permissions_iam_permissions_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### POST /iam/check

Verificar permissões de plataforma do chamador

Autorização: **JWT ou API key**. Operation ID: `check_permissions_iam_check_post`.

Answers for the caller only, as IAM_MODE decides it, and never audits (asking
is not exercising). Only platform/IAM permissions in this slice: a data or 0009
engine permission, or a name outside the catalog, is a 422.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: array de [PermissionCheck](#model-permissioncheck).

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | array de [PermissionCheckResult](#model-permissioncheckresult) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/iam/bindings

Listar vínculos de plataforma e de engines

Autorização: **Administrador (JWT ou API key)**. Operation ID: `list_bindings_admin_iam_bindings_get`.

Filtered per row: platform bindings for `iam.bindings.read` (as IAM_MODE
decides it); engines bindings the caller's 0009 delegation covers (bootstrap
sees them all), with `engine_access_enabled`. Newest first.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `include_inactive` | query | não | boolean | default=false |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/iam/bindings

Conceder papel de plataforma ou de engines

Autorização: **Administrador (somente JWT)**. Operation ID: `grant_binding_admin_iam_bindings_post`.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [BindingCreate](#model-bindingcreate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `subject_type` | não | string | default="user" |  |
| `subject_id` | sim | string |  |  |
| `role` | sim | string |  |  |
| `expires_at` | não | string / null |  |  |
| `permissions` | não | array de string / null |  |  |
| `condition_ref` | não | string / null |  |  |
| `delegation` | não | [Delegation](#model-delegation) / null |  |  |
| `parent_id` | não | string / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/iam/bindings/{binding_id}/revoke

Revogar vínculo de plataforma ou de engines

Autorização: **Administrador (somente JWT)**. Operation ID: `revoke_binding_admin_iam_bindings__binding_id__revoke_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `binding_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [BindingRevoke](#model-bindingrevoke).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## Admin & Monitoring

Administração da plataforma: estatísticas, jobs travados, retry em massa, limpeza e saúde do broker e do monitoramento.

### GET /admin/stats

Estatísticas do sistema

Autorização: **Administrador (JWT ou API key)**. Operation ID: `get_stats_admin_stats_get`.

Get comprehensive system statistics for monitoring dashboard

Returns counts of jobs/pages by status, stuck jobs, etc.
Useful for building admin dashboards and monitoring tools.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |

### GET /admin/jobs/stuck

Listar jobs travados

Autorização: **Administrador (JWT ou API key)**. Operation ID: `list_stuck_jobs_admin_jobs_stuck_get`.

List all jobs currently stuck in processing state

Args:
    threshold_minutes: Override default threshold (from config if not specified)
    limit: Maximum number of jobs to return

Returns:
    List of stuck jobs with details

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `threshold_minutes` | query | não | integer |  |  |
| `limit` | query | não | integer | default=100 |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/jobs/recover-stuck

Recuperar jobs travados

Autorização: **Administrador (JWT ou API key)**. Operation ID: `recover_stuck_jobs_admin_jobs_recover_stuck_post`.

Manually trigger the stuck job detection and recovery process

This runs the same logic as the periodic monitoring task,
but can be triggered on-demand by administrators.

Args:
    threshold_minutes: Override default threshold (from config if not specified)

Returns:
    Number of jobs/pages marked as failed

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `threshold_minutes` | query | não | integer |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/jobs/{job_id}/retry-all-failed

Refazer todas as páginas com falha de um job

Autorização: **Administrador (JWT ou API key)**. Operation ID: `retry_all_failed_pages_admin_jobs__job_id__retry_all_failed_post`.

Retry all failed pages of a specific job

Requeues every FAILED page still under the retry limit
(`MONITORING_MAX_RETRY_COUNT`), exactly like the per-page retry
(`POST /jobs/{job_id}/pages/{n}/retry`): the original PDF is located first,
then the pages become pending and the job processing, under the job's row
lock (the same lock the source purge takes).

Returns:
    Number of pages queued for retry

Errors:
    404: job not found
    409 `SOURCE_NOT_AVAILABLE`: the original was deleted (purge_source /
    DELETE /jobs/{id}/source); nothing was changed

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/cleanup

Limpar jobs antigos

Autorização: **Administrador (JWT ou API key)**. Operation ID: `trigger_cleanup_admin_cleanup_post`.

Manually trigger cleanup of old completed/failed jobs from Redis

Args:
    days_old: Override default days threshold (from config if not specified)

Returns:
    Number of jobs cleaned up

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `days_old` | query | não | integer |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/health/monitoring

Saúde do monitoramento

Autorização: **Administrador (JWT ou API key)**. Operation ID: `monitoring_health_admin_health_monitoring_get`.

Check if the monitoring system (Celery Beat) is functioning

Returns information about scheduled tasks and their last run times

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |

### GET /admin/broker/unacked

Listar mensagens não confirmadas do broker

Autorização: **Administrador (JWT ou API key)**. Operation ID: `list_broker_unacked_admin_broker_unacked_get`.

Messages the Celery broker holds as delivered but not yet acknowledged.

Each one is either a task running now or one whose worker died - the latter only
returns to its queue after CELERY_VISIBILITY_TIMEOUT_SECONDS (hours). `orphans` is
the latest check by workers.monitoring.check_broker_unacked: messages no live
worker held on two consecutive checks. Requeue one with
POST /admin/broker/unacked/{delivery_tag}/requeue.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |

### GET /admin/docling/cold-starts

Cold starts do Docling por hora e por worker

Autorização: **Administrador (JWT ou API key)**. Operation ID: `docling_cold_starts_admin_docling_cold_starts_get`.

Últimas 24 h (UTC), uma linha por hora e por worker: quantas vezes o conversor do
Docling foi construído (cada vez custa ~10 s carregando pesos), por motivo
(`process_start` = primeiro conversor do processo, `new_options` = combinação nova de
opções, `evicted` = combinação expulsa do cache LRU), segundos totais, processos
filhos iniciados/encerrados (reciclagem por --max-memory-per-child), maior RSS atual visto
no encerramento (`rss_kb_max`, KB), maior pico de RSS (`peak_rss_kb`, KB: o valor que o
billiard compara com --max-memory-per-child) e `cold_starts_per_100_conversions` (conversões = pedidos de
conversor, um por página). `conversions_first`/`conversions_warm` contam as chamadas de
convert() (a primeira de cada conversor no processo carrega os pesos) com os segundos
em `convert_seconds_*`; `conversions_first_process` é a primeira do processo filho e
`conversions_failed` as que falharam; `pages_ok`/`pages_failed` contam páginas e
`docling_version` é a versão instalada. `recycle_memory_limit`/`recycle_max_tasks`/`recycle_shutdown`/`recycle_unknown` dizem por que os filhos saíram
(`memory_limit` = pico de RSS acima do limite, `max_tasks`, `shutdown`, `unknown`), com
`last_exitcode`, os limites do pool e `peak_rss_pct_of_limit` (pico / limite, em %).
`processes_vanished` conta os filhos que sumiram sem shutdown (SIGKILL: OOM do cgroup, time
limit rígido ou `docker kill`), notados pelo próximo filho a nascer; o OOM se separa pelo
`cgroup_oom_kill` (valor absoluto do contador do cgroup: compare hora com hora), e
`cgroup_memory_peak_kb`/`cgroup_memory_max_kb` mostram o pico e o teto do cgroup. Os contadores são cache Redis com TTL de 48 h: horas sem
dados não aparecem. Com `DOCLING_INIT_PIPELINE=true` o build já carrega os pesos: `seconds_total`
passa a incluí-los (`wrapper_seconds_total` + `pipeline_init_seconds_total`, com `pipeline_init_ok|failed|unavailable`)
e `convert_seconds_first` deve cair para perto do aquecido. `warn_per_hour` é o limiar do WARNING do monitoramento.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [DoclingColdStartsResponse](#model-doclingcoldstartsresponse) | Successful Response |

### POST /admin/broker/unacked/{delivery_tag}/requeue

Reenfileirar mensagem órfã do broker

Autorização: **Administrador (JWT ou API key)**. Operation ID: `requeue_broker_unacked_admin_broker_unacked__delivery_tag__requeue_post`.

Put an orphaned message back at the head of its queue, so its task runs again now
instead of after the visibility timeout.

Refused (409) unless the latest monitoring check flagged it as orphaned AND no
worker reports holding it right now - otherwise a task still running would run
twice.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `delivery_tag` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## Admin - Users

Visão dos usuários para o administrador da plataforma (`platform.users.read`): uso, gasto remoto do período, projetos, API keys e bindings de cada um. A única escrita é o teto mensal de gasto remoto do usuário (`platform.users.update`, auditada).

### GET /admin/users

Listar usuários com uso

Autorização: **Administrador (JWT ou API key)**. Operation ID: `list_users_admin_users_get`.

Todos os usuários (ativos e inativos) com um resumo de uso: jobs por status, bytes enviados, páginas,
último job, chaves utilizáveis, projetos e último uso de chave. O uso conta só jobs de nível superior.
Usuários sem o campo de ordenação vão para o fim. `orphan_jobs` conta jobs cujo dono foi apagado.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `q` | query | não | string / null |  | Filtra por e-mail ou username (contém, sem caixa) |
| `sort` | query | não | string | default="last_job_at"; enum=["created_at", "last_job_at", "jobs_total", "bytes_uploaded"] |  |
| `order` | query | não | string | default="desc"; enum=["asc", "desc"] |  |
| `limit` | query | não | integer | default=50; minimum=1; maximum=200 |  |
| `offset` | query | não | integer | default=0; minimum=0 |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [AdminUserList](#model-adminuserlist) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/users/{user_id}

Detalhar usuário

Autorização: **Administrador (JWT ou API key)**. Operation ID: `get_user_admin_users__user_id__get`.

O resumo do usuário mais as API keys (metadados, nunca o segredo nem o hash), os projetos com pastas e
jobs, o uso por tipo de fonte e nos últimos 30 dias, e os bindings de IAM ativos dele. Bindings de engines
aparecem só para quem os veria em `GET /admin/iam/bindings` (autoridade de engines e sessão de login).

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `user_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [AdminUserDetail](#model-adminuserdetail) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/users/{user_id}/stats

Estatísticas do usuário no período

Autorização: **Administrador (JWT ou API key)**. Operation ID: `get_user_stats_admin_users__user_id__stats_get`.

Agregados dos jobs de nível superior do usuário criados no período: por tipo de trabalho (conversão de
documento, transcrição, imagem) e operação, status, origem, nível de serviço e projeto; volume (bytes,
páginas, duração de mídia); tempos de processamento dos concluídos (média exata, p50 e p90 aproximados);
a série por dia ou mês; o gasto em engines no período (por funcionalidade, engine e nível) e quantas chaves
foram usadas. Os dias são do fuso America/Sao_Paulo e o período tem no máximo 366 dias.

Os números vêm de agregados diários recalculados a cada 30 minutos, nunca dos jobs: `computed_at` diz até
quando eles estão completos e `refresh` traz o estado de um recálculo forçado
(`POST /admin/users/{user_id}/stats/refresh`). Somente leitura; nenhum nome de arquivo, URL ou texto de
erro sai daqui. 422 `INVALID_STATS_RANGE` para `from` depois de `to` ou período longo demais.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `user_id` | path | sim | string |  |  |
| `from` | query | não | string (date) / null |  | Primeiro dia local (YYYY-MM-DD). Padrão: `to` − 29 dias. |
| `to` | query | não | string (date) / null |  | Último dia local, inclusive. Padrão: hoje em America/Sao_Paulo. |
| `granularity` | query | não | string | default="day"; enum=["day", "month"] |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [AdminUserStats](#model-adminuserstats) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/users/{user_id}/stats/refresh

Forçar o recálculo das estatísticas do usuário

Autorização: **Administrador (JWT ou API key)**. Operation ID: `refresh_user_stats_admin_users__user_id__stats_refresh_post`.

Enfileira o recálculo dos agregados do usuário agora (os dias de hoje e ontem, os que têm jobs ou tentativas
em andamento e os marcados por um retry ou uma exclusão), sem esperar a rodada de 30 minutos. Responde 202
com o estado; acompanhe por `GET /admin/users/{user_id}/stats/refresh`. Um segundo pedido enquanto há um
na fila ou em andamento não enfileira nada (`already_queued: true`). Não recalcula o histórico inteiro.
503 `QUEUE_UNAVAILABLE` quando a fila não pode ser usada agora.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `user_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 202 | application/json | [StatsRefreshRequested](#model-statsrefreshrequested) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/users/{user_id}/stats/refresh

Estado do recálculo forçado das estatísticas do usuário

Autorização: **Administrador (JWT ou API key)**. Operation ID: `get_user_stats_refresh_admin_users__user_id__stats_refresh_get`.

Estado do último recálculo forçado: `idle` (nenhum em andamento: terminou ou nunca foi pedido), `queued`,
`running` ou `failed` (com `error_code`; some em 5 minutos). Um pedido que esperou na fila mais que o prazo
da mensagem (10 minutos) ou que passou do tempo máximo de execução aparece como `failed` com
`STATS_REFRESH_TIMEOUT` e pode ser pedido de novo. `computed_at` é o instante até o qual os
agregados estão completos: quando muda, recarregue as estatísticas.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `user_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [StatsRefreshState](#model-statsrefreshstate) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/users/{user_id}/remote-spend

Gasto remoto do usuário no período

Autorização: **Administrador (JWT ou API key)**. Operation ID: `get_user_remote_spend_admin_users__user_id__remote_spend_get`.

Gasto do usuário em engines remotas (pagas) no período de orçamento atual: liquidado (`settled_usd`),
reservado em andamento (`reserved_usd`) e a soma (`committed_usd`), que é o valor que o dispatcher compara
com o teto (com os níveis de serviço ligados, compara `committed_weighted_usd`, a mesma soma ponderada pelo
`cap_weight` de cada nível). `features` lista cada rota ativa com engine remota: o teto da rota, o teto efetivo para este
usuário (o `override_usd` quando definido, senão o da rota) e quanto ainda cabe. O período é o da engine
remota (dia de corte e fuso dela; com corte no dia 1, o mês do calendário).

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `user_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [RemoteSpend](#model-remotespend) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### PUT /admin/users/{user_id}/remote-spend

Definir teto mensal de gasto remoto do usuário

Autorização: **Administrador (somente JWT)**. Operation ID: `put_user_remote_spend_admin_users__user_id__remote_spend_put`.

Substitui, para este usuário e em todas as funcionalidades, o `user_period_limit_usd` das rotas.
`null` volta ao teto de cada rota; `0` impede o usuário de rodar em engines remotas (o item roda local
ou espera/falha conforme `on_no_engine`). Não concede uso remoto: `remote_allowed_for` e
`engines.remote.use` continuam decidindo quem pode ir para a nuvem, e o teto vale também para admins.
Exige sessão de login (JWT) e fica na auditoria (`user.set_remote_spend_limit`).

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `user_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [RemoteSpendUpdate](#model-remotespendupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `remote_spend_limit_usd` | sim | number / string / null |  | Teto mensal de gasto remoto do usuário em USD, em todas as funcionalidades. Obrigatório: null volta ao `user_period_limit_usd` de cada rota; 0: o usuário nunca roda remoto. |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [RemoteSpend](#model-remotespend) | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## Admin - Engines

Engines de processamento: cadastro, funcionalidades, GPUs, orçamento, credenciais, testes, benchmarks e rotas por funcionalidade.

### GET /admin/routing

Rotas por funcionalidade e backlog

Autorização: **Administrador (JWT ou API key)**. Operation ID: `list_routes_admin_routing_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | array de object | Successful Response |

### PUT /admin/routing/{feature}

Criar ou substituir a rota de uma funcionalidade

Autorização: **Administrador (somente JWT)**. Operation ID: `put_route_admin_routing__feature__put`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `feature` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [RouteUpdate](#model-routeupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `steps` | sim | array de [RouteStep](#model-routestep) | minItems=1; maxItems=10 |  |
| `on_no_engine` | não | string | default="hold"; enum=["hold", "fail"] |  |
| `fail_after_seconds` | não | integer / null |  |  |
| `max_attempts` | não | integer | default=3; minimum=1.0; maximum=10.0 |  |
| `remote_allowed_for` | não | string | default="admins"; enum=["admins", "all"] |  |
| `user_period_limit_usd` | não | number / string / null |  |  |
| `remote_data_notice` | não | string / null |  |  |
| `dispatcher_fallback` | não | string | default="local_direct"; enum=["local_direct", "hold"] |  |
| `dispatcher_down_seconds` | não | integer | default=120; minimum=30.0; maximum=3600.0 |  |
| `max_wait_seconds` | não | integer / null |  |  |
| `tiers` | não | object / null |  |  |
| `version` | não | integer / null |  |  |
| `current_password` | não | string / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### DELETE /admin/routing/{feature}

Remover rota (volta ao caminho padrão)

Autorização: **Administrador (somente JWT)**. Operation ID: `delete_route_admin_routing__feature__delete`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `feature` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 202 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/engines/status

Dispatcher, trabalho em andamento e backlog

Autorização: **Administrador (JWT ou API key)**. Operation ID: `engines_status_admin_engines_status_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |

### GET /admin/engines/usage-stats

Estatísticas de execução por engine ou worker

Autorização: **Administrador (JWT ou API key)**. Operation ID: `engine_usage_stats_admin_engines_usage_stats_get`.

Attempts of routed work (engine_usage, kind=job) in the period: counts, failures
per error_code, measured_seconds avg/p50/p95, cold start, media seconds, speed
and cost, per engine or per worker. Today's direct path (no route) is not in
the ledger. See shared.engines.usage_stats for what each duration measures.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `feature` | query | não | string / null |  | Uma funcionalidade; vazio = todas |
| `period` | query | não | string | default="24h"; enum=["24h", "7d", "30d"] | Janela por created_at da tentativa |
| `group_by` | query | não | string | default="engine"; enum=["engine", "worker"] | `worker`: por worker local (nó Celery) ou container remoto |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/engines/workers

Engines e workers que executaram trabalho (filtro da lista de jobs)

Autorização: **Administrador (JWT ou API key)**. Operation ID: `engine_workers_admin_engines_workers_get`.

Every engine and the distinct workers (local Celery node or remote container) that
ran attempts (engine_usage, kind=job) in the period, with attempt and job counts.
It fills the `engine` / `worker` filter of `GET /jobs`. Counts cover every user's
jobs; the job list itself stays limited to the caller's own jobs. At most
`max_workers` workers (the busiest); `truncated` says more exist.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `period` | query | não | string | default="7d"; enum=["24h", "7d", "30d"] | Janela por created_at da tentativa |
| `feature` | query | não | string / null |  | Uma funcionalidade; vazio = todas |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/engines/usage

Tentativas de execução de um job

Autorização: **Administrador (JWT ou API key)**. Operation ID: `engine_usage_of_job_admin_engines_usage_get`.

The attempts of one job (its pages included), oldest first: engine, worker, timings,
cost, outcome. Paged: `total` counts them all; while `has_more`, pass `next_cursor`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `job_id` | query | sim | string | minLength=1; maxLength=64 | Job principal ou job de página |
| `limit` | query | não | integer | default=100; minimum=1; maximum=200 | Tentativas por página |
| `cursor` | query | não | integer / null |  | `next_cursor` da página anterior |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/engine-adapters

Adaptadores de engine, GPUs e limites

Autorização: **JWT**. Operation ID: `list_engine_adapters_admin_engine_adapters_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | array de object | Successful Response |

### GET /admin/engines

Listar engines

Autorização: **JWT**. Operation ID: `list_engines_admin_engines_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | array de object | Successful Response |

### GET /admin/engines/{engine_id}

Detalhar engine

Autorização: **JWT**. Operation ID: `get_engine_admin_engines__engine_id__get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/gpus

GPUs físicas: declaradas, detectadas e VRAM

Autorização: **Administrador (JWT ou API key)**. Operation ID: `list_gpus_admin_gpus_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |

### PUT /admin/engines/{engine_id}/features/{feature}

Configurar funcionalidade em uma engine

Autorização: **Administrador (somente JWT)**. Operation ID: `put_engine_feature_admin_engines__engine_id__features__feature__put`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |
| `feature` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [BindingUpdate](#model-bindingupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `gpu_type` | não | string / null |  |  |
| `gpu_ref` | não | string / null |  |  |
| `workers` | sim | integer | minimum=0.0; maximum=1000.0 |  |
| `executions_per_worker` | não | integer | default=1; minimum=1.0; maximum=64.0 |  |
| `cpu` | não | number / null |  |  |
| `vram_override_gb` | não | number / null |  |  |
| `version` | não | integer / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### DELETE /admin/engines/{engine_id}/features/{feature}

Remover funcionalidade de uma engine

Autorização: **Administrador (somente JWT)**. Operation ID: `delete_engine_feature_admin_engines__engine_id__features__feature__delete`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |
| `feature` | path | sim | string |  |  |
| `version` | query | não | integer / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### PUT /admin/engines/{engine_id}/gpus

Declarar as GPUs físicas da engine local

Autorização: **Administrador (somente JWT)**. Operation ID: `put_engine_gpus_admin_engines__engine_id__gpus_put`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [GpusUpdate](#model-gpusupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `gpus` | sim | array de [LocalGpu](#model-localgpu) |  |  |
| `version` | não | integer / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/engines/{engine_id}/test

Testar credenciais e implantação da engine (sem GPU)

Autorização: **Administrador (somente JWT)**. Operation ID: `test_engine_admin_engines__engine_id__test_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/engines/{engine_id}/activate

Ativar engine no dispatcher

Autorização: **Administrador (somente JWT)**. Operation ID: `activate_engine_admin_engines__engine_id__activate_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Corpo obrigatório: não.

Content-Type: `application/json`. Esquema: [VersionBody](#model-versionbody) / null.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/engines/{engine_id}/pause

Pausar engine (o trabalho em andamento termina)

Autorização: **Administrador (somente JWT)**. Operation ID: `pause_engine_admin_engines__engine_id__pause_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Corpo obrigatório: não.

Content-Type: `application/json`. Esquema: [VersionBody](#model-versionbody) / null.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/engines/{engine_id}/reset-health

Zerar falhas registradas da engine

Autorização: **Administrador (somente JWT)**. Operation ID: `reset_engine_health_admin_engines__engine_id__reset_health_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### PUT /admin/engines/{engine_id}/budget

Definir teto de gasto da engine por período

Autorização: **Administrador (somente JWT)**. Operation ID: `put_engine_budget_admin_engines__engine_id__budget_put`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [BudgetUpdate](#model-budgetupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `limit_usd` | não | number / string / null |  |  |
| `min_remaining_usd` | não | number / string / null |  |  |
| `soft_pct` | não | integer / null |  |  |
| `period_tz` | não | string / null |  |  |
| `period_anchor_day` | não | integer / null |  |  |
| `version` | não | integer / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### PUT /admin/engines/{engine_id}/credentials

Substituir credenciais da engine (somente escrita)

Autorização: **JWT**. Operation ID: `put_engine_credentials_admin_engines__engine_id__credentials_put`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [CredentialsUpdate](#model-credentialsupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `fields` | sim | object | additionalProperties={"type": "string"} |  |
| `current_password` | sim | string |  |  |
| `version` | não | integer / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### DELETE /admin/engines/{engine_id}/credentials

Apagar credenciais da engine

Autorização: **JWT**. Operation ID: `delete_engine_credentials_admin_engines__engine_id__credentials_delete`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [CredentialsDelete](#model-credentialsdelete).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `current_password` | sim | string |  |  |
| `version` | não | integer / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/engines/{engine_id}/benchmarks

Benchmarks e velocidade aprendida da engine

Autorização: **Administrador (JWT ou API key)**. Operation ID: `engine_benchmarks_admin_engines__engine_id__benchmarks_get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |
| `feature` | query | não | string | default="transcription" |  |
| `limit` | query | não | integer | default=50 |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/engines/{engine_id}/reconcile

Conciliar gasto da engine com o provedor

Autorização: **Administrador (somente JWT)**. Operation ID: `reconcile_engine_admin_engines__engine_id__reconcile_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/engines/test-all

Testar todas as engines remotas (sem GPU)

Autorização: **Administrador (somente JWT)**. Operation ID: `test_all_engines_admin_engines_test_all_post`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | object | Successful Response |

## Admin - Engine control

Controle de runtime das engines: adaptadores, capacidades, perfis de runtime, planos e operações (com eventos e stream SSE).

### POST /admin/engines

Criar conexão de engine

Autorização: **Administrador (somente JWT)**. Operation ID: `connection_admin_engines_post`.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [Connection](#model-connection).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `adapter_type` | sim | string |  |  |
| `display_name` | sim | string | minLength=1; maxLength=100 |  |
| `slug` | sim | string | pattern="^[a-z0-9][a-z0-9_-]{1,63}$" |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/engine-control-adapters

Listar adaptadores de controle de engine

Autorização: **JWT**. Operation ID: `adapters_admin_engine_control_adapters_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### GET /admin/engines/{engine_id}/capabilities

Capacidades da engine

Autorização: **JWT**. Operation ID: `caps_admin_engines__engine_id__capabilities_get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |
| `feature` | query | não | string / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/model-profiles

Listar perfis de modelo

Autorização: **JWT**. Operation ID: `model_profiles_admin_model_profiles_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### GET /admin/engines/{engine_id}/runtime-profile

Ler perfil de runtime da engine

Autorização: **JWT**. Operation ID: `get_profile_admin_engines__engine_id__runtime_profile_get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |
| `feature` | query | não | string | default="transcription" |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### PUT /admin/engines/{engine_id}/runtime-profile

Gravar perfil de runtime da engine

Autorização: **Administrador (somente JWT)**. Operation ID: `put_profile_admin_engines__engine_id__runtime_profile_put`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [ProfileUpdate](#model-profileupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `feature` | sim | string |  |  |
| `version` | sim | integer | minimum=0.0 |  |
| `profile` | sim | [RuntimeSettings](#model-runtimesettings) |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/engines/{engine_id}/runtime-status

Estado do runtime da engine

Autorização: **JWT**. Operation ID: `status_admin_engines__engine_id__runtime_status_get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/engines/{engine_id}/operation-plans

Planejar operação na engine

Autorização: **JWT**. Operation ID: `plan_admin_engines__engine_id__operation_plans_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [PlanRequest](#model-planrequest).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `type` | sim | string |  |  |
| `feature` | não | string | default="transcription" |  |
| `profile_revision` | não | integer / null |  |  |
| `engine_version` | sim | integer | minimum=0.0 |  |
| `drain_timeout_seconds` | não | integer | default=900; minimum=1.0; maximum=1800.0 |  |
| `max_usd` | não | number / string | default="0" |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/engines/{engine_id}/operations

Executar operação na engine

Autorização: **JWT**. Operation ID: `execute_admin_engines__engine_id__operations_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | path | sim | string |  |  |
| `idempotency-key` | header | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [Execute](#model-execute).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `plan_id` | sim | string |  |  |
| `plan_hash` | sim | string |  |  |
| `confirm_paid_operation` | não | boolean | default=false |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 202 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/engine-operations

Histórico de operações de engine

Autorização: **JWT**. Operation ID: `history_admin_engine_operations_get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `engine_id` | query | não | string / null |  |  |
| `limit` | query | não | integer | default=50 |  |
| `before` | query | não | string / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/engine-operations/{operation_id}

Detalhar operação de engine

Autorização: **JWT**. Operation ID: `snapshot_admin_engine_operations__operation_id__get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `operation_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/engine-operations/{operation_id}/events

Eventos da operação de engine

Autorização: **JWT**. Operation ID: `events_admin_engine_operations__operation_id__events_get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `operation_id` | path | sim | string |  |  |
| `after` | query | não | integer | default=0 |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/engine-operations/{operation_id}/cancel

Cancelar operação de engine

Autorização: **JWT**. Operation ID: `cancel_admin_engine_operations__operation_id__cancel_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `operation_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/engine-operations/{operation_id}/stream

Acompanhar operação de engine (SSE)

Autorização: **JWT**. Operation ID: `stream_admin_engine_operations__operation_id__stream_get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `operation_id` | path | sim | string |  |  |
| `after` | query | não | integer | default=0 |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/engine-operations/{operation_id}/recover

Recuperar operação de engine

Autorização: **JWT**. Operation ID: `recover_admin_engine_operations__operation_id__recover_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `operation_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 202 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## Admin - Execution profiles and access

Perfis de execução (revisões, publicação, vínculo) e acesso às engines: políticas, papéis, concessões, atributos de ambiente e principais.

### GET /admin/access/me

Meu acesso às engines

Autorização: **JWT**. Operation ID: `me_admin_access_me_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### GET /admin/execution-profiles

Listar perfis de execução

Autorização: **JWT**. Operation ID: `profiles_admin_execution_profiles_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### POST /admin/execution-profiles

Criar perfil de execução

Autorização: **JWT**. Operation ID: `create_admin_execution_profiles_post`.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [ProfileCreate](#model-profilecreate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `settings` | sim | [RuntimeSettings](#model-runtimesettings) |  |  |
| `warm_for_seconds` | não | integer / null |  |  |
| `name` | sim | string | minLength=1; maxLength=100 |  |
| `description` | não | string | default=""; maxLength=1000 |  |
| `adapter_type` | sim | string |  |  |
| `feature` | sim | string |  |  |
| `environment` | não | string | default="development"; enum=["development", "staging", "production"] |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/execution-profiles/{id}

Detalhar perfil de execução

Autorização: **JWT**. Operation ID: `detail_admin_execution_profiles__id__get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### PUT /admin/execution-profiles/{id}

Atualizar metadados do perfil de execução

Autorização: **JWT**. Operation ID: `metadata_admin_execution_profiles__id__put`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [MetadataUpdate](#model-metadataupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |
| `name` | sim | string | minLength=1; maxLength=100 |  |
| `description` | não | string | default=""; maxLength=1000 |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/execution-profiles/{id}/revisions

Criar revisão do perfil de execução

Autorização: **JWT**. Operation ID: `revision_admin_execution_profiles__id__revisions_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [RevisionCreate](#model-revisioncreate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `settings` | sim | [RuntimeSettings](#model-runtimesettings) |  |  |
| `warm_for_seconds` | não | integer / null |  |  |
| `version` | sim | integer | minimum=0.0 |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/execution-profiles/{id}/publish

Publicar revisão do perfil de execução

Autorização: **JWT**. Operation ID: `publish_admin_execution_profiles__id__publish_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [Publish](#model-publish).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |
| `revision_id` | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/execution-profiles/{id}/archive

Arquivar perfil de execução

Autorização: **JWT**. Operation ID: `archive_admin_execution_profiles__id__archive_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [Version](#model-version).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/engines/{id}/runtime-profile/bind

Vincular perfil publicado ao runtime da engine

Autorização: **JWT**. Operation ID: `bind_admin_engines__id__runtime_profile_bind_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [Bind](#model-bind).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |
| `feature` | sim | string |  |  |
| `revision_id` | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/engines/{id}/runtime-profile/import

Importar perfil do runtime da engine

Autorização: **JWT**. Operation ID: `import_profile_admin_engines__id__runtime_profile_import_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [ProfileCreate](#model-profilecreate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `settings` | sim | [RuntimeSettings](#model-runtimesettings) |  |  |
| `warm_for_seconds` | não | integer / null |  |  |
| `name` | sim | string | minLength=1; maxLength=100 |  |
| `description` | não | string | default=""; maxLength=1000 |  |
| `adapter_type` | sim | string |  |  |
| `feature` | sim | string |  |  |
| `environment` | não | string | default="development"; enum=["development", "staging", "production"] |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/access/policies

Listar políticas de acesso

Autorização: **JWT**. Operation ID: `policies_admin_access_policies_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### POST /admin/access/policies

Criar política de acesso

Autorização: **JWT**. Operation ID: `policy_create_admin_access_policies_post`.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [PolicyCreate](#model-policycreate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `name` | sim | string | minLength=1; maxLength=100 |  |
| `constraints` | sim | [Constraints](#model-constraints) |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/access/policies/{id}/revisions

Revisar política de acesso

Autorização: **JWT**. Operation ID: `policy_revise_admin_access_policies__id__revisions_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [PolicyUpdate](#model-policyupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |
| `constraints` | sim | [Constraints](#model-constraints) |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/access/roles

Listar papéis de engines

Autorização: **JWT**. Operation ID: `roles_admin_access_roles_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### GET /admin/access/subjects

Listar sujeitos de acesso

Autorização: **JWT**. Operation ID: `subjects_admin_access_subjects_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### GET /admin/access/grants

Listar concessões de engines

Autorização: **JWT**. Operation ID: `grants_admin_access_grants_get`.

**Depreciada**: mantida por compatibilidade; veja a rota que a substitui.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### POST /admin/access/grants

Conceder papel de engines

Autorização: **JWT**. Operation ID: `grant_admin_access_grants_post`.

**Depreciada**: mantida por compatibilidade; veja a rota que a substitui.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [GrantCreate](#model-grantcreate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `user_id` | sim | string |  |  |
| `role` | sim | string |  |  |
| `policy_revision_id` | sim | string |  |  |
| `permissions` | não | array de string / null |  |  |
| `expires_at` | sim | string (date-time) |  |  |
| `delegation` | não | [Delegation](#model-delegation) / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /admin/access/grants/{id}/revoke

Revogar concessão de engines

Autorização: **JWT**. Operation ID: `revoke_admin_access_grants__id__revoke_post`.

**Depreciada**: mantida por compatibilidade; veja a rota que a substitui.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [Version](#model-version).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/access/engine-attributes

Listar atributos de ambiente das engines

Autorização: **JWT**. Operation ID: `attributes_admin_access_engine_attributes_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### PUT /admin/access/engine-attributes/{id}

Classificar ambiente da engine

Autorização: **JWT**. Operation ID: `classify_admin_access_engine_attributes__id__put`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [AttributesUpdate](#model-attributesupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |
| `environment` | sim | string | enum=["development", "staging", "production"] |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/access/resources

Listar recursos qualificados

Autorização: **JWT**. Operation ID: `resources_admin_access_resources_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### PUT /admin/access/resources

Qualificar recurso

Autorização: **JWT**. Operation ID: `qualify_admin_access_resources_put`.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [ScopeUpdate](#model-scopeupdate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `key` | sim | string | minLength=1; maxLength=200 |  |
| `version` | sim | integer | minimum=0.0 |  |
| `consumers` | sim | array de [Consumer](#model-consumer) | minItems=1; maxItems=100 |  |
| `qualified` | não | boolean | default=false |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /admin/execution-profile-hosts

Listar hosts de perfis de execução

Autorização: **JWT**. Operation ID: `hosts_admin_execution_profile_hosts_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### GET /admin/access/installation-principals

Listar principais da instalação

Autorização: **JWT**. Operation ID: `principals_admin_access_installation_principals_get`.

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

### POST /admin/access/installation-principals

Criar principal da instalação

Autorização: **JWT**. Operation ID: `principal_create_admin_access_installation_principals_post`.

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [PrincipalCreate](#model-principalcreate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string | maxLength=36; pattern="^installation:[a-z0-9_-]{1,23}$" |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 201 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### PUT /admin/access/installation-principals/{id}

Alterar estado de principal da instalação

Autorização: **JWT**. Operation ID: `principal_state_admin_access_installation_principals__id__put`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [PrincipalState](#model-principalstate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |
| `active` | sim | boolean |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### PUT /admin/access/subjects/{id}/state

Alterar estado de sujeito de acesso

Autorização: **JWT**. Operation ID: `subject_state_admin_access_subjects__id__state_put`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [SubjectState](#model-subjectstate).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `expected_is_active` | sim | boolean |  |  |
| `expected_is_admin` | sim | boolean |  |  |
| `is_active` | sim | boolean |  |  |
| `is_admin` | sim | boolean |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## Engine hosts

Rotas internas de máquina para o agente de host das engines (`X-Engine-Host-Token`); não são para usuários.

### POST /internal/engine-hosts/{host_id}/heartbeat

Heartbeat do host de engine

Autorização: **X-Engine-Host-Token do host**. Operation ID: `host_heartbeat_internal_engine_hosts__host_id__heartbeat_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `host_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [HostHeartbeat](#model-hostheartbeat).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `inventory` | sim | object | additionalProperties=true |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /internal/engine-hosts/{host_id}/next

Próxima operação para o host

Autorização: **X-Engine-Host-Token do host**. Operation ID: `host_next_internal_engine_hosts__host_id__next_get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `host_id` | path | sim | string |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### GET /internal/engine-hosts/{host_id}/operations/{op_id}/check

Verificar se a operação ainda vale

Autorização: **X-Engine-Host-Token do host**. Operation ID: `host_check_internal_engine_hosts__host_id__operations__op_id__check_get`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `host_id` | path | sim | string |  |  |
| `op_id` | path | sim | string |  |  |
| `generation` | query | sim | integer |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /internal/engine-hosts/{host_id}/operations/{op_id}/events

Enviar evento da operação

Autorização: **X-Engine-Host-Token do host**. Operation ID: `host_event_internal_engine_hosts__host_id__operations__op_id__events_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `host_id` | path | sim | string |  |  |
| `op_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [HostEvent](#model-hostevent).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `generation` | sim | integer |  |  |
| `stage` | sim | string |  |  |
| `message` | sim | string | maxLength=8192 |  |
| `effect` | não | boolean | default=false |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

### POST /internal/engine-hosts/{host_id}/operations/{op_id}/result

Enviar resultado da operação

Autorização: **X-Engine-Host-Token do host**. Operation ID: `host_result_internal_engine_hosts__host_id__operations__op_id__result_post`.

Parâmetros:

| Nome | Local | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- | --- |
| `host_id` | path | sim | string |  |  |
| `op_id` | path | sim | string |  |  |

Corpo obrigatório: sim.

Content-Type: `application/json`. Esquema: [HostResult](#model-hostresult).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `generation` | sim | integer |  |  |
| `ok` | sim | boolean |  |  |
| `observed` | não | object | additionalProperties=true |  |
| `code` | não | string / null |  |  |

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |
| 422 | application/json | [HTTPValidationError](#model-httpvalidationerror) | Validation Error |

## Status

Identificação e saúde da API (públicas).

### GET /health

Verificar saúde da API

Autorização: **Público**. Operation ID: `health_check_health_get`.

Health check endpoint

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | [HealthCheckResponse](#model-healthcheckresponse) | Successful Response |

### GET /

Identificação da API

Autorização: **Público**. Operation ID: `root__get`.

Root endpoint

Respostas declaradas:

| Status | Content-Type | Esquema | Descrição |
| --- | --- | --- | --- |
| 200 | application/json | objeto livre | Successful Response |

## WebSocket

### WS /transcribe/live/sessions/{job_id}/stream

Ticket descartável obtido em POST /transcribe/live/sessions; primeiro frame JSON {"type":"authenticate","protocol":1,"ticket":"..."}. A versão deve corresponder à sessão; não envie credenciais na URL.

Protocolos 1 e 2 usam PCM s16le, 16 kHz, mono e cabeçalho little-endian seq:uint32/offset_samples:uint64. Protocolo 2 exige diarize=true e os gates de qualificação de diarização; consulte o guia de live. Controle finish/cancel em JSON.

Protocolo completo: [captura ao vivo](features/live-transcription.md).

## Modelos

<a id="model-apikeycreate"></a>

### APIKeyCreate

Schema for creating API key

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `name` | sim | string | minLength=1; maxLength=100 |  |
| `expires_in_days` | não | integer / null |  |  |
| `project` | não | string / null |  | Projeto vinculado, por nome (criado se não existir). Exclusivo com project_id. |
| `project_id` | não | string / null |  | Projeto vinculado, por ID. Exclusivo com project. |
| `default_service_tier` | não | string / null |  | Nível de serviço dos pedidos feitos com esta key que mandam `service_tier=auto` (ou nada): `standard`, `priority` ou `flex`; null = `standard`. Gravar `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`), conferida de novo a cada uso. Valor fora da lista: 422 `SERVICE_TIER_INVALID`. |
| `scope` | não | string / null |  | What the key may do. Omitted or null: everything its owner can. `transcription`: create transcriptions and read the account's transcription jobs, nothing else; audio sent through `POST /upload` or `POST /convert` before 1.25.0 may answer 404. It cannot be changed later. |

Esquema JSON completo:

```json
{
  "properties": {
    "name": {
      "type": "string",
      "maxLength": 100,
      "minLength": 1,
      "title": "Name",
      "example": "Production Server"
    },
    "expires_in_days": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 365.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Expires In Days",
      "example": 30
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Projeto vinculado, por nome (criado se não existir). Exclusivo com project_id."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "Projeto vinculado, por ID. Exclusivo com project."
    },
    "default_service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Default Service Tier",
      "description": "Nível de serviço dos pedidos feitos com esta key que mandam `service_tier=auto` (ou nada): `standard`, `priority` ou `flex`; null = `standard`. Gravar `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`), conferida de novo a cada uso. Valor fora da lista: 422 `SERVICE_TIER_INVALID`."
    },
    "scope": {
      "anyOf": [
        {
          "type": "string",
          "const": "transcription"
        },
        {
          "type": "null"
        }
      ],
      "title": "Scope",
      "description": "What the key may do. Omitted or null: everything its owner can. `transcription`: create transcriptions and read the account's transcription jobs, nothing else; audio sent through `POST /upload` or `POST /convert` before 1.25.0 may answer 404. It cannot be changed later."
    }
  },
  "type": "object",
  "required": [
    "name"
  ],
  "title": "APIKeyCreate",
  "description": "Schema for creating API key"
}
```

<a id="model-apikeyinfo"></a>

### APIKeyInfo

Schema for listing API keys (without the actual key)

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string (uuid) |  |  |
| `name` | sim | string |  |  |
| `last_used_at` | não | string (date-time) / null |  |  |
| `expires_at` | não | string (date-time) / null |  |  |
| `is_active` | sim | boolean |  |  |
| `created_at` | sim | string (date-time) |  |  |
| `project` | não | [ProjectRef](#model-projectref) / null |  |  |
| `default_service_tier` | não | string / null |  |  |
| `scope` | não | string / null |  | null: the key can do everything its owner can. `unknown`: its scope could not be read, and the key is refused. |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "format": "uuid",
      "title": "Id"
    },
    "name": {
      "type": "string",
      "title": "Name"
    },
    "last_used_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Last Used At"
    },
    "expires_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Expires At"
    },
    "is_active": {
      "type": "boolean",
      "title": "Is Active"
    },
    "created_at": {
      "type": "string",
      "format": "date-time",
      "title": "Created At"
    },
    "project": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/ProjectRef"
        },
        {
          "type": "null"
        }
      ]
    },
    "default_service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Default Service Tier"
    },
    "scope": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Scope",
      "description": "null: the key can do everything its owner can. `unknown`: its scope could not be read, and the key is refused."
    }
  },
  "type": "object",
  "required": [
    "id",
    "name",
    "is_active",
    "created_at"
  ],
  "title": "APIKeyInfo",
  "description": "Schema for listing API keys (without the actual key)"
}
```

<a id="model-apikeyprojectupdate"></a>

### APIKeyProjectUpdate

PATCH /api-keys/{key_id}: bind the key to a project (or unbind it with null),
and/or set its default service tier (null clears it). A field left out is not
changed; at least one of them must be sent.

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `project_id` | não | string / null |  | Projeto para onde vão os uploads desta key que não dizem o projeto; null desvincula. Omitido: o vínculo não muda. |
| `default_service_tier` | não | string / null |  | Nível de serviço dos pedidos feitos com esta key que mandam `service_tier=auto` (ou nada): `standard`, `priority` ou `flex`; null = `standard`. Gravar `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`), conferida de novo a cada uso. Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Omitido: o padrão não muda. |

Esquema JSON completo:

```json
{
  "properties": {
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "Projeto para onde vão os uploads desta key que não dizem o projeto; null desvincula. Omitido: o vínculo não muda."
    },
    "default_service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Default Service Tier",
      "description": "Nível de serviço dos pedidos feitos com esta key que mandam `service_tier=auto` (ou nada): `standard`, `priority` ou `flex`; null = `standard`. Gravar `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`), conferida de novo a cada uso. Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Omitido: o padrão não muda."
    }
  },
  "type": "object",
  "title": "APIKeyProjectUpdate",
  "description": "PATCH /api-keys/{key_id}: bind the key to a project (or unbind it with null),\nand/or set its default service tier (null clears it). A field left out is not\nchanged; at least one of them must be sent."
}
```

<a id="model-apikeyresponse"></a>

### APIKeyResponse

Schema for API key response (after creation)

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string (uuid) |  |  |
| `name` | sim | string |  |  |
| `api_key` | sim | string |  |  |
| `expires_at` | não | string (date-time) / null |  |  |
| `created_at` | sim | string (date-time) |  |  |
| `project` | não | [ProjectRef](#model-projectref) / null |  |  |
| `default_service_tier` | não | string / null |  |  |
| `scope` | não | string / null |  | null: the key can do everything its owner can |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "format": "uuid",
      "title": "Id"
    },
    "name": {
      "type": "string",
      "title": "Name"
    },
    "api_key": {
      "type": "string",
      "title": "Api Key"
    },
    "expires_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Expires At"
    },
    "created_at": {
      "type": "string",
      "format": "date-time",
      "title": "Created At"
    },
    "project": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/ProjectRef"
        },
        {
          "type": "null"
        }
      ]
    },
    "default_service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Default Service Tier"
    },
    "scope": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Scope",
      "description": "null: the key can do everything its owner can"
    }
  },
  "type": "object",
  "required": [
    "id",
    "name",
    "api_key",
    "created_at"
  ],
  "title": "APIKeyResponse",
  "description": "Schema for API key response (after creation)"
}
```

<a id="model-adminuserapikey"></a>

### AdminUserApiKey

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string |  |  |
| `name` | não | string / null |  |  |
| `is_active` | sim | boolean |  |  |
| `created_at` | não | string / null |  |  |
| `last_used_at` | não | string / null |  |  |
| `expires_at` | não | string / null |  |  |
| `expired` | sim | boolean |  |  |
| `project_id` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "title": "Id"
    },
    "name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Name"
    },
    "is_active": {
      "type": "boolean",
      "title": "Is Active"
    },
    "created_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Created At"
    },
    "last_used_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Last Used At"
    },
    "expires_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Expires At"
    },
    "expired": {
      "type": "boolean",
      "title": "Expired"
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id"
    }
  },
  "type": "object",
  "required": [
    "id",
    "is_active",
    "expired"
  ],
  "title": "AdminUserApiKey"
}
```

<a id="model-adminuserdetail"></a>

### AdminUserDetail

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string |  |  |
| `username` | sim | string |  |  |
| `email` | sim | string |  |  |
| `is_active` | sim | boolean |  |  |
| `is_admin` | sim | boolean |  |  |
| `is_root` | sim | boolean |  |  |
| `created_at` | não | string / null |  |  |
| `api_keys_active` | sim | integer |  |  |
| `projects_total` | sim | integer |  |  |
| `jobs_total` | sim | integer |  |  |
| `jobs_by_status` | sim | object | additionalProperties={"type": "integer"} |  |
| `bytes_uploaded` | sim | integer |  |  |
| `pages_total` | sim | integer |  |  |
| `last_job_at` | não | string / null |  |  |
| `last_api_key_used_at` | não | string / null |  |  |
| `remote_spend_usd` | não | number | default=0 |  |
| `remote_spend_limit_usd` | não | number / null |  |  |
| `remote_spend` | sim | [RemoteSpend](#model-remotespend) |  |  |
| `api_keys` | sim | array de [AdminUserApiKey](#model-adminuserapikey) |  |  |
| `projects` | sim | array de [AdminUserProject](#model-adminuserproject) |  |  |
| `usage` | sim | [AdminUserUsage](#model-adminuserusage) |  |  |
| `iam_bindings` | sim | array de object |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "title": "Id"
    },
    "username": {
      "type": "string",
      "title": "Username"
    },
    "email": {
      "type": "string",
      "title": "Email"
    },
    "is_active": {
      "type": "boolean",
      "title": "Is Active"
    },
    "is_admin": {
      "type": "boolean",
      "title": "Is Admin"
    },
    "is_root": {
      "type": "boolean",
      "title": "Is Root"
    },
    "created_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Created At"
    },
    "api_keys_active": {
      "type": "integer",
      "title": "Api Keys Active"
    },
    "projects_total": {
      "type": "integer",
      "title": "Projects Total"
    },
    "jobs_total": {
      "type": "integer",
      "title": "Jobs Total"
    },
    "jobs_by_status": {
      "additionalProperties": {
        "type": "integer"
      },
      "type": "object",
      "title": "Jobs By Status"
    },
    "bytes_uploaded": {
      "type": "integer",
      "title": "Bytes Uploaded"
    },
    "pages_total": {
      "type": "integer",
      "title": "Pages Total"
    },
    "last_job_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Last Job At"
    },
    "last_api_key_used_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Last Api Key Used At"
    },
    "remote_spend_usd": {
      "type": "number",
      "title": "Remote Spend Usd",
      "default": 0
    },
    "remote_spend_limit_usd": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Remote Spend Limit Usd"
    },
    "remote_spend": {
      "$ref": "#/components/schemas/RemoteSpend"
    },
    "api_keys": {
      "items": {
        "$ref": "#/components/schemas/AdminUserApiKey"
      },
      "type": "array",
      "title": "Api Keys"
    },
    "projects": {
      "items": {
        "$ref": "#/components/schemas/AdminUserProject"
      },
      "type": "array",
      "title": "Projects"
    },
    "usage": {
      "$ref": "#/components/schemas/AdminUserUsage"
    },
    "iam_bindings": {
      "items": {
        "additionalProperties": true,
        "type": "object"
      },
      "type": "array",
      "title": "Iam Bindings"
    }
  },
  "type": "object",
  "required": [
    "id",
    "username",
    "email",
    "is_active",
    "is_admin",
    "is_root",
    "api_keys_active",
    "projects_total",
    "jobs_total",
    "jobs_by_status",
    "bytes_uploaded",
    "pages_total",
    "remote_spend",
    "api_keys",
    "projects",
    "usage",
    "iam_bindings"
  ],
  "title": "AdminUserDetail"
}
```

<a id="model-adminuserlist"></a>

### AdminUserList

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `total` | sim | integer |  |  |
| `orphan_jobs` | sim | integer |  |  |
| `items` | sim | array de [AdminUserSummary](#model-adminusersummary) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "total": {
      "type": "integer",
      "title": "Total"
    },
    "orphan_jobs": {
      "type": "integer",
      "title": "Orphan Jobs"
    },
    "items": {
      "items": {
        "$ref": "#/components/schemas/AdminUserSummary"
      },
      "type": "array",
      "title": "Items"
    }
  },
  "type": "object",
  "required": [
    "total",
    "orphan_jobs",
    "items"
  ],
  "title": "AdminUserList"
}
```

<a id="model-adminuserproject"></a>

### AdminUserProject

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string |  |  |
| `name` | sim | string |  |  |
| `archived` | sim | boolean |  |  |
| `created_at` | não | string / null |  |  |
| `folder_count` | sim | integer |  |  |
| `jobs_total` | sim | integer |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "title": "Id"
    },
    "name": {
      "type": "string",
      "title": "Name"
    },
    "archived": {
      "type": "boolean",
      "title": "Archived"
    },
    "created_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Created At"
    },
    "folder_count": {
      "type": "integer",
      "title": "Folder Count"
    },
    "jobs_total": {
      "type": "integer",
      "title": "Jobs Total"
    }
  },
  "type": "object",
  "required": [
    "id",
    "name",
    "archived",
    "folder_count",
    "jobs_total"
  ],
  "title": "AdminUserProject"
}
```

<a id="model-adminuserrecentusage"></a>

### AdminUserRecentUsage

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `jobs` | sim | integer |  |  |
| `bytes` | sim | integer |  |  |
| `pages` | sim | integer |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "jobs": {
      "type": "integer",
      "title": "Jobs"
    },
    "bytes": {
      "type": "integer",
      "title": "Bytes"
    },
    "pages": {
      "type": "integer",
      "title": "Pages"
    }
  },
  "type": "object",
  "required": [
    "jobs",
    "bytes",
    "pages"
  ],
  "title": "AdminUserRecentUsage"
}
```

<a id="model-adminuserstats"></a>

### AdminUserStats

Agregados de um usuário no período: só jobs de nível superior (MAIN), nunca uma linha por job.
Lidos de agregados diários calculados a cada 30 minutos (e por "Forçar atualização"), nunca dos jobs.
Gasto, duração de mídia e tentativas vêm do ledger de engines, que só cobre o trabalho roteado.

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `user_id` | sim | string |  |  |
| `from` | sim | string |  | Primeiro dia local do período (YYYY-MM-DD). |
| `to` | sim | string |  | Último dia local do período, inclusive. |
| `granularity` | sim | string | enum=["day", "month"] |  |
| `tz` | sim | string | const="America/Sao_Paulo" | Fuso dos dias: sempre America/Sao_Paulo. |
| `computed_at` | não | string / null |  | Instante (UTC) até o qual os agregados incluem todos os jobs. null: ainda não calculado para este usuário (os números vêm zerados). |
| `history_complete` | sim | boolean |  | false: o histórico antigo do usuário ainda está sendo calculado; dias antigos podem faltar. |
| `interval_minutes` | sim | integer |  | Intervalo do recálculo automático, em minutos. |
| `refresh` | sim | [StatsRefreshState](#model-statsrefreshstate) |  |  |
| `lifetime` | sim | [StatsLifetime](#model-statslifetime) |  |  |
| `totals` | sim | [StatsTotals](#model-statstotals) |  |  |
| `by_kind` | sim | array de [StatsKind](#model-statskind) |  |  |
| `by_operation` | sim | array de [StatsOperation](#model-statsoperation) |  |  |
| `by_source_type` | sim | object | additionalProperties={"type": "integer"} |  |
| `by_service_tier` | sim | object | additionalProperties={"type": "integer"} |  |
| `by_project` | sim | array de [StatsProject](#model-statsproject) |  |  |
| `series` | sim | array de [StatsSeriesPoint](#model-statsseriespoint) |  |  |
| `remote` | sim | [StatsRemote](#model-statsremote) |  |  |
| `api_keys` | sim | [StatsApiKeys](#model-statsapikeys) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "user_id": {
      "type": "string",
      "title": "User Id"
    },
    "from": {
      "type": "string",
      "title": "From",
      "description": "Primeiro dia local do período (YYYY-MM-DD)."
    },
    "to": {
      "type": "string",
      "title": "To",
      "description": "Último dia local do período, inclusive."
    },
    "granularity": {
      "type": "string",
      "enum": [
        "day",
        "month"
      ],
      "title": "Granularity"
    },
    "tz": {
      "type": "string",
      "const": "America/Sao_Paulo",
      "title": "Tz",
      "description": "Fuso dos dias: sempre America/Sao_Paulo."
    },
    "computed_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Computed At",
      "description": "Instante (UTC) até o qual os agregados incluem todos os jobs. null: ainda não calculado para este usuário (os números vêm zerados)."
    },
    "history_complete": {
      "type": "boolean",
      "title": "History Complete",
      "description": "false: o histórico antigo do usuário ainda está sendo calculado; dias antigos podem faltar."
    },
    "interval_minutes": {
      "type": "integer",
      "title": "Interval Minutes",
      "description": "Intervalo do recálculo automático, em minutos."
    },
    "refresh": {
      "$ref": "#/components/schemas/StatsRefreshState"
    },
    "lifetime": {
      "$ref": "#/components/schemas/StatsLifetime"
    },
    "totals": {
      "$ref": "#/components/schemas/StatsTotals"
    },
    "by_kind": {
      "items": {
        "$ref": "#/components/schemas/StatsKind"
      },
      "type": "array",
      "title": "By Kind"
    },
    "by_operation": {
      "items": {
        "$ref": "#/components/schemas/StatsOperation"
      },
      "type": "array",
      "title": "By Operation"
    },
    "by_source_type": {
      "additionalProperties": {
        "type": "integer"
      },
      "type": "object",
      "title": "By Source Type"
    },
    "by_service_tier": {
      "additionalProperties": {
        "type": "integer"
      },
      "type": "object",
      "title": "By Service Tier"
    },
    "by_project": {
      "items": {
        "$ref": "#/components/schemas/StatsProject"
      },
      "type": "array",
      "title": "By Project"
    },
    "series": {
      "items": {
        "$ref": "#/components/schemas/StatsSeriesPoint"
      },
      "type": "array",
      "title": "Series"
    },
    "remote": {
      "$ref": "#/components/schemas/StatsRemote"
    },
    "api_keys": {
      "$ref": "#/components/schemas/StatsApiKeys"
    }
  },
  "type": "object",
  "required": [
    "user_id",
    "from",
    "to",
    "granularity",
    "tz",
    "history_complete",
    "interval_minutes",
    "refresh",
    "lifetime",
    "totals",
    "by_kind",
    "by_operation",
    "by_source_type",
    "by_service_tier",
    "by_project",
    "series",
    "remote",
    "api_keys"
  ],
  "title": "AdminUserStats",
  "description": "Agregados de um usuário no período: só jobs de nível superior (MAIN), nunca uma linha por job.\nLidos de agregados diários calculados a cada 30 minutos (e por \"Forçar atualização\"), nunca dos jobs.\nGasto, duração de mídia e tentativas vêm do ledger de engines, que só cobre o trabalho roteado."
}
```

<a id="model-adminusersummary"></a>

### AdminUserSummary

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string |  |  |
| `username` | sim | string |  |  |
| `email` | sim | string |  |  |
| `is_active` | sim | boolean |  |  |
| `is_admin` | sim | boolean |  |  |
| `is_root` | sim | boolean |  |  |
| `created_at` | não | string / null |  |  |
| `api_keys_active` | sim | integer |  |  |
| `projects_total` | sim | integer |  |  |
| `jobs_total` | sim | integer |  |  |
| `jobs_by_status` | sim | object | additionalProperties={"type": "integer"} |  |
| `bytes_uploaded` | sim | integer |  |  |
| `pages_total` | sim | integer |  |  |
| `last_job_at` | não | string / null |  |  |
| `last_api_key_used_at` | não | string / null |  |  |
| `remote_spend_usd` | não | number | default=0 |  |
| `remote_spend_limit_usd` | não | number / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "title": "Id"
    },
    "username": {
      "type": "string",
      "title": "Username"
    },
    "email": {
      "type": "string",
      "title": "Email"
    },
    "is_active": {
      "type": "boolean",
      "title": "Is Active"
    },
    "is_admin": {
      "type": "boolean",
      "title": "Is Admin"
    },
    "is_root": {
      "type": "boolean",
      "title": "Is Root"
    },
    "created_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Created At"
    },
    "api_keys_active": {
      "type": "integer",
      "title": "Api Keys Active"
    },
    "projects_total": {
      "type": "integer",
      "title": "Projects Total"
    },
    "jobs_total": {
      "type": "integer",
      "title": "Jobs Total"
    },
    "jobs_by_status": {
      "additionalProperties": {
        "type": "integer"
      },
      "type": "object",
      "title": "Jobs By Status"
    },
    "bytes_uploaded": {
      "type": "integer",
      "title": "Bytes Uploaded"
    },
    "pages_total": {
      "type": "integer",
      "title": "Pages Total"
    },
    "last_job_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Last Job At"
    },
    "last_api_key_used_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Last Api Key Used At"
    },
    "remote_spend_usd": {
      "type": "number",
      "title": "Remote Spend Usd",
      "default": 0
    },
    "remote_spend_limit_usd": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Remote Spend Limit Usd"
    }
  },
  "type": "object",
  "required": [
    "id",
    "username",
    "email",
    "is_active",
    "is_admin",
    "is_root",
    "api_keys_active",
    "projects_total",
    "jobs_total",
    "jobs_by_status",
    "bytes_uploaded",
    "pages_total"
  ],
  "title": "AdminUserSummary"
}
```

<a id="model-adminuserusage"></a>

### AdminUserUsage

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `by_source_type` | sim | object | additionalProperties={"type": "integer"} |  |
| `last_30_days` | sim | [AdminUserRecentUsage](#model-adminuserrecentusage) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "by_source_type": {
      "additionalProperties": {
        "type": "integer"
      },
      "type": "object",
      "title": "By Source Type"
    },
    "last_30_days": {
      "$ref": "#/components/schemas/AdminUserRecentUsage"
    }
  },
  "type": "object",
  "required": [
    "by_source_type",
    "last_30_days"
  ],
  "title": "AdminUserUsage"
}
```

<a id="model-alignmentmetadata"></a>

### AlignmentMetadata

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `status` | sim | string | enum=["completed", "unavailable"] |  |
| `model` | não | string / null |  |  |
| `revision` | não | string / null |  |  |
| `device` | não | string / null |  |  |
| `reason` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "status": {
      "type": "string",
      "enum": [
        "completed",
        "unavailable"
      ],
      "title": "Status"
    },
    "model": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Model"
    },
    "revision": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Revision"
    },
    "device": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Device"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Reason"
    }
  },
  "type": "object",
  "required": [
    "status"
  ],
  "title": "AlignmentMetadata"
}
```

<a id="model-attributesupdate"></a>

### AttributesUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |
| `environment` | sim | string | enum=["development", "staging", "production"] |  |

Esquema JSON completo:

```json
{
  "properties": {
    "version": {
      "type": "integer",
      "minimum": 0.0,
      "title": "Version"
    },
    "environment": {
      "type": "string",
      "enum": [
        "development",
        "staging",
        "production"
      ],
      "title": "Environment"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "version",
    "environment"
  ],
  "title": "AttributesUpdate"
}
```

<a id="model-audioformat"></a>

### AudioFormat

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `encoding` | não | string | default="pcm_s16le"; const="pcm_s16le" |  |
| `sample_rate` | não | integer | default=16000; const=16000 |  |
| `channels` | não | integer | default=1; const=1 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "encoding": {
      "type": "string",
      "const": "pcm_s16le",
      "title": "Encoding",
      "default": "pcm_s16le"
    },
    "sample_rate": {
      "type": "integer",
      "const": 16000,
      "title": "Sample Rate",
      "default": 16000
    },
    "channels": {
      "type": "integer",
      "const": 1,
      "title": "Channels",
      "default": 1
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "AudioFormat"
}
```

<a id="model-bind"></a>

### Bind

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |
| `feature` | sim | string |  |  |
| `revision_id` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "version": {
      "type": "integer",
      "minimum": 0.0,
      "title": "Version"
    },
    "feature": {
      "type": "string",
      "title": "Feature"
    },
    "revision_id": {
      "type": "string",
      "title": "Revision Id"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "version",
    "feature",
    "revision_id"
  ],
  "title": "Bind"
}
```

<a id="model-bindingcreate"></a>

### BindingCreate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `subject_type` | não | string | default="user" |  |
| `subject_id` | sim | string |  |  |
| `role` | sim | string |  |  |
| `expires_at` | não | string / null |  |  |
| `permissions` | não | array de string / null |  |  |
| `condition_ref` | não | string / null |  |  |
| `delegation` | não | [Delegation](#model-delegation) / null |  |  |
| `parent_id` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "subject_type": {
      "type": "string",
      "title": "Subject Type",
      "default": "user"
    },
    "subject_id": {
      "type": "string",
      "title": "Subject Id"
    },
    "role": {
      "type": "string",
      "title": "Role"
    },
    "expires_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Expires At",
      "examples": [
        "2027-01-31T00:00:00Z"
      ]
    },
    "permissions": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array",
          "maxItems": 100
        },
        {
          "type": "null"
        }
      ],
      "title": "Permissions"
    },
    "condition_ref": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Condition Ref"
    },
    "delegation": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/Delegation"
        },
        {
          "type": "null"
        }
      ]
    },
    "parent_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Parent Id"
    }
  },
  "type": "object",
  "required": [
    "subject_id",
    "role"
  ],
  "title": "BindingCreate"
}
```

<a id="model-bindingrevoke"></a>

### BindingRevoke

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "version": {
      "type": "integer",
      "title": "Version"
    }
  },
  "type": "object",
  "required": [
    "version"
  ],
  "title": "BindingRevoke"
}
```

<a id="model-bindingupdate"></a>

### BindingUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `gpu_type` | não | string / null |  |  |
| `gpu_ref` | não | string / null |  |  |
| `workers` | sim | integer | minimum=0.0; maximum=1000.0 |  |
| `executions_per_worker` | não | integer | default=1; minimum=1.0; maximum=64.0 |  |
| `cpu` | não | number / null |  |  |
| `vram_override_gb` | não | number / null |  |  |
| `version` | não | integer / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "gpu_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Gpu Type"
    },
    "gpu_ref": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Gpu Ref"
    },
    "workers": {
      "type": "integer",
      "maximum": 1000.0,
      "minimum": 0.0,
      "title": "Workers"
    },
    "executions_per_worker": {
      "type": "integer",
      "maximum": 64.0,
      "minimum": 1.0,
      "title": "Executions Per Worker",
      "default": 1
    },
    "cpu": {
      "anyOf": [
        {
          "type": "number",
          "maximum": 64.0,
          "exclusiveMinimum": 0.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Cpu"
    },
    "vram_override_gb": {
      "anyOf": [
        {
          "type": "number",
          "maximum": 200.0,
          "exclusiveMinimum": 0.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Vram Override Gb"
    },
    "version": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Version"
    }
  },
  "type": "object",
  "required": [
    "workers"
  ],
  "title": "BindingUpdate"
}
```

<a id="model-body_analyze_image_upload_images_analyze_upload_post"></a>

### Body_analyze_image_upload_images_analyze_upload_post

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `mode` | não | string | default="single"; enum=["single", "full"] |  |
| `full_options` | não | string / null |  | JSON ImageFullOptions para mode=full |
| `datalake` | não | string / null |  | JSON Destination opcional para mode=full |
| `file` | sim | string (binary) |  | Imagem PNG, JPEG, WEBP, BMP, GIF ou TIFF |
| `task` | não | string | default="<MORE_DETAILED_CAPTION>"; enum=["<CAPTION>", "<DETAILED_CAPTION>", "<MORE_DETAILED_CAPTION>", "<OCR>", "<OCR_WITH_REGION>", "<OD>", "<DENSE_REGION_CAPTION>", "<REGION_PROPOSAL>", "<CAPTION_TO_PHRASE_GROUNDING>", "<REFERRING_EXPRESSION_SEGMENTATION>", "<REGION_TO_SEGMENTATION>", "<OPEN_VOCABULARY_DETECTION>", "<REGION_TO_CATEGORY>", "<REGION_TO_DESCRIPTION>", "<REGION_TO_OCR>"] |  |
| `text_input` | não | string / null |  |  |
| `region` | não | string / null |  | Array JSON [x_min,y_min,x_max,y_max], normalizado entre 0 e 1. |
| `generation` | não | string / null |  | Objeto JSON conforme VisionGenerationOptions; omitido usa os padrões do worker. |
| `wait` | não | boolean | default=false | false retorna 202 com job_id; true espera pelo resultado. |
| `tags` | não | string / null |  | Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. mode=single com wait=true: a resposta ainda ecoa `image_base64` no topo (vem dos bytes desta requisição, não de uma cópia guardada). mode=full: a resposta (wait=true) e o relatório trazem `image.image_base64` null, e `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. Não faz parte da Idempotency-Key: repetir a chave com outro `output_format` devolve o mesmo job, apenas renderizado no formato pedido (o padrão gravado no job é o da primeira tentativa). |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Esquema JSON completo:

```json
{
  "properties": {
    "mode": {
      "type": "string",
      "enum": [
        "single",
        "full"
      ],
      "title": "Mode",
      "default": "single"
    },
    "full_options": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Full Options",
      "description": "JSON ImageFullOptions para mode=full"
    },
    "datalake": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Datalake",
      "description": "JSON Destination opcional para mode=full"
    },
    "file": {
      "type": "string",
      "contentMediaType": "application/octet-stream",
      "title": "File",
      "description": "Imagem PNG, JPEG, WEBP, BMP, GIF ou TIFF"
    },
    "task": {
      "type": "string",
      "enum": [
        "<CAPTION>",
        "<DETAILED_CAPTION>",
        "<MORE_DETAILED_CAPTION>",
        "<OCR>",
        "<OCR_WITH_REGION>",
        "<OD>",
        "<DENSE_REGION_CAPTION>",
        "<REGION_PROPOSAL>",
        "<CAPTION_TO_PHRASE_GROUNDING>",
        "<REFERRING_EXPRESSION_SEGMENTATION>",
        "<REGION_TO_SEGMENTATION>",
        "<OPEN_VOCABULARY_DETECTION>",
        "<REGION_TO_CATEGORY>",
        "<REGION_TO_DESCRIPTION>",
        "<REGION_TO_OCR>"
      ],
      "title": "Task",
      "default": "<MORE_DETAILED_CAPTION>"
    },
    "text_input": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 2000
        },
        {
          "type": "null"
        }
      ],
      "title": "Text Input"
    },
    "region": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Region",
      "description": "Array JSON [x_min,y_min,x_max,y_max], normalizado entre 0 e 1."
    },
    "generation": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Generation",
      "description": "Objeto JSON conforme VisionGenerationOptions; omitido usa os padrões do worker."
    },
    "wait": {
      "type": "boolean",
      "title": "Wait",
      "description": "false retorna 202 com job_id; true espera pelo resultado.",
      "default": false
    },
    "tags": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags",
      "description": "Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente."
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. mode=single com wait=true: a resposta ainda ecoa `image_base64` no topo (vem dos bytes desta requisição, não de uma cópia guardada). mode=full: a resposta (wait=true) e o relatório trazem `image.image_base64` null, e `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada.",
      "default": false
    },
    "output_format": {
      "type": "string",
      "enum": [
        "json",
        "markdown"
      ],
      "title": "Output Format",
      "description": "Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. Não faz parte da Idempotency-Key: repetir a chave com outro `output_format` devolve o mesmo job, apenas renderizado no formato pedido (o padrão gravado no job é o da primeira tentativa).",
      "default": "json"
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md"
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "ID de um projeto existente (alternativa a 'project'; nunca cria)."
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder",
      "description": "Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/')."
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id",
      "description": "ID de uma pasta existente do projeto (alternativa a 'folder')."
    }
  },
  "type": "object",
  "required": [
    "file"
  ],
  "title": "Body_analyze_image_upload_images_analyze_upload_post"
}
```

<a id="model-body_convert_document_convert_post"></a>

### Body_convert_document_convert_post

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `source_type` | sim | string |  | Tipo de fonte: 'file' (upload), 'url' (URL pública), 'gdrive' (Google Drive), 'dropbox' (Dropbox) |
| `source` | não | string / null |  | URL, file_id (Google Drive) ou path (Dropbox). Deixe vazio para upload de arquivo |
| `file` | não | string (binary) / null |  | Arquivo para upload direto (use quando source_type='file') |
| `name` | não | string / null |  | Nome de identificação opcional (padrão: nome do arquivo ou URL) |
| `tags` | não | string / null |  | Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente. |
| `docling_preset` | não | string / null |  | Preset do Docling para PDF: 'fast' (só texto, sem OCR), 'balanced' (com imagens), 'quality' (com OCR, para PDFs escaneados). Omitido: padrões do servidor (DOCLING_ENABLE_*) |
| `diarize` | não | boolean / null |  | Identificar falantes; omitido usa o padrão do provider |
| `min_speakers` | não | integer / null |  |  |
| `max_speakers` | não | integer / null |  |  |
| `language` | não | string / null |  | Idioma para áudio/vídeo; omitido detecta automaticamente |
| `include_word_timestamps` | não | boolean / null |  |  |
| `purge_source` | não | boolean | default=false | Se true, apaga os arquivos de origem do job — o arquivo enviado (MinIO e cópia local) e, num PDF dividido, os PDFs por página — quando o job termina: `completed`, ou `failed`/`partial` depois de esgotadas as tentativas automáticas (nunca enquanto houver retry ou página na fila). O resultado (markdown, markdown por página) fica. Depois disso o retry manual de página não é mais possível. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Arquivo repetido no mesmo projeto: com true o job existente é devolvido (`duplicate: true`) e passa a apagar a origem (na hora, se já terminou); com false um job existente cuja origem foi (ou será) apagada não é reaproveitado e um job novo é criado. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job principal termina (`job.completed`, `job.failed` ou `job.partial`): só metadados, nunca o markdown (busque-o em GET /jobs/{job_id}/result). A assinatura está em `X-Ingestify-Signature` e o segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Arquivo repetido: o job existente passa a notificar esta URL (na hora, se já terminou). Detalhes: docs/features/webhooks.md |
| `image_mode` | não | string | default="none"; enum=["none", "referenced"] | Imagens do documento (PDF, DOCX...). `none` (padrão): como sempre, o markdown traz `<!-- image -->` no lugar de cada figura e nenhuma imagem é guardada. `referenced`: cada figura vira um PNG (`assets` em GET /jobs/{job_id}/result, kind `picture`, com página, bbox, sha256 e tamanho) e o markdown a referencia: `![Image](/jobs/{job_id}/assets/{name})`. Baixe com GET /jobs/{job_id}/assets/{name}. Figuras menores que CONVERSION_ASSET_MIN_PX ou além dos limites do job (CONVERSION_ASSET_MAX_COUNT, CONVERSION_ASSET_MAX_TOTAL_MB) ficam como placeholder e são contadas em `assets_skipped`. Com purge_source=true as imagens ficam ASSET_RETENTION_SECONDS (padrão 3600) depois do fim do job e então são apagadas |
| `page_images` | não | boolean | default=false | Se true (só PDF), cada página é renderizada como PNG (CONVERSION_PAGE_IMAGE_DPI, padrão 150) e entra em `assets` com kind `page`; não aparece no markdown. Funciona com ou sem image_mode. Mesmas regras de retenção de image_mode. Padrão false |
| `describe_images` | não | boolean | default=false | Se true, cada figura do documento (PictureItem do Docling; nunca as páginas renderizadas) é descrita pelo modelo de visão Florence-2 e a descrição entra no markdown logo depois da figura, num blockquote `> **Figure (description, English):** ...`. As descrições saem em INGLÊS por enquanto. Funciona com image_mode `none` (o placeholder `<!-- image -->` é trocado pelo blockquote) ou `referenced` (a referência à imagem fica e o blockquote vem em seguida). Imagens iguais (mesmo sha256) são descritas uma vez; figuras menores que CONVERSION_ASSET_MIN_PX ou além de CONVERSION_FIGURE_MAX_COUNT por documento são puladas. O job fica `processing` até o texto entrar no markdown. Contagens em `figures_described` / `figures_skipped` de GET /jobs/{job_id}/result. Padrão false |
| `ocr_images` | não | boolean | default=false | Se true, o texto dentro de cada figura é lido (Florence-2 `<OCR>`) e entra no markdown depois da figura: `> **Text in figure (OCR):** ...`. Mesmas regras de describe_images (pode ser usado junto ou sozinho). Contagem em `figures_ocr`. Padrão false |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Esquema JSON completo:

```json
{
  "properties": {
    "source_type": {
      "type": "string",
      "title": "Source Type",
      "description": "Tipo de fonte: 'file' (upload), 'url' (URL pública), 'gdrive' (Google Drive), 'dropbox' (Dropbox)"
    },
    "source": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Source",
      "description": "URL, file_id (Google Drive) ou path (Dropbox). Deixe vazio para upload de arquivo"
    },
    "file": {
      "anyOf": [
        {
          "type": "string",
          "contentMediaType": "application/octet-stream"
        },
        {
          "type": "null"
        }
      ],
      "title": "File",
      "description": "Arquivo para upload direto (use quando source_type='file')"
    },
    "name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Name",
      "description": "Nome de identificação opcional (padrão: nome do arquivo ou URL)"
    },
    "tags": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags",
      "description": "Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente."
    },
    "docling_preset": {
      "anyOf": [
        {
          "type": "string",
          "enum": [
            "fast",
            "balanced",
            "quality"
          ]
        },
        {
          "type": "null"
        }
      ],
      "title": "Docling Preset",
      "description": "Preset do Docling para PDF: 'fast' (só texto, sem OCR), 'balanced' (com imagens), 'quality' (com OCR, para PDFs escaneados). Omitido: padrões do servidor (DOCLING_ENABLE_*)"
    },
    "diarize": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "title": "Diarize",
      "description": "Identificar falantes; omitido usa o padrão do provider"
    },
    "min_speakers": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 20.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Min Speakers"
    },
    "max_speakers": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 20.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Max Speakers"
    },
    "language": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Language",
      "description": "Idioma para áudio/vídeo; omitido detecta automaticamente"
    },
    "include_word_timestamps": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "title": "Include Word Timestamps"
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Se true, apaga os arquivos de origem do job — o arquivo enviado (MinIO e cópia local) e, num PDF dividido, os PDFs por página — quando o job termina: `completed`, ou `failed`/`partial` depois de esgotadas as tentativas automáticas (nunca enquanto houver retry ou página na fila). O resultado (markdown, markdown por página) fica. Depois disso o retry manual de página não é mais possível. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Arquivo repetido no mesmo projeto: com true o job existente é devolvido (`duplicate: true`) e passa a apagar a origem (na hora, se já terminou); com false um job existente cuja origem foi (ou será) apagada não é reaproveitado e um job novo é criado. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source",
      "default": false
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job principal termina (`job.completed`, `job.failed` ou `job.partial`): só metadados, nunca o markdown (busque-o em GET /jobs/{job_id}/result). A assinatura está em `X-Ingestify-Signature` e o segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Arquivo repetido: o job existente passa a notificar esta URL (na hora, se já terminou). Detalhes: docs/features/webhooks.md"
    },
    "image_mode": {
      "type": "string",
      "enum": [
        "none",
        "referenced"
      ],
      "title": "Image Mode",
      "description": "Imagens do documento (PDF, DOCX...). `none` (padrão): como sempre, o markdown traz `<!-- image -->` no lugar de cada figura e nenhuma imagem é guardada. `referenced`: cada figura vira um PNG (`assets` em GET /jobs/{job_id}/result, kind `picture`, com página, bbox, sha256 e tamanho) e o markdown a referencia: `![Image](/jobs/{job_id}/assets/{name})`. Baixe com GET /jobs/{job_id}/assets/{name}. Figuras menores que CONVERSION_ASSET_MIN_PX ou além dos limites do job (CONVERSION_ASSET_MAX_COUNT, CONVERSION_ASSET_MAX_TOTAL_MB) ficam como placeholder e são contadas em `assets_skipped`. Com purge_source=true as imagens ficam ASSET_RETENTION_SECONDS (padrão 3600) depois do fim do job e então são apagadas",
      "default": "none"
    },
    "page_images": {
      "type": "boolean",
      "title": "Page Images",
      "description": "Se true (só PDF), cada página é renderizada como PNG (CONVERSION_PAGE_IMAGE_DPI, padrão 150) e entra em `assets` com kind `page`; não aparece no markdown. Funciona com ou sem image_mode. Mesmas regras de retenção de image_mode. Padrão false",
      "default": false
    },
    "describe_images": {
      "type": "boolean",
      "title": "Describe Images",
      "description": "Se true, cada figura do documento (PictureItem do Docling; nunca as páginas renderizadas) é descrita pelo modelo de visão Florence-2 e a descrição entra no markdown logo depois da figura, num blockquote `> **Figure (description, English):** ...`. As descrições saem em INGLÊS por enquanto. Funciona com image_mode `none` (o placeholder `<!-- image -->` é trocado pelo blockquote) ou `referenced` (a referência à imagem fica e o blockquote vem em seguida). Imagens iguais (mesmo sha256) são descritas uma vez; figuras menores que CONVERSION_ASSET_MIN_PX ou além de CONVERSION_FIGURE_MAX_COUNT por documento são puladas. O job fica `processing` até o texto entrar no markdown. Contagens em `figures_described` / `figures_skipped` de GET /jobs/{job_id}/result. Padrão false",
      "default": false
    },
    "ocr_images": {
      "type": "boolean",
      "title": "Ocr Images",
      "description": "Se true, o texto dentro de cada figura é lido (Florence-2 `<OCR>`) e entra no markdown depois da figura: `> **Text in figure (OCR):** ...`. Mesmas regras de describe_images (pode ser usado junto ou sozinho). Contagem em `figures_ocr`. Padrão false",
      "default": false
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "ID de um projeto existente (alternativa a 'project'; nunca cria)."
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder",
      "description": "Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/')."
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id",
      "description": "ID de uma pasta existente do projeto (alternativa a 'folder')."
    }
  },
  "type": "object",
  "required": [
    "source_type"
  ],
  "title": "Body_convert_document_convert_post"
}
```

<a id="model-body_describe_image_upload_images_describe_upload_post"></a>

### Body_describe_image_upload_images_describe_upload_post

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `file` | sim | string (binary) |  | Imagem (PNG, JPEG, WEBP, BMP, GIF, TIFF) |
| `task` | não | string | default="<MORE_DETAILED_CAPTION>" | <MORE_DETAILED_CAPTION>, <DETAILED_CAPTION> ou <CAPTION> |
| `tags` | não | string / null |  | Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta síncrona ainda ecoa `image_base64` no topo: vem dos bytes desta requisição, não de uma cópia guardada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. |
| `wait` | não | boolean | default=true | true (padrão) espera pelo resultado e responde 200, ou 504 com `job_id` quando passa de VISION_REQUEST_TIMEOUT_SECONDS. false cria o job e responde 202 com `job_id` na hora; o resultado sai em GET /jobs/{job_id} e GET /jobs/{job_id}/result. |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Esquema JSON completo:

```json
{
  "properties": {
    "file": {
      "type": "string",
      "contentMediaType": "application/octet-stream",
      "title": "File",
      "description": "Imagem (PNG, JPEG, WEBP, BMP, GIF, TIFF)"
    },
    "task": {
      "type": "string",
      "title": "Task",
      "description": "<MORE_DETAILED_CAPTION>, <DETAILED_CAPTION> ou <CAPTION>",
      "default": "<MORE_DETAILED_CAPTION>"
    },
    "tags": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags",
      "description": "Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente."
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta síncrona ainda ecoa `image_base64` no topo: vem dos bytes desta requisição, não de uma cópia guardada.",
      "default": false
    },
    "output_format": {
      "type": "string",
      "enum": [
        "json",
        "markdown"
      ],
      "title": "Output Format",
      "description": "Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura.",
      "default": "json"
    },
    "wait": {
      "type": "boolean",
      "title": "Wait",
      "description": "true (padrão) espera pelo resultado e responde 200, ou 504 com `job_id` quando passa de VISION_REQUEST_TIMEOUT_SECONDS. false cria o job e responde 202 com `job_id` na hora; o resultado sai em GET /jobs/{job_id} e GET /jobs/{job_id}/result.",
      "default": true
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md"
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "ID de um projeto existente (alternativa a 'project'; nunca cria)."
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder",
      "description": "Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/')."
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id",
      "description": "ID de uma pasta existente do projeto (alternativa a 'folder')."
    }
  },
  "type": "object",
  "required": [
    "file"
  ],
  "title": "Body_describe_image_upload_images_describe_upload_post"
}
```

<a id="model-body_login_auth_login_post"></a>

### Body_login_auth_login_post

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `username` | sim | string |  |  |
| `password` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "username": {
      "type": "string",
      "title": "Username"
    },
    "password": {
      "type": "string",
      "title": "Password"
    }
  },
  "type": "object",
  "required": [
    "username",
    "password"
  ],
  "title": "Body_login_auth_login_post"
}
```

<a id="model-body_ocr_image_upload_images_ocr_upload_post"></a>

### Body_ocr_image_upload_images_ocr_upload_post

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `file` | sim | string (binary) |  | Imagem (PNG, JPEG, WEBP, BMP, GIF, TIFF) |
| `tags` | não | string / null |  | Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta síncrona ainda ecoa `image_base64` no topo: vem dos bytes desta requisição, não de uma cópia guardada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. |
| `wait` | não | boolean | default=true | true (padrão) espera pelo resultado e responde 200, ou 504 com `job_id` quando passa de VISION_REQUEST_TIMEOUT_SECONDS. false cria o job e responde 202 com `job_id` na hora; o resultado sai em GET /jobs/{job_id} e GET /jobs/{job_id}/result. |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Esquema JSON completo:

```json
{
  "properties": {
    "file": {
      "type": "string",
      "contentMediaType": "application/octet-stream",
      "title": "File",
      "description": "Imagem (PNG, JPEG, WEBP, BMP, GIF, TIFF)"
    },
    "tags": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags",
      "description": "Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente."
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta síncrona ainda ecoa `image_base64` no topo: vem dos bytes desta requisição, não de uma cópia guardada.",
      "default": false
    },
    "output_format": {
      "type": "string",
      "enum": [
        "json",
        "markdown"
      ],
      "title": "Output Format",
      "description": "Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura.",
      "default": "json"
    },
    "wait": {
      "type": "boolean",
      "title": "Wait",
      "description": "true (padrão) espera pelo resultado e responde 200, ou 504 com `job_id` quando passa de VISION_REQUEST_TIMEOUT_SECONDS. false cria o job e responde 202 com `job_id` na hora; o resultado sai em GET /jobs/{job_id} e GET /jobs/{job_id}/result.",
      "default": true
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md"
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "ID de um projeto existente (alternativa a 'project'; nunca cria)."
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder",
      "description": "Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/')."
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id",
      "description": "ID de uma pasta existente do projeto (alternativa a 'folder')."
    }
  },
  "type": "object",
  "required": [
    "file"
  ],
  "title": "Body_ocr_image_upload_images_ocr_upload_post"
}
```

<a id="model-body_transcribe_audio_transcribe_post"></a>

### Body_transcribe_audio_transcribe_post

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `file` | sim | string (binary) |  | Arquivo de áudio (MP3, WAV, M4A, FLAC, OGG...) ou vídeo (MP4, MKV, MOV, WEBM, AVI...) |
| `name` | não | string / null |  | Nome de identificação (opcional, padrão: nome do arquivo) |
| `tags` | não | string / null |  | Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente. |
| `language` | não | string / null |  | Código do idioma (ex: 'en', 'pt'). Auto-detectar se não fornecido |
| `include_timestamps` | não | boolean | default=true | Incluir marcadores de tempo na transcrição |
| `include_word_timestamps` | não | boolean | default=false | Incluir timestamps em nível de palavra (mais detalhado) |
| `output_format` | não | string | default="markdown" | Formato padrão do resultado em /jobs/{job_id}/result: markdown, vtt, srt, txt ou json |
| `purge_source` | não | boolean | default=false | Apagar o áudio/vídeo enviado quando a transcrição terminar (com sucesso, ou com falha depois das tentativas automáticas); guarda só o texto |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job principal termina (`job.completed`, `job.failed` ou `job.partial`): só metadados, nunca o markdown (busque-o em GET /jobs/{job_id}/result). A assinatura está em `X-Ingestify-Signature` e o segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Arquivo repetido: o job existente passa a notificar esta URL (na hora, se já terminou). Detalhes: docs/features/webhooks.md |
| `diarize` | não | boolean / null |  | Identificar falantes; omitido usa o padrão do provider |
| `min_speakers` | não | integer / null |  |  |
| `max_speakers` | não | integer / null |  |  |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Esquema JSON completo:

```json
{
  "properties": {
    "file": {
      "type": "string",
      "contentMediaType": "application/octet-stream",
      "title": "File",
      "description": "Arquivo de áudio (MP3, WAV, M4A, FLAC, OGG...) ou vídeo (MP4, MKV, MOV, WEBM, AVI...)"
    },
    "name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Name",
      "description": "Nome de identificação (opcional, padrão: nome do arquivo)"
    },
    "tags": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags",
      "description": "Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente."
    },
    "language": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Language",
      "description": "Código do idioma (ex: 'en', 'pt'). Auto-detectar se não fornecido"
    },
    "include_timestamps": {
      "type": "boolean",
      "title": "Include Timestamps",
      "description": "Incluir marcadores de tempo na transcrição",
      "default": true
    },
    "include_word_timestamps": {
      "type": "boolean",
      "title": "Include Word Timestamps",
      "description": "Incluir timestamps em nível de palavra (mais detalhado)",
      "default": false
    },
    "output_format": {
      "type": "string",
      "title": "Output Format",
      "description": "Formato padrão do resultado em /jobs/{job_id}/result: markdown, vtt, srt, txt ou json",
      "default": "markdown"
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Apagar o áudio/vídeo enviado quando a transcrição terminar (com sucesso, ou com falha depois das tentativas automáticas); guarda só o texto",
      "default": false
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job principal termina (`job.completed`, `job.failed` ou `job.partial`): só metadados, nunca o markdown (busque-o em GET /jobs/{job_id}/result). A assinatura está em `X-Ingestify-Signature` e o segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Arquivo repetido: o job existente passa a notificar esta URL (na hora, se já terminou). Detalhes: docs/features/webhooks.md"
    },
    "diarize": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "title": "Diarize",
      "description": "Identificar falantes; omitido usa o padrão do provider"
    },
    "min_speakers": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 20.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Min Speakers"
    },
    "max_speakers": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 20.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Max Speakers"
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "ID de um projeto existente (alternativa a 'project'; nunca cria)."
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder",
      "description": "Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/')."
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id",
      "description": "ID de uma pasta existente do projeto (alternativa a 'folder')."
    }
  },
  "type": "object",
  "required": [
    "file"
  ],
  "title": "Body_transcribe_audio_transcribe_post"
}
```

<a id="model-body_upload_and_convert_upload_post"></a>

### Body_upload_and_convert_upload_post

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `file` | sim | string (binary) |  | Arquivo para conversão (PDF, DOCX, HTML, etc.) |
| `name` | não | string / null |  | Nome de identificação (opcional, padrão: nome do arquivo) |
| `tags` | não | string / null |  | Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente. |
| `docling_preset` | não | string / null | default="fast" | Quality/speed preset for PDF conversion: 'fast' (~35s/MB, text-only), 'balanced' (~70-105s/MB, with images), 'quality' (~350s/MB, with OCR) |
| `diarize` | não | boolean / null |  | Identificar falantes; omitido usa o padrão do provider |
| `min_speakers` | não | integer / null |  |  |
| `max_speakers` | não | integer / null |  |  |
| `language` | não | string / null |  | Idioma para áudio/vídeo; omitido detecta automaticamente |
| `include_word_timestamps` | não | boolean / null |  |  |
| `purge_source` | não | boolean | default=false | Se true, apaga os arquivos de origem do job — o arquivo enviado (MinIO e cópia local) e, num PDF dividido, os PDFs por página — quando o job termina: `completed`, ou `failed`/`partial` depois de esgotadas as tentativas automáticas (nunca enquanto houver retry ou página na fila). O resultado (markdown, markdown por página) fica. Depois disso o retry manual de página não é mais possível. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Arquivo repetido no mesmo projeto: com true o job existente é devolvido (`duplicate: true`) e passa a apagar a origem (na hora, se já terminou); com false um job existente cuja origem foi (ou será) apagada não é reaproveitado e um job novo é criado. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job principal termina (`job.completed`, `job.failed` ou `job.partial`): só metadados, nunca o markdown (busque-o em GET /jobs/{job_id}/result). A assinatura está em `X-Ingestify-Signature` e o segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Arquivo repetido: o job existente passa a notificar esta URL (na hora, se já terminou). Detalhes: docs/features/webhooks.md |
| `image_mode` | não | string | default="none"; enum=["none", "referenced"] | Imagens do documento (PDF, DOCX...). `none` (padrão): como sempre, o markdown traz `<!-- image -->` no lugar de cada figura e nenhuma imagem é guardada. `referenced`: cada figura vira um PNG (`assets` em GET /jobs/{job_id}/result, kind `picture`, com página, bbox, sha256 e tamanho) e o markdown a referencia: `![Image](/jobs/{job_id}/assets/{name})`. Baixe com GET /jobs/{job_id}/assets/{name}. Figuras menores que CONVERSION_ASSET_MIN_PX ou além dos limites do job (CONVERSION_ASSET_MAX_COUNT, CONVERSION_ASSET_MAX_TOTAL_MB) ficam como placeholder e são contadas em `assets_skipped`. Com purge_source=true as imagens ficam ASSET_RETENTION_SECONDS (padrão 3600) depois do fim do job e então são apagadas |
| `page_images` | não | boolean | default=false | Se true (só PDF), cada página é renderizada como PNG (CONVERSION_PAGE_IMAGE_DPI, padrão 150) e entra em `assets` com kind `page`; não aparece no markdown. Funciona com ou sem image_mode. Mesmas regras de retenção de image_mode. Padrão false |
| `describe_images` | não | boolean | default=false | Se true, cada figura do documento (PictureItem do Docling; nunca as páginas renderizadas) é descrita pelo modelo de visão Florence-2 e a descrição entra no markdown logo depois da figura, num blockquote `> **Figure (description, English):** ...`. As descrições saem em INGLÊS por enquanto. Funciona com image_mode `none` (o placeholder `<!-- image -->` é trocado pelo blockquote) ou `referenced` (a referência à imagem fica e o blockquote vem em seguida). Imagens iguais (mesmo sha256) são descritas uma vez; figuras menores que CONVERSION_ASSET_MIN_PX ou além de CONVERSION_FIGURE_MAX_COUNT por documento são puladas. O job fica `processing` até o texto entrar no markdown. Contagens em `figures_described` / `figures_skipped` de GET /jobs/{job_id}/result. Padrão false |
| `ocr_images` | não | boolean | default=false | Se true, o texto dentro de cada figura é lido (Florence-2 `<OCR>`) e entra no markdown depois da figura: `> **Text in figure (OCR):** ...`. Mesmas regras de describe_images (pode ser usado junto ou sozinho). Contagem em `figures_ocr`. Padrão false |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Esquema JSON completo:

```json
{
  "properties": {
    "file": {
      "type": "string",
      "contentMediaType": "application/octet-stream",
      "title": "File",
      "description": "Arquivo para conversão (PDF, DOCX, HTML, etc.)"
    },
    "name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Name",
      "description": "Nome de identificação (opcional, padrão: nome do arquivo)"
    },
    "tags": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags",
      "description": "Tags separadas por vírgula (ex.: 'cliente-x, reunião'). Viram minúsculas; até 20 tags de até 50 caracteres. Enviar um arquivo repetido adiciona as tags ao job existente."
    },
    "docling_preset": {
      "anyOf": [
        {
          "type": "string",
          "enum": [
            "fast",
            "balanced",
            "quality"
          ]
        },
        {
          "type": "null"
        }
      ],
      "title": "Docling Preset",
      "description": "Quality/speed preset for PDF conversion: 'fast' (~35s/MB, text-only), 'balanced' (~70-105s/MB, with images), 'quality' (~350s/MB, with OCR)",
      "default": "fast"
    },
    "diarize": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "title": "Diarize",
      "description": "Identificar falantes; omitido usa o padrão do provider"
    },
    "min_speakers": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 20.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Min Speakers"
    },
    "max_speakers": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 20.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Max Speakers"
    },
    "language": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Language",
      "description": "Idioma para áudio/vídeo; omitido detecta automaticamente"
    },
    "include_word_timestamps": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "title": "Include Word Timestamps"
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Se true, apaga os arquivos de origem do job — o arquivo enviado (MinIO e cópia local) e, num PDF dividido, os PDFs por página — quando o job termina: `completed`, ou `failed`/`partial` depois de esgotadas as tentativas automáticas (nunca enquanto houver retry ou página na fila). O resultado (markdown, markdown por página) fica. Depois disso o retry manual de página não é mais possível. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Arquivo repetido no mesmo projeto: com true o job existente é devolvido (`duplicate: true`) e passa a apagar a origem (na hora, se já terminou); com false um job existente cuja origem foi (ou será) apagada não é reaproveitado e um job novo é criado. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source",
      "default": false
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job principal termina (`job.completed`, `job.failed` ou `job.partial`): só metadados, nunca o markdown (busque-o em GET /jobs/{job_id}/result). A assinatura está em `X-Ingestify-Signature` e o segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Arquivo repetido: o job existente passa a notificar esta URL (na hora, se já terminou). Detalhes: docs/features/webhooks.md"
    },
    "image_mode": {
      "type": "string",
      "enum": [
        "none",
        "referenced"
      ],
      "title": "Image Mode",
      "description": "Imagens do documento (PDF, DOCX...). `none` (padrão): como sempre, o markdown traz `<!-- image -->` no lugar de cada figura e nenhuma imagem é guardada. `referenced`: cada figura vira um PNG (`assets` em GET /jobs/{job_id}/result, kind `picture`, com página, bbox, sha256 e tamanho) e o markdown a referencia: `![Image](/jobs/{job_id}/assets/{name})`. Baixe com GET /jobs/{job_id}/assets/{name}. Figuras menores que CONVERSION_ASSET_MIN_PX ou além dos limites do job (CONVERSION_ASSET_MAX_COUNT, CONVERSION_ASSET_MAX_TOTAL_MB) ficam como placeholder e são contadas em `assets_skipped`. Com purge_source=true as imagens ficam ASSET_RETENTION_SECONDS (padrão 3600) depois do fim do job e então são apagadas",
      "default": "none"
    },
    "page_images": {
      "type": "boolean",
      "title": "Page Images",
      "description": "Se true (só PDF), cada página é renderizada como PNG (CONVERSION_PAGE_IMAGE_DPI, padrão 150) e entra em `assets` com kind `page`; não aparece no markdown. Funciona com ou sem image_mode. Mesmas regras de retenção de image_mode. Padrão false",
      "default": false
    },
    "describe_images": {
      "type": "boolean",
      "title": "Describe Images",
      "description": "Se true, cada figura do documento (PictureItem do Docling; nunca as páginas renderizadas) é descrita pelo modelo de visão Florence-2 e a descrição entra no markdown logo depois da figura, num blockquote `> **Figure (description, English):** ...`. As descrições saem em INGLÊS por enquanto. Funciona com image_mode `none` (o placeholder `<!-- image -->` é trocado pelo blockquote) ou `referenced` (a referência à imagem fica e o blockquote vem em seguida). Imagens iguais (mesmo sha256) são descritas uma vez; figuras menores que CONVERSION_ASSET_MIN_PX ou além de CONVERSION_FIGURE_MAX_COUNT por documento são puladas. O job fica `processing` até o texto entrar no markdown. Contagens em `figures_described` / `figures_skipped` de GET /jobs/{job_id}/result. Padrão false",
      "default": false
    },
    "ocr_images": {
      "type": "boolean",
      "title": "Ocr Images",
      "description": "Se true, o texto dentro de cada figura é lido (Florence-2 `<OCR>`) e entra no markdown depois da figura: `> **Text in figure (OCR):** ...`. Mesmas regras de describe_images (pode ser usado junto ou sozinho). Contagem em `figures_ocr`. Padrão false",
      "default": false
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "ID de um projeto existente (alternativa a 'project'; nunca cria)."
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder",
      "description": "Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/')."
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id",
      "description": "ID de uma pasta existente do projeto (alternativa a 'folder')."
    }
  },
  "type": "object",
  "required": [
    "file"
  ],
  "title": "Body_upload_and_convert_upload_post"
}
```

<a id="model-body_upload_images_faces_upload_post"></a>

### Body_upload_images_faces_upload_post

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `file` | sim | string (binary) |  |  |
| `face_options` | não | string / null |  |  |
| `wait` | não | boolean | default=false |  |
| `project` | não | string / null |  |  |
| `project_id` | não | string / null |  |  |
| `folder` | não | string / null |  |  |
| `folder_id` | não | string / null |  |  |
| `tags` | não | string / null |  |  |
| `datalake` | não | string / null |  |  |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta (wait=true) e o relatório trazem `image.image_base64` null. `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. Não faz parte da Idempotency-Key: repetir a chave com outro `output_format` devolve o mesmo job, apenas renderizado no formato pedido (o padrão gravado no job é o da primeira tentativa). |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |

Esquema JSON completo:

```json
{
  "properties": {
    "file": {
      "type": "string",
      "contentMediaType": "application/octet-stream",
      "title": "File"
    },
    "face_options": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Face Options"
    },
    "wait": {
      "type": "boolean",
      "title": "Wait",
      "default": false
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project"
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id"
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder"
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id"
    },
    "tags": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags"
    },
    "datalake": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Datalake"
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta (wait=true) e o relatório trazem `image.image_base64` null. `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada.",
      "default": false
    },
    "output_format": {
      "type": "string",
      "enum": [
        "json",
        "markdown"
      ],
      "title": "Output Format",
      "description": "Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. Não faz parte da Idempotency-Key: repetir a chave com outro `output_format` devolve o mesmo job, apenas renderizado no formato pedido (o padrão gravado no job é o da primeira tentativa).",
      "default": "json"
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md"
    }
  },
  "type": "object",
  "required": [
    "file"
  ],
  "title": "Body_upload_images_faces_upload_post"
}
```

<a id="model-budgetupdate"></a>

### BudgetUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `limit_usd` | não | number / string / null |  |  |
| `min_remaining_usd` | não | number / string / null |  |  |
| `soft_pct` | não | integer / null |  |  |
| `period_tz` | não | string / null |  |  |
| `period_anchor_day` | não | integer / null |  |  |
| `version` | não | integer / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "limit_usd": {
      "anyOf": [
        {
          "type": "number",
          "exclusiveMinimum": 0.0
        },
        {
          "type": "string",
          "pattern": "^(?!^[-+.]*$)[+-]?0*(?:\\d{0,6}|(?=[\\d.]{1,13}0*$)\\d{0,6}\\.\\d{0,6}0*$)"
        },
        {
          "type": "null"
        }
      ],
      "title": "Limit Usd"
    },
    "min_remaining_usd": {
      "anyOf": [
        {
          "type": "number",
          "minimum": 0.0
        },
        {
          "type": "string",
          "pattern": "^(?!^[-+.]*$)[+-]?0*(?:\\d{0,6}|(?=[\\d.]{1,13}0*$)\\d{0,6}\\.\\d{0,6}0*$)"
        },
        {
          "type": "null"
        }
      ],
      "title": "Min Remaining Usd"
    },
    "soft_pct": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 100.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Soft Pct"
    },
    "period_tz": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 64
        },
        {
          "type": "null"
        }
      ],
      "title": "Period Tz"
    },
    "period_anchor_day": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 28.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Period Anchor Day"
    },
    "version": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Version"
    }
  },
  "type": "object",
  "title": "BudgetUpdate"
}
```

<a id="model-childjobs"></a>

### ChildJobs

Jobs filhos de um job principal

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `split_job_id` | não | string (uuid) / null |  |  |
| `page_job_ids` | não | array de string (uuid) / null |  |  |
| `merge_job_id` | não | string (uuid) / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "split_job_id": {
      "anyOf": [
        {
          "type": "string",
          "format": "uuid"
        },
        {
          "type": "null"
        }
      ],
      "title": "Split Job Id"
    },
    "page_job_ids": {
      "anyOf": [
        {
          "items": {
            "type": "string",
            "format": "uuid"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Page Job Ids"
    },
    "merge_job_id": {
      "anyOf": [
        {
          "type": "string",
          "format": "uuid"
        },
        {
          "type": "null"
        }
      ],
      "title": "Merge Job Id"
    }
  },
  "type": "object",
  "title": "ChildJobs",
  "description": "Jobs filhos de um job principal"
}
```

<a id="model-connection"></a>

### Connection

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `adapter_type` | sim | string |  |  |
| `display_name` | sim | string | minLength=1; maxLength=100 |  |
| `slug` | sim | string | pattern="^[a-z0-9][a-z0-9_-]{1,63}$" |  |

Esquema JSON completo:

```json
{
  "properties": {
    "adapter_type": {
      "type": "string",
      "title": "Adapter Type"
    },
    "display_name": {
      "type": "string",
      "maxLength": 100,
      "minLength": 1,
      "title": "Display Name"
    },
    "slug": {
      "type": "string",
      "pattern": "^[a-z0-9][a-z0-9_-]{1,63}$",
      "title": "Slug"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "adapter_type",
    "display_name",
    "slug"
  ],
  "title": "Connection"
}
```

<a id="model-connectionconfig"></a>

### ConnectionConfig

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `endpoint` | não | string / null |  |  |
| `region` | não | string / null |  |  |
| `project_id` | não | string / null |  |  |
| `buckets` | não | array de string | maxItems=100 |  |
| `default_bucket` | não | string / null |  |  |
| `default_prefix` | não | string | default=""; maxLength=700 |  |
| `partitioning` | não | [PartitionStrategy](#model-partitionstrategy) / null |  |  |
| `default_partition_values` | não | object | additionalProperties={"type": "string"} | Valores personalizados padrão. Também preserva contexto sem criar partições, como agent_id. |

Esquema JSON completo:

```json
{
  "properties": {
    "endpoint": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Endpoint"
    },
    "region": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 100
        },
        {
          "type": "null"
        }
      ],
      "title": "Region"
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 255
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id"
    },
    "buckets": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "maxItems": 100,
      "title": "Buckets"
    },
    "default_bucket": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Default Bucket"
    },
    "default_prefix": {
      "type": "string",
      "maxLength": 700,
      "title": "Default Prefix",
      "default": ""
    },
    "partitioning": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/PartitionStrategy"
        },
        {
          "type": "null"
        }
      ]
    },
    "default_partition_values": {
      "additionalProperties": {
        "type": "string"
      },
      "type": "object",
      "title": "Default Partition Values",
      "description": "Valores personalizados padrão. Também preserva contexto sem criar partições, como agent_id."
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "ConnectionConfig"
}
```

<a id="model-connectioncreate"></a>

### ConnectionCreate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `name` | sim | string | minLength=1; maxLength=150 |  |
| `provider` | sim | string | enum=["s3", "minio", "gcs", "azure"] |  |
| `config` | não | [ConnectionConfig](#model-connectionconfig) |  |  |
| `credentials` | sim | object | additionalProperties={"type": "string", "format": "password", "writeOnly": true} |  |
| `enabled` | não | boolean | default=true |  |

Esquema JSON completo:

```json
{
  "properties": {
    "name": {
      "type": "string",
      "maxLength": 150,
      "minLength": 1,
      "title": "Name"
    },
    "provider": {
      "type": "string",
      "enum": [
        "s3",
        "minio",
        "gcs",
        "azure"
      ],
      "title": "Provider"
    },
    "config": {
      "$ref": "#/components/schemas/ConnectionConfig"
    },
    "credentials": {
      "additionalProperties": {
        "type": "string",
        "format": "password",
        "writeOnly": true
      },
      "type": "object",
      "title": "Credentials"
    },
    "enabled": {
      "type": "boolean",
      "title": "Enabled",
      "default": true
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "name",
    "provider",
    "credentials"
  ],
  "title": "ConnectionCreate"
}
```

<a id="model-connectionupdate"></a>

### ConnectionUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `name` | não | string / null |  |  |
| `config` | não | [ConnectionConfig](#model-connectionconfig) / null |  |  |
| `credentials` | não | object / null |  |  |
| `enabled` | não | boolean / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "name": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 150,
          "minLength": 1
        },
        {
          "type": "null"
        }
      ],
      "title": "Name"
    },
    "config": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/ConnectionConfig"
        },
        {
          "type": "null"
        }
      ]
    },
    "credentials": {
      "anyOf": [
        {
          "additionalProperties": {
            "type": "string",
            "format": "password",
            "writeOnly": true
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Credentials"
    },
    "enabled": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "title": "Enabled"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "ConnectionUpdate"
}
```

<a id="model-constraints"></a>

### Constraints

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `engine_ids` | não | array de string | maxItems=200 |  |
| `profile_ids` | não | array de string / null |  |  |
| `adapters` | não | array de string | maxItems=100 |  |
| `features` | não | array de string | maxItems=100 |  |
| `environments` | não | array de string |  |  |
| `host_ids` | não | array de string / null |  |  |
| `gpu_uuids` | não | array de string / null |  |  |
| `model_ids` | não | array de string / null |  |  |
| `max_replicas` | não | integer | default=0; minimum=0.0; maximum=100.0 |  |
| `max_concurrency` | não | integer | default=1; minimum=1.0; maximum=100.0 |  |
| `max_cpu` | não | number | default=1; maximum=256.0; exclusiveMinimum=0.0 |  |
| `max_memory_mb` | não | integer | default=256; minimum=256.0; maximum=262144.0 |  |
| `max_warm_seconds` | não | integer | default=0; minimum=0.0; maximum=86400.0 |  |
| `max_usd` | não | number / string | default="0" |  |

Esquema JSON completo:

```json
{
  "properties": {
    "engine_ids": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "maxItems": 200,
      "title": "Engine Ids"
    },
    "profile_ids": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array",
          "maxItems": 200
        },
        {
          "type": "null"
        }
      ],
      "title": "Profile Ids"
    },
    "adapters": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "maxItems": 100,
      "title": "Adapters"
    },
    "features": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "maxItems": 100,
      "title": "Features"
    },
    "environments": {
      "items": {
        "type": "string",
        "enum": [
          "development",
          "staging",
          "production"
        ]
      },
      "type": "array",
      "title": "Environments"
    },
    "host_ids": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array",
          "maxItems": 100
        },
        {
          "type": "null"
        }
      ],
      "title": "Host Ids"
    },
    "gpu_uuids": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array",
          "maxItems": 100
        },
        {
          "type": "null"
        }
      ],
      "title": "Gpu Uuids"
    },
    "model_ids": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array",
          "maxItems": 100
        },
        {
          "type": "null"
        }
      ],
      "title": "Model Ids"
    },
    "max_replicas": {
      "type": "integer",
      "maximum": 100.0,
      "minimum": 0.0,
      "title": "Max Replicas",
      "default": 0
    },
    "max_concurrency": {
      "type": "integer",
      "maximum": 100.0,
      "minimum": 1.0,
      "title": "Max Concurrency",
      "default": 1
    },
    "max_cpu": {
      "type": "number",
      "maximum": 256.0,
      "exclusiveMinimum": 0.0,
      "title": "Max Cpu",
      "default": 1
    },
    "max_memory_mb": {
      "type": "integer",
      "maximum": 262144.0,
      "minimum": 256.0,
      "title": "Max Memory Mb",
      "default": 256
    },
    "max_warm_seconds": {
      "type": "integer",
      "maximum": 86400.0,
      "minimum": 0.0,
      "title": "Max Warm Seconds",
      "default": 0
    },
    "max_usd": {
      "anyOf": [
        {
          "type": "number",
          "maximum": 1000.0,
          "minimum": 0.0
        },
        {
          "type": "string",
          "pattern": "^(?!^[-+.]*$)[+-]?0*\\d*\\.?\\d*$"
        }
      ],
      "title": "Max Usd",
      "default": "0"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "Constraints"
}
```

<a id="model-consumer"></a>

### Consumer

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `engine_id` | sim | string |  |  |
| `feature` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "engine_id": {
      "type": "string",
      "title": "Engine Id"
    },
    "feature": {
      "type": "string",
      "title": "Feature"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "engine_id",
    "feature"
  ],
  "title": "Consumer"
}
```

<a id="model-controlbinding"></a>

### ControlBinding

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `gpu_type` | não | string / null |  |  |
| `gpu_ref` | não | string / null |  |  |
| `workers` | sim | integer | minimum=0.0; maximum=1000.0 |  |
| `executions_per_worker` | não | integer | default=1; minimum=1.0; maximum=64.0 |  |
| `cpu` | não | number / null |  |  |
| `vram_override_gb` | não | number / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "gpu_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Gpu Type"
    },
    "gpu_ref": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Gpu Ref"
    },
    "workers": {
      "type": "integer",
      "maximum": 1000.0,
      "minimum": 0.0,
      "title": "Workers"
    },
    "executions_per_worker": {
      "type": "integer",
      "maximum": 64.0,
      "minimum": 1.0,
      "title": "Executions Per Worker",
      "default": 1
    },
    "cpu": {
      "anyOf": [
        {
          "type": "number",
          "maximum": 64.0,
          "exclusiveMinimum": 0.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Cpu"
    },
    "vram_override_gb": {
      "anyOf": [
        {
          "type": "number",
          "maximum": 200.0,
          "exclusiveMinimum": 0.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Vram Override Gb"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "workers"
  ],
  "title": "ControlBinding"
}
```

<a id="model-conversionasset"></a>

### ConversionAsset

Imagem extraída de uma conversão (image_mode=referenced) ou página renderizada (page_images=true)

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `name` | sim | string |  | Nome do asset: p{página:04d}-img{índice:02d}-{sha256[:12]}.png ou p{página:04d}-page-{sha256[:12]}.png |
| `kind` | sim | string | enum=["picture", "page"] |  |
| `page` | não | integer / null |  | Página (1-based, absoluta no documento); null em formatos sem página |
| `bbox` | não | [ConversionAssetBBox](#model-conversionassetbbox) / null |  | Só para kind=picture: posição na página |
| `sha256` | sim | string |  |  |
| `mime` | não | string | default="image/png" |  |
| `width` | sim | integer |  |  |
| `height` | sim | integer |  |  |
| `size_bytes` | sim | integer |  |  |
| `url` | sim | string |  | Caminho relativo na API: /jobs/{job_id}/assets/{name} (sempre o job principal) |
| `description` | não | string / null |  | describe_images=true: descrição da figura (Florence-2, em inglês); null se não pedida, página renderizada ou falhou |
| `ocr_text` | não | string / null |  | ocr_images=true: texto lido na figura; null se não pedido, página renderizada ou falhou |

Esquema JSON completo:

```json
{
  "properties": {
    "name": {
      "type": "string",
      "title": "Name",
      "description": "Nome do asset: p{página:04d}-img{índice:02d}-{sha256[:12]}.png ou p{página:04d}-page-{sha256[:12]}.png"
    },
    "kind": {
      "type": "string",
      "enum": [
        "picture",
        "page"
      ],
      "title": "Kind"
    },
    "page": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Page",
      "description": "Página (1-based, absoluta no documento); null em formatos sem página"
    },
    "bbox": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/ConversionAssetBBox"
        },
        {
          "type": "null"
        }
      ],
      "description": "Só para kind=picture: posição na página"
    },
    "sha256": {
      "type": "string",
      "title": "Sha256"
    },
    "mime": {
      "type": "string",
      "title": "Mime",
      "default": "image/png"
    },
    "width": {
      "type": "integer",
      "title": "Width"
    },
    "height": {
      "type": "integer",
      "title": "Height"
    },
    "size_bytes": {
      "type": "integer",
      "title": "Size Bytes"
    },
    "url": {
      "type": "string",
      "title": "Url",
      "description": "Caminho relativo na API: /jobs/{job_id}/assets/{name} (sempre o job principal)"
    },
    "description": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Description",
      "description": "describe_images=true: descrição da figura (Florence-2, em inglês); null se não pedida, página renderizada ou falhou"
    },
    "ocr_text": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Ocr Text",
      "description": "ocr_images=true: texto lido na figura; null se não pedido, página renderizada ou falhou"
    }
  },
  "type": "object",
  "required": [
    "name",
    "kind",
    "sha256",
    "width",
    "height",
    "size_bytes",
    "url"
  ],
  "title": "ConversionAsset",
  "description": "Imagem extraída de uma conversão (image_mode=referenced) ou página renderizada (page_images=true)"
}
```

<a id="model-conversionassetbbox"></a>

### ConversionAssetBBox

Caixa da figura na página, em pontos PDF, origem no canto superior esquerdo

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `l` | sim | number |  |  |
| `t` | sim | number |  |  |
| `r` | sim | number |  |  |
| `b` | sim | number |  |  |
| `coord_origin` | não | string | default="TOPLEFT" |  |
| `page_width` | não | number / null |  |  |
| `page_height` | não | number / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "l": {
      "type": "number",
      "title": "L"
    },
    "t": {
      "type": "number",
      "title": "T"
    },
    "r": {
      "type": "number",
      "title": "R"
    },
    "b": {
      "type": "number",
      "title": "B"
    },
    "coord_origin": {
      "type": "string",
      "title": "Coord Origin",
      "default": "TOPLEFT"
    },
    "page_width": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Page Width"
    },
    "page_height": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Page Height"
    }
  },
  "type": "object",
  "required": [
    "l",
    "t",
    "r",
    "b"
  ],
  "title": "ConversionAssetBBox",
  "description": "Caixa da figura na página, em pontos PDF, origem no canto superior esquerdo"
}
```

<a id="model-conversionassetsskipped"></a>

### ConversionAssetsSkipped

Imagens não guardadas, por motivo

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `too_small` | não | integer | default=0 |  |
| `count_limit` | não | integer | default=0 |  |
| `size_limit` | não | integer | default=0 |  |
| `unavailable` | não | integer | default=0 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "too_small": {
      "type": "integer",
      "title": "Too Small",
      "default": 0
    },
    "count_limit": {
      "type": "integer",
      "title": "Count Limit",
      "default": 0
    },
    "size_limit": {
      "type": "integer",
      "title": "Size Limit",
      "default": 0
    },
    "unavailable": {
      "type": "integer",
      "title": "Unavailable",
      "default": 0
    }
  },
  "type": "object",
  "title": "ConversionAssetsSkipped",
  "description": "Imagens não guardadas, por motivo"
}
```

<a id="model-conversionresult"></a>

### ConversionResult

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `markdown` | sim | string |  |  |
| `metadata` | sim | [DocumentMetadata](#model-documentmetadata) |  |  |
| `image` | não | [ImageJobResult](#model-imagejobresult) / [ImageFullAnalysisResult](#model-imagefullanalysisresult) / [ImageFullV2Result](#model-imagefullv2result) / [FaceAnalysisResult](#model-faceanalysisresult) / null |  |  |
| `assets` | não | array de [ConversionAsset](#model-conversionasset) / null |  |  |
| `assets_skipped` | não | [ConversionAssetsSkipped](#model-conversionassetsskipped) / null |  |  |
| `figures_described` | não | integer / null |  | Figuras que receberam descrição |
| `figures_ocr` | não | integer / null |  | Figuras cujo texto foi lido (OCR) |
| `figures_skipped` | não | integer / null |  | Figuras sem texto: pequenas demais, além do limite ou falha na análise |

Esquema JSON completo:

```json
{
  "properties": {
    "markdown": {
      "type": "string",
      "title": "Markdown"
    },
    "metadata": {
      "$ref": "#/components/schemas/DocumentMetadata"
    },
    "image": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/ImageJobResult"
        },
        {
          "$ref": "#/components/schemas/ImageFullAnalysisResult"
        },
        {
          "$ref": "#/components/schemas/ImageFullV2Result"
        },
        {
          "$ref": "#/components/schemas/FaceAnalysisResult"
        },
        {
          "type": "null"
        }
      ],
      "title": "Image"
    },
    "assets": {
      "anyOf": [
        {
          "items": {
            "$ref": "#/components/schemas/ConversionAsset"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Assets"
    },
    "assets_skipped": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/ConversionAssetsSkipped"
        },
        {
          "type": "null"
        }
      ]
    },
    "figures_described": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Figures Described",
      "description": "Figuras que receberam descrição"
    },
    "figures_ocr": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Figures Ocr",
      "description": "Figuras cujo texto foi lido (OCR)"
    },
    "figures_skipped": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Figures Skipped",
      "description": "Figuras sem texto: pequenas demais, além do limite ou falha na análise"
    }
  },
  "type": "object",
  "required": [
    "markdown",
    "metadata"
  ],
  "title": "ConversionResult"
}
```

<a id="model-createbucket"></a>

### CreateBucket

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `provider` | sim | string | enum=["s3", "minio", "gcs", "azure"] |  |
| `config` | não | [ConnectionConfig](#model-connectionconfig) |  |  |
| `credentials` | não | object / null |  |  |
| `connection_id` | não | string / null |  |  |
| `bucket` | sim | string | minLength=3; maxLength=222 |  |
| `location` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "provider": {
      "type": "string",
      "enum": [
        "s3",
        "minio",
        "gcs",
        "azure"
      ],
      "title": "Provider"
    },
    "config": {
      "$ref": "#/components/schemas/ConnectionConfig"
    },
    "credentials": {
      "anyOf": [
        {
          "additionalProperties": {
            "type": "string",
            "format": "password",
            "writeOnly": true
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Credentials"
    },
    "connection_id": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 36
        },
        {
          "type": "null"
        }
      ],
      "title": "Connection Id"
    },
    "bucket": {
      "type": "string",
      "maxLength": 222,
      "minLength": 3,
      "title": "Bucket"
    },
    "location": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 100,
          "minLength": 1,
          "pattern": "^[a-zA-Z0-9-]+$"
        },
        {
          "type": "null"
        }
      ],
      "title": "Location"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "provider",
    "bucket"
  ],
  "title": "CreateBucket"
}
```

<a id="model-createsession"></a>

### CreateSession

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `project` | não | string / null |  |  |
| `project_id` | não | string / null |  |  |
| `folder` | não | string / null |  |  |
| `folder_id` | não | string / null |  |  |
| `name` | não | string | default="Transcrição ao vivo"; minLength=1; maxLength=1000 |  |
| `tags` | não | array de string |  |  |
| `language` | não | string | default="pt"; const="pt" |  |
| `audio` | não | [AudioFormat](#model-audioformat) |  |  |
| `protocol` | não | integer | default=1; enum=[1, 2] |  |
| `diarize` | não | boolean | default=false |  |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando a sessão termina: `job.completed` quando a transcrição final é publicada, `job.failed` se a sessão falhar (cancelada: sem evento). Só metadados; assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL: 422 `INVALID_CALLBACK_URL`. Detalhes: docs/features/webhooks.md |

Esquema JSON completo:

```json
{
  "properties": {
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project"
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id"
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder"
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id"
    },
    "name": {
      "type": "string",
      "maxLength": 1000,
      "minLength": 1,
      "title": "Name",
      "default": "Transcrição ao vivo"
    },
    "tags": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "title": "Tags"
    },
    "language": {
      "type": "string",
      "const": "pt",
      "title": "Language",
      "default": "pt"
    },
    "audio": {
      "$ref": "#/components/schemas/AudioFormat"
    },
    "protocol": {
      "type": "integer",
      "enum": [
        1,
        2
      ],
      "title": "Protocol",
      "default": 1
    },
    "diarize": {
      "type": "boolean",
      "title": "Diarize",
      "default": false
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando a sessão termina: `job.completed` quando a transcrição final é publicada, `job.failed` se a sessão falhar (cancelada: sem evento). Só metadados; assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL: 422 `INVALID_CALLBACK_URL`. Detalhes: docs/features/webhooks.md"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "CreateSession"
}
```

<a id="model-credentialsdelete"></a>

### CredentialsDelete

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `current_password` | sim | string |  |  |
| `version` | não | integer / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "current_password": {
      "type": "string",
      "title": "Current Password"
    },
    "version": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Version"
    }
  },
  "type": "object",
  "required": [
    "current_password"
  ],
  "title": "CredentialsDelete"
}
```

<a id="model-credentialsupdate"></a>

### CredentialsUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `fields` | sim | object | additionalProperties={"type": "string"} |  |
| `current_password` | sim | string |  |  |
| `version` | não | integer / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "fields": {
      "additionalProperties": {
        "type": "string"
      },
      "type": "object",
      "title": "Fields"
    },
    "current_password": {
      "type": "string",
      "title": "Current Password"
    },
    "version": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Version"
    }
  },
  "type": "object",
  "required": [
    "fields",
    "current_password"
  ],
  "title": "CredentialsUpdate"
}
```

<a id="model-currentapikey"></a>

### CurrentAPIKey

GET /api-keys/current: the key that made the request, without its secret

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string (uuid) |  |  |
| `name` | não | string / null |  |  |
| `scope` | não | string / null |  | null: the key can do everything its owner can |
| `project` | não | [ProjectRef](#model-projectref) / null |  |  |
| `expires_at` | não | string (date-time) / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "format": "uuid",
      "title": "Id"
    },
    "name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Name"
    },
    "scope": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Scope",
      "description": "null: the key can do everything its owner can"
    },
    "project": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/ProjectRef"
        },
        {
          "type": "null"
        }
      ]
    },
    "expires_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Expires At"
    }
  },
  "type": "object",
  "required": [
    "id"
  ],
  "title": "CurrentAPIKey",
  "description": "GET /api-keys/current: the key that made the request, without its secret"
}
```

<a id="model-delegation"></a>

### Delegation

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `permissions` | sim | array de string | maxItems=100 |  |
| `constraints` | sim | [Constraints](#model-constraints) |  |  |
| `max_grant_seconds` | não | integer | default=3600; minimum=60.0; maximum=31536000.0 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "permissions": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "maxItems": 100,
      "title": "Permissions"
    },
    "constraints": {
      "$ref": "#/components/schemas/Constraints"
    },
    "max_grant_seconds": {
      "type": "integer",
      "maximum": 31536000.0,
      "minimum": 60.0,
      "title": "Max Grant Seconds",
      "default": 3600
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "permissions",
    "constraints"
  ],
  "title": "Delegation"
}
```

<a id="model-destination"></a>

### Destination

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `connection_id` | sim | string | minLength=1; maxLength=36 |  |
| `bucket` | sim | string | minLength=1; maxLength=255 |  |
| `prefix` | não | string | default=""; maxLength=700 |  |
| `partitioning` | não | [PartitionStrategy](#model-partitionstrategy) / null |  | Estratégia desta solicitação. Ausência herda a conexão; mode=none desativa partições. |
| `partition_values` | não | object | additionalProperties={"type": "string"} | Valores personalizados por job, como client_id, conversation_id e agent_id. Somente chaves da estratégia criam diretórios; todos os valores ficam congelados e, com analytics=jsonl, preservados em partition_values_json. Sobrescrevem os padrões da conexão. |

Esquema JSON completo:

```json
{
  "properties": {
    "connection_id": {
      "type": "string",
      "maxLength": 36,
      "minLength": 1,
      "title": "Connection Id"
    },
    "bucket": {
      "type": "string",
      "maxLength": 255,
      "minLength": 1,
      "title": "Bucket"
    },
    "prefix": {
      "type": "string",
      "maxLength": 700,
      "title": "Prefix",
      "default": ""
    },
    "partitioning": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/PartitionStrategy"
        },
        {
          "type": "null"
        }
      ],
      "description": "Estratégia desta solicitação. Ausência herda a conexão; mode=none desativa partições."
    },
    "partition_values": {
      "additionalProperties": {
        "type": "string"
      },
      "type": "object",
      "title": "Partition Values",
      "description": "Valores personalizados por job, como client_id, conversation_id e agent_id. Somente chaves da estratégia criam diretórios; todos os valores ficam congelados e, com analytics=jsonl, preservados em partition_values_json. Sobrescrevem os padrões da conexão."
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "connection_id",
    "bucket"
  ],
  "title": "Destination"
}
```

<a id="model-diarizationmetadata"></a>

### DiarizationMetadata

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `status` | sim | string | enum=["completed", "disabled"] |  |
| `speaker_count` | não | integer / null |  |  |
| `engine` | não | string / null |  |  |
| `model` | não | string / null |  |  |
| `revision` | não | objeto livre / null |  |  |
| `turns` | não | array de [DiarizationTurn](#model-diarizationturn) | default=[] |  |
| `generation` | não | integer / null |  |  |
| `provenance` | não | object / null |  |  |
| `analysis_status` | não | string / null |  |  |
| `reason_code` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "status": {
      "type": "string",
      "enum": [
        "completed",
        "disabled"
      ],
      "title": "Status"
    },
    "speaker_count": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Speaker Count"
    },
    "engine": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Engine"
    },
    "model": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Model"
    },
    "revision": {
      "anyOf": [
        {},
        {
          "type": "null"
        }
      ],
      "title": "Revision"
    },
    "turns": {
      "items": {
        "$ref": "#/components/schemas/DiarizationTurn"
      },
      "type": "array",
      "title": "Turns",
      "default": []
    },
    "generation": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Generation"
    },
    "provenance": {
      "anyOf": [
        {
          "additionalProperties": true,
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Provenance"
    },
    "analysis_status": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Analysis Status"
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Reason Code"
    }
  },
  "type": "object",
  "required": [
    "status"
  ],
  "title": "DiarizationMetadata"
}
```

<a id="model-diarizationturn"></a>

### DiarizationTurn

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `start` | sim | number |  |  |
| `end` | sim | number |  |  |
| `speaker_id` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "start": {
      "type": "number",
      "title": "Start"
    },
    "end": {
      "type": "number",
      "title": "End"
    },
    "speaker_id": {
      "type": "string",
      "title": "Speaker Id"
    }
  },
  "type": "object",
  "required": [
    "start",
    "end",
    "speaker_id"
  ],
  "title": "DiarizationTurn"
}
```

<a id="model-discoverconnection"></a>

### DiscoverConnection

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `provider` | sim | string | enum=["s3", "minio", "gcs", "azure"] |  |
| `config` | não | [ConnectionConfig](#model-connectionconfig) |  |  |
| `credentials` | não | object / null |  |  |
| `connection_id` | não | string / null |  |  |
| `bucket` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "provider": {
      "type": "string",
      "enum": [
        "s3",
        "minio",
        "gcs",
        "azure"
      ],
      "title": "Provider"
    },
    "config": {
      "$ref": "#/components/schemas/ConnectionConfig"
    },
    "credentials": {
      "anyOf": [
        {
          "additionalProperties": {
            "type": "string",
            "format": "password",
            "writeOnly": true
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Credentials"
    },
    "connection_id": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 36
        },
        {
          "type": "null"
        }
      ],
      "title": "Connection Id"
    },
    "bucket": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 255
        },
        {
          "type": "null"
        }
      ],
      "title": "Bucket"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "provider"
  ],
  "title": "DiscoverConnection"
}
```

<a id="model-doclingcoldstartreasons"></a>

### DoclingColdStartReasons

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `process_start` | sim | integer |  |  |
| `new_options` | sim | integer |  |  |
| `evicted` | sim | integer |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "process_start": {
      "type": "integer",
      "title": "Process Start"
    },
    "new_options": {
      "type": "integer",
      "title": "New Options"
    },
    "evicted": {
      "type": "integer",
      "title": "Evicted"
    }
  },
  "type": "object",
  "required": [
    "process_start",
    "new_options",
    "evicted"
  ],
  "title": "DoclingColdStartReasons"
}
```

<a id="model-doclingcoldstartrow"></a>

### DoclingColdStartRow

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `hour` | sim | string |  |  |
| `worker` | sim | string |  |  |
| `cold_starts` | sim | integer |  |  |
| `by_reason` | sim | [DoclingColdStartReasons](#model-doclingcoldstartreasons) |  |  |
| `seconds_total` | sim | number |  |  |
| `processes_started` | sim | integer |  |  |
| `processes_stopped` | sim | integer |  |  |
| `rss_kb_max` | não | integer / null |  |  |
| `peak_rss_kb` | não | integer / null |  |  |
| `conversions` | sim | integer |  |  |
| `cold_starts_per_100_conversions` | não | number / null |  |  |
| `conversions_first` | não | integer | default=0 |  |
| `conversions_warm` | não | integer | default=0 |  |
| `conversions_first_process` | não | integer | default=0 |  |
| `conversions_failed` | não | integer | default=0 |  |
| `convert_seconds_first` | não | number | default=0.0 |  |
| `convert_seconds_warm` | não | number | default=0.0 |  |
| `wrapper_seconds_total` | não | number | default=0.0 |  |
| `pipeline_init_seconds_total` | não | number | default=0.0 |  |
| `pipeline_init_ok` | não | integer | default=0 |  |
| `pipeline_init_failed` | não | integer | default=0 |  |
| `pipeline_init_unavailable` | não | integer | default=0 |  |
| `pages_ok` | não | integer | default=0 |  |
| `pages_failed` | não | integer | default=0 |  |
| `docling_version` | não | string / null |  |  |
| `recycle_memory_limit` | não | integer | default=0 |  |
| `recycle_max_tasks` | não | integer | default=0 |  |
| `recycle_shutdown` | não | integer | default=0 |  |
| `recycle_unknown` | não | integer | default=0 |  |
| `processes_vanished` | não | integer | default=0 |  |
| `last_exitcode` | não | integer / null |  |  |
| `max_memory_per_child_kb` | não | integer / null |  |  |
| `max_tasks_per_child` | não | integer / null |  |  |
| `peak_rss_pct_of_limit` | não | number / null |  |  |
| `cgroup_oom_kill` | não | integer / null |  |  |
| `cgroup_memory_peak_kb` | não | integer / null |  |  |
| `cgroup_memory_max_kb` | não | integer / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "hour": {
      "type": "string",
      "title": "Hour"
    },
    "worker": {
      "type": "string",
      "title": "Worker"
    },
    "cold_starts": {
      "type": "integer",
      "title": "Cold Starts"
    },
    "by_reason": {
      "$ref": "#/components/schemas/DoclingColdStartReasons"
    },
    "seconds_total": {
      "type": "number",
      "title": "Seconds Total"
    },
    "processes_started": {
      "type": "integer",
      "title": "Processes Started"
    },
    "processes_stopped": {
      "type": "integer",
      "title": "Processes Stopped"
    },
    "rss_kb_max": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Rss Kb Max"
    },
    "peak_rss_kb": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Peak Rss Kb"
    },
    "conversions": {
      "type": "integer",
      "title": "Conversions"
    },
    "cold_starts_per_100_conversions": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Cold Starts Per 100 Conversions"
    },
    "conversions_first": {
      "type": "integer",
      "title": "Conversions First",
      "default": 0
    },
    "conversions_warm": {
      "type": "integer",
      "title": "Conversions Warm",
      "default": 0
    },
    "conversions_first_process": {
      "type": "integer",
      "title": "Conversions First Process",
      "default": 0
    },
    "conversions_failed": {
      "type": "integer",
      "title": "Conversions Failed",
      "default": 0
    },
    "convert_seconds_first": {
      "type": "number",
      "title": "Convert Seconds First",
      "default": 0.0
    },
    "convert_seconds_warm": {
      "type": "number",
      "title": "Convert Seconds Warm",
      "default": 0.0
    },
    "wrapper_seconds_total": {
      "type": "number",
      "title": "Wrapper Seconds Total",
      "default": 0.0
    },
    "pipeline_init_seconds_total": {
      "type": "number",
      "title": "Pipeline Init Seconds Total",
      "default": 0.0
    },
    "pipeline_init_ok": {
      "type": "integer",
      "title": "Pipeline Init Ok",
      "default": 0
    },
    "pipeline_init_failed": {
      "type": "integer",
      "title": "Pipeline Init Failed",
      "default": 0
    },
    "pipeline_init_unavailable": {
      "type": "integer",
      "title": "Pipeline Init Unavailable",
      "default": 0
    },
    "pages_ok": {
      "type": "integer",
      "title": "Pages Ok",
      "default": 0
    },
    "pages_failed": {
      "type": "integer",
      "title": "Pages Failed",
      "default": 0
    },
    "docling_version": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Docling Version"
    },
    "recycle_memory_limit": {
      "type": "integer",
      "title": "Recycle Memory Limit",
      "default": 0
    },
    "recycle_max_tasks": {
      "type": "integer",
      "title": "Recycle Max Tasks",
      "default": 0
    },
    "recycle_shutdown": {
      "type": "integer",
      "title": "Recycle Shutdown",
      "default": 0
    },
    "recycle_unknown": {
      "type": "integer",
      "title": "Recycle Unknown",
      "default": 0
    },
    "processes_vanished": {
      "type": "integer",
      "title": "Processes Vanished",
      "default": 0
    },
    "last_exitcode": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Last Exitcode"
    },
    "max_memory_per_child_kb": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Max Memory Per Child Kb"
    },
    "max_tasks_per_child": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Max Tasks Per Child"
    },
    "peak_rss_pct_of_limit": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Peak Rss Pct Of Limit"
    },
    "cgroup_oom_kill": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Cgroup Oom Kill"
    },
    "cgroup_memory_peak_kb": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Cgroup Memory Peak Kb"
    },
    "cgroup_memory_max_kb": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Cgroup Memory Max Kb"
    }
  },
  "type": "object",
  "required": [
    "hour",
    "worker",
    "cold_starts",
    "by_reason",
    "seconds_total",
    "processes_started",
    "processes_stopped",
    "conversions"
  ],
  "title": "DoclingColdStartRow"
}
```

<a id="model-doclingcoldstartsresponse"></a>

### DoclingColdStartsResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `hours` | sim | integer |  |  |
| `warn_per_hour` | sim | integer |  |  |
| `rows` | sim | array de [DoclingColdStartRow](#model-doclingcoldstartrow) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "hours": {
      "type": "integer",
      "title": "Hours"
    },
    "warn_per_hour": {
      "type": "integer",
      "title": "Warn Per Hour"
    },
    "rows": {
      "items": {
        "$ref": "#/components/schemas/DoclingColdStartRow"
      },
      "type": "array",
      "title": "Rows"
    }
  },
  "type": "object",
  "required": [
    "hours",
    "warn_per_hour",
    "rows"
  ],
  "title": "DoclingColdStartsResponse"
}
```

<a id="model-documentmetadata"></a>

### DocumentMetadata

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `pages` | não | integer / null |  |  |
| `words` | não | integer / null |  |  |
| `format` | sim | string |  |  |
| `size_bytes` | sim | integer |  |  |
| `title` | não | string / null |  |  |
| `author` | não | string / null |  |  |
| `language` | não | string / null |  |  |
| `duration` | não | number / null |  |  |
| `device` | não | string / null |  |  |
| `available_formats` | não | array de string / null |  |  |
| `schema_version` | não | integer / null |  |  |
| `speakers` | não | array de [TranscriptSpeaker](#model-transcriptspeaker) / null |  |  |
| `diarization` | não | [DiarizationMetadata](#model-diarizationmetadata) / null |  |  |
| `alignment` | não | [AlignmentMetadata](#model-alignmentmetadata) / null |  |  |
| `provenance` | não | object / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "pages": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Pages"
    },
    "words": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Words"
    },
    "format": {
      "type": "string",
      "title": "Format"
    },
    "size_bytes": {
      "type": "integer",
      "title": "Size Bytes"
    },
    "title": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Title"
    },
    "author": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Author"
    },
    "language": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Language"
    },
    "duration": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Duration"
    },
    "device": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Device"
    },
    "available_formats": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Available Formats"
    },
    "schema_version": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Schema Version"
    },
    "speakers": {
      "anyOf": [
        {
          "items": {
            "$ref": "#/components/schemas/TranscriptSpeaker"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Speakers"
    },
    "diarization": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/DiarizationMetadata"
        },
        {
          "type": "null"
        }
      ]
    },
    "alignment": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/AlignmentMetadata"
        },
        {
          "type": "null"
        }
      ]
    },
    "provenance": {
      "anyOf": [
        {
          "additionalProperties": true,
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Provenance"
    }
  },
  "type": "object",
  "required": [
    "format",
    "size_bytes"
  ],
  "title": "DocumentMetadata"
}
```

<a id="model-execute"></a>

### Execute

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `plan_id` | sim | string |  |  |
| `plan_hash` | sim | string |  |  |
| `confirm_paid_operation` | não | boolean | default=false |  |

Esquema JSON completo:

```json
{
  "properties": {
    "plan_id": {
      "type": "string",
      "title": "Plan Id"
    },
    "plan_hash": {
      "type": "string",
      "title": "Plan Hash"
    },
    "confirm_paid_operation": {
      "type": "boolean",
      "title": "Confirm Paid Operation",
      "default": false
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "plan_id",
    "plan_hash"
  ],
  "title": "Execute"
}
```

<a id="model-faceanalysisresult"></a>

### FaceAnalysisResult

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `detection` | sim | object | additionalProperties=true |  |
| `faces` | não | array de [FaceRecord](#model-facerecord) |  |  |
| `models` | não | array de [FaceModelInfo](#model-facemodelinfo) |  |  |
| `request` | sim | object | additionalProperties=true |  |
| `coverage` | sim | object | additionalProperties=true |  |
| `steps` | sim | array de [FaceStepResult](#model-facestepresult) |  |  |
| `operation` | não | string | default="face_analysis"; const="face_analysis" |  |
| `schema_version` | não | string | default="face-result-v1"; const="face-result-v1" |  |
| `profile` | não | string | default="image-faces-v1"; const="image-faces-v1" |  |
| `analysis_status` | sim | string | enum=["completed", "partial", "failed", "cancelled"] |  |
| `width` | sim | integer |  |  |
| `height` | sim | integer |  |  |
| `image_base64` | não | string / null |  |  |
| `image_mime_type` | não | string | default="image/png" |  |
| `duration_ms` | não | integer | default=0 |  |
| `calls_started` | não | integer | default=0 |  |
| `calls_by_provider` | não | object | additionalProperties={"type": "integer"} |  |
| `reason_code` | não | string / null |  |  |
| `source_sha256` | não | string | default="" |  |
| `frame_policy` | não | string | default="first_frame" |  |

Esquema JSON completo:

```json
{
  "properties": {
    "detection": {
      "additionalProperties": true,
      "type": "object",
      "title": "Detection"
    },
    "faces": {
      "items": {
        "$ref": "#/components/schemas/FaceRecord"
      },
      "type": "array",
      "title": "Faces"
    },
    "models": {
      "items": {
        "$ref": "#/components/schemas/FaceModelInfo"
      },
      "type": "array",
      "title": "Models"
    },
    "request": {
      "additionalProperties": true,
      "type": "object",
      "title": "Request"
    },
    "coverage": {
      "additionalProperties": true,
      "type": "object",
      "title": "Coverage"
    },
    "steps": {
      "items": {
        "$ref": "#/components/schemas/FaceStepResult"
      },
      "type": "array",
      "title": "Steps"
    },
    "operation": {
      "type": "string",
      "const": "face_analysis",
      "title": "Operation",
      "default": "face_analysis"
    },
    "schema_version": {
      "type": "string",
      "const": "face-result-v1",
      "title": "Schema Version",
      "default": "face-result-v1"
    },
    "profile": {
      "type": "string",
      "const": "image-faces-v1",
      "title": "Profile",
      "default": "image-faces-v1"
    },
    "analysis_status": {
      "type": "string",
      "enum": [
        "completed",
        "partial",
        "failed",
        "cancelled"
      ],
      "title": "Analysis Status"
    },
    "width": {
      "type": "integer",
      "title": "Width"
    },
    "height": {
      "type": "integer",
      "title": "Height"
    },
    "image_base64": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Image Base64"
    },
    "image_mime_type": {
      "type": "string",
      "title": "Image Mime Type",
      "default": "image/png"
    },
    "duration_ms": {
      "type": "integer",
      "title": "Duration Ms",
      "default": 0
    },
    "calls_started": {
      "type": "integer",
      "title": "Calls Started",
      "default": 0
    },
    "calls_by_provider": {
      "additionalProperties": {
        "type": "integer"
      },
      "type": "object",
      "title": "Calls By Provider"
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Reason Code"
    },
    "source_sha256": {
      "type": "string",
      "title": "Source Sha256",
      "default": ""
    },
    "frame_policy": {
      "type": "string",
      "title": "Frame Policy",
      "default": "first_frame"
    }
  },
  "type": "object",
  "required": [
    "detection",
    "request",
    "coverage",
    "steps",
    "analysis_status",
    "width",
    "height"
  ],
  "title": "FaceAnalysisResult"
}
```

<a id="model-faceanalyzerequest"></a>

### FaceAnalyzeRequest

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `image_base64` | sim | string |  | Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF. |
| `tags` | não | array de string / null |  | Tags do job (ex.: ["cliente-x", "nf"]). Viram minúsculas; até 20 de até 50 caracteres. |
| `filename` | não | string / null |  | Nome de identificação opcional. |
| `project` | não | string / null |  | Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a `project`). |
| `folder` | não | string / null |  | Nome da pasta no projeto (opcional, get-or-add, sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta (wait=true) e o relatório trazem `image.image_base64` null. `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. Não faz parte da Idempotency-Key: repetir a chave com outro `output_format` devolve o mesmo job, apenas renderizado no formato pedido (o padrão gravado no job é o da primeira tentativa). |
| `wait` | não | boolean | default=false |  |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |
| `face_options` | não | [FaceRequestOptions](#model-facerequestoptions) |  |  |
| `datalake` | não | [Destination](#model-destination) / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "image_base64": {
      "type": "string",
      "title": "Image Base64",
      "description": "Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF."
    },
    "tags": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags",
      "description": "Tags do job (ex.: [\"cliente-x\", \"nf\"]). Viram minúsculas; até 20 de até 50 caracteres."
    },
    "filename": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Filename",
      "description": "Nome de identificação opcional."
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "ID de um projeto existente (alternativa a `project`)."
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder",
      "description": "Nome da pasta no projeto (opcional, get-or-add, sem '/')."
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id",
      "description": "ID de uma pasta existente do projeto."
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta (wait=true) e o relatório trazem `image.image_base64` null. `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada.",
      "default": false
    },
    "output_format": {
      "type": "string",
      "enum": [
        "json",
        "markdown"
      ],
      "title": "Output Format",
      "description": "Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. Não faz parte da Idempotency-Key: repetir a chave com outro `output_format` devolve o mesmo job, apenas renderizado no formato pedido (o padrão gravado no job é o da primeira tentativa).",
      "default": "json"
    },
    "wait": {
      "type": "boolean",
      "title": "Wait",
      "default": false
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md"
    },
    "face_options": {
      "$ref": "#/components/schemas/FaceRequestOptions"
    },
    "datalake": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/Destination"
        },
        {
          "type": "null"
        }
      ]
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "image_base64"
  ],
  "title": "FaceAnalyzeRequest"
}
```

<a id="model-faceanalyzeresponse"></a>

### FaceAnalyzeResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string |  |  |
| `status` | sim | string |  |  |
| `markdown` | sim | string |  |  |
| `image` | sim | [FaceAnalysisResult](#model-faceanalysisresult) |  |  |
| `attempt` | não | integer / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "title": "Job Id"
    },
    "status": {
      "type": "string",
      "title": "Status"
    },
    "markdown": {
      "type": "string",
      "title": "Markdown"
    },
    "image": {
      "$ref": "#/components/schemas/FaceAnalysisResult"
    },
    "attempt": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Attempt"
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "status",
    "markdown",
    "image"
  ],
  "title": "FaceAnalyzeResponse"
}
```

<a id="model-facemodelinfo"></a>

### FaceModelInfo

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `operation` | sim | string |  |  |
| `provider` | sim | string |  |  |
| `model_id` | sim | string |  |  |
| `revision` | sim | string |  |  |
| `sha256` | sim | string |  |  |
| `runtime` | sim | string |  |  |
| `runtime_version` | sim | string |  |  |
| `device` | não | string | default="cpu"; const="cpu" |  |
| `license` | sim | string |  |  |
| `license_url` | sim | string |  |  |
| `additional_license_urls` | não | array de string |  |  |
| `source_url` | sim | string |  |  |
| `preprocessing` | não | object | additionalProperties=true |  |
| `labels` | não | array de string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "operation": {
      "type": "string",
      "title": "Operation"
    },
    "provider": {
      "type": "string",
      "title": "Provider"
    },
    "model_id": {
      "type": "string",
      "title": "Model Id"
    },
    "revision": {
      "type": "string",
      "title": "Revision"
    },
    "sha256": {
      "type": "string",
      "title": "Sha256"
    },
    "runtime": {
      "type": "string",
      "title": "Runtime"
    },
    "runtime_version": {
      "type": "string",
      "title": "Runtime Version"
    },
    "device": {
      "type": "string",
      "const": "cpu",
      "title": "Device",
      "default": "cpu"
    },
    "license": {
      "type": "string",
      "title": "License"
    },
    "license_url": {
      "type": "string",
      "title": "License Url"
    },
    "additional_license_urls": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "title": "Additional License Urls"
    },
    "source_url": {
      "type": "string",
      "title": "Source Url"
    },
    "preprocessing": {
      "additionalProperties": true,
      "type": "object",
      "title": "Preprocessing"
    },
    "labels": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "title": "Labels"
    }
  },
  "type": "object",
  "required": [
    "operation",
    "provider",
    "model_id",
    "revision",
    "sha256",
    "runtime",
    "runtime_version",
    "license",
    "license_url",
    "source_url"
  ],
  "title": "FaceModelInfo"
}
```

<a id="model-facerecord"></a>

### FaceRecord

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `face_id` | sim | string |  |  |
| `bbox` | sim | array de number | minItems=4; maxItems=4 |  |
| `bbox_normalized` | sim | array de number | minItems=4; maxItems=4 |  |
| `detection_confidence` | sim | number | minimum=0.0; maximum=1.0 |  |
| `keypoints` | não | array de object |  |  |
| `crop` | sim | array de integer | minItems=4; maxItems=4 |  |
| `movements` | não | object | additionalProperties=true |  |
| `expression` | não | object | additionalProperties=true |  |

Esquema JSON completo:

```json
{
  "properties": {
    "face_id": {
      "type": "string",
      "title": "Face Id"
    },
    "bbox": {
      "items": {
        "type": "number"
      },
      "type": "array",
      "maxItems": 4,
      "minItems": 4,
      "title": "Bbox"
    },
    "bbox_normalized": {
      "items": {
        "type": "number"
      },
      "type": "array",
      "maxItems": 4,
      "minItems": 4,
      "title": "Bbox Normalized"
    },
    "detection_confidence": {
      "type": "number",
      "maximum": 1.0,
      "minimum": 0.0,
      "title": "Detection Confidence"
    },
    "keypoints": {
      "items": {
        "additionalProperties": true,
        "type": "object"
      },
      "type": "array",
      "title": "Keypoints"
    },
    "crop": {
      "items": {
        "type": "integer"
      },
      "type": "array",
      "maxItems": 4,
      "minItems": 4,
      "title": "Crop"
    },
    "movements": {
      "additionalProperties": true,
      "type": "object",
      "title": "Movements"
    },
    "expression": {
      "additionalProperties": true,
      "type": "object",
      "title": "Expression"
    }
  },
  "type": "object",
  "required": [
    "face_id",
    "bbox",
    "bbox_normalized",
    "detection_confidence",
    "crop"
  ],
  "title": "FaceRecord"
}
```

<a id="model-facerequestoptions"></a>

### FaceRequestOptions

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `mode` | não | string | default="expressions"; enum=["detection", "expressions"] |  |
| `max_faces` | não | integer | default=5; minimum=1.0; maximum=10.0 |  |
| `min_detection_confidence` | não | number | default=0.5; minimum=0.0; maximum=1.0 |  |
| `min_suppression_threshold` | não | number | default=0.3; minimum=0.0; maximum=1.0 |  |
| `min_face_presence_confidence` | não | number | default=0.5; minimum=0.0; maximum=1.0 |  |
| `min_expression_score` | não | number | default=0.5; minimum=0.0; maximum=1.0 |  |
| `deadline_seconds` | não | integer | default=300; minimum=1.0; maximum=300.0 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "mode": {
      "type": "string",
      "enum": [
        "detection",
        "expressions"
      ],
      "title": "Mode",
      "default": "expressions"
    },
    "max_faces": {
      "type": "integer",
      "maximum": 10.0,
      "minimum": 1.0,
      "title": "Max Faces",
      "default": 5
    },
    "min_detection_confidence": {
      "type": "number",
      "maximum": 1.0,
      "minimum": 0.0,
      "title": "Min Detection Confidence",
      "default": 0.5
    },
    "min_suppression_threshold": {
      "type": "number",
      "maximum": 1.0,
      "minimum": 0.0,
      "title": "Min Suppression Threshold",
      "default": 0.3
    },
    "min_face_presence_confidence": {
      "type": "number",
      "maximum": 1.0,
      "minimum": 0.0,
      "title": "Min Face Presence Confidence",
      "default": 0.5
    },
    "min_expression_score": {
      "type": "number",
      "maximum": 1.0,
      "minimum": 0.0,
      "title": "Min Expression Score",
      "default": 0.5
    },
    "deadline_seconds": {
      "type": "integer",
      "maximum": 300.0,
      "minimum": 1.0,
      "title": "Deadline Seconds",
      "default": 300
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "FaceRequestOptions"
}
```

<a id="model-facestepresult"></a>

### FaceStepResult

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `kind` | não | string | default="face"; const="face" |  |
| `step_id` | sim | string |  |  |
| `operation` | sim | string | enum=["face_detection", "face_movements", "face_expression_classification"] |  |
| `face_id` | não | string / null |  |  |
| `input` | não | object | additionalProperties=true |  |
| `status` | sim | string | enum=["pending", "running", "succeeded", "failed", "skipped", "not_applicable"] |  |
| `reason_code` | não | string / null |  |  |
| `output` | não | object | additionalProperties=true |  |
| `attempts` | não | integer | default=0 |  |
| `duration_ms` | não | integer | default=0 |  |
| `truncated` | não | boolean | default=false |  |

Esquema JSON completo:

```json
{
  "properties": {
    "kind": {
      "type": "string",
      "const": "face",
      "title": "Kind",
      "default": "face"
    },
    "step_id": {
      "type": "string",
      "title": "Step Id"
    },
    "operation": {
      "type": "string",
      "enum": [
        "face_detection",
        "face_movements",
        "face_expression_classification"
      ],
      "title": "Operation"
    },
    "face_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Face Id"
    },
    "input": {
      "additionalProperties": true,
      "type": "object",
      "title": "Input"
    },
    "status": {
      "type": "string",
      "enum": [
        "pending",
        "running",
        "succeeded",
        "failed",
        "skipped",
        "not_applicable"
      ],
      "title": "Status"
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Reason Code"
    },
    "output": {
      "additionalProperties": true,
      "type": "object",
      "title": "Output"
    },
    "attempts": {
      "type": "integer",
      "title": "Attempts",
      "default": 0
    },
    "duration_ms": {
      "type": "integer",
      "title": "Duration Ms",
      "default": 0
    },
    "truncated": {
      "type": "boolean",
      "title": "Truncated",
      "default": false
    }
  },
  "type": "object",
  "required": [
    "step_id",
    "operation",
    "status"
  ],
  "title": "FaceStepResult"
}
```

<a id="model-facialblock"></a>

### FacialBlock

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `detection` | sim | object | additionalProperties=true |  |
| `faces` | não | array de [FaceRecord](#model-facerecord) |  |  |
| `models` | não | array de [FaceModelInfo](#model-facemodelinfo) |  |  |
| `request` | sim | object | additionalProperties=true |  |
| `coverage` | sim | object | additionalProperties=true |  |
| `steps` | sim | array de [FaceStepResult](#model-facestepresult) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "detection": {
      "additionalProperties": true,
      "type": "object",
      "title": "Detection"
    },
    "faces": {
      "items": {
        "$ref": "#/components/schemas/FaceRecord"
      },
      "type": "array",
      "title": "Faces"
    },
    "models": {
      "items": {
        "$ref": "#/components/schemas/FaceModelInfo"
      },
      "type": "array",
      "title": "Models"
    },
    "request": {
      "additionalProperties": true,
      "type": "object",
      "title": "Request"
    },
    "coverage": {
      "additionalProperties": true,
      "type": "object",
      "title": "Coverage"
    },
    "steps": {
      "items": {
        "$ref": "#/components/schemas/FaceStepResult"
      },
      "type": "array",
      "title": "Steps"
    }
  },
  "type": "object",
  "required": [
    "detection",
    "request",
    "coverage",
    "steps"
  ],
  "title": "FacialBlock"
}
```

<a id="model-florencev2stepresult"></a>

### FlorenceV2StepResult

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `step_id` | sim | string |  |  |
| `task` | sim | string | enum=["<CAPTION>", "<DETAILED_CAPTION>", "<MORE_DETAILED_CAPTION>", "<OCR>", "<OCR_WITH_REGION>", "<OD>", "<DENSE_REGION_CAPTION>", "<REGION_PROPOSAL>", "<CAPTION_TO_PHRASE_GROUNDING>", "<REFERRING_EXPRESSION_SEGMENTATION>", "<REGION_TO_SEGMENTATION>", "<OPEN_VOCABULARY_DETECTION>", "<REGION_TO_CATEGORY>", "<REGION_TO_DESCRIPTION>", "<REGION_TO_OCR>"] |  |
| `input` | não | object | additionalProperties=true |  |
| `status` | sim | string | enum=["pending", "running", "succeeded", "failed", "skipped", "not_applicable"] |  |
| `reason_code` | não | string / null |  |  |
| `text` | não | string | default="" |  |
| `output` | não | object / string | default="" |  |
| `regions` | não | array de [ImageRegion](#model-imageregion) |  |  |
| `lines` | não | array de [OcrLine](#model-ocrline) |  |  |
| `duration_ms` | não | integer | default=0 |  |
| `truncated` | não | boolean | default=false |  |
| `generation_metadata` | não | object | additionalProperties=true |  |
| `attempts` | não | integer | default=0 |  |
| `kind` | não | string | default="florence"; const="florence" |  |

Esquema JSON completo:

```json
{
  "properties": {
    "step_id": {
      "type": "string",
      "title": "Step Id"
    },
    "task": {
      "type": "string",
      "enum": [
        "<CAPTION>",
        "<DETAILED_CAPTION>",
        "<MORE_DETAILED_CAPTION>",
        "<OCR>",
        "<OCR_WITH_REGION>",
        "<OD>",
        "<DENSE_REGION_CAPTION>",
        "<REGION_PROPOSAL>",
        "<CAPTION_TO_PHRASE_GROUNDING>",
        "<REFERRING_EXPRESSION_SEGMENTATION>",
        "<REGION_TO_SEGMENTATION>",
        "<OPEN_VOCABULARY_DETECTION>",
        "<REGION_TO_CATEGORY>",
        "<REGION_TO_DESCRIPTION>",
        "<REGION_TO_OCR>"
      ],
      "title": "Task"
    },
    "input": {
      "additionalProperties": true,
      "type": "object",
      "title": "Input"
    },
    "status": {
      "type": "string",
      "enum": [
        "pending",
        "running",
        "succeeded",
        "failed",
        "skipped",
        "not_applicable"
      ],
      "title": "Status"
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Reason Code"
    },
    "text": {
      "type": "string",
      "title": "Text",
      "default": ""
    },
    "output": {
      "anyOf": [
        {
          "additionalProperties": true,
          "type": "object"
        },
        {
          "type": "string"
        }
      ],
      "title": "Output",
      "default": ""
    },
    "regions": {
      "items": {
        "$ref": "#/components/schemas/ImageRegion"
      },
      "type": "array",
      "title": "Regions"
    },
    "lines": {
      "items": {
        "$ref": "#/components/schemas/OcrLine"
      },
      "type": "array",
      "title": "Lines"
    },
    "duration_ms": {
      "type": "integer",
      "title": "Duration Ms",
      "default": 0
    },
    "truncated": {
      "type": "boolean",
      "title": "Truncated",
      "default": false
    },
    "generation_metadata": {
      "additionalProperties": true,
      "type": "object",
      "title": "Generation Metadata"
    },
    "attempts": {
      "type": "integer",
      "title": "Attempts",
      "default": 0
    },
    "kind": {
      "type": "string",
      "const": "florence",
      "title": "Kind",
      "default": "florence"
    }
  },
  "type": "object",
  "required": [
    "step_id",
    "task",
    "status"
  ],
  "title": "FlorenceV2StepResult"
}
```

<a id="model-folderref"></a>

### FolderRef

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string |  |  |
| `name` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "title": "Id"
    },
    "name": {
      "type": "string",
      "title": "Name"
    }
  },
  "type": "object",
  "required": [
    "id",
    "name"
  ],
  "title": "FolderRef"
}
```

<a id="model-fullfaceoptions"></a>

### FullFaceOptions

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `mode` | não | string | default="expressions"; const="expressions" |  |
| `max_faces` | não | integer | default=5; minimum=1.0; maximum=5.0 |  |
| `min_detection_confidence` | não | number | default=0.5; minimum=0.0; maximum=1.0 |  |
| `min_suppression_threshold` | não | number | default=0.3; minimum=0.0; maximum=1.0 |  |
| `min_face_presence_confidence` | não | number | default=0.5; minimum=0.0; maximum=1.0 |  |
| `min_expression_score` | não | number | default=0.5; minimum=0.0; maximum=1.0 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "mode": {
      "type": "string",
      "const": "expressions",
      "title": "Mode",
      "default": "expressions"
    },
    "max_faces": {
      "type": "integer",
      "maximum": 5.0,
      "minimum": 1.0,
      "title": "Max Faces",
      "default": 5
    },
    "min_detection_confidence": {
      "type": "number",
      "maximum": 1.0,
      "minimum": 0.0,
      "title": "Min Detection Confidence",
      "default": 0.5
    },
    "min_suppression_threshold": {
      "type": "number",
      "maximum": 1.0,
      "minimum": 0.0,
      "title": "Min Suppression Threshold",
      "default": 0.3
    },
    "min_face_presence_confidence": {
      "type": "number",
      "maximum": 1.0,
      "minimum": 0.0,
      "title": "Min Face Presence Confidence",
      "default": 0.5
    },
    "min_expression_score": {
      "type": "number",
      "maximum": 1.0,
      "minimum": 0.0,
      "title": "Min Expression Score",
      "default": 0.5
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "FullFaceOptions"
}
```

<a id="model-gpusupdate"></a>

### GpusUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `gpus` | sim | array de [LocalGpu](#model-localgpu) |  |  |
| `version` | não | integer / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "gpus": {
      "items": {
        "$ref": "#/components/schemas/LocalGpu"
      },
      "type": "array",
      "title": "Gpus"
    },
    "version": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Version"
    }
  },
  "type": "object",
  "required": [
    "gpus"
  ],
  "title": "GpusUpdate"
}
```

<a id="model-grantcreate"></a>

### GrantCreate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `user_id` | sim | string |  |  |
| `role` | sim | string |  |  |
| `policy_revision_id` | sim | string |  |  |
| `permissions` | não | array de string / null |  |  |
| `expires_at` | sim | string (date-time) |  |  |
| `delegation` | não | [Delegation](#model-delegation) / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "user_id": {
      "type": "string",
      "title": "User Id"
    },
    "role": {
      "type": "string",
      "title": "Role"
    },
    "policy_revision_id": {
      "type": "string",
      "title": "Policy Revision Id"
    },
    "permissions": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array",
          "maxItems": 100
        },
        {
          "type": "null"
        }
      ],
      "title": "Permissions"
    },
    "expires_at": {
      "type": "string",
      "format": "date-time",
      "title": "Expires At"
    },
    "delegation": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/Delegation"
        },
        {
          "type": "null"
        }
      ]
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "user_id",
    "role",
    "policy_revision_id",
    "expires_at"
  ],
  "title": "GrantCreate"
}
```

<a id="model-httpvalidationerror"></a>

### HTTPValidationError

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `detail` | não | array de [ValidationError](#model-validationerror) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "detail": {
      "items": {
        "$ref": "#/components/schemas/ValidationError"
      },
      "type": "array",
      "title": "Detail"
    }
  },
  "type": "object",
  "title": "HTTPValidationError"
}
```

<a id="model-healthcheckresponse"></a>

### HealthCheckResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `status` | sim | string | enum=["healthy", "degraded", "unhealthy"] |  |
| `version` | não | string | default="1.0.0" |  |
| `redis` | sim | boolean |  |  |
| `workers` | sim | object | additionalProperties=true |  |
| `timestamp` | sim | string (date-time) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "status": {
      "type": "string",
      "enum": [
        "healthy",
        "degraded",
        "unhealthy"
      ],
      "title": "Status"
    },
    "version": {
      "type": "string",
      "title": "Version",
      "default": "1.0.0"
    },
    "redis": {
      "type": "boolean",
      "title": "Redis"
    },
    "workers": {
      "additionalProperties": true,
      "type": "object",
      "title": "Workers"
    },
    "timestamp": {
      "type": "string",
      "format": "date-time",
      "title": "Timestamp"
    }
  },
  "type": "object",
  "required": [
    "status",
    "redis",
    "workers",
    "timestamp"
  ],
  "title": "HealthCheckResponse"
}
```

<a id="model-hostevent"></a>

### HostEvent

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `generation` | sim | integer |  |  |
| `stage` | sim | string |  |  |
| `message` | sim | string | maxLength=8192 |  |
| `effect` | não | boolean | default=false |  |

Esquema JSON completo:

```json
{
  "properties": {
    "generation": {
      "type": "integer",
      "title": "Generation"
    },
    "stage": {
      "type": "string",
      "title": "Stage"
    },
    "message": {
      "type": "string",
      "maxLength": 8192,
      "title": "Message"
    },
    "effect": {
      "type": "boolean",
      "title": "Effect",
      "default": false
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "generation",
    "stage",
    "message"
  ],
  "title": "HostEvent"
}
```

<a id="model-hostheartbeat"></a>

### HostHeartbeat

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `inventory` | sim | object | additionalProperties=true |  |

Esquema JSON completo:

```json
{
  "properties": {
    "inventory": {
      "additionalProperties": true,
      "type": "object",
      "title": "Inventory"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "inventory"
  ],
  "title": "HostHeartbeat"
}
```

<a id="model-hostresult"></a>

### HostResult

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `generation` | sim | integer |  |  |
| `ok` | sim | boolean |  |  |
| `observed` | não | object | additionalProperties=true |  |
| `code` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "generation": {
      "type": "integer",
      "title": "Generation"
    },
    "ok": {
      "type": "boolean",
      "title": "Ok"
    },
    "observed": {
      "additionalProperties": true,
      "type": "object",
      "title": "Observed"
    },
    "code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Code"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "generation",
    "ok"
  ],
  "title": "HostResult"
}
```

<a id="model-imageanalyzeoptions"></a>

### ImageAnalyzeOptions

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `task` | não | string | default="<MORE_DETAILED_CAPTION>"; enum=["<CAPTION>", "<DETAILED_CAPTION>", "<MORE_DETAILED_CAPTION>", "<OCR>", "<OCR_WITH_REGION>", "<OD>", "<DENSE_REGION_CAPTION>", "<REGION_PROPOSAL>", "<CAPTION_TO_PHRASE_GROUNDING>", "<REFERRING_EXPRESSION_SEGMENTATION>", "<REGION_TO_SEGMENTATION>", "<OPEN_VOCABULARY_DETECTION>", "<REGION_TO_CATEGORY>", "<REGION_TO_DESCRIPTION>", "<REGION_TO_OCR>"] |  |
| `text_input` | não | string / null | default=null | Frase/descrição/objetos nas tarefas que recebem texto. |
| `region` | não | array de number / null | default=null | Região normalizada [x_min,y_min,x_max,y_max], valores entre 0 e 1. |
| `generation` | não | [VisionGenerationOptions](#model-visiongenerationoptions) |  |  |

Esquema JSON completo:

```json
{
  "additionalProperties": false,
  "properties": {
    "task": {
      "default": "<MORE_DETAILED_CAPTION>",
      "enum": [
        "<CAPTION>",
        "<DETAILED_CAPTION>",
        "<MORE_DETAILED_CAPTION>",
        "<OCR>",
        "<OCR_WITH_REGION>",
        "<OD>",
        "<DENSE_REGION_CAPTION>",
        "<REGION_PROPOSAL>",
        "<CAPTION_TO_PHRASE_GROUNDING>",
        "<REFERRING_EXPRESSION_SEGMENTATION>",
        "<REGION_TO_SEGMENTATION>",
        "<OPEN_VOCABULARY_DETECTION>",
        "<REGION_TO_CATEGORY>",
        "<REGION_TO_DESCRIPTION>",
        "<REGION_TO_OCR>"
      ],
      "title": "Task",
      "type": "string",
      "x-task-catalog": [
        {
          "input": "none",
          "label": "Descrição breve",
          "output": "text",
          "task": "<CAPTION>"
        },
        {
          "input": "none",
          "label": "Descrição detalhada",
          "output": "text",
          "task": "<DETAILED_CAPTION>"
        },
        {
          "input": "none",
          "label": "Descrição muito detalhada",
          "output": "text",
          "task": "<MORE_DETAILED_CAPTION>"
        },
        {
          "input": "none",
          "label": "Extrair texto",
          "output": "text",
          "task": "<OCR>"
        },
        {
          "input": "none",
          "label": "Extrair texto com regiões",
          "output": "ocr",
          "task": "<OCR_WITH_REGION>"
        },
        {
          "input": "none",
          "label": "Detectar objetos",
          "output": "boxes",
          "task": "<OD>"
        },
        {
          "input": "none",
          "label": "Descrever regiões",
          "output": "boxes",
          "task": "<DENSE_REGION_CAPTION>"
        },
        {
          "input": "none",
          "label": "Propor regiões",
          "output": "boxes",
          "task": "<REGION_PROPOSAL>"
        },
        {
          "input": "text",
          "label": "Localizar frases na imagem",
          "output": "boxes",
          "task": "<CAPTION_TO_PHRASE_GROUNDING>"
        },
        {
          "input": "text",
          "label": "Segmentar por descrição",
          "output": "polygons",
          "task": "<REFERRING_EXPRESSION_SEGMENTATION>"
        },
        {
          "input": "region",
          "label": "Segmentar uma região",
          "output": "polygons",
          "task": "<REGION_TO_SEGMENTATION>"
        },
        {
          "input": "text",
          "label": "Detectar objetos por texto",
          "output": "mixed",
          "task": "<OPEN_VOCABULARY_DETECTION>"
        },
        {
          "input": "region",
          "label": "Classificar uma região",
          "output": "text",
          "task": "<REGION_TO_CATEGORY>"
        },
        {
          "input": "region",
          "label": "Descrever uma região",
          "output": "text",
          "task": "<REGION_TO_DESCRIPTION>"
        },
        {
          "input": "region",
          "label": "Extrair texto de uma região",
          "output": "text",
          "task": "<REGION_TO_OCR>"
        }
      ]
    },
    "text_input": {
      "anyOf": [
        {
          "maxLength": 2000,
          "minLength": 1,
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "description": "Frase/descrição/objetos nas tarefas que recebem texto.",
      "title": "Text Input"
    },
    "region": {
      "anyOf": [
        {
          "items": {
            "type": "number"
          },
          "maxItems": 4,
          "minItems": 4,
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "description": "Região normalizada [x_min,y_min,x_max,y_max], valores entre 0 e 1.",
      "title": "Region"
    },
    "generation": {
      "$ref": "#/components/schemas/VisionGenerationOptions"
    }
  },
  "title": "ImageAnalyzeOptions",
  "type": "object"
}
```

<a id="model-imageanalyzerequest"></a>

### ImageAnalyzeRequest

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `task` | não | string | default="<MORE_DETAILED_CAPTION>"; enum=["<CAPTION>", "<DETAILED_CAPTION>", "<MORE_DETAILED_CAPTION>", "<OCR>", "<OCR_WITH_REGION>", "<OD>", "<DENSE_REGION_CAPTION>", "<REGION_PROPOSAL>", "<CAPTION_TO_PHRASE_GROUNDING>", "<REFERRING_EXPRESSION_SEGMENTATION>", "<REGION_TO_SEGMENTATION>", "<OPEN_VOCABULARY_DETECTION>", "<REGION_TO_CATEGORY>", "<REGION_TO_DESCRIPTION>", "<REGION_TO_OCR>"] |  |
| `text_input` | não | string / null |  | Frase/descrição/objetos nas tarefas que recebem texto. |
| `region` | não | array de number / null |  | Região normalizada [x_min,y_min,x_max,y_max], valores entre 0 e 1. |
| `generation` | não | [VisionGenerationOptions](#model-visiongenerationoptions) |  |  |
| `image_base64` | sim | string |  | Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF. |
| `tags` | não | array de string / null |  | Tags do job (ex.: ["cliente-x", "nf"]). Viram minúsculas; até 20 de até 50 caracteres. |
| `filename` | não | string / null |  | Nome de identificação opcional. |
| `project` | não | string / null |  | Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a `project`). |
| `folder` | não | string / null |  | Nome da pasta no projeto (opcional, get-or-add, sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. mode=single com wait=true: a resposta ainda ecoa `image_base64` no topo (vem dos bytes desta requisição, não de uma cópia guardada). mode=full: a resposta (wait=true) e o relatório trazem `image.image_base64` null, e `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. |
| `wait` | não | boolean | default=false | false cria um job e retorna 202; true espera pelo resultado (sujeito ao timeout de visão). |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |
| `mode` | não | string | default="single"; const="single" |  |

Esquema JSON completo:

```json
{
  "properties": {
    "task": {
      "type": "string",
      "enum": [
        "<CAPTION>",
        "<DETAILED_CAPTION>",
        "<MORE_DETAILED_CAPTION>",
        "<OCR>",
        "<OCR_WITH_REGION>",
        "<OD>",
        "<DENSE_REGION_CAPTION>",
        "<REGION_PROPOSAL>",
        "<CAPTION_TO_PHRASE_GROUNDING>",
        "<REFERRING_EXPRESSION_SEGMENTATION>",
        "<REGION_TO_SEGMENTATION>",
        "<OPEN_VOCABULARY_DETECTION>",
        "<REGION_TO_CATEGORY>",
        "<REGION_TO_DESCRIPTION>",
        "<REGION_TO_OCR>"
      ],
      "title": "Task",
      "default": "<MORE_DETAILED_CAPTION>",
      "x-task-catalog": [
        {
          "input": "none",
          "label": "Descrição breve",
          "output": "text",
          "task": "<CAPTION>"
        },
        {
          "input": "none",
          "label": "Descrição detalhada",
          "output": "text",
          "task": "<DETAILED_CAPTION>"
        },
        {
          "input": "none",
          "label": "Descrição muito detalhada",
          "output": "text",
          "task": "<MORE_DETAILED_CAPTION>"
        },
        {
          "input": "none",
          "label": "Extrair texto",
          "output": "text",
          "task": "<OCR>"
        },
        {
          "input": "none",
          "label": "Extrair texto com regiões",
          "output": "ocr",
          "task": "<OCR_WITH_REGION>"
        },
        {
          "input": "none",
          "label": "Detectar objetos",
          "output": "boxes",
          "task": "<OD>"
        },
        {
          "input": "none",
          "label": "Descrever regiões",
          "output": "boxes",
          "task": "<DENSE_REGION_CAPTION>"
        },
        {
          "input": "none",
          "label": "Propor regiões",
          "output": "boxes",
          "task": "<REGION_PROPOSAL>"
        },
        {
          "input": "text",
          "label": "Localizar frases na imagem",
          "output": "boxes",
          "task": "<CAPTION_TO_PHRASE_GROUNDING>"
        },
        {
          "input": "text",
          "label": "Segmentar por descrição",
          "output": "polygons",
          "task": "<REFERRING_EXPRESSION_SEGMENTATION>"
        },
        {
          "input": "region",
          "label": "Segmentar uma região",
          "output": "polygons",
          "task": "<REGION_TO_SEGMENTATION>"
        },
        {
          "input": "text",
          "label": "Detectar objetos por texto",
          "output": "mixed",
          "task": "<OPEN_VOCABULARY_DETECTION>"
        },
        {
          "input": "region",
          "label": "Classificar uma região",
          "output": "text",
          "task": "<REGION_TO_CATEGORY>"
        },
        {
          "input": "region",
          "label": "Descrever uma região",
          "output": "text",
          "task": "<REGION_TO_DESCRIPTION>"
        },
        {
          "input": "region",
          "label": "Extrair texto de uma região",
          "output": "text",
          "task": "<REGION_TO_OCR>"
        }
      ]
    },
    "text_input": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 2000,
          "minLength": 1
        },
        {
          "type": "null"
        }
      ],
      "title": "Text Input",
      "description": "Frase/descrição/objetos nas tarefas que recebem texto."
    },
    "region": {
      "anyOf": [
        {
          "items": {
            "type": "number"
          },
          "type": "array",
          "maxItems": 4,
          "minItems": 4
        },
        {
          "type": "null"
        }
      ],
      "title": "Region",
      "description": "Região normalizada [x_min,y_min,x_max,y_max], valores entre 0 e 1."
    },
    "generation": {
      "$ref": "#/components/schemas/VisionGenerationOptions"
    },
    "image_base64": {
      "type": "string",
      "title": "Image Base64",
      "description": "Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF."
    },
    "tags": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags",
      "description": "Tags do job (ex.: [\"cliente-x\", \"nf\"]). Viram minúsculas; até 20 de até 50 caracteres."
    },
    "filename": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Filename",
      "description": "Nome de identificação opcional."
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "ID de um projeto existente (alternativa a `project`)."
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder",
      "description": "Nome da pasta no projeto (opcional, get-or-add, sem '/')."
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id",
      "description": "ID de uma pasta existente do projeto."
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. mode=single com wait=true: a resposta ainda ecoa `image_base64` no topo (vem dos bytes desta requisição, não de uma cópia guardada). mode=full: a resposta (wait=true) e o relatório trazem `image.image_base64` null, e `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada.",
      "default": false
    },
    "output_format": {
      "type": "string",
      "enum": [
        "json",
        "markdown"
      ],
      "title": "Output Format",
      "description": "Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura.",
      "default": "json"
    },
    "wait": {
      "type": "boolean",
      "title": "Wait",
      "description": "false cria um job e retorna 202; true espera pelo resultado (sujeito ao timeout de visão).",
      "default": false
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md"
    },
    "mode": {
      "type": "string",
      "const": "single",
      "title": "Mode",
      "default": "single"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "image_base64"
  ],
  "title": "ImageAnalyzeRequest"
}
```

<a id="model-imageanalyzeresponse"></a>

### ImageAnalyzeResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string |  |  |
| `status` | sim | string | const="completed" |  |
| `image_base64` | sim | string |  |  |
| `image_mime_type` | sim | string |  |  |
| `image_bytes` | sim | integer |  |  |
| `image_sha256` | sim | string |  |  |
| `width` | sim | integer |  |  |
| `height` | sim | integer |  |  |
| `model` | sim | [VisionModelInfo](#model-visionmodelinfo) |  |  |
| `duration_ms` | sim | integer |  |  |
| `project` | não | [UploadProjectInfo](#model-uploadprojectinfo) / null |  |  |
| `folder` | não | [UploadFolderInfo](#model-uploadfolderinfo) / null |  |  |
| `service_tier_requested` | não | string / null |  | O `service_tier` pedido (`auto` quando não foi enviado). Ausente nas rotas que não aceitam o parâmetro. |
| `service_tier` | não | string / null |  | O nível de serviço aplicado ao job (`standard`, `priority` ou `flex`). Enquanto os níveis estão desligados no servidor, sempre `standard`. |
| `task` | sim | string | enum=["<CAPTION>", "<DETAILED_CAPTION>", "<MORE_DETAILED_CAPTION>", "<OCR>", "<OCR_WITH_REGION>", "<OD>", "<DENSE_REGION_CAPTION>", "<REGION_PROPOSAL>", "<CAPTION_TO_PHRASE_GROUNDING>", "<REFERRING_EXPRESSION_SEGMENTATION>", "<REGION_TO_SEGMENTATION>", "<OPEN_VOCABULARY_DETECTION>", "<REGION_TO_CATEGORY>", "<REGION_TO_DESCRIPTION>", "<REGION_TO_OCR>"] |  |
| `text` | sim | string |  |  |
| `output` | sim | object / string |  |  |
| `regions` | sim | array de [ImageRegion](#model-imageregion) |  |  |
| `request` | sim | [ImageAnalyzeOptions](#model-imageanalyzeoptions) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "title": "Job Id"
    },
    "status": {
      "type": "string",
      "const": "completed",
      "title": "Status"
    },
    "image_base64": {
      "type": "string",
      "title": "Image Base64"
    },
    "image_mime_type": {
      "type": "string",
      "title": "Image Mime Type"
    },
    "image_bytes": {
      "type": "integer",
      "title": "Image Bytes"
    },
    "image_sha256": {
      "type": "string",
      "title": "Image Sha256"
    },
    "width": {
      "type": "integer",
      "title": "Width"
    },
    "height": {
      "type": "integer",
      "title": "Height"
    },
    "model": {
      "$ref": "#/components/schemas/VisionModelInfo"
    },
    "duration_ms": {
      "type": "integer",
      "title": "Duration Ms"
    },
    "project": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/UploadProjectInfo"
        },
        {
          "type": "null"
        }
      ]
    },
    "folder": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/UploadFolderInfo"
        },
        {
          "type": "null"
        }
      ]
    },
    "service_tier_requested": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier Requested",
      "description": "O `service_tier` pedido (`auto` quando não foi enviado). Ausente nas rotas que não aceitam o parâmetro."
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "O nível de serviço aplicado ao job (`standard`, `priority` ou `flex`). Enquanto os níveis estão desligados no servidor, sempre `standard`."
    },
    "task": {
      "type": "string",
      "enum": [
        "<CAPTION>",
        "<DETAILED_CAPTION>",
        "<MORE_DETAILED_CAPTION>",
        "<OCR>",
        "<OCR_WITH_REGION>",
        "<OD>",
        "<DENSE_REGION_CAPTION>",
        "<REGION_PROPOSAL>",
        "<CAPTION_TO_PHRASE_GROUNDING>",
        "<REFERRING_EXPRESSION_SEGMENTATION>",
        "<REGION_TO_SEGMENTATION>",
        "<OPEN_VOCABULARY_DETECTION>",
        "<REGION_TO_CATEGORY>",
        "<REGION_TO_DESCRIPTION>",
        "<REGION_TO_OCR>"
      ],
      "title": "Task"
    },
    "text": {
      "type": "string",
      "title": "Text"
    },
    "output": {
      "anyOf": [
        {
          "additionalProperties": true,
          "type": "object"
        },
        {
          "type": "string"
        }
      ],
      "title": "Output"
    },
    "regions": {
      "items": {
        "$ref": "#/components/schemas/ImageRegion"
      },
      "type": "array",
      "title": "Regions"
    },
    "request": {
      "$ref": "#/components/schemas/ImageAnalyzeOptions"
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "status",
    "image_base64",
    "image_mime_type",
    "image_bytes",
    "image_sha256",
    "width",
    "height",
    "model",
    "duration_ms",
    "task",
    "text",
    "output",
    "regions",
    "request"
  ],
  "title": "ImageAnalyzeResponse"
}
```

<a id="model-imagedescriberequest"></a>

### ImageDescribeRequest

Corpo JSON de `POST /images/describe`.

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `image_base64` | sim | string |  | Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF. |
| `tags` | não | array de string / null |  | Tags do job (ex.: ["cliente-x", "nf"]). Viram minúsculas; até 20 de até 50 caracteres. |
| `filename` | não | string / null |  | Nome de identificação opcional (usado no job e no storage). |
| `project` | não | string / null |  | Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a `project`). |
| `folder` | não | string / null |  | Nome da pasta no projeto (opcional, get-or-add, sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta síncrona ainda ecoa `image_base64` no topo: vem dos bytes desta requisição, não de uma cópia guardada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. |
| `wait` | não | boolean | default=true | true (padrão) espera pelo resultado e responde 200, ou 504 com `job_id` quando passa de VISION_REQUEST_TIMEOUT_SECONDS. false cria o job e responde 202 com `job_id` na hora; o resultado sai em GET /jobs/{job_id} e GET /jobs/{job_id}/result. |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |
| `task` | não | string | default="<MORE_DETAILED_CAPTION>"; enum=["<MORE_DETAILED_CAPTION>", "<DETAILED_CAPTION>", "<CAPTION>"] | Prompt de caption do Florence-2. |

Esquema JSON completo:

```json
{
  "properties": {
    "image_base64": {
      "type": "string",
      "title": "Image Base64",
      "description": "Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF."
    },
    "tags": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags",
      "description": "Tags do job (ex.: [\"cliente-x\", \"nf\"]). Viram minúsculas; até 20 de até 50 caracteres."
    },
    "filename": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Filename",
      "description": "Nome de identificação opcional (usado no job e no storage)."
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "ID de um projeto existente (alternativa a `project`)."
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder",
      "description": "Nome da pasta no projeto (opcional, get-or-add, sem '/')."
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id",
      "description": "ID de uma pasta existente do projeto."
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta síncrona ainda ecoa `image_base64` no topo: vem dos bytes desta requisição, não de uma cópia guardada.",
      "default": false
    },
    "output_format": {
      "type": "string",
      "enum": [
        "json",
        "markdown"
      ],
      "title": "Output Format",
      "description": "Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura.",
      "default": "json"
    },
    "wait": {
      "type": "boolean",
      "title": "Wait",
      "description": "true (padrão) espera pelo resultado e responde 200, ou 504 com `job_id` quando passa de VISION_REQUEST_TIMEOUT_SECONDS. false cria o job e responde 202 com `job_id` na hora; o resultado sai em GET /jobs/{job_id} e GET /jobs/{job_id}/result.",
      "default": true
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md"
    },
    "task": {
      "type": "string",
      "enum": [
        "<MORE_DETAILED_CAPTION>",
        "<DETAILED_CAPTION>",
        "<CAPTION>"
      ],
      "title": "Task",
      "description": "Prompt de caption do Florence-2.",
      "default": "<MORE_DETAILED_CAPTION>"
    }
  },
  "type": "object",
  "required": [
    "image_base64"
  ],
  "title": "ImageDescribeRequest",
  "description": "Corpo JSON de `POST /images/describe`."
}
```

<a id="model-imagedescriberesponse"></a>

### ImageDescribeResponse

Resposta de `POST /images/describe` e `/images/describe/upload`.

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string |  |  |
| `status` | sim | string | const="completed" |  |
| `image_base64` | sim | string |  |  |
| `image_mime_type` | sim | string |  |  |
| `image_bytes` | sim | integer |  |  |
| `image_sha256` | sim | string |  |  |
| `width` | sim | integer |  |  |
| `height` | sim | integer |  |  |
| `model` | sim | [VisionModelInfo](#model-visionmodelinfo) |  |  |
| `duration_ms` | sim | integer |  |  |
| `project` | não | [UploadProjectInfo](#model-uploadprojectinfo) / null |  |  |
| `folder` | não | [UploadFolderInfo](#model-uploadfolderinfo) / null |  |  |
| `service_tier_requested` | não | string / null |  | O `service_tier` pedido (`auto` quando não foi enviado). Ausente nas rotas que não aceitam o parâmetro. |
| `service_tier` | não | string / null |  | O nível de serviço aplicado ao job (`standard`, `priority` ou `flex`). Enquanto os níveis estão desligados no servidor, sempre `standard`. |
| `description` | sim | string |  |  |
| `task` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "title": "Job Id"
    },
    "status": {
      "type": "string",
      "const": "completed",
      "title": "Status"
    },
    "image_base64": {
      "type": "string",
      "title": "Image Base64"
    },
    "image_mime_type": {
      "type": "string",
      "title": "Image Mime Type"
    },
    "image_bytes": {
      "type": "integer",
      "title": "Image Bytes"
    },
    "image_sha256": {
      "type": "string",
      "title": "Image Sha256"
    },
    "width": {
      "type": "integer",
      "title": "Width"
    },
    "height": {
      "type": "integer",
      "title": "Height"
    },
    "model": {
      "$ref": "#/components/schemas/VisionModelInfo"
    },
    "duration_ms": {
      "type": "integer",
      "title": "Duration Ms"
    },
    "project": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/UploadProjectInfo"
        },
        {
          "type": "null"
        }
      ]
    },
    "folder": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/UploadFolderInfo"
        },
        {
          "type": "null"
        }
      ]
    },
    "service_tier_requested": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier Requested",
      "description": "O `service_tier` pedido (`auto` quando não foi enviado). Ausente nas rotas que não aceitam o parâmetro."
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "O nível de serviço aplicado ao job (`standard`, `priority` ou `flex`). Enquanto os níveis estão desligados no servidor, sempre `standard`."
    },
    "description": {
      "type": "string",
      "title": "Description"
    },
    "task": {
      "type": "string",
      "title": "Task"
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "status",
    "image_base64",
    "image_mime_type",
    "image_bytes",
    "image_sha256",
    "width",
    "height",
    "model",
    "duration_ms",
    "description",
    "task"
  ],
  "title": "ImageDescribeResponse",
  "description": "Resposta de `POST /images/describe` e `/images/describe/upload`."
}
```

<a id="model-imagefullanalysisresult"></a>

### ImageFullAnalysisResult

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `operation` | sim | string | const="full_analysis" |  |
| `schema_version` | não | string | default="image-full-result-v1"; const="image-full-result-v1" |  |
| `profile` | não | string | default="image-full-v1"; const="image-full-v1" |  |
| `analysis_status` | sim | string | enum=["completed", "partial", "failed", "cancelled"] |  |
| `task` | não | string | default="full" |  |
| `task_label` | não | string | default="Full Analysis" |  |
| `image_base64` | não | string / null |  |  |
| `image_mime_type` | não | string | default="image/png" |  |
| `width` | sim | integer |  |  |
| `height` | sim | integer |  |  |
| `model` | sim | [VisionModelInfo](#model-visionmodelinfo) |  |  |
| `duration_ms` | sim | integer |  |  |
| `description` | não | string | default="" |  |
| `text` | não | string | default="" |  |
| `lines` | não | array de [OcrLine](#model-ocrline) |  |  |
| `regions` | não | array de [ImageRegion](#model-imageregion) |  |  |
| `request` | não | object / null |  |  |
| `coverage` | sim | object | additionalProperties=true |  |
| `resolved_inputs` | não | object | additionalProperties=true |  |
| `results` | sim | array de [ImageFullStepResult](#model-imagefullstepresult) |  |  |
| `calls_started` | não | integer | default=0 |  |
| `reason_code` | não | string / null |  |  |
| `source_sha256` | não | string | default="" |  |
| `frame_policy` | não | string | default="first_frame" |  |

Esquema JSON completo:

```json
{
  "properties": {
    "operation": {
      "type": "string",
      "const": "full_analysis",
      "title": "Operation"
    },
    "schema_version": {
      "type": "string",
      "const": "image-full-result-v1",
      "title": "Schema Version",
      "default": "image-full-result-v1"
    },
    "profile": {
      "type": "string",
      "const": "image-full-v1",
      "title": "Profile",
      "default": "image-full-v1"
    },
    "analysis_status": {
      "type": "string",
      "enum": [
        "completed",
        "partial",
        "failed",
        "cancelled"
      ],
      "title": "Analysis Status"
    },
    "task": {
      "type": "string",
      "title": "Task",
      "default": "full"
    },
    "task_label": {
      "type": "string",
      "title": "Task Label",
      "default": "Full Analysis"
    },
    "image_base64": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Image Base64"
    },
    "image_mime_type": {
      "type": "string",
      "title": "Image Mime Type",
      "default": "image/png"
    },
    "width": {
      "type": "integer",
      "title": "Width"
    },
    "height": {
      "type": "integer",
      "title": "Height"
    },
    "model": {
      "$ref": "#/components/schemas/VisionModelInfo"
    },
    "duration_ms": {
      "type": "integer",
      "title": "Duration Ms"
    },
    "description": {
      "type": "string",
      "title": "Description",
      "default": ""
    },
    "text": {
      "type": "string",
      "title": "Text",
      "default": ""
    },
    "lines": {
      "items": {
        "$ref": "#/components/schemas/OcrLine"
      },
      "type": "array",
      "title": "Lines"
    },
    "regions": {
      "items": {
        "$ref": "#/components/schemas/ImageRegion"
      },
      "type": "array",
      "title": "Regions"
    },
    "request": {
      "anyOf": [
        {
          "additionalProperties": true,
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Request"
    },
    "coverage": {
      "additionalProperties": true,
      "type": "object",
      "title": "Coverage"
    },
    "resolved_inputs": {
      "additionalProperties": true,
      "type": "object",
      "title": "Resolved Inputs"
    },
    "results": {
      "items": {
        "$ref": "#/components/schemas/ImageFullStepResult"
      },
      "type": "array",
      "title": "Results"
    },
    "calls_started": {
      "type": "integer",
      "title": "Calls Started",
      "default": 0
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Reason Code"
    },
    "source_sha256": {
      "type": "string",
      "title": "Source Sha256",
      "default": ""
    },
    "frame_policy": {
      "type": "string",
      "title": "Frame Policy",
      "default": "first_frame"
    }
  },
  "type": "object",
  "required": [
    "operation",
    "analysis_status",
    "width",
    "height",
    "model",
    "duration_ms",
    "coverage",
    "results"
  ],
  "title": "ImageFullAnalysisResult"
}
```

<a id="model-imagefullanalyzerequest"></a>

### ImageFullAnalyzeRequest

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `image_base64` | sim | string |  | Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF. |
| `tags` | não | array de string / null |  | Tags do job (ex.: ["cliente-x", "nf"]). Viram minúsculas; até 20 de até 50 caracteres. |
| `filename` | não | string / null |  | Nome de identificação opcional. |
| `project` | não | string / null |  | Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a `project`). |
| `folder` | não | string / null |  | Nome da pasta no projeto (opcional, get-or-add, sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. mode=single com wait=true: a resposta ainda ecoa `image_base64` no topo (vem dos bytes desta requisição, não de uma cópia guardada). mode=full: a resposta (wait=true) e o relatório trazem `image.image_base64` null, e `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. Não faz parte da Idempotency-Key: repetir a chave com outro `output_format` devolve o mesmo job, apenas renderizado no formato pedido (o padrão gravado no job é o da primeira tentativa). |
| `wait` | não | boolean | default=false |  |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |
| `mode` | sim | string | const="full" |  |
| `full_options` | não | [ImageFullOptions](#model-imagefulloptions) |  |  |
| `datalake` | não | [Destination](#model-destination) / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "image_base64": {
      "type": "string",
      "title": "Image Base64",
      "description": "Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF."
    },
    "tags": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags",
      "description": "Tags do job (ex.: [\"cliente-x\", \"nf\"]). Viram minúsculas; até 20 de até 50 caracteres."
    },
    "filename": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Filename",
      "description": "Nome de identificação opcional."
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "ID de um projeto existente (alternativa a `project`)."
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder",
      "description": "Nome da pasta no projeto (opcional, get-or-add, sem '/')."
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id",
      "description": "ID de uma pasta existente do projeto."
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. mode=single com wait=true: a resposta ainda ecoa `image_base64` no topo (vem dos bytes desta requisição, não de uma cópia guardada). mode=full: a resposta (wait=true) e o relatório trazem `image.image_base64` null, e `purge_source` não faz parte da Idempotency-Key: repetir a chave com outro purge_source devolve a tentativa existente, sem mudar nada.",
      "default": false
    },
    "output_format": {
      "type": "string",
      "enum": [
        "json",
        "markdown"
      ],
      "title": "Output Format",
      "description": "Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. Não faz parte da Idempotency-Key: repetir a chave com outro `output_format` devolve o mesmo job, apenas renderizado no formato pedido (o padrão gravado no job é o da primeira tentativa).",
      "default": "json"
    },
    "wait": {
      "type": "boolean",
      "title": "Wait",
      "default": false
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md"
    },
    "mode": {
      "type": "string",
      "const": "full",
      "title": "Mode"
    },
    "full_options": {
      "$ref": "#/components/schemas/ImageFullOptions"
    },
    "datalake": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/Destination"
        },
        {
          "type": "null"
        }
      ]
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "image_base64",
    "mode"
  ],
  "title": "ImageFullAnalyzeRequest"
}
```

<a id="model-imagefullanalyzeresponse"></a>

### ImageFullAnalyzeResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string |  |  |
| `status` | sim | string |  |  |
| `markdown` | sim | string |  |  |
| `image` | sim | [ImageFullAnalysisResult](#model-imagefullanalysisresult) / [ImageFullV2Result](#model-imagefullv2result) |  |  |
| `attempt` | não | integer / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "title": "Job Id"
    },
    "status": {
      "type": "string",
      "title": "Status"
    },
    "markdown": {
      "type": "string",
      "title": "Markdown"
    },
    "image": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/ImageFullAnalysisResult"
        },
        {
          "$ref": "#/components/schemas/ImageFullV2Result"
        }
      ],
      "title": "Image"
    },
    "attempt": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Attempt"
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "status",
    "markdown",
    "image"
  ],
  "title": "ImageFullAnalyzeResponse"
}
```

<a id="model-imagefulloptions"></a>

### ImageFullOptions

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `profile` | não | string | default="image-full-v1"; enum=["image-full-v1", "image-full-v2"] |  |
| `faces` | não | [FullFaceOptions](#model-fullfaceoptions) / null |  |  |
| `queries` | não | array de string / null |  |  |
| `regions` | não | array de array de number / null |  |  |
| `generation` | não | [VisionGenerationOptions](#model-visiongenerationoptions) |  |  |
| `deadline_seconds` | não | integer | default=900; minimum=1.0; maximum=900.0 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "profile": {
      "type": "string",
      "enum": [
        "image-full-v1",
        "image-full-v2"
      ],
      "title": "Profile",
      "default": "image-full-v1"
    },
    "faces": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/FullFaceOptions"
        },
        {
          "type": "null"
        }
      ]
    },
    "queries": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array",
          "maxItems": 3,
          "minItems": 1
        },
        {
          "type": "null"
        }
      ],
      "title": "Queries"
    },
    "regions": {
      "anyOf": [
        {
          "items": {
            "items": {
              "type": "number"
            },
            "type": "array"
          },
          "type": "array",
          "maxItems": 4,
          "minItems": 1
        },
        {
          "type": "null"
        }
      ],
      "title": "Regions"
    },
    "generation": {
      "$ref": "#/components/schemas/VisionGenerationOptions"
    },
    "deadline_seconds": {
      "type": "integer",
      "maximum": 900.0,
      "minimum": 1.0,
      "title": "Deadline Seconds",
      "default": 900
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "ImageFullOptions"
}
```

<a id="model-imagefullqueuedresponse"></a>

### ImageFullQueuedResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string (uuid) |  |  |
| `status` | sim | [JobStatus](#model-jobstatus) |  |  |
| `created_at` | sim | string (date-time) |  |  |
| `message` | sim | string |  |  |
| `project` | não | [UploadProjectInfo](#model-uploadprojectinfo) / null |  |  |
| `folder` | não | [UploadFolderInfo](#model-uploadfolderinfo) / null |  |  |
| `duplicate` | não | boolean | default=false |  |
| `source_available` | não | boolean / null |  |  |
| `service_tier_requested` | não | string / null |  | O `service_tier` pedido (`auto` quando não foi enviado). Ausente nas rotas que não aceitam o parâmetro. |
| `service_tier` | não | string / null |  | O nível de serviço aplicado ao job (`standard`, `priority` ou `flex`). Enquanto os níveis estão desligados no servidor, sempre `standard`. |
| `poll_url` | sim | string |  |  |
| `result_url` | sim | string |  |  |
| `attempt` | não | integer | default=1 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "format": "uuid",
      "title": "Job Id"
    },
    "status": {
      "$ref": "#/components/schemas/JobStatus"
    },
    "created_at": {
      "type": "string",
      "format": "date-time",
      "title": "Created At"
    },
    "message": {
      "type": "string",
      "title": "Message"
    },
    "project": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/UploadProjectInfo"
        },
        {
          "type": "null"
        }
      ]
    },
    "folder": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/UploadFolderInfo"
        },
        {
          "type": "null"
        }
      ]
    },
    "duplicate": {
      "type": "boolean",
      "title": "Duplicate",
      "default": false
    },
    "source_available": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "title": "Source Available"
    },
    "service_tier_requested": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier Requested",
      "description": "O `service_tier` pedido (`auto` quando não foi enviado). Ausente nas rotas que não aceitam o parâmetro."
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "O nível de serviço aplicado ao job (`standard`, `priority` ou `flex`). Enquanto os níveis estão desligados no servidor, sempre `standard`."
    },
    "poll_url": {
      "type": "string",
      "title": "Poll Url"
    },
    "result_url": {
      "type": "string",
      "title": "Result Url"
    },
    "attempt": {
      "type": "integer",
      "title": "Attempt",
      "default": 1
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "status",
    "created_at",
    "message",
    "poll_url",
    "result_url"
  ],
  "title": "ImageFullQueuedResponse"
}
```

<a id="model-imagefullstepresult"></a>

### ImageFullStepResult

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `step_id` | sim | string |  |  |
| `task` | sim | string | enum=["<CAPTION>", "<DETAILED_CAPTION>", "<MORE_DETAILED_CAPTION>", "<OCR>", "<OCR_WITH_REGION>", "<OD>", "<DENSE_REGION_CAPTION>", "<REGION_PROPOSAL>", "<CAPTION_TO_PHRASE_GROUNDING>", "<REFERRING_EXPRESSION_SEGMENTATION>", "<REGION_TO_SEGMENTATION>", "<OPEN_VOCABULARY_DETECTION>", "<REGION_TO_CATEGORY>", "<REGION_TO_DESCRIPTION>", "<REGION_TO_OCR>"] |  |
| `input` | não | object | additionalProperties=true |  |
| `status` | sim | string | enum=["pending", "running", "succeeded", "failed", "skipped", "not_applicable"] |  |
| `reason_code` | não | string / null |  |  |
| `text` | não | string | default="" |  |
| `output` | não | object / string | default="" |  |
| `regions` | não | array de [ImageRegion](#model-imageregion) |  |  |
| `lines` | não | array de [OcrLine](#model-ocrline) |  |  |
| `duration_ms` | não | integer | default=0 |  |
| `truncated` | não | boolean | default=false |  |
| `generation_metadata` | não | object | additionalProperties=true |  |
| `attempts` | não | integer | default=0 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "step_id": {
      "type": "string",
      "title": "Step Id"
    },
    "task": {
      "type": "string",
      "enum": [
        "<CAPTION>",
        "<DETAILED_CAPTION>",
        "<MORE_DETAILED_CAPTION>",
        "<OCR>",
        "<OCR_WITH_REGION>",
        "<OD>",
        "<DENSE_REGION_CAPTION>",
        "<REGION_PROPOSAL>",
        "<CAPTION_TO_PHRASE_GROUNDING>",
        "<REFERRING_EXPRESSION_SEGMENTATION>",
        "<REGION_TO_SEGMENTATION>",
        "<OPEN_VOCABULARY_DETECTION>",
        "<REGION_TO_CATEGORY>",
        "<REGION_TO_DESCRIPTION>",
        "<REGION_TO_OCR>"
      ],
      "title": "Task"
    },
    "input": {
      "additionalProperties": true,
      "type": "object",
      "title": "Input"
    },
    "status": {
      "type": "string",
      "enum": [
        "pending",
        "running",
        "succeeded",
        "failed",
        "skipped",
        "not_applicable"
      ],
      "title": "Status"
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Reason Code"
    },
    "text": {
      "type": "string",
      "title": "Text",
      "default": ""
    },
    "output": {
      "anyOf": [
        {
          "additionalProperties": true,
          "type": "object"
        },
        {
          "type": "string"
        }
      ],
      "title": "Output",
      "default": ""
    },
    "regions": {
      "items": {
        "$ref": "#/components/schemas/ImageRegion"
      },
      "type": "array",
      "title": "Regions"
    },
    "lines": {
      "items": {
        "$ref": "#/components/schemas/OcrLine"
      },
      "type": "array",
      "title": "Lines"
    },
    "duration_ms": {
      "type": "integer",
      "title": "Duration Ms",
      "default": 0
    },
    "truncated": {
      "type": "boolean",
      "title": "Truncated",
      "default": false
    },
    "generation_metadata": {
      "additionalProperties": true,
      "type": "object",
      "title": "Generation Metadata"
    },
    "attempts": {
      "type": "integer",
      "title": "Attempts",
      "default": 0
    }
  },
  "type": "object",
  "required": [
    "step_id",
    "task",
    "status"
  ],
  "title": "ImageFullStepResult"
}
```

<a id="model-imagefullv2result"></a>

### ImageFullV2Result

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `operation` | sim | string | const="full_analysis" |  |
| `schema_version` | não | string | default="image-full-result-v2"; const="image-full-result-v2" |  |
| `profile` | não | string | default="image-full-v2"; const="image-full-v2" |  |
| `analysis_status` | sim | string | enum=["completed", "partial", "failed", "cancelled"] |  |
| `task` | não | string | default="full" |  |
| `task_label` | não | string | default="Full Analysis" |  |
| `image_base64` | não | string / null |  |  |
| `image_mime_type` | não | string | default="image/png" |  |
| `width` | sim | integer |  |  |
| `height` | sim | integer |  |  |
| `model` | sim | [VisionModelInfo](#model-visionmodelinfo) |  |  |
| `duration_ms` | sim | integer |  |  |
| `description` | não | string | default="" |  |
| `text` | não | string | default="" |  |
| `lines` | não | array de [OcrLine](#model-ocrline) |  |  |
| `regions` | não | array de [ImageRegion](#model-imageregion) |  |  |
| `request` | não | object / null |  |  |
| `coverage` | sim | object | additionalProperties=true |  |
| `resolved_inputs` | não | object | additionalProperties=true |  |
| `results` | sim | array de [FlorenceV2StepResult](#model-florencev2stepresult) / [FaceStepResult](#model-facestepresult) |  |  |
| `calls_started` | não | integer | default=0 |  |
| `reason_code` | não | string / null |  |  |
| `source_sha256` | não | string | default="" |  |
| `frame_policy` | não | string | default="first_frame" |  |
| `models` | sim | array de [FaceModelInfo](#model-facemodelinfo) / object |  |  |
| `faces` | sim | [FacialBlock](#model-facialblock) |  |  |
| `calls_by_provider` | não | object | additionalProperties={"type": "integer"} |  |

Esquema JSON completo:

```json
{
  "properties": {
    "operation": {
      "type": "string",
      "const": "full_analysis",
      "title": "Operation"
    },
    "schema_version": {
      "type": "string",
      "const": "image-full-result-v2",
      "title": "Schema Version",
      "default": "image-full-result-v2"
    },
    "profile": {
      "type": "string",
      "const": "image-full-v2",
      "title": "Profile",
      "default": "image-full-v2"
    },
    "analysis_status": {
      "type": "string",
      "enum": [
        "completed",
        "partial",
        "failed",
        "cancelled"
      ],
      "title": "Analysis Status"
    },
    "task": {
      "type": "string",
      "title": "Task",
      "default": "full"
    },
    "task_label": {
      "type": "string",
      "title": "Task Label",
      "default": "Full Analysis"
    },
    "image_base64": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Image Base64"
    },
    "image_mime_type": {
      "type": "string",
      "title": "Image Mime Type",
      "default": "image/png"
    },
    "width": {
      "type": "integer",
      "title": "Width"
    },
    "height": {
      "type": "integer",
      "title": "Height"
    },
    "model": {
      "$ref": "#/components/schemas/VisionModelInfo"
    },
    "duration_ms": {
      "type": "integer",
      "title": "Duration Ms"
    },
    "description": {
      "type": "string",
      "title": "Description",
      "default": ""
    },
    "text": {
      "type": "string",
      "title": "Text",
      "default": ""
    },
    "lines": {
      "items": {
        "$ref": "#/components/schemas/OcrLine"
      },
      "type": "array",
      "title": "Lines"
    },
    "regions": {
      "items": {
        "$ref": "#/components/schemas/ImageRegion"
      },
      "type": "array",
      "title": "Regions"
    },
    "request": {
      "anyOf": [
        {
          "additionalProperties": true,
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Request"
    },
    "coverage": {
      "additionalProperties": true,
      "type": "object",
      "title": "Coverage"
    },
    "resolved_inputs": {
      "additionalProperties": true,
      "type": "object",
      "title": "Resolved Inputs"
    },
    "results": {
      "items": {
        "oneOf": [
          {
            "$ref": "#/components/schemas/FlorenceV2StepResult"
          },
          {
            "$ref": "#/components/schemas/FaceStepResult"
          }
        ],
        "discriminator": {
          "propertyName": "kind",
          "mapping": {
            "face": "#/components/schemas/FaceStepResult",
            "florence": "#/components/schemas/FlorenceV2StepResult"
          }
        }
      },
      "type": "array",
      "title": "Results"
    },
    "calls_started": {
      "type": "integer",
      "title": "Calls Started",
      "default": 0
    },
    "reason_code": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Reason Code"
    },
    "source_sha256": {
      "type": "string",
      "title": "Source Sha256",
      "default": ""
    },
    "frame_policy": {
      "type": "string",
      "title": "Frame Policy",
      "default": "first_frame"
    },
    "models": {
      "items": {
        "anyOf": [
          {
            "$ref": "#/components/schemas/FaceModelInfo"
          },
          {
            "additionalProperties": true,
            "type": "object"
          }
        ]
      },
      "type": "array",
      "title": "Models"
    },
    "faces": {
      "$ref": "#/components/schemas/FacialBlock"
    },
    "calls_by_provider": {
      "additionalProperties": {
        "type": "integer"
      },
      "type": "object",
      "title": "Calls By Provider"
    }
  },
  "type": "object",
  "required": [
    "operation",
    "analysis_status",
    "width",
    "height",
    "model",
    "duration_ms",
    "coverage",
    "results",
    "models",
    "faces"
  ],
  "title": "ImageFullV2Result"
}
```

<a id="model-imagejobresult"></a>

### ImageJobResult

Persisted vision output, including the operation selected at upload.

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `operation` | sim | string | enum=["describe", "ocr", "analyze"] |  |
| `task` | sim | string |  |  |
| `task_label` | não | string / null |  |  |
| `image_base64` | não | string / null |  |  |
| `image_mime_type` | não | string / null |  |  |
| `width` | sim | integer |  |  |
| `height` | sim | integer |  |  |
| `description` | não | string / null |  |  |
| `text` | não | string / null |  |  |
| `lines` | não | array de [OcrLine](#model-ocrline) | default=[] |  |
| `model` | sim | [VisionModelInfo](#model-visionmodelinfo) |  |  |
| `duration_ms` | sim | integer |  |  |
| `output` | não | object / string / null |  |  |
| `regions` | não | array de [ImageRegion](#model-imageregion) | default=[] |  |
| `request` | não | [ImageAnalyzeOptions](#model-imageanalyzeoptions) / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "operation": {
      "type": "string",
      "enum": [
        "describe",
        "ocr",
        "analyze"
      ],
      "title": "Operation"
    },
    "task": {
      "type": "string",
      "title": "Task"
    },
    "task_label": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Task Label"
    },
    "image_base64": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Image Base64"
    },
    "image_mime_type": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Image Mime Type"
    },
    "width": {
      "type": "integer",
      "title": "Width"
    },
    "height": {
      "type": "integer",
      "title": "Height"
    },
    "description": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Description"
    },
    "text": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Text"
    },
    "lines": {
      "items": {
        "$ref": "#/components/schemas/OcrLine"
      },
      "type": "array",
      "title": "Lines",
      "default": []
    },
    "model": {
      "$ref": "#/components/schemas/VisionModelInfo"
    },
    "duration_ms": {
      "type": "integer",
      "title": "Duration Ms"
    },
    "output": {
      "anyOf": [
        {
          "additionalProperties": true,
          "type": "object"
        },
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Output"
    },
    "regions": {
      "items": {
        "$ref": "#/components/schemas/ImageRegion"
      },
      "type": "array",
      "title": "Regions",
      "default": []
    },
    "request": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/ImageAnalyzeOptions"
        },
        {
          "type": "null"
        }
      ]
    }
  },
  "type": "object",
  "required": [
    "operation",
    "task",
    "width",
    "height",
    "model",
    "duration_ms"
  ],
  "title": "ImageJobResult",
  "description": "Persisted vision output, including the operation selected at upload."
}
```

<a id="model-imageocrrequest"></a>

### ImageOcrRequest

Corpo JSON de `POST /images/ocr`.

Sem campo `task`: OCR é sempre `<OCR_WITH_REGION>`, não é escolha do
chamador.

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `image_base64` | sim | string |  | Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF. |
| `tags` | não | array de string / null |  | Tags do job (ex.: ["cliente-x", "nf"]). Viram minúsculas; até 20 de até 50 caracteres. |
| `filename` | não | string / null |  | Nome de identificação opcional. |
| `project` | não | string / null |  | Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a `project`). |
| `folder` | não | string / null |  | Nome da pasta no projeto (opcional, get-or-add, sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto. |
| `purge_source` | não | boolean | default=false | Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta síncrona ainda ecoa `image_base64` no topo: vem dos bytes desta requisição, não de uma cópia guardada. |
| `output_format` | não | string | default="json"; enum=["json", "markdown"] | Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura. |
| `wait` | não | boolean | default=true | true (padrão) espera pelo resultado e responde 200, ou 504 com `job_id` quando passa de VISION_REQUEST_TIMEOUT_SECONDS. false cria o job e responde 202 com `job_id` na hora; o resultado sai em GET /jobs/{job_id} e GET /jobs/{job_id}/result. |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md |

Esquema JSON completo:

```json
{
  "properties": {
    "image_base64": {
      "type": "string",
      "title": "Image Base64",
      "description": "Imagem em base64. Um prefixo `data:image/png;base64,` é aceito e removido. Formatos: PNG, JPEG, WEBP, BMP, GIF, TIFF."
    },
    "tags": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags",
      "description": "Tags do job (ex.: [\"cliente-x\", \"nf\"]). Viram minúsculas; até 20 de até 50 caracteres."
    },
    "filename": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Filename",
      "description": "Nome de identificação opcional."
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Nome do projeto (get-or-add). Obrigatório, a menos que a API key esteja vinculada a um projeto."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "ID de um projeto existente (alternativa a `project`)."
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder",
      "description": "Nome da pasta no projeto (opcional, get-or-add, sem '/')."
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id",
      "description": "ID de uma pasta existente do projeto."
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Se true, apaga todas as cópias guardadas da imagem original enviada quando o job termina: `completed`, ou `failed`/`partial`/`cancelled` (as rotas de imagem não têm retry automático). Apaga a cópia local de processamento, o original e a cópia normalizada (prévia em tamanho real) da análise completa/facial no armazenamento, e a imagem embutida no resultado guardado (`image.image_base64` do resultado fica null). O resultado da inferência (descrição, OCR, regiões, rostos, markdown) fica. GET /jobs/{job_id} informa `source_available` e `source_deleted_at`. Padrão false (mantém). Para apagar depois: DELETE /jobs/{job_id}/source. A resposta síncrona ainda ecoa `image_base64` no topo: vem dos bytes desta requisição, não de uma cópia guardada.",
      "default": false
    },
    "output_format": {
      "type": "string",
      "enum": [
        "json",
        "markdown"
      ],
      "title": "Output Format",
      "description": "Formato da resposta e padrão de `GET /jobs/{job_id}/result`: `json` (padrão, o corpo de sempre) ou `markdown` (o mesmo resultado renderizado como `text/markdown; charset=utf-8`, sem `image_base64`). Vale para a resposta síncrona de sucesso (200); 202 (enfileirado), 504 e erros continuam JSON. Fica gravado no job: `GET /jobs/{job_id}/result` sem `?format=` usa este formato, e `?format=json` ou `?format=markdown` escolhe na leitura.",
      "default": "json"
    },
    "wait": {
      "type": "boolean",
      "title": "Wait",
      "description": "true (padrão) espera pelo resultado e responde 200, ou 504 com `job_id` quando passa de VISION_REQUEST_TIMEOUT_SECONDS. false cria o job e responde 202 com `job_id` na hora; o resultado sai em GET /jobs/{job_id} e GET /jobs/{job_id}/result.",
      "default": true
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job termina (`job.completed`, `job.failed` ou, só em mode=full e na análise facial, `job.partial`): só metadados, nunca o resultado (busque-o em GET /jobs/{job_id}/result). Assinatura em `X-Ingestify-Signature`, segredo em GET /webhooks/signing-secret. Hosts locais, redes privadas e credenciais na URL são recusados (422 `INVALID_CALLBACK_URL`). O estado da entrega aparece em `webhook` de GET /jobs/{job_id}. Não faz parte da Idempotency-Key: uma repetição com URL passa a notificar essa URL (na hora, se o job já terminou; a mesma URL não recebe de novo); sem URL, nada muda. Detalhes: docs/features/webhooks.md"
    }
  },
  "type": "object",
  "required": [
    "image_base64"
  ],
  "title": "ImageOcrRequest",
  "description": "Corpo JSON de `POST /images/ocr`.\n\nSem campo `task`: OCR é sempre `<OCR_WITH_REGION>`, não é escolha do\nchamador."
}
```

<a id="model-imageocrresponse"></a>

### ImageOcrResponse

Resposta de `POST /images/ocr` e `/images/ocr/upload`.

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string |  |  |
| `status` | sim | string | const="completed" |  |
| `image_base64` | sim | string |  |  |
| `image_mime_type` | sim | string |  |  |
| `image_bytes` | sim | integer |  |  |
| `image_sha256` | sim | string |  |  |
| `width` | sim | integer |  |  |
| `height` | sim | integer |  |  |
| `model` | sim | [VisionModelInfo](#model-visionmodelinfo) |  |  |
| `duration_ms` | sim | integer |  |  |
| `project` | não | [UploadProjectInfo](#model-uploadprojectinfo) / null |  |  |
| `folder` | não | [UploadFolderInfo](#model-uploadfolderinfo) / null |  |  |
| `service_tier_requested` | não | string / null |  | O `service_tier` pedido (`auto` quando não foi enviado). Ausente nas rotas que não aceitam o parâmetro. |
| `service_tier` | não | string / null |  | O nível de serviço aplicado ao job (`standard`, `priority` ou `flex`). Enquanto os níveis estão desligados no servidor, sempre `standard`. |
| `text` | sim | string |  |  |
| `lines` | sim | array de [OcrLine](#model-ocrline) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "title": "Job Id"
    },
    "status": {
      "type": "string",
      "const": "completed",
      "title": "Status"
    },
    "image_base64": {
      "type": "string",
      "title": "Image Base64"
    },
    "image_mime_type": {
      "type": "string",
      "title": "Image Mime Type"
    },
    "image_bytes": {
      "type": "integer",
      "title": "Image Bytes"
    },
    "image_sha256": {
      "type": "string",
      "title": "Image Sha256"
    },
    "width": {
      "type": "integer",
      "title": "Width"
    },
    "height": {
      "type": "integer",
      "title": "Height"
    },
    "model": {
      "$ref": "#/components/schemas/VisionModelInfo"
    },
    "duration_ms": {
      "type": "integer",
      "title": "Duration Ms"
    },
    "project": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/UploadProjectInfo"
        },
        {
          "type": "null"
        }
      ]
    },
    "folder": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/UploadFolderInfo"
        },
        {
          "type": "null"
        }
      ]
    },
    "service_tier_requested": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier Requested",
      "description": "O `service_tier` pedido (`auto` quando não foi enviado). Ausente nas rotas que não aceitam o parâmetro."
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "O nível de serviço aplicado ao job (`standard`, `priority` ou `flex`). Enquanto os níveis estão desligados no servidor, sempre `standard`."
    },
    "text": {
      "type": "string",
      "title": "Text"
    },
    "lines": {
      "items": {
        "$ref": "#/components/schemas/OcrLine"
      },
      "type": "array",
      "title": "Lines"
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "status",
    "image_base64",
    "image_mime_type",
    "image_bytes",
    "image_sha256",
    "width",
    "height",
    "model",
    "duration_ms",
    "text",
    "lines"
  ],
  "title": "ImageOcrResponse",
  "description": "Resposta de `POST /images/ocr` e `/images/ocr/upload`."
}
```

<a id="model-imageregion"></a>

### ImageRegion

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `label` | não | string | default="" |  |
| `score` | não | number / null |  |  |
| `bbox` | não | array de number / null |  |  |
| `quad_box` | não | array de number / null |  |  |
| `polygons` | não | array de array de number | default=[] |  |

Esquema JSON completo:

```json
{
  "properties": {
    "label": {
      "type": "string",
      "title": "Label",
      "default": ""
    },
    "score": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Score"
    },
    "bbox": {
      "anyOf": [
        {
          "items": {
            "type": "number"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Bbox"
    },
    "quad_box": {
      "anyOf": [
        {
          "items": {
            "type": "number"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Quad Box"
    },
    "polygons": {
      "items": {
        "items": {
          "type": "number"
        },
        "type": "array"
      },
      "type": "array",
      "title": "Polygons",
      "default": []
    }
  },
  "type": "object",
  "title": "ImageRegion"
}
```

<a id="model-jobcreatedresponse"></a>

### JobCreatedResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string (uuid) |  |  |
| `status` | sim | string | const="queued" |  |
| `created_at` | sim | string (date-time) |  |  |
| `message` | sim | string |  |  |
| `project` | não | [UploadProjectInfo](#model-uploadprojectinfo) / null |  |  |
| `folder` | não | [UploadFolderInfo](#model-uploadfolderinfo) / null |  |  |
| `duplicate` | não | boolean | default=false |  |
| `source_available` | não | boolean / null |  |  |
| `service_tier_requested` | não | string / null |  | O `service_tier` pedido (`auto` quando não foi enviado). Ausente nas rotas que não aceitam o parâmetro. |
| `service_tier` | não | string / null |  | O nível de serviço aplicado ao job (`standard`, `priority` ou `flex`). Enquanto os níveis estão desligados no servidor, sempre `standard`. |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "format": "uuid",
      "title": "Job Id"
    },
    "status": {
      "type": "string",
      "const": "queued",
      "title": "Status"
    },
    "created_at": {
      "type": "string",
      "format": "date-time",
      "title": "Created At"
    },
    "message": {
      "type": "string",
      "title": "Message"
    },
    "project": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/UploadProjectInfo"
        },
        {
          "type": "null"
        }
      ]
    },
    "folder": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/UploadFolderInfo"
        },
        {
          "type": "null"
        }
      ]
    },
    "duplicate": {
      "type": "boolean",
      "title": "Duplicate",
      "default": false
    },
    "source_available": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "title": "Source Available"
    },
    "service_tier_requested": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier Requested",
      "description": "O `service_tier` pedido (`auto` quando não foi enviado). Ausente nas rotas que não aceitam o parâmetro."
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "O nível de serviço aplicado ao job (`standard`, `priority` ou `flex`). Enquanto os níveis estão desligados no servidor, sempre `standard`."
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "status",
    "created_at",
    "message"
  ],
  "title": "JobCreatedResponse"
}
```

<a id="model-jobengine"></a>

### JobEngine

Onde um job roteado roda: no servidor (local) ou numa conta de nuvem (cloud)

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `kind` | sim | string | enum=["local", "cloud"] |  |

Esquema JSON completo:

```json
{
  "properties": {
    "kind": {
      "type": "string",
      "enum": [
        "local",
        "cloud"
      ],
      "title": "Kind"
    }
  },
  "type": "object",
  "required": [
    "kind"
  ],
  "title": "JobEngine",
  "description": "Onde um job roteado roda: no servidor (local) ou numa conta de nuvem (cloud)"
}
```

<a id="model-jobpagesresponse"></a>

### JobPagesResponse

Detalhes de progresso por página

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string (uuid) |  |  |
| `total_pages` | sim | integer |  |  |
| `pages_completed` | sim | integer |  |  |
| `pages_failed` | sim | integer |  |  |
| `pages` | sim | array de [PageJobInfo](#model-pagejobinfo) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "format": "uuid",
      "title": "Job Id"
    },
    "total_pages": {
      "type": "integer",
      "title": "Total Pages"
    },
    "pages_completed": {
      "type": "integer",
      "title": "Pages Completed"
    },
    "pages_failed": {
      "type": "integer",
      "title": "Pages Failed"
    },
    "pages": {
      "items": {
        "$ref": "#/components/schemas/PageJobInfo"
      },
      "type": "array",
      "title": "Pages"
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "total_pages",
    "pages_completed",
    "pages_failed",
    "pages"
  ],
  "title": "JobPagesResponse",
  "description": "Detalhes de progresso por página"
}
```

<a id="model-jobresultresponse"></a>

### JobResultResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string (uuid) |  |  |
| `type` | sim | [JobType](#model-jobtype) |  |  |
| `status` | sim | [JobStatus](#model-jobstatus) |  |  |
| `result` | sim | [ConversionResult](#model-conversionresult) |  |  |
| `completed_at` | sim | string (date-time) |  |  |
| `page_number` | não | integer / null |  |  |
| `parent_job_id` | não | string (uuid) / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "format": "uuid",
      "title": "Job Id"
    },
    "type": {
      "$ref": "#/components/schemas/JobType"
    },
    "status": {
      "$ref": "#/components/schemas/JobStatus"
    },
    "result": {
      "$ref": "#/components/schemas/ConversionResult"
    },
    "completed_at": {
      "type": "string",
      "format": "date-time",
      "title": "Completed At"
    },
    "page_number": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Page Number"
    },
    "parent_job_id": {
      "anyOf": [
        {
          "type": "string",
          "format": "uuid"
        },
        {
          "type": "null"
        }
      ],
      "title": "Parent Job Id"
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "type",
    "status",
    "result",
    "completed_at"
  ],
  "title": "JobResultResponse"
}
```

<a id="model-jobstatus"></a>

### JobStatus

Estados possíveis de um job

Esquema JSON completo:

```json
{
  "type": "string",
  "enum": [
    "pending",
    "queued",
    "processing",
    "partial",
    "completed",
    "failed",
    "cancelled"
  ],
  "title": "JobStatus",
  "description": "Estados possíveis de um job"
}
```

<a id="model-jobstatusresponse"></a>

### JobStatusResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string (uuid) |  |  |
| `type` | sim | [JobType](#model-jobtype) |  |  |
| `status` | sim | [JobStatus](#model-jobstatus) |  |  |
| `progress` | sim | integer | minimum=0.0; maximum=100.0 |  |
| `created_at` | sim | string (date-time) |  |  |
| `started_at` | não | string (date-time) / null |  |  |
| `completed_at` | não | string (date-time) / null |  |  |
| `error` | não | string / null |  |  |
| `name` | não | string / null |  |  |
| `tags` | não | array de string | default=[] |  |
| `source_available` | não | boolean | default=false |  |
| `source_deleted_at` | não | string (date-time) / null |  |  |
| `source_deletable` | não | boolean | default=false |  |
| `assets_available` | não | boolean | default=false |  |
| `assets_expire_at` | não | string (date-time) / null |  |  |
| `project` | não | [ProjectRef](#model-projectref) / null |  |  |
| `folder` | não | [FolderRef](#model-folderref) / null |  |  |
| `webhook` | não | [WebhookInfo](#model-webhookinfo) / null |  |  |
| `parent_job_id` | não | string (uuid) / null |  |  |
| `total_pages` | não | integer / null |  |  |
| `pages_completed` | não | integer / null |  |  |
| `pages_failed` | não | integer / null |  |  |
| `pages` | não | array de [PageJobInfo](#model-pagejobinfo) / null |  |  |
| `child_jobs` | não | [ChildJobs](#model-childjobs) / null |  |  |
| `page_number` | não | integer / null |  |  |
| `transcribed_seconds` | não | number / null |  |  |
| `media_duration` | não | number / null |  |  |
| `phase` | não | string / null |  |  |
| `kind` | não | string / null |  |  |
| `configuration` | não | object / null |  |  |
| `image_analysis` | não | object / null |  |  |
| `datalake` | não | object / null |  |  |
| `engine` | não | [JobEngine](#model-jobengine) / null |  |  |
| `queue_reason` | não | string / null |  |  |
| `service_tier` | não | string / null |  | Nível de serviço aplicado ao job: `standard`, `priority` ou `flex` (`standard` nos jobs antigos). |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "format": "uuid",
      "title": "Job Id"
    },
    "type": {
      "$ref": "#/components/schemas/JobType"
    },
    "status": {
      "$ref": "#/components/schemas/JobStatus"
    },
    "progress": {
      "type": "integer",
      "maximum": 100.0,
      "minimum": 0.0,
      "title": "Progress"
    },
    "created_at": {
      "type": "string",
      "format": "date-time",
      "title": "Created At"
    },
    "started_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Started At"
    },
    "completed_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Completed At"
    },
    "error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Error"
    },
    "name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Name"
    },
    "tags": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "title": "Tags",
      "default": []
    },
    "source_available": {
      "type": "boolean",
      "title": "Source Available",
      "default": false
    },
    "source_deleted_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Source Deleted At"
    },
    "source_deletable": {
      "type": "boolean",
      "title": "Source Deletable",
      "default": false
    },
    "assets_available": {
      "type": "boolean",
      "title": "Assets Available",
      "default": false
    },
    "assets_expire_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Assets Expire At"
    },
    "project": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/ProjectRef"
        },
        {
          "type": "null"
        }
      ]
    },
    "folder": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/FolderRef"
        },
        {
          "type": "null"
        }
      ]
    },
    "webhook": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/WebhookInfo"
        },
        {
          "type": "null"
        }
      ]
    },
    "parent_job_id": {
      "anyOf": [
        {
          "type": "string",
          "format": "uuid"
        },
        {
          "type": "null"
        }
      ],
      "title": "Parent Job Id"
    },
    "total_pages": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Total Pages"
    },
    "pages_completed": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Pages Completed"
    },
    "pages_failed": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Pages Failed"
    },
    "pages": {
      "anyOf": [
        {
          "items": {
            "$ref": "#/components/schemas/PageJobInfo"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Pages"
    },
    "child_jobs": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/ChildJobs"
        },
        {
          "type": "null"
        }
      ]
    },
    "page_number": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Page Number"
    },
    "transcribed_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Transcribed Seconds"
    },
    "media_duration": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Media Duration"
    },
    "phase": {
      "anyOf": [
        {
          "type": "string",
          "enum": [
            "transcribing",
            "aligning",
            "diarizing",
            "saving"
          ]
        },
        {
          "type": "null"
        }
      ],
      "title": "Phase"
    },
    "kind": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Kind"
    },
    "configuration": {
      "anyOf": [
        {
          "additionalProperties": true,
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Configuration"
    },
    "image_analysis": {
      "anyOf": [
        {
          "additionalProperties": true,
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Image Analysis"
    },
    "datalake": {
      "anyOf": [
        {
          "additionalProperties": true,
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Datalake"
    },
    "engine": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/JobEngine"
        },
        {
          "type": "null"
        }
      ]
    },
    "queue_reason": {
      "anyOf": [
        {
          "type": "string",
          "enum": [
            "in_queue",
            "starting"
          ]
        },
        {
          "type": "null"
        }
      ],
      "title": "Queue Reason"
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string",
          "enum": [
            "standard",
            "priority",
            "flex"
          ]
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço aplicado ao job: `standard`, `priority` ou `flex` (`standard` nos jobs antigos)."
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "type",
    "status",
    "progress",
    "created_at"
  ],
  "title": "JobStatusResponse"
}
```

<a id="model-jobtagsresponse"></a>

### JobTagsResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string |  |  |
| `tags` | sim | array de string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "title": "Job Id"
    },
    "tags": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "title": "Tags"
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "tags"
  ],
  "title": "JobTagsResponse"
}
```

<a id="model-jobtagsupdate"></a>

### JobTagsUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `tags` | sim | array de string |  | A lista completa de tags do job (substitui as atuais). |

Esquema JSON completo:

```json
{
  "properties": {
    "tags": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "title": "Tags",
      "description": "A lista completa de tags do job (substitui as atuais)."
    }
  },
  "type": "object",
  "required": [
    "tags"
  ],
  "title": "JobTagsUpdate"
}
```

<a id="model-jobtype"></a>

### JobType

Tipos de jobs no sistema

Esquema JSON completo:

```json
{
  "type": "string",
  "enum": [
    "main",
    "split",
    "page",
    "merge",
    "download",
    "crawler"
  ],
  "title": "JobType",
  "description": "Tipos de jobs no sistema"
}
```

<a id="model-localgpu"></a>

### LocalGpu

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `ref` | sim | string | pattern="^[a-z0-9][a-z0-9_-]*$" |  |
| `name` | não | string | default="" |  |
| `uuid` | não | string / null |  |  |
| `vram_gb` | sim | number | maximum=1000.0; exclusiveMinimum=0.0 |  |
| `vram_reserve_gb` | não | number | default=1.0; minimum=0.0 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "ref": {
      "type": "string",
      "pattern": "^[a-z0-9][a-z0-9_-]*$",
      "title": "Ref"
    },
    "name": {
      "type": "string",
      "title": "Name",
      "default": ""
    },
    "uuid": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Uuid"
    },
    "vram_gb": {
      "type": "number",
      "maximum": 1000.0,
      "exclusiveMinimum": 0.0,
      "title": "Vram Gb"
    },
    "vram_reserve_gb": {
      "type": "number",
      "minimum": 0.0,
      "title": "Vram Reserve Gb",
      "default": 1.0
    }
  },
  "type": "object",
  "required": [
    "ref",
    "vram_gb"
  ],
  "title": "LocalGpu"
}
```

<a id="model-metadataupdate"></a>

### MetadataUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |
| `name` | sim | string | minLength=1; maxLength=100 |  |
| `description` | não | string | default=""; maxLength=1000 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "version": {
      "type": "integer",
      "minimum": 0.0,
      "title": "Version"
    },
    "name": {
      "type": "string",
      "maxLength": 100,
      "minLength": 1,
      "title": "Name"
    },
    "description": {
      "type": "string",
      "maxLength": 1000,
      "title": "Description",
      "default": ""
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "version",
    "name"
  ],
  "title": "MetadataUpdate"
}
```

<a id="model-nameresolveresponse"></a>

### NameResolveResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `valid` | sim | boolean |  |  |
| `match` | não | [ProjectRef](#model-projectref) / null |  | The existing project/folder, or null if it would be created |
| `error` | não | string / null |  | Why the name is not acceptable (valid=false) |

Esquema JSON completo:

```json
{
  "properties": {
    "valid": {
      "type": "boolean",
      "title": "Valid"
    },
    "match": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/ProjectRef"
        },
        {
          "type": "null"
        }
      ],
      "description": "The existing project/folder, or null if it would be created"
    },
    "error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Error",
      "description": "Why the name is not acceptable (valid=false)"
    }
  },
  "type": "object",
  "required": [
    "valid"
  ],
  "title": "NameResolveResponse"
}
```

<a id="model-ocrline"></a>

### OcrLine

Uma linha detectada pelo `<OCR_WITH_REGION>` do Florence-2.

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `text` | sim | string |  |  |
| `quad_box` | sim | array de number |  | 8 valores: x1,y1,x2,y2,x3,y3,x4,y4 (pixels da imagem original). |
| `bbox` | sim | array de number |  | 4 valores derivados do quad_box: x_min,y_min,x_max,y_max. |

Esquema JSON completo:

```json
{
  "properties": {
    "text": {
      "type": "string",
      "title": "Text"
    },
    "quad_box": {
      "items": {
        "type": "number"
      },
      "type": "array",
      "title": "Quad Box",
      "description": "8 valores: x1,y1,x2,y2,x3,y3,x4,y4 (pixels da imagem original)."
    },
    "bbox": {
      "items": {
        "type": "number"
      },
      "type": "array",
      "title": "Bbox",
      "description": "4 valores derivados do quad_box: x_min,y_min,x_max,y_max."
    }
  },
  "type": "object",
  "required": [
    "text",
    "quad_box",
    "bbox"
  ],
  "title": "OcrLine",
  "description": "Uma linha detectada pelo `<OCR_WITH_REGION>` do Florence-2."
}
```

<a id="model-pagejobinfo"></a>

### PageJobInfo

Informação de um page job

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `page_number` | sim | integer |  |  |
| `job_id` | não | string / null |  |  |
| `status` | sim | [JobStatus](#model-jobstatus) |  |  |
| `url` | sim | string |  |  |
| `error_message` | não | string / null |  |  |
| `retry_count` | não | integer | default=0 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "page_number": {
      "type": "integer",
      "title": "Page Number"
    },
    "job_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Job Id"
    },
    "status": {
      "$ref": "#/components/schemas/JobStatus"
    },
    "url": {
      "type": "string",
      "title": "Url"
    },
    "error_message": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Error Message"
    },
    "retry_count": {
      "type": "integer",
      "title": "Retry Count",
      "default": 0
    }
  },
  "type": "object",
  "required": [
    "page_number",
    "status",
    "url"
  ],
  "title": "PageJobInfo",
  "description": "Informação de um page job"
}
```

<a id="model-partialtranscriptresponse"></a>

### PartialTranscriptResponse

Texto de uma transcrição em andamento, a partir do segmento `since`

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string (uuid) |  |  |
| `status` | sim | [JobStatus](#model-jobstatus) |  |  |
| `segments` | sim | array de [TranscriptSegment](#model-transcriptsegment) |  |  |
| `next` | sim | integer |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "format": "uuid",
      "title": "Job Id"
    },
    "status": {
      "$ref": "#/components/schemas/JobStatus"
    },
    "segments": {
      "items": {
        "$ref": "#/components/schemas/TranscriptSegment"
      },
      "type": "array",
      "title": "Segments"
    },
    "next": {
      "type": "integer",
      "title": "Next"
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "status",
    "segments",
    "next"
  ],
  "title": "PartialTranscriptResponse",
  "description": "Texto de uma transcrição em andamento, a partir do segmento `since`"
}
```

<a id="model-partitionfield"></a>

### PartitionField

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `field` | sim | string | enum=["date", "year", "month", "day", "hour", "project_id", "folder_id", "source_type", "custom"] |  |
| `key` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "field": {
      "type": "string",
      "enum": [
        "date",
        "year",
        "month",
        "day",
        "hour",
        "project_id",
        "folder_id",
        "source_type",
        "custom"
      ],
      "title": "Field"
    },
    "key": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 32,
          "pattern": "^[a-z][a-z0-9_]*$"
        },
        {
          "type": "null"
        }
      ],
      "title": "Key"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "field"
  ],
  "title": "PartitionField"
}
```

<a id="model-partitionpreview"></a>

### PartitionPreview

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `connection_id` | não | string / null |  |  |
| `partitioning` | não | [PartitionStrategy](#model-partitionstrategy) / null |  |  |
| `partition_values` | não | object | additionalProperties={"type": "string"} |  |
| `prefix` | não | string | default=""; maxLength=700 |  |
| `created_at` | não | string (date-time) / null |  |  |
| `project_id` | não | string / null |  |  |
| `folder_id` | não | string / null |  |  |
| `source_type` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "connection_id": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 36
        },
        {
          "type": "null"
        }
      ],
      "title": "Connection Id"
    },
    "partitioning": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/PartitionStrategy"
        },
        {
          "type": "null"
        }
      ]
    },
    "partition_values": {
      "additionalProperties": {
        "type": "string"
      },
      "type": "object",
      "title": "Partition Values"
    },
    "prefix": {
      "type": "string",
      "maxLength": 700,
      "title": "Prefix",
      "default": ""
    },
    "created_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Created At"
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 36
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id"
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 36
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id"
    },
    "source_type": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 50
        },
        {
          "type": "null"
        }
      ],
      "title": "Source Type"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "PartitionPreview"
}
```

<a id="model-partitionstrategy"></a>

### PartitionStrategy

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `mode` | não | string | default="none"; enum=["none", "date", "project_date", "custom"] |  |
| `fields` | não | array de [PartitionField](#model-partitionfield) | maxItems=8 |  |
| `granularity` | não | string | default="day"; enum=["month", "day", "hour"] |  |
| `timezone` | não | string | default="UTC"; maxLength=100 |  |
| `missing` | não | string | default="fallback"; enum=["fallback", "require"] |  |
| `fallback` | não | string | default="_unassigned"; minLength=1; maxLength=128 |  |
| `analytics` | não | string | default="none"; enum=["none", "jsonl"] |  |

Esquema JSON completo:

```json
{
  "properties": {
    "mode": {
      "type": "string",
      "enum": [
        "none",
        "date",
        "project_date",
        "custom"
      ],
      "title": "Mode",
      "default": "none"
    },
    "fields": {
      "items": {
        "$ref": "#/components/schemas/PartitionField"
      },
      "type": "array",
      "maxItems": 8,
      "title": "Fields"
    },
    "granularity": {
      "type": "string",
      "enum": [
        "month",
        "day",
        "hour"
      ],
      "title": "Granularity",
      "default": "day"
    },
    "timezone": {
      "type": "string",
      "maxLength": 100,
      "title": "Timezone",
      "default": "UTC"
    },
    "missing": {
      "type": "string",
      "enum": [
        "fallback",
        "require"
      ],
      "title": "Missing",
      "default": "fallback"
    },
    "fallback": {
      "type": "string",
      "maxLength": 128,
      "minLength": 1,
      "title": "Fallback",
      "default": "_unassigned"
    },
    "analytics": {
      "type": "string",
      "enum": [
        "none",
        "jsonl"
      ],
      "title": "Analytics",
      "default": "none"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "PartitionStrategy"
}
```

<a id="model-permissioncheck"></a>

### PermissionCheck

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `permission` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "permission": {
      "type": "string",
      "title": "Permission"
    }
  },
  "type": "object",
  "required": [
    "permission"
  ],
  "title": "PermissionCheck"
}
```

<a id="model-permissioncheckresult"></a>

### PermissionCheckResult

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `permission` | sim | string |  |  |
| `allowed` | sim | boolean |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "permission": {
      "type": "string",
      "title": "Permission"
    },
    "allowed": {
      "type": "boolean",
      "title": "Allowed"
    }
  },
  "type": "object",
  "required": [
    "permission",
    "allowed"
  ],
  "title": "PermissionCheckResult"
}
```

<a id="model-planrequest"></a>

### PlanRequest

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `type` | sim | string |  |  |
| `feature` | não | string | default="transcription" |  |
| `profile_revision` | não | integer / null |  |  |
| `engine_version` | sim | integer | minimum=0.0 |  |
| `drain_timeout_seconds` | não | integer | default=900; minimum=1.0; maximum=1800.0 |  |
| `max_usd` | não | number / string | default="0" |  |

Esquema JSON completo:

```json
{
  "properties": {
    "type": {
      "type": "string",
      "title": "Type"
    },
    "feature": {
      "type": "string",
      "title": "Feature",
      "default": "transcription"
    },
    "profile_revision": {
      "anyOf": [
        {
          "type": "integer",
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Profile Revision"
    },
    "engine_version": {
      "type": "integer",
      "minimum": 0.0,
      "title": "Engine Version"
    },
    "drain_timeout_seconds": {
      "type": "integer",
      "maximum": 1800.0,
      "minimum": 1.0,
      "title": "Drain Timeout Seconds",
      "default": 900
    },
    "max_usd": {
      "anyOf": [
        {
          "type": "number",
          "maximum": 1000.0,
          "minimum": 0.0
        },
        {
          "type": "string",
          "pattern": "^(?!^[-+.]*$)[+-]?0*\\d*\\.?\\d*$"
        }
      ],
      "title": "Max Usd",
      "default": "0"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "type",
    "engine_version"
  ],
  "title": "PlanRequest"
}
```

<a id="model-policycreate"></a>

### PolicyCreate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `name` | sim | string | minLength=1; maxLength=100 |  |
| `constraints` | sim | [Constraints](#model-constraints) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "name": {
      "type": "string",
      "maxLength": 100,
      "minLength": 1,
      "title": "Name"
    },
    "constraints": {
      "$ref": "#/components/schemas/Constraints"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "name",
    "constraints"
  ],
  "title": "PolicyCreate"
}
```

<a id="model-policyupdate"></a>

### PolicyUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |
| `constraints` | sim | [Constraints](#model-constraints) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "version": {
      "type": "integer",
      "minimum": 0.0,
      "title": "Version"
    },
    "constraints": {
      "$ref": "#/components/schemas/Constraints"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "version",
    "constraints"
  ],
  "title": "PolicyUpdate"
}
```

<a id="model-principalcreate"></a>

### PrincipalCreate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string | maxLength=36; pattern="^installation:[a-z0-9_-]{1,23}$" |  |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "maxLength": 36,
      "pattern": "^installation:[a-z0-9_-]{1,23}$",
      "title": "Id"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "id"
  ],
  "title": "PrincipalCreate"
}
```

<a id="model-principalstate"></a>

### PrincipalState

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |
| `active` | sim | boolean |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "version": {
      "type": "integer",
      "minimum": 0.0,
      "title": "Version"
    },
    "active": {
      "type": "boolean",
      "title": "Active"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "version",
    "active"
  ],
  "title": "PrincipalState"
}
```

<a id="model-profilecreate"></a>

### ProfileCreate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `settings` | sim | [RuntimeSettings](#model-runtimesettings) |  |  |
| `warm_for_seconds` | não | integer / null |  |  |
| `name` | sim | string | minLength=1; maxLength=100 |  |
| `description` | não | string | default=""; maxLength=1000 |  |
| `adapter_type` | sim | string |  |  |
| `feature` | sim | string |  |  |
| `environment` | não | string | default="development"; enum=["development", "staging", "production"] |  |

Esquema JSON completo:

```json
{
  "properties": {
    "settings": {
      "$ref": "#/components/schemas/RuntimeSettings"
    },
    "warm_for_seconds": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 86400.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Warm For Seconds"
    },
    "name": {
      "type": "string",
      "maxLength": 100,
      "minLength": 1,
      "title": "Name"
    },
    "description": {
      "type": "string",
      "maxLength": 1000,
      "title": "Description",
      "default": ""
    },
    "adapter_type": {
      "type": "string",
      "title": "Adapter Type"
    },
    "feature": {
      "type": "string",
      "title": "Feature"
    },
    "environment": {
      "type": "string",
      "enum": [
        "development",
        "staging",
        "production"
      ],
      "title": "Environment",
      "default": "development"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "settings",
    "name",
    "adapter_type",
    "feature"
  ],
  "title": "ProfileCreate"
}
```

<a id="model-profileupdate"></a>

### ProfileUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `feature` | sim | string |  |  |
| `version` | sim | integer | minimum=0.0 |  |
| `profile` | sim | [RuntimeSettings](#model-runtimesettings) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "feature": {
      "type": "string",
      "title": "Feature"
    },
    "version": {
      "type": "integer",
      "minimum": 0.0,
      "title": "Version"
    },
    "profile": {
      "$ref": "#/components/schemas/RuntimeSettings"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "feature",
    "version",
    "profile"
  ],
  "title": "ProfileUpdate"
}
```

<a id="model-projectfoldersummary"></a>

### ProjectFolderSummary

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string |  |  |
| `name` | sim | string |  |  |
| `job_count` | sim | integer |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "title": "Id"
    },
    "name": {
      "type": "string",
      "title": "Name"
    },
    "job_count": {
      "type": "integer",
      "title": "Job Count"
    }
  },
  "type": "object",
  "required": [
    "id",
    "name",
    "job_count"
  ],
  "title": "ProjectFolderSummary"
}
```

<a id="model-projectlimits"></a>

### ProjectLimits

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `max_projects` | sim | integer |  | 0 = sem limite |
| `max_folders_per_project` | sim | integer |  | 0 = sem limite |

Esquema JSON completo:

```json
{
  "properties": {
    "max_projects": {
      "type": "integer",
      "title": "Max Projects",
      "description": "0 = sem limite"
    },
    "max_folders_per_project": {
      "type": "integer",
      "title": "Max Folders Per Project",
      "description": "0 = sem limite"
    }
  },
  "type": "object",
  "required": [
    "max_projects",
    "max_folders_per_project"
  ],
  "title": "ProjectLimits"
}
```

<a id="model-projectlistresponse"></a>

### ProjectListResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `projects` | sim | array de [ProjectSummary](#model-projectsummary) |  |  |
| `limits` | sim | [ProjectLimits](#model-projectlimits) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "projects": {
      "items": {
        "$ref": "#/components/schemas/ProjectSummary"
      },
      "type": "array",
      "title": "Projects"
    },
    "limits": {
      "$ref": "#/components/schemas/ProjectLimits"
    }
  },
  "type": "object",
  "required": [
    "projects",
    "limits"
  ],
  "title": "ProjectListResponse"
}
```

<a id="model-projectref"></a>

### ProjectRef

A project as other resources point at it.

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string |  |  |
| `name` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "title": "Id"
    },
    "name": {
      "type": "string",
      "title": "Name"
    }
  },
  "type": "object",
  "required": [
    "id",
    "name"
  ],
  "title": "ProjectRef",
  "description": "A project as other resources point at it."
}
```

<a id="model-projectsummary"></a>

### ProjectSummary

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string |  |  |
| `name` | sim | string |  |  |
| `description` | não | string / null |  |  |
| `archived` | sim | boolean |  |  |
| `job_count` | sim | integer |  |  |
| `root_job_count` | sim | integer |  | Jobs of the project that are in no folder |
| `failed_count` | sim | integer |  |  |
| `active_count` | sim | integer |  | Jobs queued or processing |
| `last_job_at` | não | string (date-time) / null |  |  |
| `api_keys` | sim | array de [ProjectRef](#model-projectref) |  | API keys bound to this project |
| `folders` | não | array de [ProjectFolderSummary](#model-projectfoldersummary) / null |  | Only with ?include=folders |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "title": "Id"
    },
    "name": {
      "type": "string",
      "title": "Name"
    },
    "description": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Description"
    },
    "archived": {
      "type": "boolean",
      "title": "Archived"
    },
    "job_count": {
      "type": "integer",
      "title": "Job Count"
    },
    "root_job_count": {
      "type": "integer",
      "title": "Root Job Count",
      "description": "Jobs of the project that are in no folder"
    },
    "failed_count": {
      "type": "integer",
      "title": "Failed Count"
    },
    "active_count": {
      "type": "integer",
      "title": "Active Count",
      "description": "Jobs queued or processing"
    },
    "last_job_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Last Job At"
    },
    "api_keys": {
      "items": {
        "$ref": "#/components/schemas/ProjectRef"
      },
      "type": "array",
      "title": "Api Keys",
      "description": "API keys bound to this project"
    },
    "folders": {
      "anyOf": [
        {
          "items": {
            "$ref": "#/components/schemas/ProjectFolderSummary"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folders",
      "description": "Only with ?include=folders"
    }
  },
  "type": "object",
  "required": [
    "id",
    "name",
    "archived",
    "job_count",
    "root_job_count",
    "failed_count",
    "active_count",
    "api_keys"
  ],
  "title": "ProjectSummary"
}
```

<a id="model-publish"></a>

### Publish

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |
| `revision_id` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "version": {
      "type": "integer",
      "minimum": 0.0,
      "title": "Version"
    },
    "revision_id": {
      "type": "string",
      "title": "Revision Id"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "version",
    "revision_id"
  ],
  "title": "Publish"
}
```

<a id="model-remotespend"></a>

### RemoteSpend

Remote (paid) engine spend of one user in the current budget period and the limit
of each route with a remote engine. `override_usd` replaces every route's
`user_period_limit_usd` for this user when set (0: never remote).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `user_id` | sim | string |  |  |
| `override_usd` | não | number / null |  |  |
| `period_start` | sim | string |  |  |
| `period_end` | sim | string |  |  |
| `settled_usd` | sim | number |  |  |
| `reserved_usd` | sim | number |  |  |
| `committed_usd` | sim | number |  |  |
| `committed_weighted_usd` | sim | number |  | `committed_usd` com cada execução multiplicada pelo `cap_weight` do seu nível de serviço (`priority` pesa 2 por padrão). Com os níveis de serviço ligados, é este valor que o dispatcher compara com o teto; os demais campos continuam em dólares. |
| `features` | sim | array de [RemoteSpendFeature](#model-remotespendfeature) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "user_id": {
      "type": "string",
      "title": "User Id"
    },
    "override_usd": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Override Usd"
    },
    "period_start": {
      "type": "string",
      "title": "Period Start"
    },
    "period_end": {
      "type": "string",
      "title": "Period End"
    },
    "settled_usd": {
      "type": "number",
      "title": "Settled Usd"
    },
    "reserved_usd": {
      "type": "number",
      "title": "Reserved Usd"
    },
    "committed_usd": {
      "type": "number",
      "title": "Committed Usd"
    },
    "committed_weighted_usd": {
      "type": "number",
      "title": "Committed Weighted Usd",
      "description": "`committed_usd` com cada execução multiplicada pelo `cap_weight` do seu nível de serviço (`priority` pesa 2 por padrão). Com os níveis de serviço ligados, é este valor que o dispatcher compara com o teto; os demais campos continuam em dólares."
    },
    "features": {
      "items": {
        "$ref": "#/components/schemas/RemoteSpendFeature"
      },
      "type": "array",
      "title": "Features"
    }
  },
  "type": "object",
  "required": [
    "user_id",
    "period_start",
    "period_end",
    "settled_usd",
    "reserved_usd",
    "committed_usd",
    "committed_weighted_usd",
    "features"
  ],
  "title": "RemoteSpend",
  "description": "Remote (paid) engine spend of one user in the current budget period and the limit\nof each route with a remote engine. `override_usd` replaces every route's\n`user_period_limit_usd` for this user when set (0: never remote)."
}
```

<a id="model-remotespendfeature"></a>

### RemoteSpendFeature

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `feature` | sim | string |  |  |
| `route_limit_usd` | não | number / null |  |  |
| `limit_usd` | não | number / null |  |  |
| `limit_source` | sim | string | enum=["user", "route", "none"] |  |
| `remaining_usd` | não | number / null |  | Quanto ainda cabe no limite: `limit_usd` − `committed_usd`; com os níveis de serviço ligados, `limit_usd` − `committed_weighted_usd`, o total que o dispatcher compara. |

Esquema JSON completo:

```json
{
  "properties": {
    "feature": {
      "type": "string",
      "title": "Feature"
    },
    "route_limit_usd": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Route Limit Usd"
    },
    "limit_usd": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Limit Usd"
    },
    "limit_source": {
      "type": "string",
      "enum": [
        "user",
        "route",
        "none"
      ],
      "title": "Limit Source"
    },
    "remaining_usd": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Remaining Usd",
      "description": "Quanto ainda cabe no limite: `limit_usd` − `committed_usd`; com os níveis de serviço ligados, `limit_usd` − `committed_weighted_usd`, o total que o dispatcher compara."
    }
  },
  "type": "object",
  "required": [
    "feature",
    "limit_source"
  ],
  "title": "RemoteSpendFeature"
}
```

<a id="model-remotespendupdate"></a>

### RemoteSpendUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `remote_spend_limit_usd` | sim | number / string / null |  | Teto mensal de gasto remoto do usuário em USD, em todas as funcionalidades. Obrigatório: null volta ao `user_period_limit_usd` de cada rota; 0: o usuário nunca roda remoto. |

Esquema JSON completo:

```json
{
  "properties": {
    "remote_spend_limit_usd": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "string",
          "pattern": "^(?!^[-+.]*$)[+-]?0*(?:\\d{0,6}|(?=[\\d.]{1,13}0*$)\\d{0,6}\\.\\d{0,6}0*$)"
        },
        {
          "type": "null"
        }
      ],
      "title": "Remote Spend Limit Usd",
      "description": "Teto mensal de gasto remoto do usuário em USD, em todas as funcionalidades. Obrigatório: null volta ao `user_period_limit_usd` de cada rota; 0: o usuário nunca roda remoto."
    }
  },
  "type": "object",
  "required": [
    "remote_spend_limit_usd"
  ],
  "title": "RemoteSpendUpdate"
}
```

<a id="model-revisioncreate"></a>

### RevisionCreate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `settings` | sim | [RuntimeSettings](#model-runtimesettings) |  |  |
| `warm_for_seconds` | não | integer / null |  |  |
| `version` | sim | integer | minimum=0.0 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "settings": {
      "$ref": "#/components/schemas/RuntimeSettings"
    },
    "warm_for_seconds": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 86400.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Warm For Seconds"
    },
    "version": {
      "type": "integer",
      "minimum": 0.0,
      "title": "Version"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "settings",
    "version"
  ],
  "title": "RevisionCreate"
}
```

<a id="model-routestep"></a>

### RouteStep

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `position` | não | integer / null |  |  |
| `engine_ids` | sim | array de string | minItems=1; maxItems=20 |  |
| `group_strategy` | não | string | default="priority"; enum=["priority", "fill_first"] |  |
| `scale_out_after_seconds` | não | integer / null |  |  |
| `when` | não | [When](#model-when) / null |  |  |
| `spend_cap` | não | [SpendCap](#model-spendcap) / null |  |  |
| `tiers` | não | array de string / null |  |  |
| `tier_rules` | não | object / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "position": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Position"
    },
    "engine_ids": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "maxItems": 20,
      "minItems": 1,
      "title": "Engine Ids"
    },
    "group_strategy": {
      "type": "string",
      "enum": [
        "priority",
        "fill_first"
      ],
      "title": "Group Strategy",
      "default": "priority"
    },
    "scale_out_after_seconds": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 86400.0,
          "minimum": 0.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Scale Out After Seconds"
    },
    "when": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/When"
        },
        {
          "type": "null"
        }
      ]
    },
    "spend_cap": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/SpendCap"
        },
        {
          "type": "null"
        }
      ]
    },
    "tiers": {
      "anyOf": [
        {
          "items": {
            "type": "string",
            "enum": [
              "priority",
              "standard",
              "flex"
            ]
          },
          "type": "array",
          "maxItems": 3,
          "minItems": 1
        },
        {
          "type": "null"
        }
      ],
      "title": "Tiers"
    },
    "tier_rules": {
      "anyOf": [
        {
          "additionalProperties": {
            "$ref": "#/components/schemas/TierRule"
          },
          "propertyNames": {
            "enum": [
              "priority",
              "flex"
            ]
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tier Rules"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "engine_ids"
  ],
  "title": "RouteStep"
}
```

<a id="model-routeupdate"></a>

### RouteUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `steps` | sim | array de [RouteStep](#model-routestep) | minItems=1; maxItems=10 |  |
| `on_no_engine` | não | string | default="hold"; enum=["hold", "fail"] |  |
| `fail_after_seconds` | não | integer / null |  |  |
| `max_attempts` | não | integer | default=3; minimum=1.0; maximum=10.0 |  |
| `remote_allowed_for` | não | string | default="admins"; enum=["admins", "all"] |  |
| `user_period_limit_usd` | não | number / string / null |  |  |
| `remote_data_notice` | não | string / null |  |  |
| `dispatcher_fallback` | não | string | default="local_direct"; enum=["local_direct", "hold"] |  |
| `dispatcher_down_seconds` | não | integer | default=120; minimum=30.0; maximum=3600.0 |  |
| `max_wait_seconds` | não | integer / null |  |  |
| `tiers` | não | object / null |  |  |
| `version` | não | integer / null |  |  |
| `current_password` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "steps": {
      "items": {
        "$ref": "#/components/schemas/RouteStep"
      },
      "type": "array",
      "maxItems": 10,
      "minItems": 1,
      "title": "Steps"
    },
    "on_no_engine": {
      "type": "string",
      "enum": [
        "hold",
        "fail"
      ],
      "title": "On No Engine",
      "default": "hold"
    },
    "fail_after_seconds": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 2592000.0,
          "minimum": 0.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Fail After Seconds"
    },
    "max_attempts": {
      "type": "integer",
      "maximum": 10.0,
      "minimum": 1.0,
      "title": "Max Attempts",
      "default": 3
    },
    "remote_allowed_for": {
      "type": "string",
      "enum": [
        "admins",
        "all"
      ],
      "title": "Remote Allowed For",
      "default": "admins"
    },
    "user_period_limit_usd": {
      "anyOf": [
        {
          "type": "number",
          "minimum": 0.0
        },
        {
          "type": "string",
          "pattern": "^(?!^[-+.]*$)[+-]?0*(?:\\d{0,6}|(?=[\\d.]{1,13}0*$)\\d{0,6}\\.\\d{0,6}0*$)"
        },
        {
          "type": "null"
        }
      ],
      "title": "User Period Limit Usd"
    },
    "remote_data_notice": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 2000
        },
        {
          "type": "null"
        }
      ],
      "title": "Remote Data Notice"
    },
    "dispatcher_fallback": {
      "type": "string",
      "enum": [
        "local_direct",
        "hold"
      ],
      "title": "Dispatcher Fallback",
      "default": "local_direct"
    },
    "dispatcher_down_seconds": {
      "type": "integer",
      "maximum": 3600.0,
      "minimum": 30.0,
      "title": "Dispatcher Down Seconds",
      "default": 120
    },
    "max_wait_seconds": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 2592000.0,
          "minimum": 300.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Max Wait Seconds"
    },
    "tiers": {
      "anyOf": [
        {
          "additionalProperties": {
            "$ref": "#/components/schemas/TierSettings"
          },
          "propertyNames": {
            "enum": [
              "priority",
              "standard",
              "flex"
            ]
          },
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tiers"
    },
    "version": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Version"
    },
    "current_password": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Current Password"
    }
  },
  "type": "object",
  "required": [
    "steps"
  ],
  "title": "RouteUpdate"
}
```

<a id="model-runtimesettings"></a>

### RuntimeSettings

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `adapter_version` | não | integer | default=1; minimum=1.0; maximum=1.0 |  |
| `schema_version` | não | integer | default=1; minimum=1.0; maximum=1.0 |  |
| `binding` | sim | [ControlBinding](#model-controlbinding) |  |  |
| `model_profile_id` | sim | string |  |  |
| `desired_replicas` | não | integer | default=1; minimum=0.0; maximum=100.0 |  |
| `max_replicas` | não | integer | default=1; minimum=0.0; maximum=100.0 |  |
| `min_ready_replicas` | não | integer | default=0; minimum=0.0; maximum=100.0 |  |
| `idle_timeout_seconds` | não | integer | default=60; minimum=2.0; maximum=3600.0 |  |
| `memory_mb` | não | integer / null |  |  |
| `warmup_mode` | não | string | default="on_start"; enum=["on_start", "manual"] |  |
| `idle_cooldown` | não | boolean | default=false |  |
| `warm_until` | não | string (date-time) / null |  |  |
| `provider_settings` | não | object | additionalProperties=true |  |

Esquema JSON completo:

```json
{
  "properties": {
    "adapter_version": {
      "type": "integer",
      "maximum": 1.0,
      "minimum": 1.0,
      "title": "Adapter Version",
      "default": 1
    },
    "schema_version": {
      "type": "integer",
      "maximum": 1.0,
      "minimum": 1.0,
      "title": "Schema Version",
      "default": 1
    },
    "binding": {
      "$ref": "#/components/schemas/ControlBinding"
    },
    "model_profile_id": {
      "type": "string",
      "title": "Model Profile Id"
    },
    "desired_replicas": {
      "type": "integer",
      "maximum": 100.0,
      "minimum": 0.0,
      "title": "Desired Replicas",
      "default": 1
    },
    "max_replicas": {
      "type": "integer",
      "maximum": 100.0,
      "minimum": 0.0,
      "title": "Max Replicas",
      "default": 1
    },
    "min_ready_replicas": {
      "type": "integer",
      "maximum": 100.0,
      "minimum": 0.0,
      "title": "Min Ready Replicas",
      "default": 0
    },
    "idle_timeout_seconds": {
      "type": "integer",
      "maximum": 3600.0,
      "minimum": 2.0,
      "title": "Idle Timeout Seconds",
      "default": 60
    },
    "memory_mb": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 262144.0,
          "minimum": 256.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Memory Mb"
    },
    "warmup_mode": {
      "type": "string",
      "enum": [
        "on_start",
        "manual"
      ],
      "title": "Warmup Mode",
      "default": "on_start"
    },
    "idle_cooldown": {
      "type": "boolean",
      "title": "Idle Cooldown",
      "default": false
    },
    "warm_until": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Warm Until"
    },
    "provider_settings": {
      "additionalProperties": true,
      "type": "object",
      "title": "Provider Settings"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "binding",
    "model_profile_id"
  ],
  "title": "RuntimeSettings"
}
```

<a id="model-scopeupdate"></a>

### ScopeUpdate

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `key` | sim | string | minLength=1; maxLength=200 |  |
| `version` | sim | integer | minimum=0.0 |  |
| `consumers` | sim | array de [Consumer](#model-consumer) | minItems=1; maxItems=100 |  |
| `qualified` | não | boolean | default=false |  |

Esquema JSON completo:

```json
{
  "properties": {
    "key": {
      "type": "string",
      "maxLength": 200,
      "minLength": 1,
      "title": "Key"
    },
    "version": {
      "type": "integer",
      "minimum": 0.0,
      "title": "Version"
    },
    "consumers": {
      "items": {
        "$ref": "#/components/schemas/Consumer"
      },
      "type": "array",
      "maxItems": 100,
      "minItems": 1,
      "title": "Consumers"
    },
    "qualified": {
      "type": "boolean",
      "title": "Qualified",
      "default": false
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "key",
    "version",
    "consumers"
  ],
  "title": "ScopeUpdate"
}
```

<a id="model-setupstatus"></a>

### SetupStatus

Whether the installation still needs its root user (spec 0019)

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `root_exists` | sim | boolean |  |  |
| `root_pending` | sim | boolean |  |  |
| `setup_token_required` | sim | boolean |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "root_exists": {
      "type": "boolean",
      "title": "Root Exists"
    },
    "root_pending": {
      "type": "boolean",
      "title": "Root Pending"
    },
    "setup_token_required": {
      "type": "boolean",
      "title": "Setup Token Required"
    }
  },
  "type": "object",
  "required": [
    "root_exists",
    "root_pending",
    "setup_token_required"
  ],
  "title": "SetupStatus",
  "description": "Whether the installation still needs its root user (spec 0019)"
}
```

<a id="model-signingsecretresponse"></a>

### SigningSecretResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `secret` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "secret": {
      "type": "string",
      "title": "Secret"
    }
  },
  "type": "object",
  "required": [
    "secret"
  ],
  "title": "SigningSecretResponse"
}
```

<a id="model-sourcedeletedresponse"></a>

### SourceDeletedResponse

Resposta de DELETE /jobs/{job_id}/source

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `job_id` | sim | string |  |  |
| `source_deleted` | sim | boolean |  |  |
| `source_deleted_at` | não | string (date-time) / null |  |  |
| `assets_deleted` | não | boolean | default=false |  |

Esquema JSON completo:

```json
{
  "properties": {
    "job_id": {
      "type": "string",
      "title": "Job Id"
    },
    "source_deleted": {
      "type": "boolean",
      "title": "Source Deleted"
    },
    "source_deleted_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Source Deleted At"
    },
    "assets_deleted": {
      "type": "boolean",
      "title": "Assets Deleted",
      "default": false
    }
  },
  "type": "object",
  "required": [
    "job_id",
    "source_deleted"
  ],
  "title": "SourceDeletedResponse",
  "description": "Resposta de DELETE /jobs/{job_id}/source"
}
```

<a id="model-spendcap"></a>

### SpendCap

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `usd` | sim | number / string |  |  |
| `window` | sim | string | enum=["day", "period"] |  |

Esquema JSON completo:

```json
{
  "properties": {
    "usd": {
      "anyOf": [
        {
          "type": "number",
          "exclusiveMinimum": 0.0
        },
        {
          "type": "string",
          "pattern": "^(?!^[-+.]*$)[+-]?0*(?:\\d{0,6}|(?=[\\d.]{1,13}0*$)\\d{0,6}\\.\\d{0,6}0*$)"
        }
      ],
      "title": "Usd"
    },
    "window": {
      "type": "string",
      "enum": [
        "day",
        "period"
      ],
      "title": "Window"
    }
  },
  "type": "object",
  "required": [
    "usd",
    "window"
  ],
  "title": "SpendCap"
}
```

<a id="model-statsapikeys"></a>

### StatsApiKeys

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `used_in_period` | sim | integer |  | Chaves cujo último uso cai no período: o job não registra a chave. |

Esquema JSON completo:

```json
{
  "properties": {
    "used_in_period": {
      "type": "integer",
      "title": "Used In Period",
      "description": "Chaves cujo último uso cai no período: o job não registra a chave."
    }
  },
  "type": "object",
  "required": [
    "used_in_period"
  ],
  "title": "StatsApiKeys"
}
```

<a id="model-statsduration"></a>

### StatsDuration

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `n` | sim | integer |  | Jobs concluídos com as duas datas, base da média e dos percentis. |
| `avg_seconds` | não | number / null |  | Média exata. |
| `p50_seconds` | não | number / null |  | Mediana aproximada (nearest rank sobre um histograma de baldes fixos; exata até 10 s, erro abaixo da largura do balde acima disso: ≤ 25% entre 10 e 100 s, ≤ 20% acima). |
| `p90_seconds` | não | number / null |  | Percentil 90 aproximado (mesma precisão da mediana). |

Esquema JSON completo:

```json
{
  "properties": {
    "n": {
      "type": "integer",
      "title": "N",
      "description": "Jobs concluídos com as duas datas, base da média e dos percentis."
    },
    "avg_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Avg Seconds",
      "description": "Média exata."
    },
    "p50_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "P50 Seconds",
      "description": "Mediana aproximada (nearest rank sobre um histograma de baldes fixos; exata até 10 s, erro abaixo da largura do balde acima disso: ≤ 25% entre 10 e 100 s, ≤ 20% acima)."
    },
    "p90_seconds": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "P90 Seconds",
      "description": "Percentil 90 aproximado (mesma precisão da mediana)."
    }
  },
  "type": "object",
  "required": [
    "n"
  ],
  "title": "StatsDuration"
}
```

<a id="model-statsdurations"></a>

### StatsDurations

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `total` | sim | [StatsDuration](#model-statsduration) |  | Da criação à conclusão (fila incluída). |
| `execution` | sim | [StatsDuration](#model-statsduration) |  | Do início à conclusão; um retry zera o início, então mede a última tentativa. |

Esquema JSON completo:

```json
{
  "properties": {
    "total": {
      "$ref": "#/components/schemas/StatsDuration",
      "description": "Da criação à conclusão (fila incluída)."
    },
    "execution": {
      "$ref": "#/components/schemas/StatsDuration",
      "description": "Do início à conclusão; um retry zera o início, então mede a última tentativa."
    }
  },
  "type": "object",
  "required": [
    "total",
    "execution"
  ],
  "title": "StatsDurations"
}
```

<a id="model-statskind"></a>

### StatsKind

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `kind` | sim | string | enum=["document", "transcription", "image"] |  |
| `jobs` | sim | integer |  |  |
| `by_status` | sim | object | additionalProperties={"type": "integer"} |  |
| `bytes` | sim | integer |  |  |
| `pages` | sim | integer |  |  |
| `media_seconds` | sim | number |  | Mídia roteada mais o áudio ao vivo (em `totals` eles vêm separados). |
| `duration` | sim | [StatsDurations](#model-statsdurations) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "kind": {
      "type": "string",
      "enum": [
        "document",
        "transcription",
        "image"
      ],
      "title": "Kind"
    },
    "jobs": {
      "type": "integer",
      "title": "Jobs"
    },
    "by_status": {
      "additionalProperties": {
        "type": "integer"
      },
      "type": "object",
      "title": "By Status"
    },
    "bytes": {
      "type": "integer",
      "title": "Bytes"
    },
    "pages": {
      "type": "integer",
      "title": "Pages"
    },
    "media_seconds": {
      "type": "number",
      "title": "Media Seconds",
      "description": "Mídia roteada mais o áudio ao vivo (em `totals` eles vêm separados)."
    },
    "duration": {
      "$ref": "#/components/schemas/StatsDurations"
    }
  },
  "type": "object",
  "required": [
    "kind",
    "jobs",
    "by_status",
    "bytes",
    "pages",
    "media_seconds",
    "duration"
  ],
  "title": "StatsKind"
}
```

<a id="model-statslifetime"></a>

### StatsLifetime

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `jobs_total` | sim | integer |  | Agregado, atualizado a cada 30 min: o mesmo número que `jobs_total` de GET /admin/users/{user_id} quando o histórico está completo. |
| `first_job_at` | não | string / null |  |  |
| `last_job_at` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "jobs_total": {
      "type": "integer",
      "title": "Jobs Total",
      "description": "Agregado, atualizado a cada 30 min: o mesmo número que `jobs_total` de GET /admin/users/{user_id} quando o histórico está completo."
    },
    "first_job_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "First Job At"
    },
    "last_job_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Last Job At"
    }
  },
  "type": "object",
  "required": [
    "jobs_total"
  ],
  "title": "StatsLifetime"
}
```

<a id="model-statsoperation"></a>

### StatsOperation

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `kind` | sim | string | enum=["document", "transcription", "image"] |  |
| `operation` | sim | string |  | document: plain &#124; describe_images &#124; ocr_images &#124; describe_ocr_images; transcription: file &#124; live; image: describe &#124; ocr &#124; analyze &#124; full &#124; faces. |
| `jobs` | sim | integer |  |  |
| `completed` | sim | integer |  |  |
| `failed` | sim | integer |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "kind": {
      "type": "string",
      "enum": [
        "document",
        "transcription",
        "image"
      ],
      "title": "Kind"
    },
    "operation": {
      "type": "string",
      "title": "Operation",
      "description": "document: plain | describe_images | ocr_images | describe_ocr_images; transcription: file | live; image: describe | ocr | analyze | full | faces."
    },
    "jobs": {
      "type": "integer",
      "title": "Jobs"
    },
    "completed": {
      "type": "integer",
      "title": "Completed"
    },
    "failed": {
      "type": "integer",
      "title": "Failed"
    }
  },
  "type": "object",
  "required": [
    "kind",
    "operation",
    "jobs",
    "completed",
    "failed"
  ],
  "title": "StatsOperation"
}
```

<a id="model-statsproject"></a>

### StatsProject

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `project_id` | não | string / null |  | null: jobs sem projeto. |
| `jobs` | sim | integer |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "null: jobs sem projeto."
    },
    "jobs": {
      "type": "integer",
      "title": "Jobs"
    }
  },
  "type": "object",
  "required": [
    "jobs"
  ],
  "title": "StatsProject"
}
```

<a id="model-statsrefreshrequested"></a>

### StatsRefreshRequested

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `state` | sim | string | enum=["idle", "queued", "running", "failed"] | idle: nenhum pedido em andamento; queued: na fila (ou esperando outra rodada do mesmo usuário terminar); running: recalculando; failed: o último pedido falhou (some em 5 min). |
| `requested_at` | não | string / null |  |  |
| `started_at` | não | string / null |  |  |
| `error_code` | não | string / null |  |  |
| `computed_at` | não | string / null |  | Instante até o qual os agregados estão completos. |
| `already_queued` | sim | boolean |  | true: já havia um recálculo na fila ou em andamento; nada foi enfileirado de novo. |

Esquema JSON completo:

```json
{
  "properties": {
    "state": {
      "type": "string",
      "enum": [
        "idle",
        "queued",
        "running",
        "failed"
      ],
      "title": "State",
      "description": "idle: nenhum pedido em andamento; queued: na fila (ou esperando outra rodada do mesmo usuário terminar); running: recalculando; failed: o último pedido falhou (some em 5 min)."
    },
    "requested_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Requested At"
    },
    "started_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Started At"
    },
    "error_code": {
      "anyOf": [
        {
          "type": "string",
          "enum": [
            "STATS_REFRESH_FAILED",
            "STATS_REFRESH_TIMEOUT"
          ]
        },
        {
          "type": "null"
        }
      ],
      "title": "Error Code"
    },
    "computed_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Computed At",
      "description": "Instante até o qual os agregados estão completos."
    },
    "already_queued": {
      "type": "boolean",
      "title": "Already Queued",
      "description": "true: já havia um recálculo na fila ou em andamento; nada foi enfileirado de novo."
    }
  },
  "type": "object",
  "required": [
    "state",
    "already_queued"
  ],
  "title": "StatsRefreshRequested"
}
```

<a id="model-statsrefreshstate"></a>

### StatsRefreshState

Recálculo forçado dos agregados de um usuário (POST /admin/users/{user_id}/stats/refresh).

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `state` | sim | string | enum=["idle", "queued", "running", "failed"] | idle: nenhum pedido em andamento; queued: na fila (ou esperando outra rodada do mesmo usuário terminar); running: recalculando; failed: o último pedido falhou (some em 5 min). |
| `requested_at` | não | string / null |  |  |
| `started_at` | não | string / null |  |  |
| `error_code` | não | string / null |  |  |
| `computed_at` | não | string / null |  | Instante até o qual os agregados estão completos. |

Esquema JSON completo:

```json
{
  "properties": {
    "state": {
      "type": "string",
      "enum": [
        "idle",
        "queued",
        "running",
        "failed"
      ],
      "title": "State",
      "description": "idle: nenhum pedido em andamento; queued: na fila (ou esperando outra rodada do mesmo usuário terminar); running: recalculando; failed: o último pedido falhou (some em 5 min)."
    },
    "requested_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Requested At"
    },
    "started_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Started At"
    },
    "error_code": {
      "anyOf": [
        {
          "type": "string",
          "enum": [
            "STATS_REFRESH_FAILED",
            "STATS_REFRESH_TIMEOUT"
          ]
        },
        {
          "type": "null"
        }
      ],
      "title": "Error Code"
    },
    "computed_at": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Computed At",
      "description": "Instante até o qual os agregados estão completos."
    }
  },
  "type": "object",
  "required": [
    "state"
  ],
  "title": "StatsRefreshState",
  "description": "Recálculo forçado dos agregados de um usuário (POST /admin/users/{user_id}/stats/refresh)."
}
```

<a id="model-statsremote"></a>

### StatsRemote

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `settled_usd` | sim | number |  |  |
| `in_flight_usd` | sim | number |  | Reservado das tentativas em andamento no momento do cálculo. |
| `attempts` | sim | integer |  | Tentativas encerradas (liquidadas), como na página Execuções; reservas liberadas, que nunca rodaram, ficam de fora. |
| `in_flight` | sim | integer |  | Tentativas reservadas ou em execução no momento do cálculo. |
| `succeeded` | sim | integer |  |  |
| `failed` | sim | integer |  |  |
| `failed_by_code` | sim | object | additionalProperties={"type": "integer"} | Falhas por `error_code` do ledger. |
| `by_feature` | sim | array de [StatsRemoteFeature](#model-statsremotefeature) |  |  |
| `by_engine` | sim | array de [StatsRemoteEngine](#model-statsremoteengine) |  |  |
| `by_service_tier` | sim | object | additionalProperties={"type": "number"} |  |

Esquema JSON completo:

```json
{
  "properties": {
    "settled_usd": {
      "type": "number",
      "title": "Settled Usd"
    },
    "in_flight_usd": {
      "type": "number",
      "title": "In Flight Usd",
      "description": "Reservado das tentativas em andamento no momento do cálculo."
    },
    "attempts": {
      "type": "integer",
      "title": "Attempts",
      "description": "Tentativas encerradas (liquidadas), como na página Execuções; reservas liberadas, que nunca rodaram, ficam de fora."
    },
    "in_flight": {
      "type": "integer",
      "title": "In Flight",
      "description": "Tentativas reservadas ou em execução no momento do cálculo."
    },
    "succeeded": {
      "type": "integer",
      "title": "Succeeded"
    },
    "failed": {
      "type": "integer",
      "title": "Failed"
    },
    "failed_by_code": {
      "additionalProperties": {
        "type": "integer"
      },
      "type": "object",
      "title": "Failed By Code",
      "description": "Falhas por `error_code` do ledger."
    },
    "by_feature": {
      "items": {
        "$ref": "#/components/schemas/StatsRemoteFeature"
      },
      "type": "array",
      "title": "By Feature"
    },
    "by_engine": {
      "items": {
        "$ref": "#/components/schemas/StatsRemoteEngine"
      },
      "type": "array",
      "title": "By Engine"
    },
    "by_service_tier": {
      "additionalProperties": {
        "type": "number"
      },
      "type": "object",
      "title": "By Service Tier"
    }
  },
  "type": "object",
  "required": [
    "settled_usd",
    "in_flight_usd",
    "attempts",
    "in_flight",
    "succeeded",
    "failed",
    "failed_by_code",
    "by_feature",
    "by_engine",
    "by_service_tier"
  ],
  "title": "StatsRemote"
}
```

<a id="model-statsremoteengine"></a>

### StatsRemoteEngine

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `engine` | sim | string |  |  |
| `adapter_type` | sim | string |  |  |
| `settled_usd` | sim | number |  |  |
| `attempts` | sim | integer |  | Tentativas liquidadas. |

Esquema JSON completo:

```json
{
  "properties": {
    "engine": {
      "type": "string",
      "title": "Engine"
    },
    "adapter_type": {
      "type": "string",
      "title": "Adapter Type"
    },
    "settled_usd": {
      "type": "number",
      "title": "Settled Usd"
    },
    "attempts": {
      "type": "integer",
      "title": "Attempts",
      "description": "Tentativas liquidadas."
    }
  },
  "type": "object",
  "required": [
    "engine",
    "adapter_type",
    "settled_usd",
    "attempts"
  ],
  "title": "StatsRemoteEngine"
}
```

<a id="model-statsremotefeature"></a>

### StatsRemoteFeature

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `feature` | sim | string |  |  |
| `settled_usd` | sim | number |  |  |
| `attempts` | sim | integer |  | Tentativas liquidadas. |

Esquema JSON completo:

```json
{
  "properties": {
    "feature": {
      "type": "string",
      "title": "Feature"
    },
    "settled_usd": {
      "type": "number",
      "title": "Settled Usd"
    },
    "attempts": {
      "type": "integer",
      "title": "Attempts",
      "description": "Tentativas liquidadas."
    }
  },
  "type": "object",
  "required": [
    "feature",
    "settled_usd",
    "attempts"
  ],
  "title": "StatsRemoteFeature"
}
```

<a id="model-statsseriespoint"></a>

### StatsSeriesPoint

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `bucket` | sim | string |  | Dia local (YYYY-MM-DD) ou mês (YYYY-MM). |
| `jobs` | sim | integer |  |  |
| `completed` | sim | integer |  |  |
| `failed` | sim | integer |  |  |
| `by_kind` | sim | object | additionalProperties={"type": "integer"} |  |
| `bytes` | sim | integer |  |  |
| `pages` | sim | integer |  |  |
| `remote_usd` | sim | number |  | Gasto liquidado das tentativas criadas no balde. |

Esquema JSON completo:

```json
{
  "properties": {
    "bucket": {
      "type": "string",
      "title": "Bucket",
      "description": "Dia local (YYYY-MM-DD) ou mês (YYYY-MM)."
    },
    "jobs": {
      "type": "integer",
      "title": "Jobs"
    },
    "completed": {
      "type": "integer",
      "title": "Completed"
    },
    "failed": {
      "type": "integer",
      "title": "Failed"
    },
    "by_kind": {
      "additionalProperties": {
        "type": "integer"
      },
      "type": "object",
      "title": "By Kind"
    },
    "bytes": {
      "type": "integer",
      "title": "Bytes"
    },
    "pages": {
      "type": "integer",
      "title": "Pages"
    },
    "remote_usd": {
      "type": "number",
      "title": "Remote Usd",
      "description": "Gasto liquidado das tentativas criadas no balde."
    }
  },
  "type": "object",
  "required": [
    "bucket",
    "jobs",
    "completed",
    "failed",
    "by_kind",
    "bytes",
    "pages",
    "remote_usd"
  ],
  "title": "StatsSeriesPoint"
}
```

<a id="model-statstotals"></a>

### StatsTotals

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `jobs` | sim | integer |  |  |
| `by_status` | sim | object | additionalProperties={"type": "integer"} |  |
| `success_rate` | não | number / null |  | completed / (completed + failed + cancelled + partial); null sem job encerrado. |
| `bytes` | sim | integer |  |  |
| `bytes_known_jobs` | sim | integer |  | Jobs com tamanho conhecido (URL e nuvem não têm). |
| `pages` | sim | integer |  | Só PDFs têm páginas. |
| `media_seconds` | sim | number |  | Duração da mídia das transcrições roteadas (fila de engines). |
| `media_seconds_known_jobs` | sim | integer |  |  |
| `transcription_jobs` | sim | integer |  |  |
| `live_seconds` | sim | number |  | Áudio recebido pelas sessões ao vivo. |
| `duration` | sim | [StatsDurations](#model-statsdurations) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "jobs": {
      "type": "integer",
      "title": "Jobs"
    },
    "by_status": {
      "additionalProperties": {
        "type": "integer"
      },
      "type": "object",
      "title": "By Status"
    },
    "success_rate": {
      "anyOf": [
        {
          "type": "number"
        },
        {
          "type": "null"
        }
      ],
      "title": "Success Rate",
      "description": "completed / (completed + failed + cancelled + partial); null sem job encerrado."
    },
    "bytes": {
      "type": "integer",
      "title": "Bytes"
    },
    "bytes_known_jobs": {
      "type": "integer",
      "title": "Bytes Known Jobs",
      "description": "Jobs com tamanho conhecido (URL e nuvem não têm)."
    },
    "pages": {
      "type": "integer",
      "title": "Pages",
      "description": "Só PDFs têm páginas."
    },
    "media_seconds": {
      "type": "number",
      "title": "Media Seconds",
      "description": "Duração da mídia das transcrições roteadas (fila de engines)."
    },
    "media_seconds_known_jobs": {
      "type": "integer",
      "title": "Media Seconds Known Jobs"
    },
    "transcription_jobs": {
      "type": "integer",
      "title": "Transcription Jobs"
    },
    "live_seconds": {
      "type": "number",
      "title": "Live Seconds",
      "description": "Áudio recebido pelas sessões ao vivo."
    },
    "duration": {
      "$ref": "#/components/schemas/StatsDurations"
    }
  },
  "type": "object",
  "required": [
    "jobs",
    "by_status",
    "bytes",
    "bytes_known_jobs",
    "pages",
    "media_seconds",
    "media_seconds_known_jobs",
    "transcription_jobs",
    "live_seconds",
    "duration"
  ],
  "title": "StatsTotals"
}
```

<a id="model-subjectstate"></a>

### SubjectState

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `expected_is_active` | sim | boolean |  |  |
| `expected_is_admin` | sim | boolean |  |  |
| `is_active` | sim | boolean |  |  |
| `is_admin` | sim | boolean |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "expected_is_active": {
      "type": "boolean",
      "title": "Expected Is Active"
    },
    "expected_is_admin": {
      "type": "boolean",
      "title": "Expected Is Admin"
    },
    "is_active": {
      "type": "boolean",
      "title": "Is Active"
    },
    "is_admin": {
      "type": "boolean",
      "title": "Is Admin"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "expected_is_active",
    "expected_is_admin",
    "is_active",
    "is_admin"
  ],
  "title": "SubjectState"
}
```

<a id="model-tagcount"></a>

### TagCount

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `tag` | sim | string |  |  |
| `count` | sim | integer |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "tag": {
      "type": "string",
      "title": "Tag"
    },
    "count": {
      "type": "integer",
      "title": "Count"
    }
  },
  "type": "object",
  "required": [
    "tag",
    "count"
  ],
  "title": "TagCount"
}
```

<a id="model-taglistresponse"></a>

### TagListResponse

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `tags` | sim | array de [TagCount](#model-tagcount) |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "tags": {
      "items": {
        "$ref": "#/components/schemas/TagCount"
      },
      "type": "array",
      "title": "Tags"
    }
  },
  "type": "object",
  "required": [
    "tags"
  ],
  "title": "TagListResponse"
}
```

<a id="model-testconnection"></a>

### TestConnection

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `bucket` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "bucket": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 255
        },
        {
          "type": "null"
        }
      ],
      "title": "Bucket"
    }
  },
  "type": "object",
  "title": "TestConnection"
}
```

<a id="model-tierrule"></a>

### TierRule

One tier's rules on one remote step (spec 0025 §4.3)

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `when` | não | [When](#model-when) / null |  |  |
| `remote_queue_ahead` | não | integer / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "when": {
      "anyOf": [
        {
          "$ref": "#/components/schemas/When"
        },
        {
          "type": "null"
        }
      ]
    },
    "remote_queue_ahead": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 4.0,
          "minimum": 0.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Remote Queue Ahead"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "TierRule",
  "description": "One tier's rules on one remote step (spec 0025 §4.3)"
}
```

<a id="model-tiersettings"></a>

### TierSettings

Route-wide values of one tier (FeatureRoute.tiers); unset = the factory value

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `cap_weight` | não | number / string / null |  |  |
| `max_wait_seconds` | não | integer / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "cap_weight": {
      "anyOf": [
        {
          "type": "number",
          "maximum": 10.0,
          "minimum": 1.0
        },
        {
          "type": "string",
          "pattern": "^(?!^[-+.]*$)[+-]?0*(?:\\d{0,3}|(?=[\\d.]{1,7}0*$)\\d{0,3}\\.\\d{0,3}0*$)"
        },
        {
          "type": "null"
        }
      ],
      "title": "Cap Weight"
    },
    "max_wait_seconds": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 2592000.0,
          "minimum": 300.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Max Wait Seconds"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "TierSettings",
  "description": "Route-wide values of one tier (FeatureRoute.tiers); unset = the factory value"
}
```

<a id="model-token"></a>

### Token

Schema for JWT token response

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `access_token` | sim | string |  |  |
| `token_type` | não | string | default="bearer" |  |

Esquema JSON completo:

```json
{
  "properties": {
    "access_token": {
      "type": "string",
      "title": "Access Token"
    },
    "token_type": {
      "type": "string",
      "title": "Token Type",
      "default": "bearer"
    }
  },
  "type": "object",
  "required": [
    "access_token"
  ],
  "title": "Token",
  "description": "Schema for JWT token response"
}
```

<a id="model-transcribeurlrequest"></a>

### TranscribeUrlRequest

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `url` | sim | string |  | URL http(s) pública do arquivo de áudio ou vídeo, até 2048 caracteres. Tem de entregar o próprio arquivo, não uma página com player |
| `name` | não | string / null |  | Nome de identificação (padrão: nome do arquivo na URL) |
| `tags` | não | array de string / null |  | Tags do job. Viram minúsculas |
| `language` | não | string / null |  | Código do idioma (ex.: 'pt'). Omitido: detecta |
| `include_timestamps` | não | boolean | default=true | Incluir marcadores de tempo na transcrição |
| `include_word_timestamps` | não | boolean | default=false | Incluir o tempo de cada palavra |
| `output_format` | não | string | default="markdown" | Formato padrão do resultado: markdown, vtt, srt, txt ou json |
| `purge_source` | não | boolean | default=false | Apagar o arquivo baixado quando a transcrição terminar |
| `callback_url` | não | string / null |  | URL https que recebe um POST assinado quando o job termina, só com metadados. Hosts locais, redes privadas e credenciais na URL são recusados. Um pedido repetido com outra URL cria outro job. Detalhes: docs/features/webhooks.md |
| `diarize` | não | boolean / null |  | Identificar falantes; omitido usa o padrão do servidor |
| `min_speakers` | não | integer / null |  |  |
| `max_speakers` | não | integer / null |  |  |
| `service_tier` | não | string / null | default="auto" | Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`. |
| `project` | não | string / null |  | Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto. |
| `project_id` | não | string / null |  | ID de um projeto existente (alternativa a 'project'; nunca cria). |
| `folder` | não | string / null |  | Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/'). |
| `folder_id` | não | string / null |  | ID de uma pasta existente do projeto (alternativa a 'folder'). |

Esquema JSON completo:

```json
{
  "properties": {
    "url": {
      "type": "string",
      "title": "Url",
      "description": "URL http(s) pública do arquivo de áudio ou vídeo, até 2048 caracteres. Tem de entregar o próprio arquivo, não uma página com player"
    },
    "name": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 1000
        },
        {
          "type": "null"
        }
      ],
      "title": "Name",
      "description": "Nome de identificação (padrão: nome do arquivo na URL)"
    },
    "tags": {
      "anyOf": [
        {
          "items": {
            "type": "string"
          },
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Tags",
      "description": "Tags do job. Viram minúsculas"
    },
    "language": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Language",
      "description": "Código do idioma (ex.: 'pt'). Omitido: detecta"
    },
    "include_timestamps": {
      "type": "boolean",
      "title": "Include Timestamps",
      "description": "Incluir marcadores de tempo na transcrição",
      "default": true
    },
    "include_word_timestamps": {
      "type": "boolean",
      "title": "Include Word Timestamps",
      "description": "Incluir o tempo de cada palavra",
      "default": false
    },
    "output_format": {
      "type": "string",
      "title": "Output Format",
      "description": "Formato padrão do resultado: markdown, vtt, srt, txt ou json",
      "default": "markdown"
    },
    "purge_source": {
      "type": "boolean",
      "title": "Purge Source",
      "description": "Apagar o arquivo baixado quando a transcrição terminar",
      "default": false
    },
    "callback_url": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Callback Url",
      "description": "URL https que recebe um POST assinado quando o job termina, só com metadados. Hosts locais, redes privadas e credenciais na URL são recusados. Um pedido repetido com outra URL cria outro job. Detalhes: docs/features/webhooks.md"
    },
    "diarize": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "type": "null"
        }
      ],
      "title": "Diarize",
      "description": "Identificar falantes; omitido usa o padrão do servidor"
    },
    "min_speakers": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 20.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Min Speakers"
    },
    "max_speakers": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 20.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Max Speakers"
    },
    "service_tier": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Service Tier",
      "description": "Nível de serviço: `auto` (padrão), `standard`, `priority` ou `flex`. `auto` usa o padrão da API key (`default_service_tier`) e, sem ele, `standard`. `priority` exige a permissão `engines.service_tier.priority` (403 `SERVICE_TIER_NOT_ALLOWED`); `flex` só é aceito sem espera (`wait=false`; senão 422 `SERVICE_TIER_REQUIRES_ASYNC`). Valor fora da lista: 422 `SERVICE_TIER_INVALID`. Enquanto os níveis estão desligados no servidor, todo pedido válido é processado como `standard`; a resposta traz o pedido em `service_tier_requested` e o aplicado em `service_tier`.",
      "default": "auto"
    },
    "project": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project",
      "description": "Nome do projeto (obrigatório, a menos que a API key esteja vinculada a um projeto). É criado se não existir; grafias equivalentes ('Reunião', ' reuniao ') são o mesmo projeto."
    },
    "project_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Project Id",
      "description": "ID de um projeto existente (alternativa a 'project'; nunca cria)."
    },
    "folder": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder",
      "description": "Nome da pasta dentro do projeto (opcional; criada se não existir; sem '/')."
    },
    "folder_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Folder Id",
      "description": "ID de uma pasta existente do projeto (alternativa a 'folder')."
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "url"
  ],
  "title": "TranscribeUrlRequest"
}
```

<a id="model-transcriptsegment"></a>

### TranscriptSegment

Trecho transcrito, com início e fim em segundos da mídia

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `start` | sim | number |  |  |
| `end` | sim | number |  |  |
| `text` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "start": {
      "type": "number",
      "title": "Start"
    },
    "end": {
      "type": "number",
      "title": "End"
    },
    "text": {
      "type": "string",
      "title": "Text"
    }
  },
  "type": "object",
  "required": [
    "start",
    "end",
    "text"
  ],
  "title": "TranscriptSegment",
  "description": "Trecho transcrito, com início e fim em segundos da mídia"
}
```

<a id="model-transcriptspeaker"></a>

### TranscriptSpeaker

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string |  |  |
| `label` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "title": "Id"
    },
    "label": {
      "type": "string",
      "title": "Label"
    }
  },
  "type": "object",
  "required": [
    "id",
    "label"
  ],
  "title": "TranscriptSpeaker"
}
```

<a id="model-uploadfolderinfo"></a>

### UploadFolderInfo

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string |  |  |
| `name` | sim | string |  |  |
| `created` | sim | boolean |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "title": "Id"
    },
    "name": {
      "type": "string",
      "title": "Name"
    },
    "created": {
      "type": "boolean",
      "title": "Created"
    }
  },
  "type": "object",
  "required": [
    "id",
    "name",
    "created"
  ],
  "title": "UploadFolderInfo"
}
```

<a id="model-uploadprojectinfo"></a>

### UploadProjectInfo

Where an upload went (spec 0004): the project and how it was chosen.

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string |  |  |
| `name` | sim | string |  |  |
| `created` | sim | boolean |  | true when this upload created the project (get-or-add) |
| `source` | sim | string | enum=["request", "api_key", "fallback"] | request: named in the request; api_key: the key's bound project; fallback: UPLOAD_FALLBACK_PROJECT (emergency valve) |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "title": "Id"
    },
    "name": {
      "type": "string",
      "title": "Name"
    },
    "created": {
      "type": "boolean",
      "title": "Created",
      "description": "true when this upload created the project (get-or-add)"
    },
    "source": {
      "type": "string",
      "enum": [
        "request",
        "api_key",
        "fallback"
      ],
      "title": "Source",
      "description": "request: named in the request; api_key: the key's bound project; fallback: UPLOAD_FALLBACK_PROJECT (emergency valve)"
    }
  },
  "type": "object",
  "required": [
    "id",
    "name",
    "created",
    "source"
  ],
  "title": "UploadProjectInfo",
  "description": "Where an upload went (spec 0004): the project and how it was chosen."
}
```

<a id="model-usercreate"></a>

### UserCreate

Schema for user registration

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `email` | sim | string |  |  |
| `username` | sim | string | minLength=3; maxLength=50 |  |
| `password` | sim | string | minLength=8; maxLength=20 |  |
| `setup_token` | não | string / null |  | Installation setup token; only read when creating the root user |

Esquema JSON completo:

```json
{
  "properties": {
    "email": {
      "type": "string",
      "title": "Email",
      "example": "user@example.com"
    },
    "username": {
      "type": "string",
      "maxLength": 50,
      "minLength": 3,
      "title": "Username",
      "example": "testuser"
    },
    "password": {
      "type": "string",
      "maxLength": 20,
      "minLength": 8,
      "title": "Password",
      "example": "SecurePass123"
    },
    "setup_token": {
      "anyOf": [
        {
          "type": "string",
          "maxLength": 256
        },
        {
          "type": "null"
        }
      ],
      "title": "Setup Token",
      "description": "Installation setup token; only read when creating the root user"
    }
  },
  "type": "object",
  "required": [
    "email",
    "username",
    "password"
  ],
  "title": "UserCreate",
  "description": "Schema for user registration"
}
```

<a id="model-userresponse"></a>

### UserResponse

Schema for user response

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `id` | sim | string (uuid) |  |  |
| `email` | sim | string |  |  |
| `username` | sim | string |  |  |
| `is_active` | sim | boolean |  |  |
| `created_at` | sim | string (date-time) |  |  |
| `is_admin` | não | boolean | default=false |  |
| `is_root` | não | boolean | default=false |  |
| `permissions` | não | array de string | default=[] |  |
| `engine_access_enabled` | não | boolean | default=false |  |
| `bootstrap` | não | boolean | default=false |  |
| `platform_roles` | não | array de string | default=[] |  |

Esquema JSON completo:

```json
{
  "properties": {
    "id": {
      "type": "string",
      "format": "uuid",
      "title": "Id"
    },
    "email": {
      "type": "string",
      "title": "Email"
    },
    "username": {
      "type": "string",
      "title": "Username"
    },
    "is_active": {
      "type": "boolean",
      "title": "Is Active"
    },
    "created_at": {
      "type": "string",
      "format": "date-time",
      "title": "Created At"
    },
    "is_admin": {
      "type": "boolean",
      "title": "Is Admin",
      "default": false
    },
    "is_root": {
      "type": "boolean",
      "title": "Is Root",
      "default": false
    },
    "permissions": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "title": "Permissions",
      "default": []
    },
    "engine_access_enabled": {
      "type": "boolean",
      "title": "Engine Access Enabled",
      "default": false
    },
    "bootstrap": {
      "type": "boolean",
      "title": "Bootstrap",
      "default": false
    },
    "platform_roles": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "title": "Platform Roles",
      "default": []
    }
  },
  "type": "object",
  "required": [
    "id",
    "email",
    "username",
    "is_active",
    "created_at"
  ],
  "title": "UserResponse",
  "description": "Schema for user response"
}
```

<a id="model-validationerror"></a>

### ValidationError

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `loc` | sim | array de string / integer |  |  |
| `msg` | sim | string |  |  |
| `type` | sim | string |  |  |
| `input` | não | objeto livre |  |  |
| `ctx` | não | object |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "loc": {
      "items": {
        "anyOf": [
          {
            "type": "string"
          },
          {
            "type": "integer"
          }
        ]
      },
      "type": "array",
      "title": "Location"
    },
    "msg": {
      "type": "string",
      "title": "Message"
    },
    "type": {
      "type": "string",
      "title": "Error Type"
    },
    "input": {
      "title": "Input"
    },
    "ctx": {
      "type": "object",
      "title": "Context"
    }
  },
  "type": "object",
  "required": [
    "loc",
    "msg",
    "type"
  ],
  "title": "ValidationError"
}
```

<a id="model-version"></a>

### Version

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | sim | integer | minimum=0.0 |  |

Esquema JSON completo:

```json
{
  "properties": {
    "version": {
      "type": "integer",
      "minimum": 0.0,
      "title": "Version"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "required": [
    "version"
  ],
  "title": "Version"
}
```

<a id="model-versionbody"></a>

### VersionBody

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `version` | não | integer / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "version": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Version"
    }
  },
  "type": "object",
  "title": "VersionBody"
}
```

<a id="model-visioncapabilitiesresponse"></a>

### VisionCapabilitiesResponse

Resposta de `GET /images/capabilities`.

Respondida pelo worker de visão, não pela API: a única resposta que vale
alguma coisa descreve o processo que realmente carrega o modelo.

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `enabled` | sim | boolean |  |  |
| `provider` | sim | string |  |  |
| `model_id` | sim | string |  |  |
| `revision` | sim | string |  |  |
| `device_requested` | sim | string |  |  |
| `device_resolved` | sim | string |  |  |
| `torch_available` | sim | boolean |  |  |
| `cuda_available` | sim | boolean |  |  |
| `cuda_device_name` | não | string / null |  |  |
| `dependencies_installed` | sim | boolean |  |  |
| `model_downloaded` | sim | boolean |  |  |
| `model_loaded` | sim | boolean |  |  |
| `trust_remote_code` | sim | boolean |  |  |
| `reason` | não | string / null |  |  |
| `max_image_size_mb` | não | integer | default=10 |  |
| `caption_tasks` | não | array de string | default=["<MORE_DETAILED_CAPTION>", "<DETAILED_CAPTION>", "<CAPTION>"] |  |
| `default_caption_task` | não | string | default="<MORE_DETAILED_CAPTION>" |  |
| `tasks` | não | array de [VisionTaskInfo](#model-visiontaskinfo) |  |  |
| `generation_schema` | não | object | additionalProperties=true |  |
| `generation_defaults` | não | object | additionalProperties=true |  |
| `analysis_modes` | não | array de string | default=["single", "full"] |  |
| `full_profiles` | não | array de object |  |  |
| `faces` | não | object / null |  |  |
| `full_profile` | não | string | default="image-full-v1" |  |
| `full_limits` | não | object | default={"max_queries": 3, "max_regions": 4, "max_calls": 32, "deadline_seconds": 900}; additionalProperties=true |  |

Esquema JSON completo:

```json
{
  "properties": {
    "enabled": {
      "type": "boolean",
      "title": "Enabled"
    },
    "provider": {
      "type": "string",
      "title": "Provider"
    },
    "model_id": {
      "type": "string",
      "title": "Model Id"
    },
    "revision": {
      "type": "string",
      "title": "Revision"
    },
    "device_requested": {
      "type": "string",
      "title": "Device Requested"
    },
    "device_resolved": {
      "type": "string",
      "title": "Device Resolved"
    },
    "torch_available": {
      "type": "boolean",
      "title": "Torch Available"
    },
    "cuda_available": {
      "type": "boolean",
      "title": "Cuda Available"
    },
    "cuda_device_name": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Cuda Device Name"
    },
    "dependencies_installed": {
      "type": "boolean",
      "title": "Dependencies Installed"
    },
    "model_downloaded": {
      "type": "boolean",
      "title": "Model Downloaded"
    },
    "model_loaded": {
      "type": "boolean",
      "title": "Model Loaded"
    },
    "trust_remote_code": {
      "type": "boolean",
      "title": "Trust Remote Code"
    },
    "reason": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Reason"
    },
    "max_image_size_mb": {
      "type": "integer",
      "title": "Max Image Size Mb",
      "default": 10
    },
    "caption_tasks": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "title": "Caption Tasks",
      "default": [
        "<MORE_DETAILED_CAPTION>",
        "<DETAILED_CAPTION>",
        "<CAPTION>"
      ]
    },
    "default_caption_task": {
      "type": "string",
      "title": "Default Caption Task",
      "default": "<MORE_DETAILED_CAPTION>"
    },
    "tasks": {
      "items": {
        "$ref": "#/components/schemas/VisionTaskInfo"
      },
      "type": "array",
      "title": "Tasks"
    },
    "generation_schema": {
      "additionalProperties": true,
      "type": "object",
      "title": "Generation Schema"
    },
    "generation_defaults": {
      "additionalProperties": true,
      "type": "object",
      "title": "Generation Defaults"
    },
    "analysis_modes": {
      "items": {
        "type": "string"
      },
      "type": "array",
      "title": "Analysis Modes",
      "default": [
        "single",
        "full"
      ]
    },
    "full_profiles": {
      "items": {
        "additionalProperties": true,
        "type": "object"
      },
      "type": "array",
      "title": "Full Profiles"
    },
    "faces": {
      "anyOf": [
        {
          "additionalProperties": true,
          "type": "object"
        },
        {
          "type": "null"
        }
      ],
      "title": "Faces"
    },
    "full_profile": {
      "type": "string",
      "title": "Full Profile",
      "default": "image-full-v1"
    },
    "full_limits": {
      "additionalProperties": true,
      "type": "object",
      "title": "Full Limits",
      "default": {
        "max_queries": 3,
        "max_regions": 4,
        "max_calls": 32,
        "deadline_seconds": 900
      }
    }
  },
  "type": "object",
  "required": [
    "enabled",
    "provider",
    "model_id",
    "revision",
    "device_requested",
    "device_resolved",
    "torch_available",
    "cuda_available",
    "dependencies_installed",
    "model_downloaded",
    "model_loaded",
    "trust_remote_code"
  ],
  "title": "VisionCapabilitiesResponse",
  "description": "Resposta de `GET /images/capabilities`.\n\nRespondida pelo worker de visão, não pela API: a única resposta que vale\nalguma coisa descreve o processo que realmente carrega o modelo."
}
```

<a id="model-visiongenerationoptions"></a>

### VisionGenerationOptions

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `max_new_tokens` | não | integer / null | default=null | Limite de tokens gerados (contexto do checkpoint integrado: 1024); omitido usa a configuração do worker. |
| `num_beams` | não | integer / null | default=null | Número de candidatos na busca; omitido usa a configuração do worker. |
| `do_sample` | não | boolean | default=false | Amostrar o próximo token em vez de usar busca determinística. |
| `temperature` | não | number | default=1.0; maximum=2; exclusiveMinimum=0 | Variação da amostragem; utilizada quando do_sample=true. |
| `top_p` | não | number | default=1.0; maximum=1; exclusiveMinimum=0 | Fração acumulada de probabilidade na amostragem. |
| `top_k` | não | integer | default=50; minimum=0; maximum=100 | Quantidade de candidatos na amostragem; zero não limita. |
| `repetition_penalty` | não | number | default=1.0; minimum=0.5; maximum=3 | Penalidade de tokens repetidos. |
| `length_penalty` | não | number | default=1.0; minimum=-2; maximum=2 | Preferência por sequências longas na busca por beams. |
| `no_repeat_ngram_size` | não | integer | default=0; minimum=0; maximum=20 | Impedir repetição de sequências deste tamanho; zero desativa. |
| `early_stopping` | não | boolean / string | default=false | Critério de parada da busca por beams. |

Esquema JSON completo:

```json
{
  "additionalProperties": false,
  "properties": {
    "max_new_tokens": {
      "anyOf": [
        {
          "maximum": 1024,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "description": "Limite de tokens gerados (contexto do checkpoint integrado: 1024); omitido usa a configuração do worker.",
      "title": "Max New Tokens"
    },
    "num_beams": {
      "anyOf": [
        {
          "maximum": 8,
          "minimum": 1,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "description": "Número de candidatos na busca; omitido usa a configuração do worker.",
      "title": "Num Beams"
    },
    "do_sample": {
      "default": false,
      "description": "Amostrar o próximo token em vez de usar busca determinística.",
      "title": "Do Sample",
      "type": "boolean"
    },
    "temperature": {
      "default": 1.0,
      "description": "Variação da amostragem; utilizada quando do_sample=true.",
      "exclusiveMinimum": 0,
      "maximum": 2,
      "title": "Temperature",
      "type": "number"
    },
    "top_p": {
      "default": 1.0,
      "description": "Fração acumulada de probabilidade na amostragem.",
      "exclusiveMinimum": 0,
      "maximum": 1,
      "title": "Top P",
      "type": "number"
    },
    "top_k": {
      "default": 50,
      "description": "Quantidade de candidatos na amostragem; zero não limita.",
      "maximum": 100,
      "minimum": 0,
      "title": "Top K",
      "type": "integer"
    },
    "repetition_penalty": {
      "default": 1.0,
      "description": "Penalidade de tokens repetidos.",
      "maximum": 3,
      "minimum": 0.5,
      "title": "Repetition Penalty",
      "type": "number"
    },
    "length_penalty": {
      "default": 1.0,
      "description": "Preferência por sequências longas na busca por beams.",
      "maximum": 2,
      "minimum": -2,
      "title": "Length Penalty",
      "type": "number"
    },
    "no_repeat_ngram_size": {
      "default": 0,
      "description": "Impedir repetição de sequências deste tamanho; zero desativa.",
      "maximum": 20,
      "minimum": 0,
      "title": "No Repeat Ngram Size",
      "type": "integer"
    },
    "early_stopping": {
      "anyOf": [
        {
          "type": "boolean"
        },
        {
          "const": "never",
          "type": "string"
        }
      ],
      "default": false,
      "description": "Critério de parada da busca por beams.",
      "title": "Early Stopping"
    }
  },
  "title": "VisionGenerationOptions",
  "type": "object"
}
```

<a id="model-visionmodelinfo"></a>

### VisionModelInfo

Qual modelo, em qual revisão e em qual device produziu esta resposta.

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `model_id` | sim | string |  |  |
| `revision` | sim | string |  |  |
| `device` | sim | string |  |  |
| `dtype` | sim | string |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "model_id": {
      "type": "string",
      "title": "Model Id"
    },
    "revision": {
      "type": "string",
      "title": "Revision"
    },
    "device": {
      "type": "string",
      "title": "Device"
    },
    "dtype": {
      "type": "string",
      "title": "Dtype"
    }
  },
  "type": "object",
  "required": [
    "model_id",
    "revision",
    "device",
    "dtype"
  ],
  "title": "VisionModelInfo",
  "description": "Qual modelo, em qual revisão e em qual device produziu esta resposta."
}
```

<a id="model-visiontaskinfo"></a>

### VisionTaskInfo

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `task` | sim | string | enum=["<CAPTION>", "<DETAILED_CAPTION>", "<MORE_DETAILED_CAPTION>", "<OCR>", "<OCR_WITH_REGION>", "<OD>", "<DENSE_REGION_CAPTION>", "<REGION_PROPOSAL>", "<CAPTION_TO_PHRASE_GROUNDING>", "<REFERRING_EXPRESSION_SEGMENTATION>", "<REGION_TO_SEGMENTATION>", "<OPEN_VOCABULARY_DETECTION>", "<REGION_TO_CATEGORY>", "<REGION_TO_DESCRIPTION>", "<REGION_TO_OCR>"] |  |
| `label` | sim | string |  |  |
| `output` | sim | string | enum=["text", "ocr", "boxes", "polygons", "mixed"] |  |
| `input` | sim | string | enum=["none", "text", "region"] |  |

Esquema JSON completo:

```json
{
  "properties": {
    "task": {
      "type": "string",
      "enum": [
        "<CAPTION>",
        "<DETAILED_CAPTION>",
        "<MORE_DETAILED_CAPTION>",
        "<OCR>",
        "<OCR_WITH_REGION>",
        "<OD>",
        "<DENSE_REGION_CAPTION>",
        "<REGION_PROPOSAL>",
        "<CAPTION_TO_PHRASE_GROUNDING>",
        "<REFERRING_EXPRESSION_SEGMENTATION>",
        "<REGION_TO_SEGMENTATION>",
        "<OPEN_VOCABULARY_DETECTION>",
        "<REGION_TO_CATEGORY>",
        "<REGION_TO_DESCRIPTION>",
        "<REGION_TO_OCR>"
      ],
      "title": "Task"
    },
    "label": {
      "type": "string",
      "title": "Label"
    },
    "output": {
      "type": "string",
      "enum": [
        "text",
        "ocr",
        "boxes",
        "polygons",
        "mixed"
      ],
      "title": "Output"
    },
    "input": {
      "type": "string",
      "enum": [
        "none",
        "text",
        "region"
      ],
      "title": "Input"
    }
  },
  "type": "object",
  "required": [
    "task",
    "label",
    "output",
    "input"
  ],
  "title": "VisionTaskInfo"
}
```

<a id="model-webhookinfo"></a>

### WebhookInfo

Entrega do webhook de conclusão (callback_url) do job

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `url_host` | não | string / null |  |  |
| `status` | não | string | default="pending"; enum=["pending", "delivered", "failed"] |  |
| `attempts` | não | integer | default=0 |  |
| `last_http_status` | não | integer / null |  |  |
| `last_error` | não | string / null |  |  |
| `last_attempt_at` | não | string (date-time) / null |  |  |
| `delivered_at` | não | string (date-time) / null |  |  |
| `delivery_id` | não | string / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "url_host": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Url Host"
    },
    "status": {
      "type": "string",
      "enum": [
        "pending",
        "delivered",
        "failed"
      ],
      "title": "Status",
      "default": "pending"
    },
    "attempts": {
      "type": "integer",
      "title": "Attempts",
      "default": 0
    },
    "last_http_status": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Last Http Status"
    },
    "last_error": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Last Error"
    },
    "last_attempt_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Last Attempt At"
    },
    "delivered_at": {
      "anyOf": [
        {
          "type": "string",
          "format": "date-time"
        },
        {
          "type": "null"
        }
      ],
      "title": "Delivered At"
    },
    "delivery_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Delivery Id"
    }
  },
  "type": "object",
  "title": "WebhookInfo",
  "description": "Entrega do webhook de conclusão (callback_url) do job"
}
```

<a id="model-when"></a>

### When

| Campo | Obrigatório | Tipo | Padrões/limites | Descrição |
| --- | --- | --- | --- | --- |
| `min_wait_seconds` | não | integer / null |  |  |
| `min_backlog` | não | integer / null |  |  |

Esquema JSON completo:

```json
{
  "properties": {
    "min_wait_seconds": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 604800.0,
          "minimum": 0.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Min Wait Seconds"
    },
    "min_backlog": {
      "anyOf": [
        {
          "type": "integer",
          "maximum": 100000.0,
          "minimum": 1.0
        },
        {
          "type": "null"
        }
      ],
      "title": "Min Backlog"
    }
  },
  "additionalProperties": false,
  "type": "object",
  "title": "When"
}
```
