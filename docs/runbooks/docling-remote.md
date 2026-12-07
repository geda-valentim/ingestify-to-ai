# Docling no Modal: implantar `ingestify-docling` e ligar o transbordo de páginas

Liga o transbordo da conversão de páginas de PDF (`document_conversion`) para as contas Modal
`modal_1..4`. Os workers locais (`worker`, Docling na GPU) continuam sendo o primeiro destino. Uma
página só vai para o Modal quando a fila local de páginas está longa.

Nada disto está ligado em produção. Sem rota de `document_conversion`, cada página segue direto para
a fila `ingestify`, como sempre. Cada passo abaixo é uma decisão do operador.

## O que vai e o que não vai para o Modal

A unidade de trabalho remoto é **uma página** de um PDF dividido (`units: {"pages": 1}`).

| Caso | Onde roda |
|---|---|
| Página de um PDF com 2 ou mais páginas, job sem imagens | local primeiro; Modal só no transbordo |
| PDF de 1 página, DOCX, HTML, PPTX e outros formatos | sempre local (não passam pela rota de páginas) |
| Job com `image_mode=referenced`, `page_images`, `describe_images` ou `ocr_images` | sempre local (recusa `assets`): o app remoto devolve só markdown |
| Retry de página (`POST /jobs/{id}/pages/{n}/retry`) | sempre local (recusa `needs_page_file`): o retry leva o PDF inteiro e o `worker-remote` não tem pypdf/qpdf para extrair a página |
| Item enfileirado antes deste código (sem as flags do Docling no payload) | sempre local (recusa `no_flags`) |
| Página sem tamanho conhecido ou acima de 32 MiB (limite do app remoto) | sempre local (recusas `unsized`, `too_large`) |

O despachante e a checagem de claim do `worker-remote` aplicam as mesmas recusas
(`shared/engines/dispatch.py: remote_refusal`). Na dúvida (opções do job ilegíveis), a página fica
local.

## Como funciona

- Com rota de `document_conversion` ativa, o `split_pdf_task` põe cada página no backlog durável
  (`job_dispatches`, `subject_type=page`). O despachante (`worker-dispatch`) coloca cada página num
  motor, passo a passo. O payload grava as flags do Docling (`ocr`, `tables`, `images`) que o
  worker local usaria: as do preset, ou `DOCLING_ENABLE_*` do worker quando o job não tem preset.
- O passo remoto tem a condição `when.min_backlog`, o limiar de transbordo. Uma página vai para o
  Modal só enquanto **260 ou mais** páginas esperam vaga local. O valor é o padrão quando o passo é
  salvo sem `when`. A conta: 2 vagas locais a cerca de 0,70 s por página (medição X0, 2026-12-07)
  esvaziam 260 páginas em cerca de 90 s, que é o cold start assumido de um container Modal. Abaixo
  disso, o Modal não termina a página antes do worker local. Para outro limiar, use
  `min_backlog=N` no passo; `min_wait=S` (espera mínima do item) também é aceito.
- No passo `modal_1,modal_2,modal_3,modal_4` (estratégia `priority`), cada conta tem uma vaga
  (`workers: 1`). Nos picos medidos (300 a 1.300 páginas em voo em dias de lote), o transbordo
  acrescenta até 4 páginas em paralelo às 2 locais.
- O `worker-remote` lê o arquivo da página do volume temporário compartilhado (ou do bucket de
  páginas do MinIO, se o arquivo sumiu), chama o app `ingestify-docling` (GPU T4, docling 2.156.0,
  os mesmos pesos do worker local, fixados por commit) e publica a página exatamente como o worker
  local (`workers/engines/page_pipeline.py`: Redis, Elasticsearch, MinIO
  `results/{job}/page_NNNN.md`, MySQL, recontagem e merge pela tarefa `merge_pages_task`).
