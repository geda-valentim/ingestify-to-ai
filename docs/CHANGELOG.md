# Changelog - Hierarquia de Jobs Implementada

> **Registro histórico (2025-10).** Não é mantido; para mudanças posteriores use `git log`. Observação: `workers/tasks_old.py`, citado abaixo, não existe (há um `workers/tasks.py.backup`). Exceção: mudanças de comportamento intencionais que uma spec manda registrar aqui entram na seção abaixo.

## 2026-12: API key só de transcrição (API 1.26.0)

**Por que é minor:** campo opcional, rota e códigos de erro novos. Chaves e sessões atuais não mudam.

**Novo**
- `scope` em `POST /api-keys` (#198, #200): com `"scope": "transcription"`, a chave só cria transcrições e só
  lê as transcrições da conta. Um áudio enviado por `/upload` ou `/convert` antes da 1.25.0 pode não aparecer
  para ela (404). Qualquer outra rota responde 403 `API_KEY_SCOPE_DENIED`, mesmo se o dono for
  administrador. Sem `scope`, a chave continua com o acesso completo do dono. O escopo não muda depois.
- `GET /api-keys` e as respostas de criação e edição trazem `scope` (nulo = acesso completo).
- `GET /api-keys/current` descreve a chave do próprio pedido. Com sessão de login, responde 400
  `API_KEY_REQUIRED`.
- Limite por chave com escopo: 120 pedidos por minuto e 60 envios ao `/transcribe` por hora, contando os
  recusados e os repetidos. Passado o limite, 429 `REQUEST_RATE_LIMITED` com `Retry-After`. As chaves sem escopo não têm esse limite.
- Tela `/api-keys` (#196): escolha entre acesso completo e só transcrição, e o acesso de cada chave na lista.

**Como a chave com escopo usa o `/transcribe`**
- Projeto e pasta precisam existir: um nome desconhecido responde 404, e nada é criado.
- Um arquivo repetido só devolve um job existente se ele já tem tudo o que o pedido pede. O job existente
  nunca é alterado; se algo difere, um job novo é criado.

**Mudança de comportamento**
- `POST /api-keys` responde 422 se receber `scopes`, ou `scope` em outra caixa (`Scope`): o nome do campo é
  `scope`. Outros campos desconhecidos continuam ignorados.

**Segurança (#197)**
- Os logs e as mensagens de erro que passam pela máscara perdem a query das URLs `http(s)` e o usuário e a
  senha de qualquer URL. O host e o caminho continuam.

**Implantação:** uma coluna nova, `api_keys.scope` (nula, sem backfill), criada na subida da API ou pela
migration `f7a60028c8e2`. Duas variáveis opcionais na API: `API_KEY_REQUESTS_PER_MINUTE` (120) e
`API_KEY_JOBS_PER_HOUR` (60). Rebuild das imagens do backend, incluindo `worker-live`, e do frontend;
recriação da API e de todos os workers antes de criar a primeira chave com escopo. Numa volta à versão
anterior, as chaves com escopo são recusadas (401) e nunca viram chaves completas. Sem redeploy dos motores
no Modal.

## 2026-12: queda de conexão com o motor remoto (API 1.25.1)

**Por que é patch:** correção interna; nenhuma rota, campo ou código muda para o cliente.

**Corrigido (#194)**
- Se a conexão com o motor remoto (Modal) cai enquanto um item é processado, o worker volta a consultar
  a mesma chamada até o prazo dela, em vez de enviar o item de novo.
- Uma chamada que ainda pode estar rodando quando a tentativa termina (prazo vencido, envio sem
  resposta) recebe um pedido de parada.
- Um arquivo que o worker não consegue ler do disco antes do envio passa a contar como tentativa do job.

**Interno (#189)**
- Base para API keys com escopo: o que uma key assim poderá acessar. Ainda não é possível criar nem usar
  uma; sessões e keys atuais continuam iguais.

**Implantação:** rebuild das imagens do backend e recriação da API e de todos os workers. Sem migration,
variável nova ou redeploy dos motores no Modal.

## 2026-12: idioma e formato validados na transcrição (API 1.25.0)

**Por que é minor:** dois códigos de erro novos. Nenhuma rota ou campo muda de forma.

**Novo**
- `AUDIO_LANGUAGE_INVALID` (#191): o idioma da transcrição precisa ser um código aceito (`pt`, `en`,
  `es`...). Maiúsculas não importam, e vazio continua sendo detecção automática. Em `/transcribe`, e em
  `/upload` e `/convert` com áudio ou vídeo, a resposta é 422 e nenhum job é criado. Em arquivo de URL,
  Google Drive ou Dropbox, o job falha com o mesmo código se o conteúdo for áudio ou vídeo. Documentos
  continuam ignorando o idioma.
- `AUDIO_CONTAINER_UNSUPPORTED` (#190): o formato do áudio ou vídeo é reconhecido pelo conteúdo, não
  pelo nome do arquivo. Um formato fora da lista aceita falha na hora, sem nova tentativa.

**Mudança de comportamento**
- Idioma por nome ou com região, em áudio e vídeo, passa a ser recusado: troque `portuguese` ou `pt-BR`
  por `pt`.
- Um formato raro renomeado para uma extensão aceita (por exemplo, WavPack ou DTS com nome `.mp3`)
  passa a ser recusado. Exporte a gravação como MP3, WAV, M4A ou MP4. Arquivos cuja extensão
  corresponde ao formato continuam aceitos.
- Com `openai-whisper`, a duração informada passa a ser a do arquivo inteiro, não o fim do último
  trecho. Com `openai-api`, uma duração ausente aparece como desconhecida, e não 0 (#188).

**Corrigido (#192)**
- Os erros dos motores de transcrição, locais e remotos, são classificados pelo tipo do erro, e não pelo
  texto dele. Falha interna de um motor remoto passa a contar como tentativa.

**Interno**
- O worker registra em `jobs.is_transcription` que o arquivo do job é mesmo áudio ou vídeo (#188).
- `api/iam_deps` dividido por domínio, sem mudança de comportamento (#187).

**Implantação:** uma coluna nova, `jobs.is_transcription` (nula, sem backfill), criada na subida da API ou
pela migration `e6f50028b7d1`. Rebuild das imagens do backend e recriação da API e de todos os workers,
incluindo `worker-audio`, `worker-remote` e `worker-dispatch`. Sem variável nova e sem redeploy dos
motores no Modal.

## 2026-12: validade das API keys criadas pela tela (API 1.24.2)

**Por que é patch:** correção de bug na tela; a API e o contrato não mudam.

**Corrigido (#185)**
- A tela de API keys pedia a validade em dias (30 por padrão), mas não a enviava, e toda key criada
  por ela ficava sem validade. Agora o valor é enviado, e a tela só aceita um número inteiro de 1 a 365.

**Mudança de comportamento**
- As keys novas criadas pela tela expiram no prazo escolhido. Uma key vencida responde 401.
- As keys criadas antes continuam como estão, sem validade. Para dar prazo a uma delas, crie uma key
  nova, troque-a na integração e só então revogue a antiga.
- `POST /api-keys/` sem `expires_in_days` continua criando uma key sem validade.

**Implantação:** rebuild do frontend; sem migration.

## 2026-12: resultado de jobs antigos depois da expiração do cache (API 1.24.1)

**Por que é patch:** correção de bug; nenhum campo ou código novo.

**Corrigido (#183)**
- `GET /jobs/{id}/result` de um job concluído há mais de 24 h respondia 404
  `JOB_NOT_FOUND_OR_EXPIRED`, embora `GET /jobs/{id}` dissesse `completed` e o Markdown estivesse no
  Elasticsearch. Agora o status vem do banco quando o Redis expirou, e o resultado é servido do
  Elasticsearch (ou do MinIO). Afeta quem reutiliza jobs antigos (por exemplo, por tag ou checksum).
- Sem resultado guardado, a resposta é 404 `RESULT_NOT_FOUND`; um job que falhou responde
  `JOB_FAILED`, como antes.

**Implantação:** só a API.

## 2026-12: estatísticas por usuário no perfil admin (API 1.24.0)

**Por que é minor:** endpoints novos e um código de erro novo; nada existente muda de forma.

**Novo (#180)**
- `GET /admin/users/{id}/stats?from&to&granularity=day|month` (permissão `platform.users.read`):
  pedidos (jobs MAIN) por tipo e operação, status, origem, nível de serviço e projeto; volume
  (bytes, páginas, mídia, tempo ao vivo); tempos dos concluídos (média, p50/p90 aproximados por
  histograma); série por dia ou mês; gasto em engines por funcionalidade, engine e nível, com
  falhas por código; chaves com último uso no período; primeira e última atividade. Período de até
  366 dias, dias locais de America/Sao_Paulo. Erro novo `INVALID_STATS_RANGE` (422).
- A resposta vem de agregados diários (`user_stats_*`) que o beat recalcula a cada 30 min (:07 e
  :37) e traz `computed_at`. `POST /admin/users/{id}/stats/refresh` (202) força o recálculo de um
  usuário, com dedup por usuário; `GET .../stats/refresh` dá o estado. A página `/admin/users/[id]`
  mostra "atualizado em" e o botão "Forçar atualização".
- `GET /admin/users/{id}` passa a ler os mesmos agregados quando o histórico do usuário está completo.

**Implantação:** índice `ix_jobs_user_type_created` e as cinco tabelas criados antes do deploy com
`scripts/migrate_user_stats.py` (online, `ALGORITHM=INPLACE, LOCK=NONE`); histórico preenchido com
`scripts/backfill_user_stats.py` (verificado contra o cálculo ao vivo). Restart dos workers, do beat
e da API; rebuild do frontend.

## 2026-12: motor Colab para o nível `flex` da visão (API 1.23.1)

**Por que é patch:** mudança interna de motores e rotas; o contrato dos clientes não muda.

**Novo (#174, #176, #177; spec 0026)**
- Motor remoto `colab` para a visão (OCR e descrição com Florence-2): abre uma sessão Colab T4 só
  com fila `flex`, processa as imagens em blocos numa conexão persistente com o kernel e para a
  sessão quando ociosa. Custo rateado por item (`cost_basis="shared"`) mais uma linha `idle_tail`
  por sessão; teto mensal em CU (`monthly_cu`, padrão 200).
- Rotas: um passo pode ter `tiers` sem `standard`; um passo `colab` exige `tiers=["flex"]`; com
  `ENGINE_SERVICE_TIERS_ENABLED=false`, passos sem `standard` são pulados.
- Operação: `scripts/engines.py colab-import`, `colab-login-check`, `colab-status`, `colab-config`;
  runbook em `docs/runbooks/colab-flex.md`.

**Implantação:** rebuild da imagem do `worker-remote` (instala `google-colab-cli` 0.8.1 por hash) e
recriação de `worker-remote`, `worker-control` e `worker-control-watchdog`; restart da API, do
dispatch e do beat. O motor nasce pausado e sem rota; a ativação segue o runbook.

## 2026-12: webhook de conclusão (`callback_url`) em todas as rotas que criam job (API 1.23.0)

**Por que é minor:** parâmetro opcional novo e campo aditivo no evento. Sem `callback_url`, nada muda.

**Novo (#175)**
- `callback_url` (https) passa a ser aceito em `/images/describe`, `/images/ocr`, `/images/analyze`
  (`mode=single` e `mode=full`), `/images/faces` (JSON e `/upload`) e em `/transcribe/live/sessions`,
  além de `/upload`, `/convert` e `/transcribe`. Mesma assinatura, cabeçalhos e repetições de antes.
- Antes, `describe` e `ocr` em JSON ignoravam `callback_url` sem avisar; agora o valor é validado
  (422 `INVALID_CALLBACK_URL`) e usado.
- Eventos: `job.completed` e `job.failed` em todas; `job.partial` só em documentos, `analyze`
  `mode=full` e faces. O corpo ganha `data.source_type`.
- Com `Idempotency-Key`: a URL não entra no hash da chave (outra URL não dá 409). Vale a URL do último
  pedido; job já concluído recebe o evento na hora, uma vez por URL. Repetição sem URL não muda nada.
- Corrigido: um replay que anexava a URL no instante em que o job terminava podia perder o evento
  (também no arquivo repetido de `/upload`).
- Limitação: numa falha de visão, `data.error.code` vem `null`; o código tipado está em `GET /jobs/{id}`.

**Implantação:** sem migração. Reiniciar a API e os workers que gravam jobs (visão, remoto, dispatch,
faces/full, ao vivo e documentos), para carregarem o listener novo.

## 2026-12: `Idempotency-Key` nas operações simples de imagem (API 1.22.0)

**Por que é minor:** header opcional novo. Sem ele, nada muda.

**Novo (#171)**
- `Idempotency-Key` (1 a 128 caracteres) opcional em `/images/describe`, `/images/ocr`,
  `/images/analyze` com `mode=single` e nas versões `/upload`. Antes era aceita, mas ignorada,
  fora do `mode=full`.
- Mesma chave e mesmo pedido devolvem o job existente: 202 com o mesmo `job_id`, ou, com
  `wait=true`, o resultado dele (ou 504 com o `job_id`, se ainda roda). Um job concluído responde
  do resultado guardado, mesmo depois de o cache expirar.
- Job anterior FAILED: a mesma chave cria a próxima tentativa.
- A chave é por usuário e divide o espaço de chaves com `mode=full` e faces. A mesma chave com outro
  pedido (imagem, operação, opções, projeto/pasta ou tags) recebe 409 `IMAGE_IDEMPOTENCY_KEY_REUSED`.
  Chave de job apagado recebe 410 `IMAGE_JOB_DELETED`. Não entram no pedido: `purge_source`,
  `output_format`, `service_tier` e `wait`.
- `DELETE /jobs/{id}` libera as chaves de qualquer job de imagem, não só as do modo full.

**Implantação:** só a API; sem migração (usa `image_analysis_submissions`).

## 2026-12: fim dos congelamentos de 120 s da API (API 1.21.1)

**Por que é patch:** correção de bug, sem mudança de contrato.

**Corrigido (#170)**
- A API parava de responder por exatamente 120 s cerca de 10 vezes por dia. Atrás da Cloudflare,
  os clientes recebiam HTTP 524, e as requisições síncronas de imagem que esperavam falhavam.
- Causa: a cada `send_task`, o backend de resultados Redis do Celery inscrevia o pubsub da API no
  canal do resultado. Ninguém lia esse canal; o Redis derrubava a conexão no limite de buffer, e o
  SUBSCRIBE seguinte travava o event loop até a queda.
- Agora a assinatura só acontece sob demanda (`AsyncResult.get()`). Os resultados continuam sendo gravados.

**Implantação:** rebuild da imagem da API e do beat. Nada muda nos workers; sem migração.

## 2026-12: níveis de serviço `service_tier` (API 1.21.0)

**Por que é minor:** parâmetro opcional novo, campos novos na resposta e códigos de erro novos.
Nada que já existe muda de forma; sem `service_tier` o comportamento é o de antes.

**Novo (#168, spec 0025)**
- `service_tier` = `auto | standard | priority | flex` em `/images/describe`, `/images/ocr`,
  `/images/analyze`, `/images/faces` (campo do corpo JSON ou do formulário) e em `/upload`,
  `/convert` e `/transcribe` (campo de formulário). Não é aceito na query string.
- Resposta traz `service_tier` (aplicado) e `service_tier_requested`; `GET /jobs/{id}` e `GET /jobs`
  trazem `service_tier` (jobs antigos aparecem como `standard`).
- `api_keys.default_service_tier` (POST/PATCH `/api-keys`) define o nível usado em `auto`.
- Erros novos: `SERVICE_TIER_INVALID` (422), `SERVICE_TIER_NOT_ALLOWED` (403, `priority` exige
  `engines.service_tier.priority`), `SERVICE_TIER_REQUIRES_ASYNC` (422, `flex` com `wait=true`).
  Em `/images/*` vêm em `error_code`; nas demais rotas, em `detail.code`.
- `GET /admin/users/{id}/remote-spend` e `/auth/me/remote-spend` ganham `committed_weighted_usd`;
  com a flag ligada, `remaining_usd` desconta o gasto ponderado (`priority` pesa ×2).
- Admin de rotas: `tiers` por rota e `tiers`/`tier_rules` por passo.

**Comportamento**
- Tudo atrás de `ENGINE_SERVICE_TIERS_ENABLED` (padrão `false`). Desligada: qualquer nível válido
  roda como `standard` e a fila funciona como antes.
- Ligada: prioridade 3/5/7 (priority/standard/flex); item devolvido à fila volta com a prioridade do
  seu nível menos 1 (antes: 0). `flex` espera até 12 h e manda imagens em rajadas para o Modal.
- `REMOTE_WORKER_CONCURRENCY` padrão passa de 24 para 32.

**Rollout**
- Migração `c3f30030a1b2` (também aplicada pelo patcher no boot). Sem redeploy no Modal: nada em
  `modal_apps/` mudou.
- Subir com a flag desligada. Voltar para uma versão anterior exige que a soma das capacidades
  remotas de cada rota caiba em 22 (ver `docs/runbooks/deploy.md`).

## 2026-12: capacidade local de faces pelo engine control (API 1.20.2)

**Por que é patch:** sem mudança na API; destrava a configuração que a rota de faces exige.

**Correção**
- **#166:** a engine local gerenciada recusava `set-capacity local faces` e não havia perfil local
  de faces. Agora há o perfil de catálogo `faces-local` (CPU, sem VRAM), o seed publica e vincula
  "<engine> — faces", a prontidão de faces é verificada e o `worker-faces` pode ser registrado no
  host agent.

**Rollout**
- Deploy; registrar o host de novo com `--service worker-faces`; rodar o seed; aplicar o perfil de
  faces fora do pico (a drenagem vale para a engine local inteira). Depois disso o deploy não
  recria mais o `worker-faces`: ele passa a ser gerenciado pelo host agent.

## 2026-12: faces no Modal pode ser publicado (API 1.20.1)

**Por que é patch:** correção de configuração, sem mudança na API.

**Correção**
- **#164:** o perfil `faces-modal` só fica aprovado com `FACE_ANALYSIS_ENABLED` ligado, mas
  worker-remote, worker-control, o watchdog, worker-dispatch e beat não recebiam a variável. O
  primeiro deploy do `ingestify-faces` falhou com `MODEL_METADATA_CHANGED` (sem custo). Agora todo
  processo de engine recebe a variável.

**Rollout**
- Recriar os serviços de engine (mudança de ambiente no compose).

## 2026-12: faces pode transbordar para o Modal (API 1.20.0)

**Por que é minor:** `faces` passa a ser uma funcionalidade roteável (o enum de funcionalidade das
rotas no admin ganha `faces`). Nenhum campo ou endpoint existente muda.

**Novo**
- **Faces no Modal (#162):** com uma rota `faces` ativa, `/images/faces` passa pelo backlog; um
  passo Modal (modal_1..4, app `ingestify-faces`, só CPU) só recebe pedidos quando o backlog local
  passa de `min_backlog` (padrão 20). A rota exige um passo local (`worker-faces`).
- Um pedido sem folga para um cold start antes do prazo fica no local
  (`FACES_RUN_DEADLINE_TOO_CLOSE`, sem culpar a conta).
- O worker-remote decodifica no máximo `REMOTE_FACES_MAX_PREPARED` (padrão 2) imagens ao mesmo
  tempo.

**Correções**
- O teste de conexão de uma engine (`test` do engine control) agora confere o app da
  funcionalidade pedida; antes conferia sempre o app da transcrição.

**Rollout**
- Rebuild de api, workers, worker-remote, worker-dispatch e worker-faces.
- Sem redeploy dos outros apps Modal. Para ligar, seguir `docs/runbooks/faces-remote.md`.
- LGPD: com o transbordo ligado, imagens de rosto (dado biométrico) saem do servidor para o Modal
  (EUA). Registrado como débito técnico; padrão `remote_allowed_for=admins`.

## 2026-12: páginas de PDF podem transbordar para o Modal (API 1.19.0)

**Por que é minor:** a conversão de documentos passa a aceitar rota com passo remoto. Nenhum campo
ou endpoint existente muda.

**Novo**
- **Docling no Modal (#160):** com uma rota `document_conversion` ativa, as páginas de um PDF
  dividido passam pelo backlog; um passo Modal (modal_1..4, app `ingestify-docling`, T4, Docling
  2.156.0 com modelos fixados) só recebe páginas quando o backlog local passa de `min_backlog`
  (padrão 260 páginas). A rota exige um passo local.
- Ficam sempre no local: documentos de uma página e não-PDF, páginas que extraem imagens ou
  figuras, novas tentativas de página e páginas acima de 32 MiB.
- Uma página que falha ao converter no Modal volta para as tentativas locais.
- O resultado de uma página remota é publicado pelo mesmo caminho da local (Redis, ES, MinIO,
  MySQL, merge).

**Mudança de capacidade**
- `REMOTE_WORKER_CONCURRENCY` padrão 16 → 24 e `REMOTE_WORKER_MEM_LIMIT` 3g → 4g.

**Rollout**
- Rebuild de api, workers, worker-remote e worker-dispatch. O worker-remote passa a usar até 4 GB.
- Sem redeploy dos apps Whisper e `ingestify-vision`. Para ligar, seguir
  `docs/runbooks/docling-remote.md` (deploy do `ingestify-docling` e rota com
  `user_period_limit_usd=5`).
- LGPD: com o transbordo ligado, páginas de documentos saem do servidor para o Modal (EUA);
  registrado como débito técnico.

## 2026-12: despacho roteado mais rápido (API 1.18.1)

**Por que é patch:** desempenho, sem mudança na API.

**Correções**
- **Rodada do despachante (#157):** cada rodada procurava os workers locais vivos no Redis
  andando 10 chaves por vez (cerca de 2,2 s por rota com ~335 mil chaves). Agora anda 1.000 e
  guarda a contagem por 5 s. A rodada cai de ~3,5 s para ~0,1 s; a visão admin de engines também
  fica mais rápida.
- **Fila adiantada no local (#158):** com uma rota ativa, o despachante deixa um item já esperando
  na fila de cada worker local rápido (`ENGINES_LOCAL_QUEUE_AHEAD_PER_WORKER`, padrão
  `{"vision": 1}`; transcrição e documentos ficam em 0). O transbordo para o Modal continua
  contando só o que espera no backlog. O aviso de vaga livre reage em 100 ms (antes 500 ms) e
  toda rodada do worker-dispatch chega ao líder.

**Rollout**
- Rebuild de api e worker-dispatch. Sem efeito até uma rota de visão estar ativa.

## 2026-12: describe e OCR podem transbordar para o Modal; faces em fila própria (API 1.18.0)

**Por que é minor:** `/images/describe` e `/images/ocr` ganham o parâmetro opcional `wait`, e as
rotas de visão passam a aceitar passos remotos. Nada existente é removido; o padrão (`wait=true`)
responde como antes.

**Novo**
- **`wait=false` em describe e OCR (#155):** a resposta é 202 com `job_id` na hora; o resultado
  sai por `GET /jobs/{job_id}/result`. Com `wait=true` (padrão), passou do tempo limite, a
  resposta continua 504 com `job_id`/`poll_url` e o job segue.
- **Visão pelo backlog durável (#155):** com uma rota `vision` ativa, describe e OCR passam pelo
  backlog como a transcrição. A rota exige um passo local; um passo Modal (modal_1..4) só recebe
  itens quando o backlog local passa de `min_backlog` (padrão 15). Um app Modal separado,
  `ingestify-vision` (T4, Florence-2-base-ft fixado), não mexe no app da transcrição.
- **Saúde por funcionalidade:** falhas de visão numa conta Modal não tiram essa conta da
  transcrição, e o contrário.
- **Faces em fila própria:** `/images/faces` roda no serviço novo `worker-faces` (CPU), fora da
  fila do Florence. Faces nunca vai para engine remota nesta versão.

**Correções**
- O perfil local do Florence reservava 3,8 GB de VRAM em vez de 1,8 GB.
- `dispatch.kick` não descarta mais um aviso de vaga dentro da janela de 500 ms.

**Rollout**
- Colunas novas em `engine_feature_state` (saúde por funcionalidade), criadas no boot. Nunca
  rodar `alembic upgrade` em produção. Alembic: `b2e20029d0a6`.
- Rebuild de api, workers, worker-remote e worker-dispatch; subir o serviço novo `worker-faces`.
- Sem redeploy do app Whisper. Para ligar a visão no Modal, seguir
  `docs/runbooks/vision-remote.md` (deploy do `ingestify-vision` e rota `vision`).

## 2026-12: visão carrega o modelo uma vez só (API 1.17.1)

**Por que é patch:** correção de um defeito, sem mudança na API.

**Correção**
- **worker-vision (#153):** ao subir com imagens na fila, o pré-carregamento e a primeira tarefa
  carregavam o Florence-2 ao mesmo tempo. As duas cargas sobrepostas deixavam o processo
  quebrado (`VISION_DEVICE_UNAVAILABLE: Cannot copy out of meta tensor`) e todas as imagens
  seguintes falhavam até reiniciar. Em 2026-12-07, logo depois do deploy da 1.17.0, isso fez
  283 jobs de imagem falharem. Agora o modelo é construído e carregado uma vez só por processo.
  A carga do Whisper ganhou a mesma proteção.

**Rollout**
- Rebuild e recriação do worker-vision, com o pré-carregamento padrão
  (`VISION_PRELOAD_MODEL` sem override). O worker-audio recebe a correção quando for recriado.

## 2026-12: onde cada job rodou, jobs presos, Modal sem pausa silenciosa e Docling 2.156.0 (API 1.17.0)

**Por que é minor:** há endpoints novos, parâmetros e campos opcionais novos e códigos de erro
novos. Nenhum campo ou endpoint existente é removido.

**Novo**
- **Onde cada job rodou (#147, #150):**
  - cada tentativa local grava o worker Celery que a executou (`engine_usage.container_id`);
  - `GET /admin/engines/usage-stats?feature=&period=24h|7d|30d&group_by=engine|worker`
    (`platform.routing.read`): tentativas, sucessos, falhas por código, tempos p50/p95, custo;
  - `GET /admin/engines/usage?job_id=`: as tentativas de um job e das páginas dele;
  - `GET /admin/engines/workers`: engines e workers com contagens, para o filtro da lista;
  - `GET /jobs` ganha, só para quem tem `platform.routing.read`: `engine`, `worker` e
    `owner=all` (jobs de todos os usuários, com `owner: {id, email}`), e o campo `ran_on`
    (engine e worker da última tentativa). Sem a permissão: 403 `JOB_FILTER_FORBIDDEN`.
    Valor inválido de `owner`: 422 `JOB_OWNER_INVALID`. O padrão (`owner=me`) não muda.
  - O detalhe, o resultado e o download de um job continuam só para o dono.
  - Front: aba **Execuções** no admin; na lista de jobs, filtro "Worker", filtro "Usuários"
    e selo "onde rodou" (só admin).
- **Jobs presos (#146):**
  - campo opcional `max_wait_seconds` nas rotas (300 s a 30 d; vazio = 6 h); um item que
    espera mais que isso no backlog falha com `QUEUE_WAIT_EXCEEDED`;
  - um job principal `pending` há mais de 120 min sem nada que o segure falha com
    `JOB_PENDING_ORPHANED`;
  - alerta `backlog_stalled` pelo webhook de engines quando o item mais velho de uma rota
    espera mais de 30 min.

**Correções**
- **Números de tentativa (#146):** depois de recriar o backlog de uma rota, o despacho repetia
  o número de tentativa e o job ficava preso para sempre. Agora a tentativa é a maior do job + 1.
- **Modal sem pausa silenciosa (#148):** um deploy pago deixava uma "manutenção" que o watchdog
  expirava na hora, mandando `max=0` e pausando a engine sem auditoria. Agora só um aquecimento
  pago cria manutenção; ao expirar, o watchdog restaura a política do perfil e grava auditoria.
  As reservas das operações são liberadas ao terminar.
- **Ações de engine no admin (#149):** ativar, pausar, zerar saúde, testar, conciliar e editar
  capacidade e GPUs agora são botões; cada confirmação diz onde a ação roda.

**Dependências (#151)**
- Docling 2.87.0 → 2.156.0 (docling-parse 7.28.0, docling-ibm-models 4.0.5, docling-core
  2.109.0); httpx 0.28. O texto convertido muda um pouco: espaçamento corrigido em PDF, listas
  de DOCX viram listas em Markdown, cabeçalhos e rodapés repetidos somem.

**Rollout**
- Colunas novas `job_dispatches.blocked_at` e `feature_routes.max_wait_seconds` e índice
  `ix_usage_created_feature`: criados no boot da API. Nunca rodar `alembic upgrade` em produção.
  Alembic: `a8e20028c9f5` → `a1e20028c9f5`.
- Rebuild limpo de todas as imagens (o Docling novo não pode ser atualizado dentro de uma
  imagem existente). A API sobe antes dos workers.
- Depois do deploy: `python -m shared.engine_control.repair --dry-run`, conferir, rodar sem
  `--dry-run`; depois `apply_profile` em modal_1..4 para restaurar o autoscaler.
- Sem redeploy do Modal.

## 2026-12: diretório de usuários, teto de gasto remoto por usuário e vídeo sem áudio (API 1.16.0)

**Por que é minor:** há endpoints novos, campos opcionais novos, duas permissões novas e
códigos de erro novos que o cliente pode tratar. Nenhum campo ou endpoint existente é
removido. Uma falha de transcrição troca a mensagem genérica por um `code` (abaixo, com a
migração).

**Novo**
- **Diretório de usuários (#139):** `GET /admin/users` lista todos os usuários com um resumo
  de uso: jobs por status, bytes enviados, páginas, último job, API keys utilizáveis e
  projetos. Tem busca, ordenação e paginação. `GET /admin/users/{user_id}` traz o detalhe:
  metadados das keys (nunca o segredo), projetos, uso por origem e nos últimos 30 dias, e
  vínculos IAM. Permissão nova `platform.users.read`, só do `platform_admin`. A seção
  **Usuários** aparece no admin do front. É só leitura e não grava auditoria.
- **Teto de gasto remoto por usuário (#141, spec 0003):** cada usuário pode ter um teto
  próprio de gasto mensal em engines remotas (Modal), no lugar do `user_period_limit_usd`
  da rota:
  - vazio (`null`): vale o teto da rota, como antes;
  - um valor: substitui o teto da rota para esse usuário, também numa rota sem teto;
  - `0`: o usuário nunca roda remoto; o item vai para um passo local ou segue
    `on_no_engine`.
  
  O teto soma todas as funcionalidades e vale também para admins. O "mês" é o período de
  orçamento da engine (`period_anchor_day` no `period_tz`); com dia 1, é o mês do
  calendário. O teto nunca dá acesso remoto a quem não tem. Endpoints:
  - `GET /admin/users/{user_id}/remote-spend` (`platform.users.read`): teto próprio,
    período, gasto liquidado, reservado e comprometido, e o teto efetivo por rota remota;
  - `PUT /admin/users/{user_id}/remote-spend`: permissão nova `platform.users.update`
    (só `platform_admin`) e sessão de login. Corpo `{"remote_spend_limit_usd": número|null}`,
    com o campo obrigatório. Cada mudança grava `AdminAudit`
    (`user.set_remote_spend_limit`);
  - `GET /auth/me/remote-spend`: o próprio usuário vê o gasto e o teto dele;
  - `GET /admin/users` ganha `remote_spend_usd` e `remote_spend_limit_usd`; o detalhe ganha
    `remote_spend`;
  - código novo `INVALID_REMOTE_SPEND_LIMIT` (422).
  
  No admin, a lista de usuários ganha a coluna "Remoto (mês)" e a página do usuário, um
  card para ver e editar o teto.

**Mudança de comportamento: arquivo sem faixa de áudio (#142)**
- Um vídeo sem som (sem faixa de áudio) quebrava o decodificador com
  `Failed to transcribe audio: tuple index out of range`. O job era tentado 3 vezes e
  falhava com essa mensagem. Agora ele falha **uma vez, sem novas tentativas**, com o
  código `AUDIO_STREAM_MISSING` e a mensagem do catálogo ("O arquivo não tem faixa de
  áudio…"). Vale no faster-whisper local, no WhisperX e no Modal.
- **Migração:** quem procurava `tuple index out of range` no `error` deve ler o código
  `AUDIO_STREAM_MISSING`. Assim como as outras recusas de áudio, ele aparece no caminho
  roteado (fila de engines) e no texto do catálogo.

**Correções**
- **Agente do host (#134, spec 0007):** quando uma chamada do agente à API falhava, a
  operação terminava com a mensagem do Python (`HTTP Error 403: Forbidden`) e perdia o
  `code` da recusa. Agora a operação registra o `detail.code` da API (`ACCESS_REVOKED`,
  `HOST_AGENT_NOT_READY`…), `HTTP_<status>` quando não há código, ou o nome da exceção.
- **Admissão sem perfil na engine local (#135, spec 0007):** uma funcionalidade sem perfil
  de execução pegava ticket em todas as linhas da engine. Assim, uma conversão de documento
  segurava a chave do serviço de transcrição e travava a drenagem dele. Agora ela pega só
  os serviços da própria funcionalidade. Na colocação, o lock de uma operação automática de
  **outra** funcionalidade não bloqueia mais.
- **Prazo das tentativas no Modal (#144):** o cold start que o ledger aprende é só o
  carregamento do modelo dentro do container (cerca de 2 s). O agendamento e a subida do
  container no Modal ficam de fora. O prazo de cada tentativa saía curto demais, e toda
  tentativa que caía num container frio era cancelada como `TIMEOUT`. Três seguidas
  deixavam a conta `unhealthy`. Agora o `cold_start_seconds` configurado (30 s por
  padrão) é o mínimo: a reserva e o prazo nunca ficam abaixo de
  `(15 + cold configurado) x taxa`. A reserva por item curto sobe de cerca de US$ 0,006
  para cerca de US$ 0,014; o custo real não muda.
- **Overlay do túnel (#140):** `docker-compose.tunnel.yml` e `deploy/cloudflare/` passam a
  ser versionados. O Caddy confia só em `CF-Connecting-IP`; antes, um cliente local podia
  forjar o IP usado no rate limit e na auditoria. `TUNNEL_HOSTNAME` passa a ser
  obrigatório. O `.gitignore` cobre os backups `.env.*`.

**Rollout**
- **Coluna nova (#141):** `users.remote_spend_limit_usd`. Em produção, **não rode
  `alembic upgrade`**: o banco não tem stamp do alembic (ver
  `docs/runbooks/0004-projects-migration.md`). A API nova cria a coluna ao iniciar
  (`_ADDED_COLUMNS`). Os workers reiniciados no mesmo deploy podem ler a tabela antes dela:
  nesse caso o dispatcher trata o teto do usuário como 0 naquele tick, e o item fica local.
  A revisão alembic `f6d10027b8e4` vale para instalações novas e para o ambiente de
  desenvolvimento.
- **Imagens:** API, workers e frontend precisam de rebuild. O frontend tem páginas novas e
  o OpenAPI embutido mudou.
- **Modal: precisa de redeploy (#142).** `whisper_core.py`, `whisperx_core.py` e
  `modal_apps/runner.py` fazem parte do fingerprint. Depois do deploy, toda engine Modal
  aparece como `needs_redeploy`, e a rota de transcrição deixa de usá-la até o redeploy.
  Faça a operação `deploy` do controle de engines em cada conta (`modal_1`…`modal_4`) e
  confira que `remote_problems` volta vazio.
- **Agente do host (#134):** depois do deploy,
  `systemctl restart ingestify-engine-host-agent`.
- **Túnel (#140):** defina `TUNNEL_HOSTNAME` no `.env` antes de subir o overlay. O
  `ingestify-tunnel-proxy` lê o Caddyfile novo no próximo restart.

## 2026-10: códigos próprios nas recusas do controle de engines e opt-in do desligamento por ociosidade (API 1.15.0)

**Por que é minor:** há códigos de erro novos que o cliente pode tratar e um campo opcional
novo no perfil de execução local. Nenhum campo ou endpoint existente é removido; uma resposta
de erro muda de `code` (abaixo, com a migração).

**Mudança de comportamento: recusas do controle de engines (#126, spec 0007)**
- As rotas de admin de engine respondiam toda recusa do controle de engines como 409
  `VERSION_CONFLICT`, com o motivo só no texto. Agora o 409 traz o `code` do motivo:
  `RUNTIME_OPERATION_REQUIRED` (salve um perfil de execução e execute um plano),
  `CLEANUP_CREDENTIAL_REQUIRED` (confirme o cooldown antes de trocar ou remover credenciais) e
  `OPERATION_CONFLICT` (o recurso está sob uma operação ativa ou incerta).
- `POST /admin/engines/{id}/reset-health` deixava a recusa escapar como **500** sem `code`;
  agora responde o mesmo 409 com `code`.
- **Migração:** quem lia o prefixo do texto de um `VERSION_CONFLICT` deve ler o `code`. O
  `VERSION_CONFLICT` continua valendo para conflito de versão de verdade. O front não dependia
  do formato antigo.

**Novo (spec 0007)**
- **Opt-in do desligamento por ociosidade (#130):** o perfil de execução local de transcrição
  e de visão aceita `idle_cooldown` (booleano, padrão `false`). Quem liga precisa poder
  planejar, desligar e iniciar a engine, porque as operações automáticas rodam com o acesso
  dele. Neste release o campo só é validado e gravado: a política que desliga e religa a
  engine sozinha vem num release seguinte. Códigos novos:
  - `IDLE_COOLDOWN_NOT_SUPPORTED` (422): engine não local, ou feature fora de transcrição e
    visão;
  - `IDLE_COOLDOWN_PERMISSION_REQUIRED` (403): falta uma das permissões acima;
  - `AUTOMATIC_EFFECT_NOT_APPLIED` e `IDLE_POLICY_NOT_OPTED_IN`: resultado de operações
    automáticas no histórico de operações. Só aparecem quando a política chegar; neste
    release nenhuma operação automática é criada.
- **Origem da operação (#130):** a resposta das operações de engine traz `trigger`: `null`
  para a operação de um admin, `"idle_policy"` ou `"wakeup"` para as automáticas (que só
  existirão com a política).

**Correções**
- **Drenagem com processo morto (#129):** o ticket de admissão de uma task cujo processo
  morreu (OOM, SIGKILL, restart do container) ficava aberto, e toda drenagem daquele recurso
  esperava até o timeout. A drenagem agora libera os tickets de processos encerrados. Os
  tickets passam a registrar o pid e o nó de quem os pegou.
- **Índice dos tickets de admissão (#127):** consultas de tickets abertos e da última
  liberação por recurso usam um índice novo `(resource_key, released_at)`.
- **Deploy e registro do host com profiles do compose (#118–#121):** `make deploy BUILD_LIVE=1`
  constrói e acompanha o `worker-live` mesmo sem o profile `live` ativo; o deploy avisa quando
  o `compose build` pularia um serviço sem `build:`; o registro do host aceita `worker-live`,
  `worker-dispatch` e `worker-remote` com os profiles deles e recusa `--use-built-image` para
  o que o deploy não constrói; o agente do host passa o `--profile` explícito.
- **Token do host (#122, #123):** o arquivo de configuração do host, que guarda o token de
  máquina, nasce com modo 0600; um registro que falha no meio não deixa configuração nem
  token órfãos.
- **Frontend (#125, #128):** configuração do ESLint (o lint roda na checagem, não no build da
  imagem) e limpeza dos erros e avisos que ela apontou. Sem mudança de comportamento.

**Correções deste CHANGELOG**
- No 1.14.0, o limite de janela que impede os serviços de subir é o **maior ou igual** a
  `CELERY_VISIBILITY_TIMEOUT_SECONDS`.
- No 1.14.0, `make deploy BUILD_LIVE=1` não construía o `worker-live` quando o profile `live`
  não estava ativo; o #118 corrige isso.

**Rollout**
- **Imagens:** o frontend precisa de rebuild (`package.json` e o OpenAPI embutido mudaram).
  API e workers não mudaram de dependência; o `make deploy` os recria.
- **Migration (#127):** em instalação existente, rode de novo o `upgrade(engine)` do controle
  de engines (passo 1 de `docs/runbooks/engine-control-bootstrap.md`) e confira o índice
  `ix_control_admissions_resource_released`. Nada avisa a falta dele. O DDL espera no máximo
  30 s pelo lock de metadados; se desistir, rode de novo.
- **Agente do host:** o `make deploy` não o reinicia. Depois do deploy:
  `systemctl restart ingestify-engine-host-agent` (#121).
- **Tickets antigos (#129):** tickets gravados antes deste release têm holder `task:<id>` sem
  pid nem nó e não são liberados automaticamente. Depois do deploy, rode a consulta só de
  leitura do runbook de bootstrap (seção "Drenagem que termina em `DRAIN_TIMEOUT`"); libere
  à mão só depois do inspect por nó. O próprio deploy pode criar tickets assim.
- **Serviços gerenciados:** se o compose ou as imagens deles mudaram, re-registre o host com
  `register_engine_host.py --use-built-image` e rode `apply_profile`.
- **Modal:** nenhum arquivo do fingerprint mudou; não há redeploy.

## 2026-10: telemetria e reciclagem do Docling, pré-carga do pipeline e /api-keys sem barra (API 1.14.0)

**Por que é minor:** as linhas de `GET /admin/docling/cold-starts` ganham campos opcionais.
Nenhum campo, código de erro ou endpoint existente muda; o resto são correções e preparação.

**Novo**
- **Telemetria de conversão do Docling (#102):** as linhas de `GET /admin/docling/cold-starts`
  trazem `conversions_first`/`conversions_warm`, `conversions_first_process`,
  `conversions_failed`, `convert_seconds_first`/`convert_seconds_warm`,
  `pages_ok`/`pages_failed` e `docling_version`. O worker registra uma linha
  `docling.conversion` por conversão.
- **Motivo da reciclagem (#108, #109):** o mesmo endpoint diz por que os processos filhos
  saíram (`recycle_memory_limit`, `recycle_max_tasks`, `recycle_shutdown`, `recycle_unknown`),
  quantos sumiram sem encerrar (`processes_vanished`, ex.: OOM do cgroup), `last_exitcode`, os
  limites do pool (`max_memory_per_child_kb`, `max_tasks_per_child`), `peak_rss_pct_of_limit`
  e a memória do cgroup (`cgroup_oom_kill`, `cgroup_memory_peak_kb`, `cgroup_memory_max_kb`).
- **Pré-carga do pipeline (#110):** `DOCLING_INIT_PIPELINE=true` carrega os pesos do PDF ao
  construir o conversor, e a primeira conversão deixa de pagar por isso. Padrão `false`. As
  linhas ganham `wrapper_seconds_total`, `pipeline_init_seconds_total` e
  `pipeline_init_ok`/`pipeline_init_failed`/`pipeline_init_unavailable`.

**Correções**
- **`/api-keys` sem barra final (#115):** `POST` e `GET /api-keys` respondem também sem a
  barra. Antes, o redirect 307 perdia o prefixo do proxy e o navegador saía da API (405 ao
  criar uma key, HTML no lugar da lista). O caminho com barra continua valendo.
- **Memória do cache de conversores (#110):** o conversor mais antigo é descartado antes de
  construir o novo, então dois conjuntos de pesos nunca ficam carregados ao mesmo tempo.
- **Versões do Docling fixadas (#100):** docling 2.87.0, docling-core 2.104.0,
  docling-parse 5.11.0 e docling-ibm-models 3.15.0, as do worker de produção. Um rebuild não
  troca mais o pipeline de conversão por baixo.

**Preparação (spec 0022, ainda sem efeito)**
- Variáveis só lidas e validadas, sem nada que as use: `DOCLING_PAGE_WINDOW`,
  `DOCLING_WINDOW_TIME_LIMIT_SECONDS` (#104), `ADMISSION_MAX_PAGES_PER_PDF`,
  `ADMISSION_MAX_PAGES_PER_CLIENT`, `ADMISSION_MAX_WAITING_PER_CLIENT` e
  `ADMISSION_GLOBAL_SLOTS` (#106). **Não defina nenhuma:** `0` num `ADMISSION_*` ou um limite
  de janela maior ou igual a `CELERY_VISIBILITY_TIMEOUT_SECONDS` impedem os serviços de subir. O
  heartbeat do worker publica a `concurrency` (#105).
- Operação: `make deploy` (#107, #111; runbook em `docs/runbooks/deploy.md`, #112) e benchmark
  HTTP do Docling (#114).

**Rollout**
- **Imagens:** api e worker precisam de rebuild (`requirements-base.txt` mudou); depois,
  confira que o worker continua no docling 2.87.0. O frontend também (o OpenAPI embutido nas
  páginas de docs mudou). O `worker-live` não é reconstruído por padrão: use
  `make deploy BUILD_LIVE=1`, re-registre o host e rode `apply_profile`.
- **Compose:** o `worker` recebe `DOCLING_INIT_PIPELINE` e precisa ser recriado.
- **Serviços gerenciados pelo engine control:** re-registre com
  `register_engine_host.py --use-built-image` e rode `apply_profile`.
- **Primeiro `make deploy`:** sem o marcador `.git/deploy-last-success`, o script para com
  `no deploy marker`; passe `DEPLOY_BASE=<commit hoje em produção>` ou `FORCE_REBUILD=1`.
- **Sem migration.** Nenhuma variável obrigatória nova.
- **Modal:** nenhum arquivo do fingerprint mudou; não há redeploy.

## 2026-10: controle de cold start do Docling e correções de configuração (API 1.13.0)

**Por que é minor:** há um endpoint novo de administração, `GET /admin/docling/cold-starts`.
O resto são correções; nenhum campo, código de erro ou endpoint existente muda.

**Novo**
- **Cold starts do Docling (#97):** cada processo do worker de conversão recarrega os pesos
  (~10 s). Agora isso é medido e controlável:
  - `GET /admin/docling/cold-starts` (permissão `platform.monitoring.read`): últimas 24 h por
    hora e por worker, com motivo (`process_start`, `new_options`, `evicted`), segundos,
    processos iniciados e parados, pico de memória e cold starts por 100 conversões;
  - WARNING no log quando um worker passa de `DOCLING_COLD_START_WARN_PER_HOUR` (padrão 6);
  - `DOCLING_MAX_MEMORY_PER_CHILD_KB` (padrão 5000000) define quando o processo é reciclado
    no overlay GPU; com 3 GB (valor anterior, local) um processo ocioso de ~2,5 GB era
    reciclado a cada ~2 páginas;
  - `DOCLING_CONVERTER_CACHE_SIZE` (padrão 3, antes 2 fixo).

**Correções**
- **Tela do job (#94):** enquanto um PDF dividido converte, `/jobs/<id>` mostra as páginas já
  prontas em ordem, sob um cabeçalho de progresso fixo com a trilha de páginas.
- **Preset no upload (#95):** a tela de conversão sempre envia o preset escolhido. Antes,
  "Fast" ia como ausência de preset e, em URL/Drive/Dropbox, o servidor aplicava
  `DOCLING_ENABLE_*`. Efeito colateral: o primeiro reenvio pela tela de um arquivo
  convertido antes sem preset é processado de novo uma vez.
- **Configuração do compose (#93, #96):**
  - `worker`/`worker-audio` recebem `WHISPER_MODEL`, `WHISPER_DEVICE` e
    `WHISPER_COMPUTE_TYPE`; no overlay GPU, `WHISPER_DEVICE=cpu` tira o áudio da placa
    (sem a variável continua cuda). Um float16 explícito em CPU vira int8 com aviso;
  - `worker-vision` consome `${VISION_QUEUE}` e recebe `REDIS_PASSWORD`;
  - `ELASTICSEARCH_USER`, `ELASTICSEARCH_PASSWORD` e `ELASTICSEARCH_VERIFY_CERTS` chegam aos
    serviços que usam o Elasticsearch.

**Rollout**
- **Imagens:** só o frontend precisa de rebuild (tela do job e preset). API e workers usam o
  código montado: basta recriar, porque o compose mudou (env e `command` do worker).
- **Sem migration.** Nenhuma variável obrigatória nova; todas têm padrão.
- **Antes do deploy neste servidor:** descartar a mudança local de
  `docker-compose.gpu.yml` (`--max-memory-per-child=5000000`), agora versionada como
  `DOCLING_MAX_MEMORY_PER_CHILD_KB`, senão o `git pull --ff-only` falha.
- **Modal:** nenhum arquivo do fingerprint mudou neste release (o redeploy pendente do
  1.12.0 continua valendo).
- **Trocar `VISION_QUEUE`:** esvazie a fila antiga antes e recrie api, worker, beat,
  worker-remote e worker-vision juntos.

## 2026-10: correções de segurança e de confiabilidade (API 1.12.0)

**Por que é minor e não patch:**
- há um código novo que o cliente pode tratar, `AUDIO_SAMPLE_RATE_UNSUPPORTED`;
- a transcrição local passa a recusar áudio acima de `MAX_AUDIO_DURATION_SECONDS`, o que
  antes era aceito.

O resto são correções. Os códigos de erro existentes não mudam.

**Segurança**
- **Dependências de parsing:** python-multipart 0.0.6 → 0.0.31, Starlette 1.3.1 e FastAPI
  0.104.1 → 0.136.3. Um `Content-Type` malicioso em `/auth/login` travava a API antes do rate
  limit (CVE-2024-24762); também ficam corrigidos os DoS posteriores de multipart e de
  formulário urlencoded.
  - Formulários passam a ter limite de 1000 campos e 1 MB por parte que não é arquivo;
    acima disso a resposta é **400**, com `detail` em texto e sem `code`.
  - Um JSON enviado sem `Content-Type` continua aceito.
  - No OpenAPI, os campos de arquivo passam de `format: binary` para `contentMediaType`
    (estilo 3.1), e `ValidationError` documenta `input`/`ctx`. Os itens do 422 deixam de
    trazer o `url` do pydantic, que nunca foi documentado.
- **Drive/Dropbox:** o download é gravado em disco por streaming e para no
  `MAX_FILE_SIZE_MB`. Um arquivo acima do limite falha uma vez só, como `FILE_TOO_LARGE`,
  sem novas tentativas. A fonte por URL também.
- **Áudio:** a decodificação conta as amostras e para no limite de duração, sem confiar
  nos metadados do arquivo. **Mudança de comportamento:** a transcrição local com
  faster-whisper/openai-whisper passa a respeitar `MAX_AUDIO_DURATION_SECONDS` (padrão
  3600 s); antes não havia limite. O WhisperX segue com o próprio limite (7200 s).
  - Áudio acima do limite: `AUDIO_DURATION_LIMIT_EXCEEDED`, e a mensagem informa o limite
    em minutos.
  - Taxa de amostragem abaixo de 8 kHz: o código novo `AUDIO_SAMPLE_RATE_UNSUPPORTED`.
  - Nenhum dos dois casos tem nova tentativa.
  - **Onde o código aparece:** no caminho roteado (fila de engines), em `error` do
    `GET /jobs/{id}` (`CODE: mensagem`) e em `data.error.code` do webhook. No caminho local
    não roteado, o job leva só a mensagem do catálogo, sem código. No Modal, a recusa vira
    `INPUT_REJECTED`, e o limite fica em 3600 s mesmo que `MAX_AUDIO_DURATION_SECONDS` seja
    maior.
- **Datalakes:** respostas de S3/MinIO são limitadas a `DATALAKE_MAX_RESPONSE_BYTES`
  (8 MiB) antes de ir para a memória. Redirects e `Retry-After` não são seguidos, e corpo
  comprimido é recusado. Cada rota responde com o seu 502 que já existia (por exemplo
  `DATALAKE_DISCOVER_FAILED` no discover, `DATALAKE_DESTINATION_UNREACHABLE` no destino de
  imagens).

**Correções**
- **`POST /upload`:** um `docling_preset` desconhecido dá **422 `VALIDATION_ERROR`**, igual
  ao `/convert`. Antes o job era criado com 200 e convertido com os padrões do servidor.
  Campo vazio continua valendo o padrão.
- **CORS:** passa a aceitar `Idempotency-Key`; com UI e API em origens diferentes, as
  operações de imagens e de controle de engines eram bloqueadas no preflight.
- **Event loop:** autenticação, polling de `GET /jobs/{id}` (`/pages`, `/transcript/partial`),
  upload ao MinIO e as leituras de banco do relay ao vivo saem do event loop. O `/health`
  ganha cache de 5 s, chamada única por vez e um 503 de verdade. Travamentos que derrubavam
  sessões ao vivo com `LIVE_BACKPRESSURE`.
- **Retry de página:** o documento é concluído quando a página retentada termina. A
  tentativa antiga saía do MySQL mas continuava na lista do Redis, e o merge nunca começava.
  O merge passa a decidir e a ler as páginas pelo MySQL, e o resultado atrasado de uma
  tentativa substituída é ignorado.
- **Resultado de página expirado:** o merge reconstrói a página a partir do MySQL em vez de
  publicar um documento incompleto como concluído. Quando não dá, o que acontece em jobs com
  assets ou figuras (que só existem no cache), nada é publicado: as páginas perdidas viram
  FAILED ("page result expired; retry the page") e o job fica **PARTIAL**.
- **Retry de Drive/Dropbox:** reutiliza o arquivo já baixado. O token continua sendo apagado
  logo após o download, e o retry não falha mais por falta dele.
- **Transcrição parcial:** o polling não se sobrepõe mais; segmentos não se repetem nem
  somem.

**Interface:** o Live passa para o menu **Labs** (mesma URL `/live`).

**Rollout**
- **Imagens:** precisam de rebuild:
  - API e workers, por causa das dependências novas;
  - worker-live, porque leva o código dentro da imagem;
  - frontend, por causa do menu Labs.
- **Sem pendências de banco ou de configuração:** nenhuma migration e nenhuma variável de
  ambiente obrigatória nova (`DATALAKE_MAX_RESPONSE_BYTES` tem padrão).
- **Áudio acima de 1 h:** passa a falhar no faster-whisper/openai-whisper. Ajuste
  `MAX_AUDIO_DURATION_SECONDS` se isso for necessário.
- **Modal:** precisa de redeploy, porque `whisper_core` faz parte do fingerprint.
- **Exceção na atualização de segurança:** a imagem live-whisperx mantém o próprio lock
  (fastapi 0.116.1, starlette 0.47.3). Ela só serve um WebSocket interno protegido por
  `LIVE_INTERNAL_TOKEN`.

## 2026-10: health check não congela mais a API (API 1.11.1)

- Correção, sem mudança de contrato. `GET /health` e `GET /admin/health/monitoring` eram
  `async def`, mas consultam os workers Celery com uma chamada bloqueante de 1–2 s. A cada
  healthcheck do container a API inteira parava; uma transcrição ao vivo em andamento
  recebia o áudio represado de uma vez e caía com `LIVE_BACKPRESSURE` ou `LIVE_FRAME_RATE`.
  Os dois endpoints passam a rodar fora do event loop.

## 2026-10: API bilíngue, inglês por padrão — parte 4 (API 1.11.0)

- Última parte: administração (`/admin/*`), engines, roteamento, controle de engines, perfis
  de execução, acesso e IAM seguem o `Accept-Language` (inglês por padrão, `pt`/`pt-BR`). Os
  63 códigos de engine/IAM que só tinham português ganharam texto em inglês; não resta
  nenhum código sem os dois idiomas (o teste não aceita mais lista de pendências).
- **`detail` em texto vira objeto** `{"code", "message", "next_steps"}` (o `code` é novo; o
  `message` segue o idioma). Quem casava o texto deve casar `detail.code`:
  - `/admin/*` (monitoramento): 403 `ADMIN_REQUIRED` (era "Acesso negado: privilégios de
    administrador necessários"); 500 `ADMIN_STATS_FAILED`, `STUCK_JOBS_LIST_FAILED`,
    `STUCK_JOBS_RECOVER_FAILED`, `PAGES_RETRY_FAILED`, `CLEANUP_FAILED`,
    `HEALTH_CHECK_FAILED`; 404 `ADMIN_JOB_NOT_FOUND`; fila do broker: 409
    `BROKER_MESSAGE_NOT_ORPHANED`, `BROKER_NO_WORKER_ANSWERED`, `BROKER_TASK_RUNNING` e 404
    `BROKER_MESSAGE_GONE`.
  - Sessão e permissões (todas as rotas que usam `require(...)`): 403 `ADMIN_REQUIRED`, 403
    `LOGIN_SESSION_REQUIRED` (era "...requires a login session (JWT)...", agora um texto
    único), 401/403 `USER_INACTIVE` (era "Inactive user") e `ACCESS_DENIED` (era "Acesso
    negado").
  - `/admin/engines*`: 404 `ENGINE_NOT_FOUND`; 403 `CURRENT_PASSWORD_REQUIRED`; 409
    `VERSION_CONFLICT`, `ENGINE_NO_CREDENTIALS`, `ENGINE_SECRETS_KEY_MISSING`,
    `REMOTE_WORKER_NOT_RUNNING`, `LOCAL_ENGINE_NO_SPEND`, `REMOTE_CAPACITY_EXCEEDED`,
    `ENGINE_NOT_ACTIVATABLE` (mantém `problems`), `ENGINE_STATE_CONFLICT`; 422
    `CAPACITY_EXCEEDED` (mantém `vram`), `INVALID_BUDGET`, `INVALID_CREDENTIAL_FIELDS`,
    `CREDENTIALS_NOT_SUPPORTED`, `INVALID_CONFIGURATION`; 504 `REMOTE_WORKER_TIMEOUT`. O texto
    técnico original (sempre em inglês) vai em `technical`.
  - `/admin/routing/*`: 403 `CURRENT_PASSWORD_REQUIRED`; 409 `VERSION_CONFLICT`; 404
    `ROUTE_NOT_FOUND`; `ROUTE_REJECTED` (o status de antes, em geral 422).
  - `/internal/engine-hosts/.../operations`: o 403 sem corpo vira `HOST_OPERATION_MISMATCH`.
  - IAM: `message` e `next_steps` vêm do catálogo no idioma pedido; o texto específico
    (por exemplo o papel desconhecido) fica em `technical`.
- Os textos de engine-control que voltam em corpos de `GET` (`setup`, `reason`/`message` das
  ações) também seguem o idioma da requisição. `code` e `next_steps` são os mesmos nos dois.
- Interface de administração: as telas de controle de engines, perfis, acesso e IAM seguem em
  português e enviam `Accept-Language: pt-BR`; as telas de computação (engines, GPUs, rotas,
  status) são em inglês e usam o padrão. `ENGINE_SECRETS_KEY_MISSING` ganhou o próximo passo
  `set_server_secret`; a falta de worker-remote ao salvar uma rota responde
  `REMOTE_WORKER_NOT_RUNNING` (409).
- Fora do escopo do P-13: OpenAPI/Swagger, a mensagem de validação do FastAPI e as
  descrições de figuras ([features/languages.md](features/languages.md)).

## 2026-10: API bilíngue, inglês por padrão — parte 3 (API 1.10.0)

- Datalake e imagens passam a responder no idioma pedido em `Accept-Language` (inglês por
  padrão; `pt-BR` mantém a redação anterior). O `code`/`error_code` não muda. Mesmo contrato
  da parte 1; ver [features/languages.md](features/languages.md).
- **Mudança de comportamento: `detail` em texto vira objeto** (`{"code", "message"}`) nas
  recusas de `POST /datalakes/discover`, `/datalakes/buckets`, `/datalakes/partition-preview`,
  `POST/PATCH/DELETE /datalakes` e `/datalakes/{id}/*` (provedor, credenciais, bucket,
  nome, conexão vinculada/desativada, 502 de provedor), de `POST /jobs/{id}/datalake/retry`
  (`DATALAKE_JOB_NOT_COMPLETED` 409, `DATALAKE_DESTINATION_MISSING` 404), da validação de
  destino/particionamento (`DATALAKE_*`, `PARTITION_*`) e das recusas de
  `mode=full` e do upload facial, que agora usam o envelope de `/images/*`
  (abaixo): `IMAGE_IDEMPOTENCY_KEY_REQUIRED` 422, `IMAGE_IDEMPOTENCY_KEY_REUSED` 409,
  `IMAGE_JOB_DELETED` 410, `FLORENCE_NOT_READY` 503, `IMAGE_SUBMISSION_CONFLICT` 503,
  `IMAGE_PERSIST_FAILED` 503, `FACE_UPLOAD_FIELDS_INVALID` 422, `FACE_REQUEST_INVALID` 422,
  e os do destino de datalake (`DATALAKE_NOT_FOUND` 404, `DATALAKE_*` 422). Quem casava o
  texto deve ler `detail.error_code` (em `/images/*`) ou `detail.code` (demais rotas).
- **`/images/*` mantém `error_code` em toda parte:** todas as recusas dessas rotas (inclusive
  `mode=full`, `/images/faces/*` e o destino de datalake) respondem
  `{"detail": {"error_code", "message", "job_id"}}`, inclusive `VISION_TIMEOUT` com
  `poll_url`/`result_url`, `FACE_UNAVAILABLE` com `stages` e `VISION_ENGINE_UNAVAILABLE` com
  `retry_after`; só `message` segue o idioma. Dentro de `/images/*`, a conexão de datalake
  inexistente é `DATALAKE_NOT_FOUND` nesse envelope. Os 404 que não revelam o que existe
  continuam texto, localizado, só em `POST /images/{id}/cancel` (Full Analysis) e nas rotas
  `/datalakes*` (conexão). Mensagens de validação do Pydantic do datalake (`ConnectionConfig`, partições)
  seguem o idioma pedido, no formato de 422 de validação.
- `GET /images/capabilities` devolve `reason` no idioma pedido quando a API não vê worker de
  visão; o `reason` que o worker publica, e o `detail` de falha devolvido pelo worker de
  visão, continuam em inglês.
- Mensagens de `workers/vision` (`VisionError`): inglês, como sempre; as checagens de imagem
  feitas pela API (base64, tamanho, formato) agora saem também em português com `pt-BR`.
  O texto de falha de entrega ao datalake gravado pelo worker (`destination.error` em
  `GET /jobs/{id}/datalake`) sai em inglês (`DATALAKE_DELIVERY_FAILED`); os já gravados
  continuam em português.
- No 422 de validação do FastAPI, o `ctx.error` de um erro de datalake (`DatalakeError`)
  passa a serializar como `{"code", "params"}`; `msg` continua o texto no idioma pedido.

## 2026-10: API bilíngue, inglês por padrão — parte 2 (API 1.9.0)

- Mesma regra da parte 1 (`Accept-Language`, padrão inglês, `code` estável) para as demais
  rotas de job, a autenticação, os limites 429 e a criação de API keys. Restam datalake,
  imagens, admin, engines e IAM (partes 3 e 4), que seguem em português.
- **`detail` em texto vira objeto `{"code", "message"}`** (o status HTTP não muda; quem lia
  o texto passa a ler `detail.message`, ou melhor, ramificar por `detail.code`):
  - `GET /jobs/{id}/result`: 400 `TRANSCRIPT_NOT_PUBLISHED`, 400 `LIVE_SESSION_NOT_COMPLETED`,
    400 `JOB_NOT_FINISHED`, 500 `JOB_FAILED`, 404 `RESULT_NOT_FOUND`,
    404 `TRANSCRIPT_FORMAT_UNAVAILABLE`, 503 `IMAGE_REPORT_PENDING`, 503 `IMAGE_REPORT_UNAVAILABLE`.
  - `GET /jobs/{id}/pages`: 404 `JOB_NO_PAGES`. `GET /jobs/{id}/pages/{n}/status` e `.../result`:
    404 `PAGE_NOT_FOUND_IN_JOB`, 404 `PAGE_STATUS_NOT_FOUND`, 404 `PAGE_RESULT_NOT_FOUND`,
    400 `PAGE_NOT_FINISHED`, 500 `PAGE_FAILED`. `GET .../pages/{n}/pdf`: 404 `PAGE_NOT_FOUND`,
    404 `PAGE_PDF_NOT_FOUND`, 503 `FILE_STORAGE_UNAVAILABLE`.
  - `POST /jobs/{id}/pages/{n}/retry`: 400 `PAGE_NOT_FAILED`, 400 `PAGE_RETRY_LIMIT`,
    404 `MAIN_JOB_NOT_FOUND`, 404 `PAGE_NOT_FOUND_IN_JOB`, 503 `QUEUE_UNAVAILABLE`,
    500 `PAGE_RETRY_FAILED`; o 503 que era `{"code": "DATABASE_UNAVAILABLE"}` sem texto agora traz `message`.
  - `DELETE /jobs/{id}`: 500 `JOB_DELETE_DB_FAILED`. `DELETE /jobs/{id}/source`: 404 `SOURCE_NOT_FOUND`.
  - `GET /jobs`: 422 `JOB_STATUS_INVALID`, 422 `JOB_KIND_INVALID`, 422 `FOLDER_ROOT_NEEDS_PROJECT`,
    422 `FOLDER_NOT_IN_PROJECT`. `GET /search`: 500 `SEARCH_FAILED`.
  - `POST /auth/register`: 400 `EMAIL_ALREADY_REGISTERED`, `USERNAME_TAKEN`, `EMAIL_OR_USERNAME_EXISTS`.
    `POST /auth/login`: 401 `INVALID_CREDENTIALS` (com `WWW-Authenticate: Bearer`), 400 `USER_INACTIVE`.
    `POST /auth/refresh`: 401 `SESSION_INVALID`. Qualquer rota autenticada: 401 `NOT_AUTHENTICATED`
    (com `WWW-Authenticate: Bearer`) e 400 `USER_INACTIVE`. O status 401 não muda, então a
    interface continua encerrando a sessão por ele.
  - 429 `REQUEST_RATE_LIMITED` (limite por IP) e `LOGIN_RATE_LIMITED` (bloqueio de conta), ambos com `Retry-After`.
  - `POST /api-keys`: 422 `LOCATION_PROJECT_AND_ID` e os erros de nome de projeto
    (`PROJECT_NAME_EMPTY`, `PROJECT_NAME_CONTROL_CHARS`, `NAME_TOO_LONG`, `NAME_KEY_TOO_LONG`).
- Continuam **texto**, só que no idioma pedido: os 404 de job (`Job not found`), de job
  expirado (`Job not found or expired`, só para quem é dono), de projeto, pasta e API key.
- Textos de corpo 200 também seguem o idioma: `message` de `POST /upload|/convert|/transcribe`
  (job enfileirado, arquivo já processado, notas de `purge_source`, reprocessamento em outro
  projeto) e de `DELETE /jobs/{id}` e do retry de página.
- Não mudou: o 503 de `GET /health` (corpo de status, sem texto), a validação 422 do FastAPI e
  os `error_message` de páginas gravados pelos workers.

## 2026-10: API bilíngue, inglês por padrão — parte 1 (API 1.8.0)

- O texto legível (`message`) segue o header `Accept-Language`: inglês (padrão) ou
  português (`pt`, `pt-BR`). O `code` não muda. Toda resposta traz `Content-Language` e
  `Vary: Accept-Language`. Detalhes em [features/languages.md](features/languages.md).
- **Mudança de comportamento: o padrão passou de português para inglês.** Clientes sem
  `Accept-Language` (curl, SDKs, scripts) passam a receber mensagens em inglês; para manter
  o português, enviem `Accept-Language: pt-BR`. Quem casava texto deve casar `detail.code`.
- Esta parte cobre as recusas de `/upload`, `/convert` e `/transcribe`, projeto/pasta
  (também em `/images/*` e o 422 de `POST /api-keys`), tags, sessões ao vivo e os 404 de
  job/projeto/pasta/API key (continuam texto, no idioma pedido). As demais rotas (auth, API keys, datalake, imagens, admin, engines, IAM) migram
  nas partes seguintes e seguem em português até lá.
- Sessões ao vivo: os 503 de `POST /transcribe/live/sessions` e o `message` de
  `GET /transcribe/live/sessions/availability` (1.6.0) seguem o idioma pedido; `Retry-After`
  continua. `GET /search` 503 (`SEARCH_UNAVAILABLE`, 1.6.1) e o 422 `INVALID_CALLBACK_URL` (1.7.0)
  também.
- Mensagens de erro de job gravadas pelos workers (`error`) passam a sair em inglês; as já
  gravadas continuam como estão. Mensagens do OpenAPI, validação do FastAPI e descrições de
  figuras não são traduzidas.

## 2026-10: Webhook de conclusão de job (API 1.7.0)

- `POST /upload`, `POST /convert` e `POST /transcribe` aceitam `callback_url` (https). Quando
  o job principal termina, a plataforma envia um `POST` assinado (HMAC-SHA256,
  `X-Ingestify-Signature: t=<unix>,v1=<hex>`) com `job.completed`, `job.failed` ou
  `job.partial`: só metadados, nunca o Markdown. Falhas de rede e 5xx/408/429 são repetidas
  até 6 vezes; 3xx e outros 4xx não. Contrato completo em `docs/features/webhooks.md`.
- Novo `GET /webhooks/signing-secret` (o segredo é por usuário, derivado de
  `WEBHOOK_SIGNING_SECRET` ou, se vazio, de `JWT_SECRET_KEY`). `GET /jobs/{job_id}` ganha o
  bloco `webhook` (host, estado e tentativas da entrega).
- Novo 422 `INVALID_CALLBACK_URL` (URL http, local, privada, com credenciais ou longa demais).
- Colunas novas em `jobs`: `callback_url` e `webhook_state` (alembic `e5c90026a7d3`; também
  criadas no boot). O antigo `callback_url` de `ConvertRequest` e `send_callback`, que nenhuma
  rota usava, foram removidos. Retrocompatível.

## 2026-10: Sem sucesso silencioso (API 1.6.1)

- `GET /search` responde `503` com `{"detail": {"code": "SEARCH_UNAVAILABLE", "message"}}`
  quando o Elasticsearch falha. Antes respondia `200` com `results: []`, indistinguível de
  "nenhum documento encontrado".
- Worker sem Docling instalado **falha** a conversão (`Docling is not available in this
  worker: <erro de import>`, com as retentativas de sempre). Documento único termina
  `failed`; PDF dividido (2 ou mais páginas) divide normalmente, cada página falha após
  as retentativas e o job termina `partial` (`PAGES_FAILED`) com o erro em cada página.
  Antes o job era marcado `completed` com um Markdown de exemplo (Lorem ipsum).

## 2026-10: Disponibilidade da transcrição ao vivo (API 1.6.0)

- `GET /transcribe/live/sessions/availability` diz, sem reservar vaga, se uma sessão
  seria aceita agora: `{"available", "code", "message", "diarization": {...}}`, com os
  mesmos códigos que o `POST` responderia (`LIVE_DISABLED`, `LIVE_NOT_READY`,
  `LIVE_CAPACITY_FULL`, `LIVE_DIARIZATION_NOT_READY`).
- A página `/live` consulta ao abrir e a cada 5 s parada: com o worker fora do ar, avisa
  antes e desabilita "Iniciar microfone"; a identificação de falantes fica desabilitada
  quando não está pronta.
- Os 503 de `POST /transcribe/live/sessions` passam a trazer `message` junto do `code`.

## 2026-10: Códigos de erro na criação de jobs (API 1.5.0)

- Toda recusa de `POST /upload`, `POST /convert` e `POST /transcribe` traz
  `{"detail": {"code", "message"}}`, e o Swagger lista os códigos de cada status
  (*Responses*). Códigos: `INVALID_FILE_FORMAT` (novo: o conteúdo contradiz a extensão,
  ex.: HTML salvo como `.pdf`, que antes era aceito e falhava no worker), `FILE_EMPTY`,
  `FILE_TOO_LARGE`, `FOLDER_LIMIT`, `PROJECT_LIMIT`, `PROJECT_REQUIRED`,
  `PROJECT_ARCHIVED`, `INVALID_LOCATION`, `INVALID_TAGS`, `INVALID_SOURCE_TYPE`,
  `FILE_REQUIRED`, `SOURCE_REQUIRED`, `SOURCE_TOKEN_REQUIRED`, `INVALID_OUTPUT_FORMAT`,
  `UNSUPPORTED_MEDIA_FORMAT`, `TRANSCRIPTION_DISABLED`, `QUEUE_UNAVAILABLE`,
  `DATABASE_UNAVAILABLE` (ganhou `message`), `JOB_CREATE_FAILED`.
- O 422 de validação do FastAPI (todas as rotas) mantém `detail` como lista e ganha `code`
  no topo: `FILE_MISSING` quando o campo `file` não chegou (em geral um upload cortado),
  `VALIDATION_ERROR` nos demais.
- `MAX_FOLDERS_PER_PROJECT` passa de 500 para 10000; `0` nele ou em
  `MAX_PROJECTS_PER_USER` desliga o limite.
- Nas rotas `/images/*`, o limite de pastas/projetos responde `error_code: FOLDER_LIMIT` /
  `PROJECT_LIMIT` (antes `INVALID_LOCATION`), no envelope de sempre.
- Tags inválidas: `INVALID_TAGS` em todas as rotas que aceitam `tags`; em `/images/*` e
  `/images/faces` como `error_code`, no envelope delas.
- **Mudança de comportamento: `detail` em texto vira objeto.** Os erros acima, e os 422 de
  tags em `PUT /jobs/{job_id}/tags` e nas sessões ao vivo, respondiam `{"detail": "texto"}`. Clientes que
  liam `detail` como texto devem ler `detail.message` (a interface web foi ajustada). Os
  404 de projeto/pasta e os 401/403 de autenticação não mudam.

## 2026-10: Saída em Markdown nas rotas de imagem (API 1.4.0)

- As oito rotas de imagem (`/images/describe`, `/images/ocr`, `/images/analyze`,
  `/images/faces` e as variantes `/upload`) aceitam `output_format`: `json` (padrão, o
  corpo de sempre, byte a byte) ou `markdown`. Com `markdown`, a resposta síncrona de
  sucesso (200) é `text/markdown; charset=utf-8`; 202 (enfileirado), 504 e erros
  continuam JSON. Valor fora de `json|markdown` responde 422.
- O formato fica gravado no job (`configuration.options.output_format`, só quando
  `markdown`) e é o padrão de `GET /jobs/{job_id}/result`; `?format=json` ou
  `?format=markdown` escolhem na leitura. Em full/faces, `?format=json` continua sendo o
  relatório sem envelope. Formatos de transcrição num job de imagem respondem 422
  `IMAGE_RESULT_FORMAT_UNSUPPORTED`; formato desconhecido, `RESULT_FORMAT_INVALID`.
- `output_format` não entra na Idempotency-Key de full/faces: repetir a chave com outro
  formato devolve o mesmo job, apenas renderizado no formato pedido.
- Renderização em `backend/shared/vision_markdown.py` (determinística; o texto do modelo
  é escapado e nunca abre HTML nem estrutura Markdown; nunca inclui `image_base64`).
- Interface: o job de imagem tem "Download Markdown" / "Download JSON" com o resultado
  servido pela API.
- **Mudança de comportamento: `?format=markdown` em jobs de imagem.** Até a API 1.3.0,
  `GET /jobs/{job_id}/result?format=markdown` de um job de imagem (describe, ocr, analyze,
  full, faces) devolvia o envelope JSON padrão; agora devolve o Markdown renderizado
  (`text/markdown; charset=utf-8`). Afeta clientes que mandavam `?format=markdown` a jobs
  de imagem e liam a resposta como JSON (a interface web fazia isso e foi ajustada).
  Migração: use `?format=json` (em describe/ocr/analyze, o mesmo envelope; em full/faces,
  o relatório sem envelope, como antes) ou omita `?format=` num job criado sem
  `output_format=markdown` para receber o envelope padrão. Transcrições e documentos não
  mudam.
- **Mudança de comportamento: `?format=` inválido.** Um formato desconhecido em
  `GET /jobs/{job_id}/result` (qualquer tipo de job) responde 422 com o objeto do catálogo
  de erros (`detail: {code: "RESULT_FORMAT_INVALID", message, next_steps}`) em vez de uma
  string em `detail`. Clientes que liam `detail` como texto devem ler `detail.message`.

## 2026-10: Descrição e OCR das figuras no Markdown (API 1.3.0)

- `POST /upload` e `POST /convert` aceitam `describe_images` e `ocr_images` (padrão
  `false`): cada figura do documento é descrita (Florence-2, **em inglês**) e/ou tem o
  texto lido (`<OCR>`) no worker de visão, e o texto entra no Markdown num blockquote
  logo depois da figura (`> **Figure (description, English):** …`,
  `> **Text in figure (OCR):** …`). Só figuras, nunca páginas renderizadas; imagens
  iguais são analisadas uma vez; limites `CONVERSION_FIGURE_MAX_COUNT`,
  `CONVERSION_FIGURE_TIMEOUT_SECONDS`, `CONVERSION_FIGURE_STALL_SECONDS`.
- Nova etapa depois da conversão/merge (`workers/figure_tasks.py`), sem nenhum worker de
  conversão esperando pela visão; o job fica `processing` (90–99%) até o texto entrar e o
  `purge_source` só roda depois disso. Falha de uma figura não derruba o job.
- Resultado: `figures_described`, `figures_ocr`, `figures_skipped`; `assets[].description`
  e `assets[].ocr_text`. As opções entram no `operation_key` só quando `true`.
- `POST /convert` aceita `docling_preset`. `/convert` (interface) reúne todas as opções de
  PDF num grupo "PDF options".
- Robustez da etapa: marcador durável `jobs.figures_stage`/`figures_stage_at` (migração
  `d4b80025f6c2`) que o monitor de jobs travados respeita (um job na etapa é completado,
  nunca falhado); figuras com prioridade 9 na fila de visão (as rotas interativas saem
  antes) e no máximo `CONVERSION_FIGURE_WINDOW` por job em voo, colocadas na rota de
  visão na hora do envio, com backoff; finalize que falha completa com placeholders;
  saídas públicas de página sem marcadores; limite de figuras temporárias por documento.

## 2026-10: PDFs com avisos do qpdf não falham mais na divisão

- O qpdf sai com código 3 quando conclui com avisos (ex.: tabela de referências cruzadas
  danificada que ele reconstrói). O divisor tratava isso como falha e o job terminava com
  `SPLIT_FAILED`. Agora todas as chamadas usam `--warning-exit-0` (avisos vão para o log),
  a contagem e a extração caem para PyPDF2 quando o qpdf falha de verdade, e cada página
  extraída é validada (abre e tem exatamente 1 página).
- A mensagem de `SPLIT_FAILED` deixou de pedir para reenviar o mesmo arquivo.

## 2026-10: Pool de conexões do banco esgotava sob carga (correção)

- Rotas de imagem com `wait=true` (`/images/describe`, `/images/ocr`, `/images/analyze` e
  `/images/faces`, inclusive `mode=full`) seguravam uma conexão do pool durante toda a
  espera pelo Celery (até `VISION_REQUEST_TIMEOUT_SECONDS`). Uma rajada de chamadas
  esgotava as 15 conexões da API e o resto do app travava esperando (`QueuePool limit ...
  reached`). Agora a sessão é fechada antes da espera, e a análise completa/faces consulta
  o job com sessões curtas fora do event loop.
- Pool configurável por processo: `DB_POOL_SIZE` (20), `DB_MAX_OVERFLOW` (20),
  `DB_POOL_TIMEOUT` (15 s). O MariaDB do dev foi para `max_connections=500`.

## 2026-10: Páginas públicas de funcionalidades (/features)

- Novas páginas públicas em inglês: `/features` (índice), `/features/documents`,
  `/features/audio-video` e `/features/images`, com metadata (title, description,
  canonical, OpenGraph `en_US`), exemplo `curl` com os endpoints e campos reais e links
  para os tópicos de `/docs` via `docsHref`.
- Conteúdo derivado do código e de `docs/features/*`: presets Docling (`fast`/`balanced`/
  `quality` só em `/upload`), páginas de PDF e retry, `image_mode`/`page_images`,
  `purge_source`, dedup; `POST /transcribe` (faster-whisper `turbo` por padrão, formatos
  markdown/srt/vtt/txt/json, live e diarização apenas quando habilitados); as 15 tarefas
  Florence-2 de `GET /images/capabilities`, `wait`, Full Analysis, faces (desligado por
  padrão) e entrega em datalake só para Full Analysis/faces.
- Header público ganha o link **Features**; `app/sitemap.ts` lista as quatro rotas.
- Testes: `frontend/tests/feature-pages.test.cjs` (slugs de docs, tarefas iguais a
  `vision_capabilities.py`, header e sitemap) e `public-navigation-browser.py` estendido.

## 2026-10: Imagens da conversão na interface e no portal /docs

- `/convert`: documentos ganham "Extract images" (`image_mode=referenced`) e "Render each
  page as an image" (`page_images=true`, com a orientação de usar em slides, escaneados e
  páginas que são uma imagem só), nas quatro abas, e o aviso de retenção ligado a "Don't
  keep the original file after converting" (as imagens ficam `ASSET_RETENTION_SECONDS`, ou
  até "Delete original files"). As abas URL / Google Drive / Dropbox deixam de mostrar
  "coming soon" e enviam para `POST /convert`; `jobsApi.convert` manda o token do provedor
  no header `X-Source-Token` (o campo `auth_token` que enviava era ignorado pela API) e as
  opções de imagem.
- Página do job: aba "Images" com miniaturas carregadas com a credencial da sessão (o
  mesmo loader do Markdown, agora `hooks/use-asset-url.ts`), página/tipo/dimensões/tamanho,
  download de cada PNG, "Download all (.zip)" (ZIP sem compressão gerado no navegador),
  `assets_expire_at`, figuras puladas (`assets_skipped`) e o estado de apagadas (410). O
  botão "Delete original files" e a confirmação dizem que as imagens extraídas também são
  apagadas; depois que o original já foi apagado, o botão vira "Delete extracted images"
  enquanto `assets_available`. Um PDF `partial` deixa de aparecer como "Waiting in the
  queue…".
- Portal /docs (pt/en): campos de `assets[]` lidos do schema OpenAPI, `assets_available` /
  `assets_expire_at` em "Acompanhar o job", ETag/304/404/410/503 da rota de assets, retenção,
  `DELETE /jobs/{id}/source` apagando as imagens (`assets_deleted`), erros novos, a receita
  "PDF → imagens → descrição/OCR" com curl, deduplicação por sha256 nas rotas de imagem e
  tentativas de `Idempotency-Key`. Removidos: a seção de imagens morta de `MediaSections`
  (dizia que o resultado de visão não persistia), "trocar o preset no reenvio não força
  outra conversão" (o preset faz parte da chave) e "as abas URL/Drive/Dropbox ainda não
  concluem o envio".

## 2026-10: Imagens da conversão de documentos (API 1.2.0)

- `POST /upload` e `POST /convert` ganham `image_mode` (`none` padrão | `referenced`) e
  `page_images` (padrão `false`). `referenced` liga `generate_picture_images`, guarda cada
  figura do Docling como PNG (`assets/{job_id}/p{pág:04d}-img{idx:02d}-{sha12}.png` no bucket
  de resultados) e o Markdown a referencia (`![Image](/jobs/{job_id}/assets/{name})`, via
  `ImageRefMode.REFERENCED`); `page_images` renderiza cada página do PDF (pypdfium2).
  Com os padrões o Markdown é idêntico ao de antes.
- `GET /jobs/{id}/result`: `result.assets[]` (`name`, `kind` `picture`|`page`, `page`,
  `bbox`, `sha256`, `mime`, `width`, `height`, `size_bytes`, `url`), em ordem de página, e
  `result.assets_skipped`. PDF dividido: cada página extrai com o número absoluto, o merge
  concatena sob o job principal e aplica os limites do job.
- Nova rota `GET /jobs/{job_id}/assets/{name}` (`jobs.read`): PNG em streaming, `ETag`
  sha256, `Cache-Control: private`, `304`; só nomes do manifesto do job (`404
  ASSET_NOT_FOUND`); `410 SOURCE_PURGED` (`cause: ASSETS_PURGED`) depois de apagadas.
- `purge_source`: as imagens não são apagadas no fim do job; expiram
  `ASSET_RETENTION_SECONDS` (3600) depois, pela task `workers.image_full_tasks.reconcile`.
  `DELETE /jobs/{id}/source` as apaga na hora (`assets_deleted` na resposta) e
  `DELETE /jobs/{id}` também. `GET /jobs/{id}` informa `assets_available`/`assets_expire_at`.
- Dedup: as opções de imagem entram no `operation_key` (só quando não são o padrão).
- Novas colunas `jobs.assets_manifest`, `assets_expire_at`, `assets_deleted_at` (alembic
  `c3a70024e5b1`, também adicionadas no boot). Novas variáveis `CONVERSION_IMAGES_SCALE`,
  `CONVERSION_PAGE_IMAGE_DPI`, `CONVERSION_ASSET_MIN_PX`, `CONVERSION_ASSET_MAX_COUNT`,
  `CONVERSION_ASSET_MAX_TOTAL_MB`, `ASSET_RETENTION_SECONDS`.
- `info.version` 1.1.0 → **1.2.0** (contrato cresceu de forma compatível).
- Revisão: `image_mode=none` não muda mais a escala das figuras (`CONVERSION_IMAGES_SCALE`
  só com `referenced`); orçamento do job por PDF dividido reservado no Redis antes de
  codificar/enviar (o merge segue como autoridade); limites checados antes de codificar e
  de renderizar; job `failed`/`partial` sem manifesto lista o que existe ou apaga o
  prefixo; manifesto gravado antes de publicar (sem URL sem manifesto); expiração com lock
  Redis e adiamento de falhas; `DELETE /jobs/{id}/source` registra as imagens antes da
  origem; resultado de página só com os campos públicos; dedup ignora jobs cujas imagens
  expiram logo; a interface carrega as imagens com a credencial.
- Teste `test_compose_passes_iam_mode_wherever_engine_access_enabled_goes` considera só os
  `docker-compose*.yml` versionados (overlays locais não rastreados não o quebram mais).

## 2026-10: OpenAPI/Swagger e portal de docs atualizados (API 1.1.0)

Só documentação e metadados: nenhuma rota, status, campo ou esquema mudou
(`operationId`s e `components.schemas` idênticos).

- `info.version` 1.0.0 → **1.1.0**. Primeira mudança desde 1.0.0: o contrato só cresceu
  de forma compatível (projetos, IAM, `purge_source`, análise de imagem, live...), então
  é um *minor*; pular para outro número inventaria versões que nunca existiram. `GET /`
  passa a ecoar `app.version` em vez de um "1.0.0" fixo.
- `info.description` reescrita: visão geral, autenticação (JWT × `X-API-Key`, root e
  `GET /auth/setup`/`ROOT_SETUP_TOKEN`), permissões IAM, projetos, estados do job
  (`pending`/`queued`/`processing`/`completed`/`partial`/`failed`/`cancelled`),
  `purge_source` e `DELETE /jobs/{job_id}/source`, `Idempotency-Key` com tentativas,
  formato do corpo de erro (`code`/`message`/`next_steps`/`cause`/`technical`) e limites
  de taxa. Vive em `backend/api/openapi_docs.py`.
- `tags` declaradas (`openapi_tags`) com descrição e ordem do Swagger; nova tag `Status`
  para `GET /` (antes sem tag, no grupo "default") e `GET /health` (antes em Conversion).
- Resumos (`summary`) de todas as 138 operações em português (121 alterados).
- Descrições de `bearerAuth`/`apiKeyAuth` explicam o Authorize e quando a API key não vale.
- `docs/api-reference.md` agrupa as operações na ordem das tags e mostra a descrição de cada uma.
- Portal (`frontend/app/docs`): autenticação com root/`GET /auth/setup`; "Acompanhar o job"
  com os sete estados (lidos do enum do snapshot) e os campos `source_*`; "PDF e
  documentos", "Páginas de PDF", transcrição e os guias de imagem com `purge_source`,
  `DELETE /jobs/{id}/source`, 410 `SOURCE_PURGED`/409 `SOURCE_NOT_AVAILABLE` e as
  tentativas da `Idempotency-Key`; "Erros" com o corpo `code`/`message`/`next_steps`/
  `cause`/`technical`; "Acesso RBAC e ABAC" vira "Acesso e permissões (IAM)" (mesmo slug
  `engine-access`) com o modelo atual; "Configurações da plataforma" deixa de citar
  `/auth/registration-settings` e `/admin/settings`, que não existem; link para o ReDoc
  ao lado do Swagger e do OpenAPI JSON.
- `tests/test_openapi_metadata.py`: toda operação tem tag declarada e resumo; Swagger e
  ReDoc carregam atrás de `root_path=/api`.

## 2026-10: Raiz do repositório enxuta

- Scripts de desenvolvimento movidos para `scripts/dev/`: `start.sh`, `rebuild.sh`, `infra.sh`,
  `run_api.sh`, `run_worker.sh`, `stop_api.sh`, `validate-frontend.sh`. Os alvos do `Makefile`
  (`make start`, `make rebuild`, …) não mudam; os scripts funcionam de qualquer diretório.
- Removidos testes manuais obsoletos da raiz: `test_auth.sh`, `test_pagination.sh`,
  `test_upload_apikey.sh`, `test_conversion_flow.py` (cobertos pela suíte `pytest` e por `scripts/`).
- Os `docker-compose*.yml` ficam na raiz: o host agent fixa o caminho e o hash de cada um.

## 2026-10: `purge_source` nas rotas de imagem

- As oito rotas de imagem aceitam `purge_source` (padrão `false`): form em
  `/images/describe/upload`, `/images/ocr/upload`, `/images/analyze/upload`,
  `/images/faces/upload`; campo JSON em `/images/describe`, `/images/ocr`,
  `/images/analyze` e `/images/faces`. Está no contrato OpenAPI.
- Com `true`, toda cópia guardada da imagem original é apagada quando o job termina
  (`completed`, `failed`, `partial` ou `cancelled`): handoff local, `images/{job_id}/source`
  e prévias normalizadas da Full Analysis/rostos, e a imagem embutida no resultado
  (`image.image_base64`, que os workers já gravam como `null`). O resultado da inferência
  fica. Grava `jobs.purge_source` e `jobs.source_deleted_at` (sem migração nova).
- `GET /jobs/{id}` passa a reportar `source_available`/`source_deleted_at`/`source_deletable`
  corretamente para jobs de imagem, e `DELETE /jobs/{id}/source` funciona neles (`404` sem
  cópia, `409` em processamento).
- O valor devolvido pelas tasks de visão ao backend do Celery não carrega mais a imagem.
- Full Analysis/rostos: `purge_source` fica fora do fingerprint da `Idempotency-Key`;
  repetir a chave com outro valor devolve a tentativa existente sem alterá-la.
- Front: a opção "Don't keep the original file after processing" aparece também para imagens.
- Purge de imagem que falhou (armazenamento fora) é refeito pela task periódica
  `workers.image_full_tasks.reconcile` (até 20 jobs por minuto, idempotente).
- Worker de Full Analysis que perdeu o lease não deixa mais a prévia em tamanho real para
  trás; `source_available`/`DELETE /jobs/{id}/source` listam `images/{id}/source`,
  `images/{id}/preview/` e relatórios não selecionados, e consideram o resultado no Redis.

## 2026-10: Guardar ou apagar os arquivos de origem de documentos

- `POST /upload` e `POST /convert` aceitam `purge_source` (form, padrão `false`; mesmo
  nome e sentido do `/transcribe`). Com `true`, os **arquivos de origem** — o original
  (MinIO `uploads/…` e cópias locais, inclusive o download de URL no diretório de
  trabalho) e os PDFs por página de um PDF dividido (`pages/{job_id}/…`) — são apagados
  quando o job MAIN termina de vez: `completed`, ou `failed`/`partial` **depois de
  esgotadas as tentativas automáticas**; nunca com retry ou página pendente. O Markdown
  fica. A opção e a data ficam nas colunas `jobs.purge_source` e `jobs.source_deleted_at`
  (a opção pedida no próprio request também aparece na configuração solicitada). Falha ao
  apagar não muda o job.
- **Migração aditiva Alembic `b8f20022e1c4`** (head única; também no boot por
  `_add_missing_columns`): colunas `jobs.purge_source`, `jobs.source_deleted_at`,
  `jobs.operation_key` e índice único `uq_pages_job_page (job_id, page_number)`. A migração
  remove antes linhas de página duplicadas (fica a `COMPLETED`, senão a mais recente); o
  boot não apaga nada e pula o índice se houver duplicatas.
- Contabilidade de purge/dedup (`operation_key`, `source_deleted_at`, `purge_source` vindo
  de uma duplicata) **não aparece mais** em `GET /jobs/{id}.configuration` nem em
  "Configuração solicitada"; os campos `source_*` de `GET /jobs/{id}` continuam.
- Split que esgota as tentativas marca o job MAIN `failed` (mensagem `SPLIT_FAILED`) e
  aplica `purge_source` (antes: `processing` para sempre, `DELETE /source` 409 para
  sempre). Um retry do split reaproveita as linhas `pages` (e os page job ids) da
  tentativa anterior e não reenfileira página que já começou.
- Retry automático que não pôde ser publicado (broker fora) marca o job `failed` (ou a
  página `failed`) com `RETRY_NOT_QUEUED`, em vez de `pending` para sempre.
- Monitoramento: `detect_stuck_jobs` agora grava de fato no MySQL (antes alterava objetos
  de uma sessão fechada); página travada → `failed`, recontagem do pai (`partial`) e
  `purge_source`. `auto_retry_failed_pages` reenfileira de verdade pelo mesmo caminho do
  retry manual (antes deixava a página `pending` sem fila); job sem original é pulado.
- **Mudança de contrato:** `POST /admin/jobs/{job_id}/retry-all-failed` reenfileira cada
  página `failed` (mesmo caminho do retry manual, sob o lock do job) e põe o job em
  `processing`; resposta com `pages_retried` e `page_job_ids` (sai
  `pages_marked_for_retry`/`note`); `404` para job inexistente; `409 SOURCE_NOT_AVAILABLE`
  sem mudar nada se o original foi apagado.
- `recount_parent_pages` lê o pai com `SELECT … FOR UPDATE` e as páginas com leitura
  bloqueante: recontagens concorrentes não gravam contagens velhas.
- Frontend: a lista de páginas e o aviso de fila tratam `partial` como estado final (antes
  a página do job consultava para sempre).
- **Mudança de comportamento:** depois do apagamento o retry manual de página responde
  `409 SOURCE_NOT_AVAILABLE` sem mudar nada (antes: página presa em `pending` e `500`), e
  `GET /jobs/{id}/pages/{n}/pdf` responde `410 SOURCE_PURGED` com a data.
- Nova rota `DELETE /jobs/{job_id}/source` (`jobs.delete`): apaga os arquivos de origem
  de um job terminado (documento ou áudio) e responde `{job_id, source_deleted: true,
  source_deleted_at}`; `404` sem arquivos ou de outro usuário; `409 JOB_STILL_PROCESSING`
  enquanto o job, um retry automático ou uma página está pendente.
- `GET /jobs/{job_id}` ganha `source_available`, `source_deleted_at` e `source_deletable`
  (todos do MySQL).
- **Mudança de comportamento (status):** um PDF dividido cujas páginas terminaram todas,
  com alguma falha definitiva, passa a **`partial`** ("N de M páginas falharam…") em vez
  de ficar `processing` para sempre; o retry de página o reabre (`processing`). Entre
  tentativas automáticas, `process_conversion` deixa o job `queued` (antes `failed`), a
  página espera como `pending` (antes `failed`) e o merge mantém o job `processing`.
- **Mudança de comportamento (deduplicação):** a chave inclui a operação (preset do
  Docling numa conversão, perfil numa transcrição); jobs de imagem nunca são devolvidos;
  jobs `failed` **ou `partial`** nunca são devolvidos (reenviar é a nova tentativa). Com
  `purge_source=true` a duplicata passa a apagar a origem (na hora se já terminou); com
  `false`, uma duplicata sem origem (ou que vai apagá-la) não é reaproveitada. A resposta
  de `/upload`, `/convert` e `/transcribe` ganha `duplicate` e `source_available`.
  Consequência: `/upload` (preset padrão `fast`) e `/convert` (sem preset) **não
  deduplicam mais entre si** — o mesmo arquivo enviado aos dois cria dois jobs.
- `DELETE /jobs/{job_id}` passa a apagar o original de qualquer job no bucket certo
  (antes: só transcrições, e sempre no bucket de áudio) e os PDFs por página.
- `/transcribe` grava `purge_source` também em `job_configurations` e apaga o áudio
  também quando a transcrição falha de vez.
- **Idempotency-Key por tentativa** (`/images/analyze` `mode=full` e rostos): uma chave
  cuja última tentativa terminou `failed` cria a tentativa seguinte (job novo) em vez de
  devolver o job falho; respostas trazem `attempt`. Migração aditiva Alembic
  `a7d30021c5e9` (`image_analysis_submissions.attempt`, também em `_ADDED_COLUMNS`).
- Frontend: caixa "Don't keep the original file after converting" no formulário de
  arquivo; botão "Delete original file" habilitado por `source_deletable`; "Original files
  deleted on …"; retry de página escondido (com explicação) sem original; aviso de
  duplicata no upload. Não há a opção nas abas URL/Drive/Dropbox (não guardam original).
- `scripts/dev/start.sh` mostra o próprio caminho (`./scripts/dev/start.sh`).

## 2026-10: Spec 0020 — perfis de execução padrão na instalação

- O root cria e publica um perfil `Padrão — <modelo>` por modelo aprovado do catálogo e
  um perfil `<engine> — <feature>` por binding configurado, e vincula este último quando a
  engine/feature ainda não tem perfil desejado. Roda na criação do root, em todo boot da
  API com root, quando um host agent se registra ou volta, e por
  `scripts/seed_execution_profiles.py` / `python -m shared.access.seed` (`--dry-run`).
- **Mudança de comportamento:** engines vinculadas pela semeadura passam a "gerenciadas"
  (escritores legados de capacidade exigem operação), e engines sem atributos recebem o
  ambiente da instalação. Nada é aplicado, implantado ou reservado.
- O perfil de engine semeado antes de poder ser vinculado é conferido com a configuração
  atual da engine antes do vínculo: se só a semeadura mexeu nele, ganha revisão nova; se um
  admin mexeu, `SEEDED_PROFILE_STALE`. Perfis locais apontam para o host que serve a
  feature/GPU (`HOST_AMBIGUOUS` com mais de um); cooldown segue o `scaledown_window` da
  engine; `ENVIRONMENT` desconhecido ⇒ `ENVIRONMENT_UNKNOWN` (antes contava como
  production); a classificação da engine só é gravada junto com o vínculo.
- O cadastro do root agenda a semeadura em background (a resposta não espera o lock do
  epoch). Mudança de manifest no heartbeat re-semeia no máximo uma vez por minuto por host.
- `register_engine_host.py` valida e prepara o JSON num arquivo temporário (fsync), guarda
  `<arquivo>.bak` e reescreve o alvo no lugar (mesmo inode); arquivo novo nasce `0600`
  com `O_EXCL` (`--identities-group 10001` o deixa `0640`). A API tenta de novo uma vez
  quando lê um JSON parcial.
- **Mudança visível ao cliente (API):** `POST /admin/engines/{id}/operation-plans` com capability
  desabilitada responde `422 RUNTIME_PROFILE_REQUIRED` / `403 ACCESS_DENIED` (antes `503`);
  cooldown sem perfil desejado responde `409 NOTHING_TO_COOL_DOWN`. Nas rotas de controle,
  perfis/acesso e IAM, `detail.message` agora é sempre em português (catálogo único) e vem
  com `next_steps`; `detail.code` não mudou. Ver
  [execution-profiles](features/execution-profiles.md#corpo-de-erro).
- Sem `IAM_MODE=enforce` a semeadura não faz nada (`ACCESS_NOT_ENABLED`). Ver
  [execution-profiles](features/execution-profiles.md#perfis-padrão-da-instalação-spec-0020).

## 2026-10: Spec 0019 — usuário root na primeira inicialização

Ver a spec 0019.

- **A primeira conta cadastrada numa instalação sem nenhum usuário vira root** (`users.root_slot = 1`,
  `is_admin = true`), único por índice único e irrevogável pela aplicação. Migration
  `f1c90019d3e4` (depois de `d4e80018a2b6`); a coluna também é criada no boot.
- **Mudança de comportamento:** numa instalação **nova** (sem usuários) com
  `ENVIRONMENT=production` e sem `ROOT_SETUP_TOKEN`, o cadastro fica fechado
  (`403 ROOT_SETUP_TOKEN_REQUIRED`) até o token ser configurado. Instalações com usuários não
  mudam; designe o root com `make_admin.py --root`. O compose repassa `ROOT_SETUP_TOKEN` à API.
- `GET /auth/setup` (público, com `root_pending`), `is_root` em `/auth/me`, `make_admin.py --root`.
- `PUT /admin/access/subjects/{id}/state` recusa desativar ou rebaixar o root (`409 ROOT_IMMUTABLE`).

## 2026-10: Spec 0018 — IAM: convergência do RBAC/ABAC de engines (0009)

Ver a spec 0018 e a
[seção 6 do runbook](runbooks/execution-profiles-access.md#6-convergência-no-iam-spec-0018).

- **Grants de engines viram `iam_bindings`** da família `engines`, com o **mesmo id** do grant
  (decisões e auditoria que citam `grant_id` continuam válidas). A decisão da 0009 não muda:
  `policy.authorize`, "um grant satisfaz integralmente", vários grants do mesmo papel,
  delegação por envelope, epoch e admissão de efeito. Papéis de plataforma e de engines nunca
  se enxergam (`/iam/check`, `platform_roles` e `ROLE_ABOVE_GRANTOR` ignoram engines).
- **Migration `d4e80018a2b6`** (depois de `03e70014b8c5`): colunas `permissions`,
  `condition_ref`, `delegation`, `parent_id`, FKs e índice `ix_iam_bindings_subject_role` em
  `iam_bindings`; cópia + reconciliação + validação sob o lock do epoch; marcador
  `0018_engine_bindings`. A reconciliação roda também a cada boot da API e dos workers e só
  restringe. Gate antes do deploy: `python -m shared.iam.engine_equivalence` (ou
  `scripts/iam_engine_equivalence.py`) com 0 divergências.
- **`access_role_grants` vira espelho só-escrita** para rollback: toda concessão/revogação de
  engines grava a linha de mesmo id na mesma transação. O downgrade aplica nela o mais
  restritivo antes de apagar os bindings `engines`.
- **Flag:** `IAM_MODE=enforce` liga o acesso de engines; `ENGINE_ACCESS_ENABLED` vira alias
  depreciado que, quando definido (`true`/`false`), vence com aviso no boot; vazio = não
  definido. `ENGINE_ACCESS_ENABLED=false` continua sendo a alavanca de emergência. Os compose
  files passam `IAM_MODE` e `ENGINE_ACCESS_ENABLED` (default vazio) a todos os processos que
  decidem engines, e cada um registra `engine_access_enabled=` no boot. **Atenção:** antes
  desta release `ENGINE_ACCESS_ENABLED` ausente valia `false`; agora segue `IAM_MODE`. Uma
  instalação com `IAM_MODE=enforce` e a variável ausente (nunca ligou engines, ou desligou
  apagando a linha) passa a ligar o enforcement de engines e a exigir o esquema da 0009, e
  os grants ativos de `access_role_grants` voltam a valer: fixe `ENGINE_ACCESS_ENABLED=false`
  ou revise/revogue esses grants antes do deploy (runbook §6.1).
- **InnoDB:** as leituras com lock da família `engines` travam bindings só pela chave
  primária (sem gap): uma admissão de efeito de um filho delegado não entra mais em deadlock
  com uma concessão de plataforma ao dono do pai. Conceder e revogar papéis `engines` leem
  autoridade e delegação com lock, vendo uma revogação do pai mesmo com snapshot antigo.
  Testes opt-in em MySQL (`ENGINE_CONTROL_TEST_DATABASE_URL`) para concorrência e para o
  round trip da migração.
- **Boot:** com `IAM_MODE` diferente de `off` (inclusive `shadow` com engines desligado) ou
  engines ligado, a API não sobe sem a migração da 0018 (colunas, FKs, índice), e esta exige a
  migração da 0009 mesmo em instalações só com IAM de plataforma.
- **API:** `/admin/iam/bindings*` administra as duas famílias, com regras por família
  (corpo ganha `permissions`, `condition_ref`, `delegation`; resposta ganha `family` e
  `parent_id`). `/admin/access/grants*` ficam como aliases **depreciados** com o contrato da
  0009, só para papéis de engines.
- **Mudança intencional:** autoconcessão de papel de engines passa a ser recusada
  (`422 SELF_GRANT`) nas duas rotas.
- **Auditoria:** concessões e revogações das duas famílias gravam `iam.binding.grant` /
  `iam.binding.revoke` em `target_type="iam_binding"`; linhas antigas (`access`) intactas.
- **Frontend:** uma tela **Admin → Acesso** (`/admin/access`) com abas Concessões, Políticas,
  Atributos de engine, Recursos e Principais de instalação; `/admin/platform-access` redireciona
  para ela e o menu tem um item "Acesso".

## 2026-10: Spec 0014 — IAM: núcleo de decisão e papéis de plataforma

Ver a spec 0014.

- **`IAM_MODE`** (`off` | `shadow` | `enforce`, padrão `off`). Em `off` as rotas da API decidem
  pela regra legada (`is_effective_admin`, dono do recurso) e os bindings ficam inertes; `shadow`
  decide pelo legado e registra `iam_shadow_divergence` no log; `enforce` decide por
  `shared/iam/decide.py`. Antes de `enforce`, rodar `scripts/iam_equivalence.py` contra o
  snapshot (CA3): precisa sair com 0 divergências.
- **Migration `a1c40014e7b2` (`iam_bindings`)**: aditiva, só `CREATE TABLE iam_bindings`
  (marcador `0014_iam_bindings` em `app_migrations`). Nenhuma tabela da 0009 muda.
- **Mudança intencional (CA10):** `user_period_limit_usd` vale também em rotas com
  `remote_allowed_for=admins`, **bootstrap incluído**. Jobs de admins em rotas restritas passam a
  receber recusa `user_cap` quando o teto da rota é atingido; antes gastavam sem teto.
- **Mudança intencional (CA9):** o dispatcher decide `engines.remote.use` do dono a cada placement
  remoto em rota `admins`, em vez de confiar só no `remote_allowed` gravado no submit. Rebaixar um
  admin (ou revogar o binding) alcança páginas já enfileiradas: vão para o caminho local ou seguem
  `on_no_engine`. Isso e o CA10 **não dependem de `IAM_MODE`**: em `off` o dispatcher usa a regra
  legada, mas a cada placement.
- `/auth/me` ganha `bootstrap` e `platform_roles`; `permissions` passa a incluir as permissões de
  plataforma. Novas rotas `/iam/permissions`, `/iam/check` e `/admin/iam/bindings*`.
- Na UI de roteamento, `remote_allowed_for=admins` aparece como "restricted (needs the remote engine
  permission)".

## 2025-10-01: Job Hierarchy Architecture + CLI Tests

### ✅ Endpoint de Upload Ajustado (Adicionado)

#### Melhorias no POST /convert:

1. **Otimizações de Performance:**
   - Arquivo lido apenas 1 vez (antes: 2 vezes)
   - Uso de Path para manipulação de caminhos
   - Validação de tamanho antes de salvar

2. **Tratamento de Erros:**
   - ImportError: HTTP 503 se Celery indisponível
   - Exception: HTTP 500 com mensagem específica
   - Job marcado como "failed" no Redis em caso de erro

3. **Logging Melhorado:**
   - Log de upload (filename, size)
   - Log de MAIN JOB criado
   - Log de arquivo salvo (path)
   - Log de job enfileirado
   - Log de erros com traceback

4. **Teste Criado:**
   - scripts/test_upload_endpoint.py
   - Simula fluxo completo: MAIN → SPLIT → PAGES → MERGE
   - Resultado: ✅ PASSOU (8 jobs criados, progresso 0% → 100%)

### ✅ Testes CLI Realizados (Adicionado)

#### Scripts de Teste Criados:

1. **scripts/test_pdf_split.py** - Teste de divisão de PDF
   - Testa PDFSplitter sem Docker
   - Divide AI-50p.pdf em 50 páginas
   - Resultado: ✅ PASSOU
   - 50 arquivos criados (page_0001.pdf a page_0050.pdf)
   - Tamanho médio: 51 KB por página

2. **scripts/test_page_jobs.py** - Simulação de hierarquia de jobs
   - Simula fluxo completo MAIN → SPLIT → PAGES → MERGE
   - Cria 53 jobs (1+1+50+1)
   - Mostra progresso 0% → 100%
   - Resultado: ✅ PASSOU
   - Hierarquia demonstrada com sucesso

3. **scripts/test_cli.py** - Cliente CLI interativo
   - 7 funcionalidades testáveis
   - Menu interativo com cores
   - Requer API rodando
   - Status: ⏳ Aguardando Docker build

4. **Documentação criada:**
   - scripts/README.md - Guia do cliente CLI
   - scripts/README_TESTS.md - Resultados completos dos testes
   - TEST_RESULTS.md - Documento de validação
   - QUICK_START.md - Guia rápido

#### Resultados dos Testes:

```
TESTE 1: PDFSplitter
✓ PDF dividido: 50 páginas
✓ Arquivos criados: 2.6 MB total
✓ Overhead: 167.9% (esperado)

TESTE 2: Job Hierarchy Simulation
✓ 53 jobs criados corretamente
✓ Progresso: 0% → 10% → 20% → ... → 90% → 100%
✓ Hierarquia parent-child validada
✓ Processamento paralelo simulado (5 workers, 10 batches)
```

### ✅ Completed Implementation

#### 1. **workers/tasks.py** (anteriormente tasks_new.py)
Implementação completa da arquitetura hierárquica de jobs:

- **process_conversion** (MAIN JOB)
  - Ponto de entrada para conversões
  - Faz download do documento
  - Cria split_job se PDF multi-página
  - Converte diretamente se documento único

- **split_pdf_task** (SPLIT JOB)
  - Divide PDF em páginas individuais
  - Cria page_job para cada página
  - Lança convert_page_task em paralelo

- **convert_page_task** (PAGE JOB)
  - Converte página individual com Docling
  - Atualiza progresso do main job
  - Triggers merge_job quando todas páginas completam

- **merge_pages_task** (MERGE JOB)
  - Combina resultados de todas as páginas
  - Armazena resultado final no main job
  - Marca main job como completed
  - Limpa arquivos temporários

#### 2. **shared/redis_client.py**
Métodos de hierarquia adicionados:

- `add_child_job()` - Liga child ao parent
- `get_child_jobs()` - Retorna children do parent
- `get_page_jobs()` - Lista page job IDs
- `count_completed_page_jobs()` - Conta páginas completas
- `count_failed_page_jobs()` - Conta páginas falhas
- `all_page_jobs_completed()` - Verifica se pode fazer merge

Atualizado `set_job_status()` para incluir:
- `job_type` (main/split/page/merge)
- `parent_job_id` (para child jobs)
- `page_number` (para page jobs)
- `child_job_ids` (dict com split_job_id, page_job_ids, merge_job_id)

#### 3. **api/routes.py**
Endpoints atualizados para suportar hierarquia:

**GET /jobs/{job_id}** - Retorna status de qualquer tipo de job
- Detecta job_type automaticamente
- Para MAIN: retorna child_jobs, total_pages, pages_completed
- Para PAGE: retorna page_number, parent_job_id
- Para SPLIT/MERGE: retorna parent_job_id

**GET /jobs/{job_id}/result** - Resultado de main ou page individual
- MAIN jobs: retorna resultado merged (armazenado pelo merge job)
- PAGE jobs: retorna resultado individual da página
- Inclui page_number e parent_job_id para page jobs

**GET /jobs/{job_id}/pages** - Lista page jobs com IDs individuais
- Retorna `PageJobInfo` com:
  - `page_number`: número da página
  - `job_id`: UUID do page job
  - `status`: status do page job
  - `url`: endpoint para consultar resultado (`/jobs/{page_job_id}/result`)

#### 4. **shared/schemas.py**
Schemas atualizados:

- `JobType` enum: MAIN, SPLIT, PAGE, MERGE, DOWNLOAD
- `JobStatus` enum: QUEUED, PROCESSING, COMPLETED, FAILED, CANCELLED
- `ChildJobs`: model para child job relationships
- `PageJobInfo`: informação de page job individual com URL
- `JobStatusResponse`: updated com type, parent_job_id, child_jobs
- `JobResultResponse`: updated com type, page_number, parent_job_id

### Fluxo Completo

```
1. POST /convert
   └─> Cria MAIN JOB
       └─> Lança process_conversion task
           ├─> Download (10-20%)
           └─> Se PDF multi-página:
               └─> Cria SPLIT JOB
                   └─> split_pdf_task
                       ├─> Divide PDF
                       └─> Cria PAGE JOBS
                           ├─> page_job_1 (convert_page_task)
                           ├─> page_job_2 (convert_page_task)
                           └─> page_job_N (convert_page_task)
                               └─> Última página triggers:
                                   └─> Cria MERGE JOB
                                       └─> merge_pages_task
                                           ├─> Combina resultados
                                           ├─> Armazena em MAIN
                                           └─> Marca MAIN como completed

2. GET /jobs/{main_job_id}
   └─> Retorna status com:
       - type: "main"
       - child_jobs: {split_job_id, page_job_ids[], merge_job_id}
       - total_pages, pages_completed, pages_failed
       - progress: calculado baseado em páginas

3. GET /jobs/{main_job_id}/pages
   └─> Retorna lista de PageJobInfo:
       [{page_number: 1, job_id: "page_job_uuid_1", url: "/jobs/page_job_uuid_1/result"}, ...]

4. GET /jobs/{page_job_id}/result
   └─> Retorna resultado individual da página com page_number

5. GET /jobs/{main_job_id}/result
   └─> Retorna resultado merged (armazenado pelo merge job)
```

### Cálculo de Progresso

- **Download**: 10-20%
- **Pages**: 20-90% (70% dividido pelo número de páginas)
- **Merge**: 90-100%

Fórmula em `convert_page_task`:
```python
pages_progress = int((completed_pages / total_pages) * 70)
main_progress = 20 + pages_progress
```

### Rastreabilidade Completa

Agora é possível:
1. ✅ Consultar status de qualquer job (main, split, page, merge)
2. ✅ Obter resultado de qualquer page individualmente
3. ✅ Ver hierarquia completa de jobs (parent/child relationships)
4. ✅ Rastrear progresso granular por página
5. ✅ Retry individual de qualquer operação

### Arquivos Modificados

- `workers/tasks.py` (renomeado de tasks_new.py)
- `workers/tasks_old.py` (backup do arquivo antigo)
- `shared/redis_client.py` (métodos de hierarquia)
- `api/routes.py` (endpoints atualizados)
- `shared/schemas.py` (já estava atualizado)

### Próximos Passos para Testes

1. Rebuild Docker containers (demora devido ao PyTorch no Docling)
2. Testar fluxo completo:
   - Upload de PDF multi-página
   - Verificar split job criado
   - Verificar page jobs executando em paralelo
   - Consultar resultados individuais de páginas
   - Verificar merge job ao final
   - Consultar resultado final merged

### Como Testar

```bash
# 1. Upload PDF multi-página
curl -X POST http://localhost:8080/convert \
  -F "source_type=file" \
  -F "file=@sample.pdf"

# Response: {"job_id": "main-job-uuid", ...}

# 2. Consultar status do main job (ver child jobs)
curl http://localhost:8080/jobs/{main-job-uuid}

# 3. Listar page jobs
curl http://localhost:8080/jobs/{main-job-uuid}/pages

# 4. Consultar resultado de página individual
curl http://localhost:8080/jobs/{page-job-uuid}/result

# 5. Consultar resultado final merged
curl http://localhost:8080/jobs/{main-job-uuid}/result
```
