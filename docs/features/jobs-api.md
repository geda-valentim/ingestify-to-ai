# Jobs: ciclo de vida e consulta

> Verificado contra o código em 2026-10-04. Fonte da verdade:
> [backend/api/routes.py](../../backend/api/routes.py),
> [backend/api/deps.py](../../backend/api/deps.py),
> [backend/shared/schemas.py](../../backend/shared/schemas.py).

## O que é um job

Toda operação assíncrona do Ingestify (conversão, transcrição, visão) cria um **job MAIN**
com um `job_id` (UUID). PDFs com 2+ páginas geram jobs filhos:

```
MAIN ─┬─ SPLIT   (divide o PDF)
      ├─ PAGE 1..N (uma conversão por página, em paralelo)
      └─ MERGE   (junta as páginas)
```

- **MySQL** (tabelas `jobs`, `pages`, `job_tags`) é a fonte da verdade de **existência,
  dono e histórico**. Só o MAIN tem linha em `jobs`; páginas têm linha em `pages`
  (com `page_job_id`); SPLIT e MERGE existem apenas no Redis.
- **Redis** guarda o status ao vivo (`job:{id}:status`, TTL 24 h) e o resultado
  (`job:{id}:result`, TTL `RESULT_TTL_SECONDS` = 1 h).
- **Elasticsearch** guarda o Markdown final (`job_results`) e por página
  (`page_results`) sem TTL — é de lá que `/result` lê primeiro.

Detalhes de armazenamento: [storage-and-retention.md](storage-and-retention.md).

### Status

| API | MySQL (`JobStatus`) | Observação |
|---|---|---|
| `queued` | `PENDING` | Recém-criado. |
| `processing` | `PROCESSING` | |
| `completed` | `COMPLETED` | |
| `failed` | `FAILED` | Pode voltar a `processing` se o Celery fizer retry. |
| `cancelled` | `CANCELLED` | Existe no enum, mas nenhum endpoint cancela jobs. |

### Progresso (job MAIN de PDF dividido)