- O prazo de uma chamada é a reserva (cerca de 132 s com os padrões), mas nunca passa de
  `CONVERSION_TIMEOUT_SECONDS − 30`, o limite brando da tarefa local.
- Uma página que o Docling remoto não converte (`CONVERSION_FAILED`, `INVALID_PDF`) falha com o
  código do catálogo `PAGE_CONVERSION_FAILED` ou `PAGE_PDF_INVALID` (pt e en) e não conta contra a
  saúde da conta. Falhas do container (CUDA, memória, timeout) contam na saúde da feature
  `document_conversion` da conta (`engine_feature_state`), nunca na saúde da transcrição.
- Um retry de página que substitui uma tentativa em voo descarta o resultado remoto (nada é
  publicado). O tempo já gasto é cobrado na mesma.

## Dinheiro

- O gasto de páginas sai do mesmo `limit_usd` de cada conta.
- O teto por usuário é `user_period_limit_usd` da rota, e `budget.user_settled` soma **todas** as
  features (transcrição, visão e páginas) do período. Para o teto de **US$ 5 por mês por usuário**,
  ponha `--user-limit-usd 5` em **todas** as rotas com passo remoto (transcrição, visão e páginas).
  Uma rota sem o valor não limita os itens dela. `users.remote_spend_limit_usd` de um usuário
  substitui o valor da rota.
- Com os preços padrão (T4, 2 CPU, 6 GiB, cerca de US$ 0,73/h), uma página reserva cerca de
  US$ 0,027 (5 s por página + 15 s + 90 s de cold start, margem de 20%). O valor cobrado é o tempo
  medido; uma página num container quente custa uma fração disso.

## Regras que a validação aplica (CLI e `PUT /admin/routing/document_conversion`)

| Situação | Resposta |
|---|---|
| Conta Modal sem binding de `document_conversion` | 422 (`has no capacity for document_conversion`) |
| Conta sem o app `ingestify-docling` implantado | 409 (`document_conversion is not_deployed`) |
| Conta com o docling implantado diferente do local | 409 (`its deployed docling is X, the local workers run 2.156.0`) |
| Rota com passo remoto e sem passo local | 422 (páginas com imagens e retries só rodam local) |
| Passo que mistura `local` com conta Modal | 422 (o limiar seguraria também o motor local) |
| `worker-remote` sem heartbeat | 409 `REMOTE_WORKER_NOT_RUNNING` |
| Soma das capacidades remotas acima de `REMOTE_WORKER_CONCURRENCY − 2` | 409 |

A capacidade remota soma **todas** as features das contas da rota. Com transcrição, visão e páginas
em quatro contas, a soma é 12. O limite com `REMOTE_WORKER_CONCURRENCY=24` (o padrão) é 22.

## Pré-requisitos

1. O código desta mudança em produção, pelo deploy normal ([deploy.md](deploy.md)). Reconstrua
   `api`, `worker`, `worker-dispatch` e `worker-remote`. Recrie o `worker-remote` com
   `REMOTE_WORKER_CONCURRENCY=24` e `REMOTE_WORKER_MEM_LIMIT=4g` (os padrões novos). O compose
   passa a ele também `CONVERSION_TIMEOUT_SECONDS=600`, `DOCLING_NUM_THREADS` e
   `MINIO_BUCKET_PAGES`, com os mesmos valores do `worker`: confira com
   `docker compose exec worker-remote env | grep -E "CONVERSION_TIMEOUT|DOCLING_NUM|BUCKET_PAGES"`.
2. Os workers locais já com docling 2.156.0 (`requirements-base.txt`). O app remoto é fixado na
   mesma versão; se um dia o local mudar, o teste `test_modal_docling_app` obriga a mudar o app
   também, e as contas caem em `needs_redeploy` até o novo deploy.
3. As quatro contas ativas, saudáveis e com orçamento (`engines.py list`).
4. `worker-dispatch` e `worker-remote` rodando (`docker compose ps`).

Nos comandos abaixo:

