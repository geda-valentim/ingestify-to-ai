# Visão no Modal: implantar `ingestify-vision` e ligar o transbordo

Liga o transbordo de `/images/describe` e `/images/ocr` para as contas Modal `modal_1..4`.
O worker local (`worker-vision`, Florence-2 na GPU) continua sendo o primeiro destino. Um item só
vai para o Modal quando a fila local de visão está cheia. `/images/analyze` e o modo `full`
**nunca** saem do servidor. Faces avulsas não passam pela rota de visão: elas têm rota própria,
`faces`, com o app `ingestify-faces` ([faces-remote.md](faces-remote.md)). Faces carregam dado
biométrico (LGPD); o transbordo delas é uma dívida técnica aceita e descrita naquele runbook.

As faces avulsas (`POST /images/faces`) rodam num worker próprio, `worker-faces` (fila
`ingestify-faces`, CPU). Elas não ocupam o slot do Florence-2 nem o slot do motor de visão, e a
rota de visão nunca as coloca no Modal; só a rota de `faces` pode
([faces-remote.md](faces-remote.md)).

Nada disto está ligado em produção. Sem rota de `vision`, as requisições seguem direto para a fila
`ingestify-vision`, como sempre. Cada passo abaixo é uma decisão do operador.

## Como funciona

- Com rota de `vision` ativa, cada describe/OCR vira um item no backlog durável (`job_dispatches`).
  O despachante (`worker-dispatch`) coloca o item em um motor, passo a passo.
- O passo remoto tem a condição `when.min_backlog`, que é o limiar de transbordo. Um item vai para o
  Modal só enquanto **15 ou mais** itens de visão esperam vaga local. O valor é o padrão quando o
  passo é salvo sem `when`; para usar outro limiar, ponha `min_backlog=N` no passo. Não há
  pré-aquecimento: o primeiro item de uma rajada paga o cold start (cerca de 45 s).
- No passo `modal_1,modal_2,modal_3,modal_4` (estratégia `priority`), cada conta tem uma vaga. Uma
  rajada se espalha pelas quatro contas.
- O `worker-remote` envia a imagem ao app Modal `ingestify-vision` (GPU T4, Florence-2-base-ft no
  mesmo commit do worker local) e conclui o job como o worker local concluiria.
- Quem pode transbordar: `remote_allowed_for` da rota. O padrão é `admins`, ou seja, só usuários com
  `engines.remote.use`. Os itens dos demais usuários esperam o worker local, por mais longa que seja
  a fila.
- Dinheiro: o gasto de visão sai do mesmo `limit_usd` de cada conta e do mesmo teto mensal por
  usuário que a transcrição já usa. Com os preços padrão, uma imagem reserva cerca de US$ 0,015
  (T4 a US$ 0,72/h, prazo de 76,8 s).
- `wait=true` (o padrão) espera o job até `VISION_REQUEST_TIMEOUT_SECONDS` (60 s). Um item que cai
  num container frio pode passar desse prazo. Nesse caso a resposta é **504** com `job_id`, e o
  resultado sai depois em `GET /jobs/{job_id}/result`. Para rajadas, use `wait=false`, que responde
  202 na hora.

## Regras que a validação aplica (CLI e `PUT /admin/routing/vision`)

| Situação | Resposta |
|---|---|
| Conta Modal sem binding de `vision` | 422 (`has no capacity for vision`) |
| Conta sem o app `ingestify-vision` implantado | 409 (`vision is not_deployed`) |
| Conta com deploy desatualizado | 409 pela API. A CLI (`routes set`) não confere o fingerprint e salva a rota, mas o despachante não coloca nada na conta (`not_deployed`). Confira `list` antes. |
| Rota de visão com passo remoto e sem passo local | 422 (`/images/analyze` só roda local) |
| Passo que mistura `local` com conta Modal | 422 (o limiar seguraria também o motor local) |
| `remote_allowed_for=admins` sem passo local | 422 |
| `worker-remote` sem heartbeat | 409 `REMOTE_WORKER_NOT_RUNNING` |
| Soma das capacidades remotas acima de `REMOTE_WORKER_CONCURRENCY − 2` | 409 |