`10%` ao iniciar → `20 + int(páginas_concluídas / total * 70)` conforme as páginas
terminam → `100%` quando o merge conclui. Documentos não divididos vão de 10 → 80 → 90 → 100.
Com `describe_images`/`ocr_images` o job fica `processing` depois do merge (ou da
conversão) em 90 → 99% enquanto as figuras passam pelo worker de visão
(`stage: describing_figures`, `figures_done`/`figures_total`) e só então vai a 100%
(ver [conversion.md](conversion.md#descrição-e-ocr-das-figuras-describe_images-ocr_images)).

## Autorização

Todos os endpoints abaixo exigem autenticação. Os que recebem `{job_id}` passam por
`get_owned_job` ([deps.py](../../backend/api/deps.py)):

- O dono é sempre resolvido no **MySQL**; para jobs filhos, sobe-se até o MAIN
  (via `pages.page_job_id` ou `parent_job_id`).
- Job inexistente **e** job de outro usuário devolvem o mesmo `404 "Job not found"`
  (texto; em português, `"Job não encontrado"`, com `Accept-Language: pt-BR`; sem enumeração).
- O dono registrado no Redis (`job:{id}:owner`) só é consultado quando o MySQL não conhece
  o job, e só autoriza com igualdade explícita.

## Endpoints

| Método e caminho | Para quê |
|---|---|
| `GET /jobs` | Lista os jobs MAIN do usuário (paginação e filtros). |
| `GET /jobs/{job_id}` | Status de qualquer job (MAIN, SPLIT, PAGE, MERGE). |
| `GET /jobs/{job_id}/result` | Resultado (Markdown) de um MAIN ou de um PAGE. |
| `GET /webhooks/signing-secret` | Segredo com que se verifica a assinatura do webhook de conclusão (`callback_url`). |
| `GET /jobs/{job_id}/pages` | Lista de páginas com status e `job_id` de cada uma. |
| `GET /jobs/{job_id}/pages/{n}/status` | Status da página `n` (1-indexada). |
| `GET /jobs/{job_id}/pages/{n}/result` | Markdown da página `n`. |
| `GET /jobs/{job_id}/pages/{n}/pdf` | URL pré-assinada (15 min) do PDF da página `n`. |
| `POST /jobs/{job_id}/pages/{n}/retry` | Reprocessa uma página `failed` (máx. 3 vezes). |
| `PUT /jobs/{job_id}/tags` | Substitui as tags (ver [tags.md](tags.md)). |
| `DELETE /jobs/{job_id}` | Apaga o job. |
| `GET /jobs/{job_id}/transcript/partial` | Só para transcrições (fora do escopo deste doc). |

### `GET /jobs`

Lista do **MySQL**, do mais recente para o mais antigo; para jobs `queued`/`processing`
o status e o progresso vêm do Redis.

| Query | Padrão | Descrição |
|---|---|---|
| `limit` | `50` | Limitado a 1..100. |
| `offset` | `0` | |
| `status` | — | `queued`, `processing`, `completed`, `failed`, `cancelled` (outro valor: `422`). |
| `job_type` | `main` | `main` ou `all` (inclui qualquer `job_type` com linha em `jobs`). |
| `tag` | — | Repetível; `?tag=a&tag=b` exige as duas (E). |
| `q` | — | Busca `ILIKE` em `name` e `filename` (não no conteúdo; para isso, [search.md](search.md)). |
| `kind` | — | `document`, `transcription` (`source_type=audio`) ou `image` (`source_type=image`). |
| `engine` | — | **Só administradores** (`platform.routing.read`): jobs com ao menos uma tentativa no motor (`local`, `modal_1`…). |
| `worker` | — | **Só administradores**: jobs com ao menos uma tentativa nesse worker (nó Celery local ou container remoto, o rótulo de `GET /admin/engines/workers`). Com `engine`, as duas condições valem para a mesma tentativa. |
| `owner` | `me` | `me`: só os jobs do próprio usuário. `all` (**só administradores**): os jobs de todos os usuários, cada um com `owner: {id, email}`. Outro valor: `422 JOB_OWNER_INVALID`. |

Resposta: `{total, limit, offset, jobs[], counts}`. `counts` traz `all` e um contador por
status, com os demais filtros aplicados (antes do filtro de status). Cada item tem
`job_id, type, status, progress, name, filename, kind, source_type, mime_type,
file_size_bytes, tags, error, created_at, completed_at` e, para PDFs divididos,
`total_pages` e `pages_completed`.

**Onde rodou (administradores).** `engine` e `worker` leem o ledger `engine_usage`
(`kind=job`, pelo `job_id`; as tentativas das páginas levam o `job_id` do pai), num
`EXISTS` sobre `ix_usage_job`. Quem não tem `platform.routing.read` recebe `403
JOB_FILTER_FORBIDDEN` (a interface nem envia os parâmetros). O filtro só estreita: sem
`owner=all`, a lista continua com os jobs do próprio usuário, também para administradores. Para quem
tem a permissão, cada item traz `ran_on: {engine, adapter_type, worker, at}` da última
tentativa (uma consulta agrupada por página), ou `null` para um job que não passou por
rota de motor (o caminho direto não grava tentativas). Na tela **Jobs**, o administrador
vê o seletor **Worker** (motores e seus workers dos últimos 7 dias, de `GET
/admin/engines/workers`; as contagens são da plataforma inteira), guardado na URL
(`?engine=&worker=`), e um selo com o motor e o worker de cada job.

**Todos os usuários (administradores).** `owner=all` exige a mesma permissão
(`platform.routing.read`; sem ela, `403 JOB_FILTER_FORBIDDEN`) e tira o filtro de dono da
consulta; os demais filtros continuam valendo, e `total` e `counts` passam a ser da
plataforma inteira. Cada item traz `owner: {id, email}` (um `LEFT JOIN` em `users` na
mesma consulta da página; `null` se o dono foi removido). `project_id` e `folder_id`
continuam sendo um projeto ou pasta do próprio chamador (alheio: 404). É uma listagem
de metadados para operar a plataforma, não acesso aos jobs: detalhe, resultado, download
e as ações de um job de outro usuário continuam respondendo 404. Na tela **Jobs**, o
seletor **Usuários** (`?owner=all`) mostra a coluna do dono; as linhas de outros
usuários não abrem o detalhe nem têm ações. Custo: sem o filtro por `user_id`, a página
usa o índice de `jobs.created_at`, mas `total` e `counts` contam a tabela inteira a cada
atualização da lista.

```bash
curl -H "X-API-Key: $INGESTIFY_API_KEY" \
  "http://localhost:8000/jobs?kind=document&status=completed&tag=financeiro&limit=20"
```

### `GET /jobs/{job_id}`

Lê o status do **Redis** (se expirou — 24 h — responde `404 "Job not found or
expired"` (`"Job não encontrado ou expirado"` com `Accept-Language: pt-BR`), mesmo que o job exista no MySQL e o resultado esteja no Elasticsearch).
Datas e nome vêm do MySQL quando existem.

Para jobs MAIN de PDF dividido, inclui `total_pages`, `pages_completed`, `pages_failed`,
`pages[]` (cada um com `page_number, job_id, status, url, error_message, retry_count`) e
`child_jobs` (`split_job_id`, `page_job_ids[]`, `merge_job_id`). Páginas ainda não criadas
pelo split aparecem como `queued` com `job_id: null`.

Paginação da lista de páginas: `?page_limit=50&page_offset=0` (sem `page_limit`, todas).

Arquivos de origem (o original e, num PDF dividido, os PDFs por página), lidos do MySQL,
nunca do Redis:

- `source_available` (bool): algum ainda existe (`Job.minio_upload_path`, `Page.minio_page_path`
  ou cópia local em `{TEMP_STORAGE_PATH}/uploads|audio/{job_id}/` ou no diretório de
  trabalho `{TEMP_STORAGE_PATH}/{job_id}/`, onde fica o download de URL). `false` depois
  de `purge_source` ou de `DELETE /jobs/{job_id}/source`, e para jobs filhos.
- `source_deleted_at` (datetime UTC ou `null`): quando foram apagados.
- `source_deletable` (bool): `DELETE /jobs/{job_id}/source` pode rodar agora (há arquivo e
  nada pendente: nem o job, nem retry automático, nem página `pending`/`processing`).

Imagens da conversão (`image_mode=referenced` / `page_images=true`; ver
[conversion.md](conversion.md#imagens-do-documento-image_mode-page_images)), também do MySQL:

- `assets_available` (bool): o job tem imagens e elas ainda podem ser baixadas.
- `assets_expire_at` (datetime UTC ou `null`): quando a task periódica vai apagá-las (só com
  `purge_source=true`: `ASSET_RETENTION_SECONDS` depois do fim do job); `null` = duram o
  mesmo que o job.

Jobs de imagem (`/images/*`): `source_available` é `true` enquanto alguma cópia da imagem
original existe — o handoff `{TEMP_STORAGE_PATH}/images/{job_id}/`, o original e a prévia
da Full Analysis/rostos (`ImageAnalysisRun.source_path`/`preview_path`) ou um resultado
nativo que ainda embute a imagem. Um job nativo que falhou já não tem nenhuma (a task apaga
o handoff), então responde `false` mesmo sem `purge_source`. Ver
[vision.md](vision.md#guardar-ou-apagar-a-imagem-original-purge_source).

`configuration` (`{operation, options, provider, model}`, do MySQL) é o pedido gravado do
job. Num job de imagem criado com `output_format=markdown`, `configuration.options` inclui
`"output_format": "markdown"` (o padrão de `GET /jobs/{job_id}/result`); sem a opção, ou com
`json`, a chave não aparece. Num job de transcrição, `options.output_format` é o formato
pedido no `/transcribe`.

`status` de um PDF dividido cujas páginas terminaram todas, com alguma falha definitiva,
é **`partial`** (com `error_message` "N de M páginas falharam…"), não mais `processing`
para sempre. Entre tentativas automáticas de `process_conversion` o job aparece `queued`
(com o erro da tentativa), e só fica `failed` na última.

### `GET /jobs/{job_id}/result`

1. Status do Redis: `queued`/`processing` → `400`; `failed` → `500` com o erro.
2. Resultado do **Elasticsearch** (`job_results`); se não houver, do Redis
   (`job:{id}:result`); se nenhum, `404`.

Resposta: `{job_id, type, status: "completed", result: {markdown, metadata, assets,
assets_skipped}, completed_at}` e, para jobs PAGE, `page_number` e `parent_job_id`. O
parâmetro `?format=` vale para transcrições (`markdown`, `vtt`, `srt`, `txt`, `json`; sem
ele, o `output_format` do `/transcribe`) e para jobs de imagem (`/images/*`): `json` ou
`markdown` (`text/markdown; charset=utf-8`, renderizado por
`backend/shared/vision_markdown.py`); sem ele vale o `output_format` com que o job de
imagem foi criado (padrão `json`). Num job de imagem, `vtt`/`srt`/`txt` respondem `422`
`IMAGE_RESULT_FORMAT_UNSUPPORTED`; um formato desconhecido responde `422`
`RESULT_FORMAT_INVALID` (`detail.code`/`message` do catálogo de erros). Ver
[vision.md](vision.md#saída-em-markdown-output_format). Até a API 1.3.0,
`?format=markdown` num job de imagem devolvia o envelope JSON; quem lia JSON deve usar
`?format=json`. Um formato inválido responde `detail` como objeto do catálogo (antes,
string). `assets`/`assets_skipped` vêm de
`jobs.assets_manifest` (o Elasticsearch guarda só o Markdown) e são `null` num job sem
`image_mode`/`page_images`; o resultado de um job PAGE traz as imagens da própria página.
Com `describe_images`/`ocr_images`: `figures_described`, `figures_ocr`, `figures_skipped`
(inteiros, por posição de figura; `null` sem as opções, lidos de `metadata.figures`) e,
em cada asset, `description` / `ocr_text` (`null` quando não pedidos ou ausentes).

```bash
curl -H "X-API-Key: $INGESTIFY_API_KEY" http://localhost:8000/jobs/$JOB_ID/result \
  | jq -r .result.markdown > saida.md
```

```bash
# job de imagem: o resultado renderizado em Markdown
curl -H "X-API-Key: $INGESTIFY_API_KEY" "http://localhost:8000/jobs/$JOB_ID/result?format=markdown" > imagem.md
```

### Páginas

- `GET /jobs/{id}/pages` — do MySQL (`pages`); se não houver linhas, cai para o Redis.
  `404` se o job não tem páginas (documento não dividido).
- `GET /jobs/{id}/pages/{n}/status` e `.../result` — dispensam conhecer o `page_job_id`.
  O resultado vem do Elasticsearch (`page_results`) ou, em fallback, do Redis.
- `GET /jobs/{id}/pages/{n}/pdf` — devolve **JSON**, não redirect:
  `{job_id, page_number, url, expires_in: 900, expires_at}`. A `url` é assinada para o
  host que o navegador usa (`MINIO_PUBLIC_ENDPOINT`, ou o host da requisição) e não aceita
  parâmetros extras na query string (invalidaria a assinatura → `403` no MinIO).
  Depois de `purge_source` / `DELETE /jobs/{id}/source`: `410` com
  `{"code": "SOURCE_PURGED", "message": "...apagados em DD/MM/AAAA HH:MM UTC...", "source_deleted_at"}`.
- `POST /jobs/{id}/pages/{n}/retry` — só para página `failed` e com `retry_count < 3`.
  Procura o PDF original primeiro (cópia local, download de URL no diretório de trabalho,
  ou restaurado de `ingestify-uploads`); sem ele responde `409`
  `{"code": "SOURCE_NOT_AVAILABLE"}` **sem mudar nada** (a página continua `failed`, o
  `retry_count` não sobe). Com ele, a página vai a `pending` e o job MAIN volta a
  `processing` até a página assentar (`completed` depois do merge, ou `partial` de novo).
  Se o enfileiramento falhar, página e job voltam ao que eram (`500`). Resposta inclui
  `new_page_job_id`, `retry_count` e `retry_limit: 3`.

### `GET /jobs/{job_id}/assets/{name}`

Devolve o PNG de uma imagem extraída (`kind: picture`) ou de uma página renderizada
(`kind: page`). Autorização `jobs.read` (a mesma de `GET /jobs/{id}`; job de outro usuário
→ `404`). `job_id` é sempre o job principal, também num PDF dividido.

- `name` precisa estar em `assets` do job (`jobs.assets_manifest`) e casar com
  `p\d{4}-(img\d{2,}|page)-[0-9a-f]{12}\.png`; qualquer outro nome — caminho, `..`, nome
  bem formado que não é do job — responde `404 {"code": "ASSET_NOT_FOUND"}` sem tocar o
  armazenamento.
- `200`: `Content-Type: image/png`, `Content-Length`, `ETag: "<sha256>"`,
  `Cache-Control: private, max-age=3600`, `X-Content-Type-Options: nosniff`; corpo em
  streaming do MinIO (`assets/{job_id}/{name}` no bucket de resultados).
- `304` com `If-None-Match` igual ao ETag.
- `410 {"code": "SOURCE_PURGED", "cause": "ASSETS_PURGED", "assets_deleted_at", ...}`
  depois que as imagens foram apagadas (`DELETE /jobs/{id}/source`, ou retenção vencida
  com `purge_source=true`).
- `503 {"code": "ASSET_STORAGE_UNAVAILABLE"}` com o MinIO fora.

```bash
curl -H "X-API-Key: $INGESTIFY_API_KEY" -o figura.png \
  http://localhost:8000/jobs/$JOB_ID/assets/p0001-img01-3f2a9c1b7d4e.png
```

### `DELETE /jobs/{job_id}`

Remove, nesta ordem: o resultado e as páginas no Elasticsearch; os arquivos de origem
(o original no bucket onde ele está — `ingestify-uploads` ou `ingestify-audio` —, os PDFs
por página e as cópias locais); as imagens da conversão (`ingestify-results/assets/{job_id}/`);
para transcrições, as legendas no MinIO; as linhas do MySQL (`jobs` filhos, `pages`, o MAIN —
`job_tags` cai por cascade); e as chaves do Redis (MAIN, SPLIT, PAGEs, MERGE e o índice
`user:{id}:jobs`). Responde `{message, job_id, deleted_at}`.

**Lacuna:** os Markdown por página (`ingestify-results/results/{job_id}/…`) permanecem
no MinIO.

### `DELETE /jobs/{job_id}/source`

Apaga os **arquivos de origem** — o enviado (documento, áudio ou vídeo) e, num PDF
dividido, os PDFs por página — mantendo o job e o resultado (Markdown do documento e das
páginas, transcrições): os objetos no MinIO (`ingestify-uploads` para `uploads/…`,
`ingestify-audio` para `audio/…`, `ingestify-pages/pages/{job_id}/`) e as cópias locais;
zera `Job.minio_upload_path`/`Page.minio_page_path` e grava `source_deleted_at`.
Autorização `jobs.delete`. O job é travado (`SELECT … FOR UPDATE`) junto com o retry de
página, então um retry não começa entre a checagem e o apagamento.

| Resposta | Quando |
|---|---|
| `200 {"job_id", "source_deleted": true, "source_deleted_at", "assets_deleted"}` | apagado |
| `404` | job inexistente, de outro usuário, job filho, ou sem arquivos de origem nem imagens (já apagados) |
| `409 {"code": "JOB_STILL_PROCESSING", "message": ...}` | o job está `queued`/`processing` (inclui um retry automático agendado, que espera como `queued`), ou alguma página está `pending`/`processing` (retry de página, ou retry automático de página) |
| `503 {"code": "SOURCE_DELETE_FAILED", ...}` | o MinIO recusou; o que não foi apagado continua referenciado (chamar de novo termina) |

Jobs de imagem: apaga toda cópia da imagem original que resta — o handoff local,
`images/{job_id}/source` e `images/{job_id}/preview/` (bucket de resultados) e a imagem
embutida no resultado guardado (`image.image_base64` vira `null` no MinIO e no Redis; o
relatório da Full Analysis é regravado sob o novo hash) — e mantém o resultado da
inferência. `409` enquanto o job está `queued`/`processing`.

Conversão com imagens (`image_mode`/`page_images`): apaga primeiro `assets/{job_id}/` e grava
`assets_deleted_at` num commit próprio (`assets_deleted: true` na resposta); depois retoma o
lock, confere de novo se há algo pendente (`409`) e apaga a origem. Se a origem falhar
(`503`), as imagens já constam como apagadas (`410`, nunca `404`) e chamar de novo termina.
Funciona mesmo depois que o purge já levou o original (as imagens ficam
`ASSET_RETENTION_SECONDS` para download): aí responde `source_deleted: false`,
`assets_deleted: true`.

Depois disso o retry de página responde `409 SOURCE_NOT_AVAILABLE`, o PDF de página `410
SOURCE_PURGED` e as imagens `410 SOURCE_PURGED` (`cause: ASSETS_PURGED`). Para apagar automaticamente quando o job terminar, use
`purge_source=true` no `/upload`, `/convert`, `/transcribe` (ver
[conversion.md](conversion.md#guardar-ou-apagar-o-arquivo-original-purge_source)) ou em
qualquer rota `/images/*` (ver
[vision.md](vision.md#guardar-ou-apagar-a-imagem-original-purge_source)).

## Níveis de serviço (`service_tier`)

Cada pedido pode escolher um nível de serviço. O nível decide a ordem na fila, quanto tempo o item
pode esperar e, na visão, para qual motor ele pode ir.

Isso vale quando os níveis estão ligados no servidor (`ENGINE_SERVICE_TIERS_ENABLED=true`) e a
funcionalidade tem uma rota de motores ativa. Sem isso, o pedido roda como `standard` (níveis
desligados) ou na fila de sempre (sem rota): o nível fica registrado, mas não muda a ordem nem o
prazo. Exceção: `/images/analyze` (e `/images/analyze/upload`) roda na hora, sem fila. Ali o nível é
aceito e aparece na resposta, mas não muda a prioridade, o prazo nem o motor.

| Nível | Fila | Espera máxima | Para que serve |
|---|---|---|---|
| `priority` | sai primeiro (3) | a da rota (padrão 6 h) | Exige a permissão `engines.service_tier.priority` e pesa ×2 no teto de gasto remoto. |
| `standard` | normal (5) | a da rota (padrão 6 h) | O padrão. Use quando alguém espera o resultado. |
| `flex` | sai por último (7) | padrão 12 h; a rota pode mudar | Lotes, reprocessamento e backfill: trabalho que pode esperar horas. |
| `auto` | — | — | Usa o `default_service_tier` da API key e, sem ele, `standard`. |

### Como pedir

- Mande `service_tier` como campo de formulário em `/upload`, `/convert` e `/transcribe`. Nas
  rotas de imagem, mande no corpo JSON de `/images/describe`, `/images/ocr`, `/images/analyze` e
  `/images/faces`, ou como campo de formulário nas versões com arquivo
  (`/images/describe/upload`, `/images/ocr/upload`, `/images/analyze/upload` e
  `/images/faces/upload`). A query string não é aceita.
- `flex` só existe sem espera. `/upload`, `/convert` e `/transcribe` já são assíncronos e não têm
  `wait`: não mande nada a mais. Nas rotas de imagem, mande `wait=false`. Em `/images/describe` e
  `/images/ocr` (e nas versões `/upload`) o padrão é `wait=true`, então ali o `wait=false` é
  obrigatório. Com os níveis ligados, `flex` com espera responde `422 SERVICE_TIER_REQUIRES_ASYNC`;
  com os níveis desligados, o pedido é aceito e roda como `standard`.
- A resposta traz o nível aplicado em `service_tier` e o pedido em `service_tier_requested`.
  `GET /jobs/{job_id}` e `GET /jobs` também trazem `service_tier`.
- Erros: `422 SERVICE_TIER_INVALID` (valor fora da lista) e, com os níveis ligados,
  `403 SERVICE_TIER_NOT_ALLOWED` (`priority` sem permissão; com os níveis desligados, o pedido roda
  como `standard`). Em `/images/*` o código vem em `error_code`; nas outras rotas, em
  `detail.code`.

### O caminho de um item `flex`

1. A API cria o job e responde na hora com o `job_id`.
2. O item entra na fila com a prioridade mais baixa. O worker local atende todos os níveis, mas
   sempre pega `priority` e `standard` antes.
3. **Para qual motor o item vai depende da rota ativa da funcionalidade**, que o operador
   configura: um passo pode aceitar todos os níveis ou só alguns (`tiers`). As regras abaixo
   descrevem as rotas desta instalação em 2026-12; outra rota pode mandar `flex` para outro motor.
4. **Visão (`/images/describe`, `/images/ocr` e as versões `/upload`):** além do local, a rota tem
   um passo só para `flex` (uma sessão Colab com GPU T4). Ele abre a sessão quando há 50 itens `flex` esperando ou
   quando o mais antigo espera 15 min. Processa blocos de até 64 imagens e fecha depois de 2 min sem
   trabalho. Se a sessão falhar, os itens voltam para a fila sem se perder. Por isso, mande os lotes
   `flex` de visão juntos, não um de cada vez.
5. **Documentos, transcrição e faces:** não há passo só para `flex`. O item vai para os mesmos
   motores que um `standard` (o local e, se a rota tiver, um passo remoto que aceite todos os
   níveis), mas sempre depois dos itens `standard` e `priority`.
6. Com rota ativa, se o item esperar mais que o prazo do `flex` (padrão 12 h), o job falha com `QUEUE_WAIT_EXCEEDED`. Trate essa falha como
   reenviável.

Não há estado novo nem resultado parcial por causa do nível: os estados são os de [Status](#status).
Também não há prazo garantido. Com a fila vazia, um `flex` sai tão rápido quanto um `standard`.

### Recomendações para o cliente

- Use `callback_url` (abaixo) em vez de consultar o job em loop. Se consultar, aceite esperar até
  o prazo do `flex` (padrão 12 h).
- Separe no seu lado a fila do trabalho `flex` da fila do trabalho urgente, para um lote grande não
  segurar o resto.
- Registre o `service_tier` da resposta para conferir o nível aplicado.
- Enquanto os níveis estão desligados no servidor (`ENGINE_SERVICE_TIERS_ENABLED=false`), todo
  pedido válido roda como `standard`.

## Webhook de conclusão (`callback_url`)

Em vez de consultar o job em loop, passe `callback_url` (https) no `/upload`, `/convert` ou
`/transcribe`: quando o job principal termina, a plataforma envia um `POST` assinado com
`job.completed`, `job.failed` ou `job.partial` (só metadados; o Markdown se busca em
`GET /jobs/{job_id}/result`). O estado da entrega vem em `webhook` de `GET /jobs/{job_id}`
(`url_host`, `status`, `attempts`, `last_http_status`, `last_error`, `delivered_at`,
`delivery_id`). Contrato, assinatura e novas tentativas: [webhooks.md](webhooks.md).

## Configuração

| Variável | Default | Efeito |
|---|---|---|
| `WEBHOOK_SIGNING_SECRET` / `WEBHOOK_QUEUE` / `WEBHOOK_ALLOW_HTTP` | vazio / vazio / `false` | Webhook de conclusão; ver [webhooks.md](webhooks.md#configuração). |
| `RESULT_TTL_SECONDS` | `3600` | TTL de `job:{id}:result` no Redis. |
| `ASSET_RETENTION_SECONDS` | `3600` | Com `purge_source=true`, quanto tempo as imagens da conversão ficam depois do fim do job. |
| (fixo no código) | 24 h | TTL de `job:{id}:status`, `job:{id}:owner`, `job:{id}:pages:total`. |
| (fixo no código) | 15 min | Validade da URL de `/pages/{n}/pdf` (`PAGE_PDF_URL_TTL_SECONDS`). |
| (fixo no código) | 3 | Limite de retries manuais por página. |

## Idioma das mensagens

O texto de `message` segue `Accept-Language` (inglês por padrão, `pt-BR` sob pedido); o
`code` não muda. Ver [languages.md](languages.md).

## Limites e lacunas conhecidas

- Depois de 24 h o status sai do Redis. Para o job principal (a linha no MySQL),
  `GET /jobs/{id}` e `GET /jobs/{id}/result` usam o MySQL e servem o Markdown guardado no
  Elasticsearch. Se nada foi guardado, `/result` responde `404 RESULT_NOT_FOUND`. Jobs filhos
  (split, página, merge) não têm linha própria e continuam respondendo `404` depois de 24 h.
- Não há cancelamento de job.
- `GET /jobs/{id}/pages/{n}/status` devolve `job_id: "page-{n}"` quando a linha da página
  não tem `page_job_id` (esse valor não é um id endereçável).