```bash
E="docker compose exec -T api python scripts/engines.py"                                   # API: rotas, capacidade
R="docker compose --profile engines run --rm worker-remote python scripts/engines.py"     # chaves privadas: deploy, test
```

Use `docker compose` direto. O `make` exporta `localhost` para o compose e pode apontar os
containers para o lugar errado.

## 1. Capacidade local (obrigatório antes da rota)

Em produção, o motor `local` declara `document_conversion {workers: 1}`, mas **2** réplicas do
`worker` rodam. Com a rota ativa, toda página passa pelo despachante, que coloca no motor local só
o que o binding declara. Com 1 declarado, a vazão local cai pela metade. Declare 2 antes do passo 4:

```bash
$E set-capacity local document_conversion --workers 2 --gpu-ref gpu0
$E list        # confira: local document_conversion workers=2
```

O comando muda só a capacidade declarada (o número de réplicas do `worker` não muda). Uma operação
de controle de engines aplicada ao motor local regrava o binding com o perfil; depois dela, confira
`$E list` de novo.

## 2. Declarar as páginas nas contas

```bash
for n in 1 2 3 4; do $E set-capacity modal_$n document_conversion --workers 1 --gpu-type T4; done
$E list
```

Acrescentar o binding de `document_conversion` **não** muda o fingerprint dos apps de transcrição
e de visão: as contas não caem em `needs_redeploy`
(`test_routing_pages_keeps_the_accounts_whisper_and_vision_deploys_current`).

## 3. Implantar `ingestify-docling` em cada conta

Simule primeiro. A simulação não gasta nada e mostra o lock, a GPU e o fingerprint:

```bash
$R modal-deploy --all --feature document_conversion --dry-run
```

Depois implante. O build baixa os pesos nos commits fixados e confere os sha256. A verificação usa
a função `meta()`, que precisa anunciar o docling 2.156.0; senão o deploy não é registrado:

```bash
$R modal-deploy --all --feature document_conversion
$R test --all
$E list        # confira o estado do deploy de document_conversion em cada conta
```

Para uma conta só: `$R modal-deploy --engine modal_2 --feature document_conversion`.

### 3.1 Medir o cold start antes da rota

O cold start de 90 s (`feature_settings.document_conversion.cold_start_seconds`) é uma suposição: o
build e o `@enter` (verificação dos pesos, conversor `balanced`, página de aquecimento) nunca foram
medidos numa T4 do Modal. O prazo padrão de uma chamada é cerca de 132 s. Se o cold start real for
maior, a primeira página de cada container estoura o prazo e conta como tentativa falha.

Para medir, ligue a rota do passo 4 com `modal_1 min_backlog=1` por alguns minutos, num horário
calmo, e converta como admin um PDF de algumas páginas. Depois leia `cold_start_seconds` e
`measured_seconds` em `engine_usage` (`feature = document_conversion`, `engine_id` da conta). Se a
primeira chamada passar de uns 100 s, aumente `feature_settings.document_conversion.cold_start_seconds`
na config da conta antes de ligar a rota de verdade (o valor entra na reserva e no prazo). Não há
comando dedicado no `engines.py` para isso, e a mudança altera o fingerprint do app de páginas: a
conta cai em `needs_redeploy` só para `document_conversion` e precisa do passo 3 de novo. Por fim,
volte o limiar para 260.

## 4. Ligar a rota

Hoje as páginas vão direto para a fila. Ao ligar a rota, todas passam pelo backlog. Escolha um
horário calmo (por volta das 07h UTC, o horário mais vazio) e acompanhe os primeiros minutos.

```bash
$E routes set document_conversion --step local \
    --step "modal_1,modal_2,modal_3,modal_4 min_backlog=260" \
    --remote-allowed-for admins --user-limit-usd 5
$E routes show
```

