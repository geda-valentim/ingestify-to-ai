# Faces no Modal: implantar `ingestify-faces` e ligar o transbordo

Liga o transbordo das faces avulsas (`POST /images/faces`, perfil `image-faces-v1`: detecção
MediaPipe, movimentos e expressão EmotiEffLib, tudo em CPU) para as contas Modal `modal_1..4`. O
`worker-faces` local (fila `ingestify-faces`) continua sendo o primeiro destino. Uma imagem só vai
para o Modal quando a fila local de faces está longa.

Nada disto está ligado em produção. Sem rota de `faces`, cada execução segue direto para a fila
`ingestify-faces`, como sempre. Cada passo abaixo é uma decisão do operador.

**Dado biométrico.** Com a rota ligada, a imagem de um rosto pode sair do servidor para o Modal (EUA).
O dono aceitou isso como dívida técnica de LGPD. Leia a seção [Dívida técnica aceita: LGPD](#dívida-técnica-aceita-lgpd)
antes do passo 4.

## O que vai e o que não vai para o Modal

A unidade de trabalho remoto é **uma imagem** (uma execução de faces, `units: {"images": 1}`). Uma
chamada leva uma imagem.

| Caso | Onde roda |
|---|---|
| `POST /images/faces` de quem tem `engines.remote.use` | local primeiro; Modal só no transbordo |
| `POST /images/faces` dos demais usuários (`remote_allowed_for=admins`) | sempre local |
| Execução gravada com modelos de rosto diferentes dos que a conta serve | sempre local (recusa `FACE_MODEL_CONFIGURATION_CHANGED`) |
| Full Analysis v2 (`/images/analyze` com rostos) e `/convert` de imagem | sempre local (não passam pela rota de faces) |

## Como funciona

- Com rota de `faces` ativa, cada execução vira um item no backlog durável (`job_dispatches`,
  `subject_type=job`, um por job). O despachante (`worker-dispatch`) coloca o item num motor, passo a
  passo. A execução (`image_analysis_runs`) continua sendo a autoridade do job: o backlog nunca
  escreve o job.
- O passo remoto tem a condição `when.min_backlog`, o limiar de transbordo. Uma imagem vai para o
  Modal só enquanto **20 ou mais** execuções de faces esperam vaga local. O valor é o padrão quando o
  passo é salvo sem `when`. Uma imagem leva cerca de 0,1 s no `worker-faces` (10 ms de detecção,
  24 ms de movimentos e 77 ms de expressão por rosto, medidos): abaixo de 20 na fila, o local termina
  antes do cold start do Modal (cerca de 30 s). Para outro limiar, use `min_backlog=N` no passo.
- O `worker-remote` toma o lease da execução (o mesmo que o `worker-faces` tomaria), baixa a origem
  durável do MinIO, confere o checksum, decodifica a imagem com o mesmo Pillow do `worker-faces`
  (EXIF, RGB, limite `VISION_MAX_IMAGE_PIXELS`) e grava o preview. Nada da imagem vai para o disco do
  `worker-remote`.
- A chamada leva o PNG normalizado, as opções de rosto da execução e a lista de modelos gravada nela.
  O app `ingestify-faces` (CPU, 2 vCPU, 2 GiB, os mesmos pesos do manifesto local, conferidos por
  sha256) roda a etapa inteira: detecção e, por rosto selecionado, movimentos e expressão. Cada
  etapa volta com o resultado ou o código de motivo local, e com a duração do container.
- O `worker-remote` reaplica essas respostas no mesmo laço de etapas do worker local e grava o
  relatório da execução. O resultado é o que o `worker-faces` produziria.
- O prazo da chamada é a reserva (cerca de 60 s com os padrões), mas nunca passa do `deadline_at` da
  execução. Uma execução com menos de 15 s + o cold start configurado (45 s com os padrões) até o
  `deadline_at` nunca gera chamada: o claim recusa o item com `FACES_RUN_DEADLINE_TOO_CLOSE` e ele
  espera só a etapa local. Se a espera pela vaga de decodificação consumir essa folga, o item volta ao
  backlog como `TRANSIENT`, sem cobrança e sem contar na saúde da conta.
- O `worker-remote` decodifica no máximo `REMOTE_FACES_MAX_PREPARED` imagens ao mesmo tempo (padrão 2).
  A vaga vai do claim da execução até o spawn; o PNG normalizado sai da memória logo depois do spawn.
- Relatório `completed`: o item termina. Relatório `partial`, `failed` ou `cancelled`: o item também
  termina (`done`), sem voltar ao backlog, e o uso é cobrado. Uma falha do container (cold start,
  timeout, app ausente) devolve o item ao backlog e solta o lease da execução na hora. Essas falhas
  contam na saúde da feature `faces` da conta (`engine_feature_state`), nunca na saúde da
  transcrição.
- Uma imagem que a execução nunca analisaria (checksum diferente, pixels acima do limite, arquivo
  ilegível) termina a execução com o código local antes de qualquer chamada, sem custo.
- Uma execução gravada com outra lista de modelos é recusada no claim, sem custo e sem culpa da
  conta, e fica só para o passo local. O `worker-faces` então a termina com
  `face_model_configuration_changed`, como faria sem rota. Uma conta com o app implantado com modelos
  diferentes do manifesto local fica em `needs_redeploy` e não recebe itens.

## Dinheiro

- O gasto de faces sai do mesmo `limit_usd` de cada conta.
- O teto por usuário é `user_period_limit_usd` da rota, e `budget.user_settled` soma **todas** as
  features (transcrição, visão, páginas e faces) do período. Para o teto de **US$ 5 por mês por
  usuário**, ponha `--user-limit-usd 5` em **todas** as rotas com passo remoto. Uma rota sem o valor
  não limita os itens dela. `users.remote_spend_limit_usd` de um usuário substitui o valor da rota.
- Com os preços padrão (CPU, 2 vCPU, 2 GiB, cerca de US$ 0,11/h), uma imagem reserva cerca de
  US$ 0,0018 (5 s + 15 s + 30 s de cold start, margem de 20%). O valor cobrado é o tempo medido.

## Regras que a validação aplica (CLI e `PUT /admin/routing/faces`)

| Situação | Resposta |
|---|---|
| Conta Modal sem binding de `faces` | 422 (`has no capacity for faces`) |
| Binding de `faces` com GPU | 422 (`faces runs on CPU only`) |
| Conta sem o app `ingestify-faces` implantado | 409 (`faces is not_deployed`) |
| Conta com modelos de rosto diferentes do manifesto local | 409 (`its deployed face models are not the local workers' manifest`) |
| Rota com passo remoto e sem passo local | 422 (usuários sem `engines.remote.use` e execuções com outros modelos só rodam local) |
| Passo que mistura `local` com conta Modal | 422 (o limiar seguraria também o motor local) |
| `worker-remote` sem heartbeat | 409 `REMOTE_WORKER_NOT_RUNNING` |
| Soma das capacidades remotas acima de `REMOTE_WORKER_CONCURRENCY − 2` | 409 |

A capacidade remota soma **todas** as features das contas da rota. Com transcrição, visão, páginas e
faces em quatro contas, a soma é 16 (4 × 4). O limite com `REMOTE_WORKER_CONCURRENCY=24` (o padrão) é
22. Cada imagem em voo ocupa uma thread do `worker-remote`.

## Pré-requisitos

1. O código desta mudança em produção, pelo deploy normal ([deploy.md](deploy.md)). Reconstrua
   `api`, `worker-faces`, `worker-dispatch` e **`worker-remote`**: a imagem do `worker-remote` passa a
   ter o Pillow (`pillow==11.3.0`, o mesmo do `worker-faces`). Sem o rebuild, uma imagem colocada no
   Modal falha no `worker-remote` ao decodificar.
2. `worker-faces` rodando com `FACE_ANALYSIS_ENABLED=true` e os pesos no volume (o passo local). Veja
   [vision-remote.md](vision-remote.md) para os tetos de CPU e memória.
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

Com a rota ativa, toda execução passa pelo despachante, que coloca no motor local só o que o binding
declara. O motor `local` é gerenciado pelo controle de engines, então `set-capacity local faces`
é recusado (`RUNTIME_OPERATION_REQUIRED`). A capacidade do `worker-faces` entra pelo caminho de
perfil: perfil publicado → vínculo → `apply_profile` → readiness.

**1a. Registrar o `worker-faces` no host agent.** O agente só opera serviços registrados. Depois do
deploy desta mudança, re-registre o host como em "Re-registrar o host"
([engine-control-bootstrap.md](engine-control-bootstrap.md#re-registrar-o-host)), com **os mesmos
argumentos do registro original** e mais `--service worker-faces`:

```bash
python3 scripts/register_engine_host.py <argumentos originais> --service worker-faces
```

Os argumentos originais estão no backup `/etc/ingestify/engine-host.json.$stamp` (chaves
`host_id`, `api_url`, `manifests`, `services`, `gpu_uuids`). Não copie o arquivo para lugar
nenhum: ele guarda o token do host. Sem o registro, o vínculo falha com `SERVICE_NOT_REGISTERED`.

**1b. Perfil e vínculo.** Com `FACE_ANALYSIS_ENABLED=true` na API, o catálogo aprova o modelo
`faces-local` (os mesmos modelos do `faces-modal`, em CPU, sem VRAM). Rode o seed: ele cria e
publica:

- `Padrão — Faces (MediaPipe + EmotiEffLib)` (seed `catalog:faces-local:local`);
- `Local workers — faces` (seed `engine:<id do motor local>:faces`): `workers=1`,
  `executions_per_worker=1`, réplicas desejadas e máximas 1, sem `gpu_ref`, sem CPU nem memória
  (valem os tetos do compose, 1 CPU e 2 GiB). O seed já vincula esse perfil ao motor `local`.

O heartbeat do host só repete o seed quando o host volta depois de mais de 30 s calado ou quando o
hash dos manifests muda, e o re-registro pode não causar nenhum dos dois. Por isso, rode o seed à mão:

```bash
docker compose exec -T api python -m shared.access.seed --dry-run --json   # só mostra o plano
docker compose exec -T api python -m shared.access.seed                    # cria, publica, vincula
```

`SERVICE_NOT_REGISTERED` ou `HOST_AGENT_NOT_READY` no item `engine:…:faces`: volte ao 1a ou
confira o agente (`journalctl -u ingestify-engine-host-agent`). O vínculo grava só o perfil
desejado: nada é recriado e o binding efetivo ainda não muda.

**1c. Aplicar.** Antes, confira que o heartbeat do `worker-faces` diz `ready: true`. O readiness do
apply usa as mesmas verificações:

```bash
docker compose exec -T redis redis-cli --raw GET faces:worker:heartbeat   # "faces": {"enabled": true, "ready": true, ...}
```

Na página da engine `Local workers`, feature `faces`, rode a ação **Aplicar perfil**
(`apply_profile`). Pela API: `POST /admin/engines/<id>/operation-plans` com
`{"type": "apply_profile", "feature": "faces", "engine_version": <versão>}` e depois
`POST /admin/engines/<id>/operations` com o `plan_id`/`plan_hash` e o header `Idempotency-Key`. O agente recria o `worker-faces` com a imagem
registrada, `DEVICE=cpu` e `--concurrency=1`, sem GPU, e espera cada processo do Celery passar no
readiness de faces: as mesmas verificações do heartbeat `faces:worker:heartbeat` (runtimes,
pesos com sha256, `FACE_ANALYSIS_ENABLED`). Com `FACE_ANALYSIS_ENABLED=false` no `worker-faces`, ou
pesos ausentes, a verificação esgota em `MODEL_READINESS_TIMEOUT` (180 s) e nada é publicado. Como o
container já foi recriado, a operação termina em `needs_attention` e o recurso
`local:<host>:service:worker-faces` fica em manutenção: as faces da rota não são admitidas. Corrija
o `worker-faces` e peça a recuperação da operação (`POST /admin/engine-operations/<id>/recover`).
A recuperação só observa o estado, sem recriar nada.

**Atenção:** a drenagem do `apply_profile` vale para a engine local inteira. As execuções locais
`reserved` (transcrição, visão, páginas) voltam à fila, e a operação espera as que estão rodando.
Rode fora de pico.

Ao terminar, o binding efetivo passa a ter `faces`:

```bash
$E list        # confira: local faces workers=1
```

Depois do primeiro `apply_profile`, o `worker-faces` passa a ser um serviço gerenciado: o deploy
não o recria mais. Depois de um deploy que mude a imagem dele, re-registre com `--use-built-image` e
rode `apply_profile` de novo ([deploy.md](deploy.md#serviços-gerenciados-re-registrar)).

## 2. Declarar faces nas contas (CPU)

```bash
for n in 1 2 3 4; do $E set-capacity modal_$n faces --workers 1; done
$E list
```

Não passe `--gpu-type`: faces roda só em CPU, e a validação recusa GPU. Acrescentar o binding de
`faces` **não** muda o fingerprint dos apps de transcrição, visão e páginas (os testes de
fingerprint conferem).

## 3. Implantar `ingestify-faces` em cada conta

Simule primeiro. A simulação não gasta nada e mostra o lock, a CPU e o fingerprint:

```bash
$R modal-deploy --all --feature faces --dry-run
```

Depois implante. O build baixa os pesos do manifesto (`shared/face_models.json`) e confere os
sha256. A verificação usa a função `meta()`, que precisa anunciar exatamente a lista de modelos
local; senão o deploy não é registrado:

```bash
$R modal-deploy --all --feature faces
$R test --all
$E list        # confira o estado do deploy de faces em cada conta
```

Para uma conta só: `$R modal-deploy --engine modal_2 --feature faces`.

## 4. Ligar a rota

```bash
$E routes set faces --step local \
    --step "modal_1,modal_2,modal_3,modal_4 min_backlog=20" \
    --remote-allowed-for admins --user-limit-usd 5
$E routes show
```

`remote_allowed_for=admins` (o padrão) deixa transbordar só quem tem `engines.remote.use`. As
execuções dos demais usuários esperam o `worker-faces`, por mais longa que seja a fila. **Não** use
`--remote-allowed-for all` com faces sem quitar a dívida LGPD abaixo.

Lembre de pôr `--user-limit-usd 5` também nas rotas de transcrição, visão e páginas, se ainda não
estiver.

Para medir o cold start (30 s assumidos), ligue por alguns minutos `modal_1 min_backlog=1`, mande
como admin algumas imagens e leia `cold_start_seconds` e `measured_seconds` em `engine_usage`
(`feature = faces`). Depois volte o limiar para 20.

## 5. Verificar

- `GET /admin/routing`: em `faces.backlog`, `waiting` sobe e desce.
- `GET /admin/engines/status`: itens em voo por conta.
- Com a fila local acima do limiar, algumas execuções de um admin aparecem em `engine_usage` com
  `engine_id` de uma conta Modal, `units.gpu = null` e `units.cpu = 2`.
- Logs: `docker compose logs -f worker-dispatch worker-remote | grep -iE "faces|usage"`.
- Sem fila (abaixo de 20), nada vai para o Modal: é o comportamento esperado.

## Rollback

```bash
$E routes delete faces   # 202: a rota drena; o backlog volta à fila ingestify-faces, e as novas execuções também
```

Execuções já colocadas no Modal terminam normalmente. Não é preciso desfazer o deploy nem os
bindings. Para tirar faces de uma conta: `$E set-capacity modal_N faces --remove` (antes, tire a
conta da rota). Para só pausar o transbordo e manter a rota local:
`$E routes set faces --step local`.

## Dívida técnica aceita: LGPD

O dono aceitou, como dívida técnica, os pontos abaixo. Revise-os antes de qualquer
`remote_allowed_for=all` na rota de faces:

- **Dado biométrico sai do servidor.** A imagem do rosto (dado pessoal sensível, LGPD art. 5º, II, e
  art. 11) vai para a infraestrutura do Modal, fora do Brasil (transferência internacional, art. 33).
  O resultado (caixas, landmarks, blendshapes, expressão) é calculado lá. Não há aviso ao titular nem
  base legal registrada para essa transferência além do aceite do dono.
- **Sem acordo de tratamento de dados** (DPA) com o Modal registrado neste repositório, e sem
  avaliação da retenção do lado do Modal (logs de chamada, entradas do `Dict` de estado e saídas
  guardadas até expirarem).
- **Sem filtro.** Qualquer imagem de um admin elegível pode sair.
- **Mitigações em vigor:**
  - só usuários com `engines.remote.use` (`remote_allowed_for=admins`, o padrão);
  - a imagem vai na chamada e não é gravada em disco nem em volume, no container ou no
    `worker-remote`;
  - o `Dict` de estado guarda por tentativa só `{container_id, call_id, started_unix}`: nenhum byte
    de imagem nem dado de rosto;
  - logs, `engine_usage` e o ledger não levam bytes de imagem nem dados de rosto (só contagens,
    tempos e códigos);
  - o container roda com os pesos fixados e conferidos; o teto de US$ 5 por usuário por mês limita o
    volume; o rollback é uma rota.
- **Para quitar a dívida:** registrar a base legal e o DPA, escrever o `remote_data_notice` (o texto
  que o usuário vê) e decidir a política de retenção antes de qualquer `remote_allowed_for=all`.

## Riscos conhecidos

- **Sem medida de cold start.** Os 30 s vêm da imagem CPU (MediaPipe, ONNX Runtime, pesos
  conferidos no start); nunca foram medidos no Modal. Um cold start maior que o prazo conta como
  timeout na saúde de faces da conta.
- **Prazo da execução curto.** Resolvido: uma execução sem folga para um cold start não gera chamada
  (recusa `FACES_RUN_DEADLINE_TOO_CLOSE`, só etapa local). Um cold start real maior que os 30 s
  configurados ainda conta como timeout; ajuste `features.faces.cold_start_seconds` se isso acontecer.
- **Memória do `worker-remote`.** Limitada: no máximo `REMOTE_FACES_MAX_PREPARED` imagens (padrão 2)
  decodificadas ou à espera do spawn, cerca de 150-400 MB cada para 50 MP. Os demais attempts de faces
  esperam a vaga com o lease da execução renovado. Suba o valor só com folga no `mem_limit` (4 GiB).
