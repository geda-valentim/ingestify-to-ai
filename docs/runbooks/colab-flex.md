# Colab em blocos para o nível `flex`: criar, ligar e operar o motor `colab`

O motor `colab` processa os itens de visão (OCR e descrição com Florence-2) do nível `flex` em
blocos, numa sessão Google Colab curta. A sessão é paga com as unidades de computação (CU) mensais do
plano Google AI do dono. Os níveis `standard` e `priority` nunca vão ao Colab: eles usam o worker
local e o Modal, como antes.

Cada passo abaixo é uma decisão do operador. Em produção, o motor `colab_1` está ativo e na rota
de visão desde 2026-12-14. O guia do cliente para pedir `flex` está em
[jobs-api.md](../features/jobs-api.md#níveis-de-serviço-service_tier).

## Como funciona

- **Quem usa.** Só itens `flex`, enviados com `service_tier=flex` e `wait=false` em
  `/images/describe` e `/images/ocr`. A rota de visão precisa de um passo só com o motor colab e
  `tiers=flex`. A validação recusa o motor colab em qualquer outro passo.
- **Sessão sob demanda.** O `worker-remote` tem um gerente por motor colab. Ele abre uma sessão
  quando a fila `flex` roteável chega a `start_min_items` (50) itens ou quando o item mais antigo
  espera há `start_max_wait_seconds` (900 s). Sem fila, não existe sessão.
- **Blocos.** Com a sessão pronta, o despachante reserva até `block_max_items` (64) itens. O gerente
  os executa numa única chamada remota. Um item que falha falha sozinho; os outros são entregues.
- **Parada.** A sessão para depois de `idle_stop_seconds` (120 s) sem itens, antes de
  `max_session_seconds` (11 h), ou quando o motor é pausado, fica sem orçamento ou sai da rota.
- **Nomes.** Toda sessão do motor se chama `ingestify-<slug>-<yyyymmddHHMMSS>-<4 hex>`. O motor só para
  sessões com esse prefixo que ele mesmo registrou. Ele nunca usa `stop --all`: a conta Colab é
  compartilhada com o Radar.
- **Queda.** Se a sessão cair no meio de um bloco, os itens sem resultado voltam para a fila, sem
  custo. Se o `worker-remote` morrer, o sweeper devolve os itens à fila em cerca de 2 min, e o próximo
  gerente para (ou adota) a sessão órfã. Quando o `worker-remote` é parado normalmente (deploy,
  `docker compose stop`), o gerente para a própria sessão antes de sair.
- **Custo.** Cada item é liquidado com `cost_basis=shared`: o tempo do bloco é rateado pelo tempo de
  cada imagem, a `cu_per_hour × usd_per_cu`. O resto do tempo da sessão (abertura, intervalos,
  ociosidade) vira uma linha `idle_tail` por sessão, com `container_id` igual ao nome da sessão.
- **Orçamento.** `limit_usd = monthly_cu × usd_per_cu`. O padrão é 200 CU × US$ 0,10 = US$ 20 por
  período. Com o teto atingido, nenhuma sessão nova abre.
- **Conferência.** O gerente lê `colab usage` a cada 10 min com sessão e a cada hora sem sessão. A
  queda do saldo durante as sessões do motor vira `provider_reported_usd`. Quando outra sessão (o
  Radar) roda junto, a queda é dividida pela taxa. Uma diferença acima de 20 % entre o ledger e essa
  queda gera o alerta `cost_divergence`, uma vez por período.

## Pré-requisitos

1. O código dos PRs da spec 0026 em produção, pelo deploy normal ([deploy.md](deploy.md)).
2. `ENGINE_SERVICE_TIERS_ENABLED=true` em `api`, `worker-dispatch`, `worker-remote` e `beat`. Já está
   ligado desde 2026-12-14.
3. A imagem do `worker-remote` reconstruída. Ela passa a instalar `google-colab-cli==0.8.1` com hash
   (`backend/requirements-colab.txt`):

   ```bash
   docker compose --profile engines build worker-remote
   docker compose --profile engines up -d --no-deps worker-remote
   ```

   `worker-control` e `worker-control-watchdog` usam a mesma imagem (`ingestify-to-ai-worker-remote`):
   recrie-os também no mesmo deploy, para que todos rodem o mesmo código.

4. Um cliente que mande os lotes visuais como `flex` assíncrono (`service_tier=flex`, `wait=false` e
   polling de `GET /jobs/{id}`).

## Passo 1: a credencial do Colab (login próprio do Ingestify)

Use um login separado do cofre do Radar. Na máquina do dono, com a conta Google que tem as CU:

```bash
gcloud auth application-default login \
  --scopes=openid,https://www.googleapis.com/auth/cloud-platform,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/colaboratory
```

O comando grava `~/.config/gcloud/application_default_credentials.json` (tipo `authorized_user`).
Copie o arquivo para o servidor com permissão `0600`, fora de qualquer repositório.

Confira a credencial **sem abrir sessão** (saldo, taxa e sessões ativas da conta). O arquivo entra
pela entrada padrão (`--adc-file -`): os containers rodam como usuário sem privilégio e não leriam um
arquivo `0600` montado do host.

```bash
docker compose --profile engines run --rm -T worker-remote \
  python scripts/engines.py colab-login-check --adc-file - < /caminho/adc.json
```

## Passo 2: criar o motor

O motor é criado pausado, com a credencial selada pela chave pública. O comando roda no `api`, que
tem a chave pública e o banco. Sem `--apply`, o comando só mostra o plano.

```bash
docker compose exec -T api python scripts/engines.py colab-import --slug colab_1 \
  --adc-file - --monthly-cu 200 --apply < /caminho/adc.json
```

Depois apague a cópia do arquivo no servidor.

O comando:
- cria o motor `colab_1` (`adapter_type=colab`) com o binding `vision` em T4;
- sela `client_id`, `client_secret` e `refresh_token` em `engines.credentials_sealed`;
- define `limit_usd = monthly_cu × usd_per_cu`.

Os segredos nunca aparecem na saída, no log nem na resposta da API.

Também dá para criar pelo admin que já existe:
1. `POST /admin/engines` com `{"adapter_type": "colab", "slug": "colab_1", "display_name": "Colab"}`;
2. `PUT /admin/engines/{id}/features/vision` com `{"gpu_type": "T4", "workers": 1, "executions_per_worker": 1}`;
3. `PUT /admin/engines/{id}/credentials` com os três campos;
4. `PUT /admin/engines/{id}/budget` com `limit_usd`.

## Passo 3: testar e ativar

```bash
# worker-remote: abre a credencial e lê a conta, sem abrir sessão
docker compose --profile engines run --rm worker-remote python scripts/engines.py test --engine colab_1
docker compose exec -T api python scripts/engines.py activate colab_1
```

## Passo 4: a rota

Com o motor ativo, grave a rota de visão. O passo colab vem depois do local e antes do Modal:

```bash
docker compose exec -T api python scripts/engines.py routes set vision --step local \
  --step "colab_1 tiers=flex min_backlog=1" \
  --step "modal_1,modal_2,modal_3,modal_4 min_backlog=15 rule.priority.min_backlog=1"
```

- **Colab cheio ou frio.** Os itens `flex` continuam podendo ir ao Modal quando a condição do passo
  Modal vale. Para guardar o `flex` só para o local e o Colab, ponha `tiers=standard,priority` no
  passo Modal.
- **Flag desligada.** Com `ENGINE_SERVICE_TIERS_ENABLED=false`, o despachante pula o passo colab para
  todos os itens. Ele nunca vira um passo para todos.

## Ajustar sem deploy

```bash
docker compose exec -T api python scripts/engines.py colab-config --engine colab_1 monthly_cu=150 start_min_items=30
docker compose exec -T api python scripts/engines.py colab-config --engine colab_1 --show
```

| Chave | Padrão | O que faz |
|---|---|---|
| `monthly_cu` | 200 | CU por período; `limit_usd` acompanha. Baixe para deixar CU ao Radar. |
| `usd_per_cu` | 0,10 | Preço de referência (Pay As You Go), só para orçamento |
| `cu_per_hour` | 1,32 | Taxa da T4; substituída pela taxa lida em `colab usage` quando a sessão está sozinha |
| `start_min_items` | 50 | Fila `flex` que abre uma sessão |
| `start_max_wait_seconds` | 900 | Espera do item mais antigo que abre uma sessão |
| `idle_stop_seconds` | 120 | Ociosidade que para a sessão |
| `max_session_seconds` | 39600 | Limite da sessão (11 h) |
| `block_max_items` | 64 | Imagens por bloco (capacidade do motor com sessão pronta) |
| `max_block_bytes` | 8 MiB | Bytes de imagens por bloco (imagens acima de 4 MiB ficam nos outros passos) |
| `transport` | `kernel` | `cli` usa o `colab exec` por bloco (plano B, se a API interna do CLI quebrar) |

A GPU é a do binding (`T4` ou `L4`): `set-capacity colab_1 vision --workers 1 --gpu-type L4`.

## Acompanhar

```bash
docker compose exec -T api python scripts/engines.py colab-status --engine colab_1
docker compose --profile engines logs -f worker-remote | grep colab
```

- `colab-status` mostra a sessão (estado, idade, itens) e o período:
  - sessões e segundos de sessão;
  - segundos em bloco;
  - itens e utilização;
  - US$ dos itens e do `idle_tail`;
  - CU conferidas no `colab usage`.
- Chaves Redis:
  - `engines:colab:{id}:session`: a sessão viva;
  - `engines:colab:{id}:owned`: as sessões que o motor pode parar;
  - `engines:colab:{id}:lease`: quem gerencia o motor;
  - `engines:colab:{id}:backoff`: a espera depois de uma abertura que falhou.

## Problemas

| Sintoma | Causa provável | Ação |
|---|---|---|
| `health=unhealthy`, `COLAB_UNAVAILABLE CAPACITY` | O Colab recusou a GPU (limite de sessões, capacidade) | Espera sozinho: 15 min, dobrando até 2 h. `reset-health` libera antes. |
| `health=unhealthy`, `AUTH` | Credencial revogada ou sem o escopo `colaboratory` | Refaça o passo 1, depois `colab-import --apply` e `test`. |
| `health=exhausted`, `QUOTA_EXHAUSTED` | A conta ficou sem CU | Volta no próximo período, ou com mais CU. |
| Itens `flex` parados com o motor ativo | Fila abaixo de `start_min_items` e mais nova que `start_max_wait_seconds` | Esperado. Baixe os limites com `colab-config` se precisar. |
| Sessão `ingestify-colab_1-…` sobrando em `colab sessions` | O gerente morreu e nenhum outro assumiu | O próximo gerente a para. Para parar à mão, só pelo nome: `colab stop -s ingestify-colab_1-…`. Nunca use `--all`. |

## Desligar

- `pause colab_1`: a sessão para no próximo ciclo e as reservas voltam para a fila.
- Para tirar o Colab da rota, grave a rota de novo sem o passo colab.

## Portão de qualidade (antes de gravar a rota)

Não há script para este passo: ele é manual. Compare o texto do Colab com o do worker local nas 200
imagens do portão do `flex`. Exija igualdade em pelo menos 95 % das imagens e revise as diferenças. O
custo esperado é menor que 0,1 CU.

## Limites ainda não verificados ao vivo

- O transporte `kernel` (websocket persistente com a credencial selada). Até agora só o caminho do CLI
  rodou numa T4, num teste manual.
- O transporte `cli` com `--auth adc`.
- A busca pelo notebook hash depois de uma queda entre a atribuição e o registro.
- A renovação do token do proxy e a reconexão.
- Blocos grandes. O padrão é `max_block_bytes` 8 MiB e imagem de até 4 MiB; blocos de até cerca de
  0,1 MB já rodaram.

No canário, acompanhe os logs do `worker-remote` (`grep colab`) e use imagens de tamanho real.