`remote_allowed_for=admins` (o padrão) deixa transbordar só quem tem `engines.remote.use`. As
páginas dos demais usuários esperam o worker local, por mais longa que seja a fila. Abrir para todos
exige `--remote-allowed-for all --remote-data-notice "<aviso>"`, e pela API também a senha do admin.
Não faça isso sem resolver a dívida LGPD abaixo.

Lembre de pôr `--user-limit-usd 5` também nas rotas de transcrição e de visão, se ainda não estiver.

## 5. Verificar

- `GET /admin/routing`: em `document_conversion.backlog`, `waiting` sobe e desce.
- `GET /admin/engines/status`: itens em voo por conta.
- Num documento grande de um admin, com a fila local acima do limiar, algumas páginas aparecem em
  `engine_usage` com `engine_id` de uma conta Modal e `units.docling_version = 2.156.0`.
- Logs: `docker compose logs -f worker-dispatch worker-remote | grep -iE "page|docling"`.
- Sem fila (abaixo de 260), nada vai para o Modal: é o comportamento esperado.

## Rollback

```bash
$E routes delete document_conversion   # 202: a rota drena; o backlog volta à fila ingestify, e as novas páginas também
```

Páginas já colocadas no Modal terminam normalmente e são publicadas. Não é preciso desfazer o deploy
nem os bindings. Sem rota, nada os consulta. Para tirar as páginas de uma conta:
`$E set-capacity modal_N document_conversion --remove` (antes, tire a conta da rota).

Para só pausar o transbordo e manter a rota local: `$E routes set document_conversion --step local`.

## Dívida técnica aceita: LGPD

O dono aceitou, como dívida técnica, os pontos abaixo. Revise-os antes de abrir o transbordo para
todos os usuários (`remote_allowed_for=all`):

- **Dado pessoal sai do servidor.** O PDF da página (texto, nomes, documentos de identificação,
  dados de saúde ou financeiros que o arquivo tiver) vai para a infraestrutura do Modal, fora do
  Brasil (transferência internacional, LGPD art. 33). Não há aviso ao titular nem base legal
  registrada para essa transferência além do aceite do dono.
- **Sem acordo de tratamento de dados** (DPA) com o Modal registrado neste repositório, e sem
  avaliação da retenção do lado do Modal (logs de chamada, entradas do `Dict` de estado e saídas
  guardadas até expirarem).
- **Sem anonimização nem filtro.** Qualquer página de um admin elegível pode sair; não há
  classificação de conteúdo sensível antes do envio.
- **Mitigações em vigor:** só usuários com `engines.remote.use` (`remote_allowed_for=admins`); a
  página vai na chamada e não é gravada em volume do Modal; o container roda offline com os pesos
  fixados; o teto de US$ 5 por usuário por mês limita o volume; o rollback é uma rota.
- **Para quitar a dívida:** registrar a base legal e o DPA, escrever o `remote_data_notice` (o texto
  que o usuário vê) e decidir a política de retenção antes de qualquer `remote_allowed_for=all`.

## Riscos conhecidos

- **Preset sem nome em produção.** Os jobs de hoje não mandam `docling_preset`, então usam os
  `DOCLING_ENABLE_*` do worker (OCR desligado, tabelas ligadas, imagens desligadas). O container
  aquece o conversor `balanced` (imagens ligadas). A primeira página desse tipo num container novo
  constrói um segundo conversor, alguns segundos a mais no cold start. O resultado não muda.
- **Sem medida de velocidade.** O limiar de 260 vem de 0,70 s por página com 2 vagas, medido no
  docling 2.87. Ninguém mediu ainda o docling 2.156 em produção. Recalcule com as linhas
  `docling.conversion seconds=` quando houver dias de lote no 2.156.
- **Arquivo de página fora do volume.** O `worker-remote` lê a página do volume temporário
  compartilhado e, se ela sumiu, do bucket de páginas do MinIO. Sem nenhum dos dois, a página falha
  com `PAGE_FILE_MISSING`. Um retry da página resolve (roda local, a partir do PDF original).