A capacidade remota soma **todas** as features das contas da rota. Com transcrição e visão em
quatro contas, a soma é 8, e o limite com `REMOTE_WORKER_CONCURRENCY=32` (o padrão) é 30. Um passo com
`tier_rules.flex.remote_queue_ahead = Q` soma, por conta, Q mais a capacidade de visão outra vez (rajadas `flex`, spec 0025): o `flex` enche a conta até capacidade + Q, e `priority` e `standard` ainda recebem a capacidade deles. Com transcrição e visão nas quatro contas e Q=2, a soma é 8 + 4 × 3 = 20.

## Pré-requisitos

1. O código desta mudança em produção, pelo deploy normal ([deploy.md](deploy.md)). As imagens
   `api`, `worker`, `worker-vision`, `worker-dispatch` e `worker-remote` precisam ser reconstruídas.
   O `worker-remote` precisa ser recriado para receber as variáveis `VISION_*` (os padrões são os
   mesmos do `worker-vision`).
2. As quatro contas ativas e saudáveis, com orçamento (`engines.py list`).
3. `worker-dispatch` e `worker-remote` rodando (`docker compose ps`).
4. `worker-faces` construído e rodando, se `FACE_ANALYSIS_ENABLED=true`. Ele é independente da rota.
   Antes de subir o serviço, combine os tetos com quem administra o host (`FACES_WORKER_CPUS`,
   padrão 1.0, e `FACES_WORKER_MEM_LIMIT`, padrão 2g). Sem ele, `/images/faces` responde 503
   `FACE_UNAVAILABLE`. Para voltar ao comportamento anterior, veja
   [Rollback do worker-faces](#rollback-do-worker-faces).

Nos comandos abaixo:

```bash
E="docker compose exec -T api python scripts/engines.py"                                   # API: rotas, capacidade
R="docker compose --profile engines run --rm worker-remote python scripts/engines.py"     # chaves privadas: deploy, test
```

Use `docker compose` direto. O `make` exporta `localhost` para o compose e pode apontar os
containers para o lugar errado.

## 1. Declarar a visão nas contas

```bash
for n in 1 2 3 4; do $E set-capacity modal_$n vision --workers 1 --gpu-type T4; done
$E list
```

Acrescentar o binding de `vision` **não** muda o fingerprint do app de transcrição: as contas não
caem em `needs_redeploy` (teste `test_adding_a_vision_binding_keeps_the_accounts_whisper_deploy_current`).
Se o controle de engines estiver com uma operação aberta na conta, o comando responde
`OPERATION_CONFLICT`. Espere a operação terminar e repita.

## 2. Implantar `ingestify-vision` em cada conta

Simule primeiro. A simulação não gasta nada e mostra o lock, a GPU e o fingerprint:

```bash
$R modal-deploy --all --feature vision --dry-run
```

Depois implante. O build baixa os pesos no momento do build (sem container de GPU). A verificação
usa só a função `meta()` em CPU. Uma conta que falha não interrompe as próximas:

```bash
$R modal-deploy --all --feature vision
$R test --all
$E list        # confira o estado do deploy de vision em cada conta
```

Para uma conta só: `$R modal-deploy --engine modal_2 --feature vision`.

## 3. Capacidade local (obrigatório antes da rota)

Em produção, o binding local de `vision` está com `workers: 1`. Com a rota ativa, cada item precisa
de um placement do despachante. Sem folga na fila, a vaga fica parada entre o fim de um item e o
placement do próximo, a vazão local fica abaixo da taxa de chegada e o backlog cresce.

Por isso o despachante usa **queue-ahead** no motor local: além das vagas em execução
(`workers × executions_per_worker`), ele pode deixar `ENGINES_LOCAL_QUEUE_AHEAD_PER_WORKER × workers`
itens publicados na fila `ingestify-vision`. O padrão é `{"vision": 1}`: com `workers: 1`, um item
roda e o próximo já espera na fila. Esses itens não executam, então a conta de VRAM continua com
`workers × executions_per_worker`. O transbordo para o Modal só é tentado além de "rodando + na fila".
Transcrição e conversão de documentos ficam em 0. Um item na fila que nenhum worker pega em 120 s
volta para o backlog pelo sweeper.

Declare `workers` igual ao número real de réplicas do `worker-vision` (hoje 1). Não declare 2 para
ganhar folga: isso agora soma 2 vagas e mais 2 itens de queue-ahead para uma réplica só.

```bash
$E list        # confira: local vision workers=1
```

Para desligar o queue-ahead: `ENGINES_LOCAL_QUEUE_AHEAD_PER_WORKER='{}'` no `worker-dispatch` e na API
(o watchdog da API também posiciona), e recrie os dois serviços.

Antes do passo 4, meça a fila sem a rota: `docker compose exec -T redis redis-cli llen ingestify-vision`
algumas vezes num horário de pico. Se a fila já acumula com o tráfego direto, não ligue a rota.

## 4. Ligar a rota

Hoje cerca de 1,7 requisições de visão por segundo passam direto pela fila. Ao ligar a rota, todas
passam pelo backlog. Escolha um horário calmo e acompanhe os primeiros minutos.

```bash
$E routes set vision --step local --step "modal_1,modal_2,modal_3,modal_4 min_backlog=15"
# opcional: teto diário do passo remoto
#   --step "modal_1,modal_2,modal_3,modal_4 min_backlog=15 cap=2.00/day"
$E routes show
```

`remote_allowed_for` fica em `admins` (o padrão). Abrir o transbordo para todos os usuários exige
`--remote-allowed-for all --user-limit-usd <teto> --remote-data-notice "<aviso>"`. Esse aviso diz
que a imagem sai do servidor. Pela API, a mudança também exige a senha do admin.

## 5. Verificar

- `GET /admin/routing`: em `vision.backlog`, `waiting` sobe e desce, e `oldest_wait_seconds` fica
  baixo.
- `GET /admin/engines/status`: itens em voo por conta.
- Um describe pequeno com `wait=false` deve responder 202 com `job_id`, e depois
  `GET /jobs/{id}/result` deve trazer o resultado. Com fila curta, o item roda no worker local (o
  resultado mostra `model.device` local). Só com 15 ou mais itens esperando aparece
  `device: modal:T4`.
- Logs: `docker compose logs -f worker-dispatch worker-remote | grep -i vision`.

## Rollback

```bash
$E routes delete vision     # 202: a rota drena; o backlog volta à fila ingestify-vision, e as novas requisições também
```

Itens já colocados no Modal terminam normalmente. Não é preciso desfazer o deploy nem os bindings
das contas. Sem rota, nada os consulta. Para tirar a visão de uma conta:
`$E set-capacity modal_N vision --remove` (antes, tire a conta da rota).

### Rollback do worker-faces

Faça os dois passos juntos, no mesmo `up`: mude a fila e zere as réplicas do `worker-faces`.
`docker compose stop` sozinho não basta, porque o próximo `docker compose up -d` sobe o serviço de
novo.

1. No `.env`: `FACES_QUEUE=ingestify-vision` e `FACES_WORKER_REPLICAS=0`.
2. Recrie a api e os workers que leem `FACES_QUEUE` (`api`, `worker`, `worker-vision`, `worker-remote`, `beat`) e
   aplique o zero ao `worker-faces`, num horário calmo.

O `worker-faces` consome sempre a fila fixa `ingestify-faces`, e nunca a de `FACES_QUEUE`. Assim,
mesmo se ele continuar no ar, não pega tarefas do Florence e não publica o heartbeat da visão. Mas
ele fica parado à toa, então zere as réplicas.
