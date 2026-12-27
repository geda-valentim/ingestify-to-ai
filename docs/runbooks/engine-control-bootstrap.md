# Habilitar o controle de engines

O merge mantém `ENGINE_CONTROL_ENABLED=false`. `CONTROL_NOT_ENABLED` indica
que a API ainda está com esse valor; habilitar exige o bootstrap abaixo.

1. Preserve os manifests, perfis e a escala usados pela instalação e acrescente
   `docker-compose.engine-control.yml`. Runner e watchdog usam o perfil
   `engine-control`; os serviços remotos existentes usam `engines`.
   Persista essa combinação em `COMPOSE_FILE` e `COMPOSE_PROFILES` no `.env`,
   sem remover os overlays de GPU, portas, live ou tunnel já usados.
2. Execute a migração explícita no ambiente da API:

   ```bash
   docker compose exec -T api python -c 'from shared.database import engine; from shared.engine_control.migration import upgrade; upgrade(engine)'
   ```

   A migração também acrescenta `maintenance_operation_id` e seu índice em
   instalações que criaram as tabelas durante o desenvolvimento da spec 0007.
   Preserva dados, operações em voo e gates de admissão. Rode-a de novo em instalações
   existentes ao atualizar (é idempotente): ela acrescenta índices novos às tabelas que já
   existem, como `ix_control_admissions_resource_released`, usado pela política de ociosidade.
   O índice é criado online, mas espera um lock de metadados curto; a migração desiste depois
   de 30 s em vez de enfileirar a admissão das tasks atrás de uma transação longa. Se ela
   falhar com `Lock wait timeout exceeded`, nada ficou pela metade: rode de novo fora de pico.
   Rollback do índice: nada a fazer (o código anterior convive com ele).
3. Registre o host com `scripts/register_engine_host.py`: forneça `--host-id`,
   `--api-url`, todos os manifests efetivos, os serviços permitidos e os UUIDs
   das GPUs. Use loopback ou HTTPS verificado para a API. Cada serviço precisa
   de uma imagem instalada; serviços parados podem declarar `image` no overlay
   local para que o registro resolva o digest sem iniciá-los. O registro não
   imprime tokens e recusa sobrescrever uma identidade existente.
   Serviços com profile (`worker-live`: `live`; `worker-dispatch` e `worker-remote`:
   `engines`) são renderizados com o próprio profile, mesmo que o `COMPOSE_PROFILES`
   do `.env` não o inclua. Os demais seguem o `COMPOSE_PROFILES` do `.env`, como no
   `make deploy` (que roda sob `env -i`): qualquer `COMPOSE_*` exportado no shell
   (`COMPOSE_PROFILES`, `COMPOSE_ENV_FILES`…) é ignorado pelo registro. Com
   `--use-built-image`, um serviço que, depois de juntar os manifests, fica sem `build:`
   (por exemplo, declarado só num override local, ou com `build: !reset`) é recusado,
   porque o deploy não construiu imagem para ele. Um `image:` somado a um serviço com
   `build:` continua valendo como a tag construída. Também é recusado, com a flag, um
   serviço com profile fora do `COMPOSE_PROFILES` (exceto o `worker-live`, que o
   `BUILD_LIVE=1` constrói), porque o deploy só constrói o que esse profile ativa: ponha o
   profile no `COMPOSE_PROFILES` do `.env` e rode `make deploy FORCE_REBUILD=1` (o `.env` não
   é versionado, então um deploy simples pode não detectar mudança e não construir nada; o
   `FORCE_REBUILD=1` reconstrói tudo, recria os não gerenciados em execução e reconstrói o
   frontend), ou registre sem a flag. O registro não tem como saber se houve deploy depois
   da mudança: sempre que mexer no `COMPOSE_PROFILES` (inclusive no passo 1), rode
   `make deploy FORCE_REBUILD=1` antes de usar `--use-built-image`. Do mesmo modo, sem
   `BUILD_LIVE=1` antes, a flag grava a imagem existente do `worker-live`. Um override local com `depends_on`
   num serviço de outro profile pode fazer o render com `--profile` falhar.
4. O arquivo de identidades montado na API contém hashes dos tokens. Ele fica
   sob controle de root, mas precisa ser legível pelo usuário da API. Para a
   imagem padrão, que executa como UID/GID `10001`:

   ```bash
   chgrp 10001 secrets/engine_host_identities.json
   chmod 0640 secrets/engine_host_identities.json
   ```

   Confirme o GID da imagem se usar outro usuário. O registro com o token
   original em `/etc/ingestify/engine-host.json` permanece root, modo `0600`.
5. Configure `ENGINE_CONTROL_ENABLED=true` no `.env`. Garanta imagens para
   `worker-control` e `worker-control-watchdog`: construa esses serviços ou
   declare no overlay local a imagem instalada de `worker-remote`.
   Recrie a API e os workers de conteúdo com o overlay de controle, preservando
   as réplicas e aguardando o trabalho em voo terminar. Suba runner e watchdog
   com `--no-deps`; não ative áudio/live apenas para registrar suas imagens.
6. Instale e habilite o agente:

   ```bash
   install -m 0644 deploy/systemd/ingestify-engine-host-agent.service /etc/systemd/system/ingestify-engine-host-agent.service
   systemctl daemon-reload
   systemctl enable --now ingestify-engine-host-agent.service
   ```

   Ajuste o caminho do script na unit se o checkout estiver em outro diretório.
   O agente precisa dos diretórios de registro e estado criados pelo bootstrap.
7. Verifique um heartbeat recente do host, a fila `ingestify-engine-control`
   consumida pelo runner e o heartbeat `engine-control:watchdog` no Redis.
   Com uma sessão de admin, capabilities, runtime-profile, runtime-status e
   histórico de operações devem responder `200`, inclusive pelo proxy público.
   Atualize a página e selecione o host registrado ao salvar o perfil desejado.

O bootstrap habilita a infraestrutura de controle. A disponibilidade de ações
continua dependente do perfil, credenciais e capacidades do adapter. Os gates
de qualificação da spec 0007
continuam aplicáveis, inclusive aos perfis WhisperX.

## Diagnosticar `HOST_AGENT_NOT_READY`

A página da engine e a API dizem há quanto tempo o host não envia heartbeat.
O motivo fica no journal do agente, que registra o tipo, o código e uma dica
(nunca o token):

```bash
journalctl -u ingestify-engine-host-agent -n 50 --no-pager
```

- `REGISTERED_MANIFEST_CHANGED`: algum arquivo compose registrado mudou desde o
  registro (deploy, overlay novo, edição do `.env` que altera o compose). O
  agente recusa operar até o host ser registrado de novo (abaixo).
- `HTTP 403 HOST_IDENTITY_REQUIRED`: a API não reconhece o
  token. Confira se `secrets/engine_host_identities.json` está montado e
  legível pela API (passo 4) e se o host não foi rotacionado só de um lado.
- `API unreachable`: a API não responde no `--api-url` registrado.

O agente volta a registrar `Agent recovered` quando o heartbeat é aceito.

## Drenagem que termina em `DRAIN_TIMEOUT`

Durante a drenagem, o runner libera sozinho o ticket de admissão de uma task cujo
processo morreu, desde que o nó Celery que a executava responda sem ela. Dois casos
ficam sem essa prova, e a drenagem espera até o timeout:

- tickets gravados antes desta versão, com holder `task:<id>` sem pid nem nó;
- o container do worker foi recriado com a task em execução (deploy, `--force-recreate`):
  o nó antigo nunca mais responde.

O evento final da operação lista quantos tickets ficaram abertos e os holders mais
antigos. Este procedimento é **provisório**, até existir o cancelamento forçado pelo
painel. Ele só libera um ticket com prova de que nenhum processo vivo executa aquela task.
Se qualquer passo não confirmar, não libere: recuse e tente a operação de novo mais tarde.

1. **Liste os tickets abertos** dos recursos da operação (só leitura; as chaves estão no
   plano da operação). Anote `id`, `holder` e o task id, que é o trecho entre `task:` e o
   primeiro `|`, se houver:

   ```sql
   SELECT id, resource_key, holder, created_at
   FROM engine_control_admissions
   WHERE released_at IS NULL AND resource_key IN ('<chave 1>', '<chave 2>');
   ```

2. **Liste os containers dos serviços Celery** da instalação, com os mesmos `-f` do
   registro, em qualquer estado. O nome do nó de cada um termina com o id curto do
   container (`<fila>@<id>`). Só estes serviços são Celery; `worker-live` e
   `worker-control-watchdog` não são e ficam de fora:

   ```bash
   docker compose <os mesmos -f> ps -a --format '{{.Service}} {{.ID}} {{.State}}' \
     | grep -E '^(worker|worker-audio|worker-faces|worker-media|worker-vision|worker-remote|worker-dispatch|worker-control) ' \
     > /tmp/celery-containers.txt
   cat /tmp/celery-containers.txt
   ```

   Se a instalação tem workers em mais de um host, rode isto em cada host e junte as
   listas no mesmo arquivo. O passo 3 recusa um nó que responde sem estar na lista.

3. **Pergunte a todos os nós quais tasks estão ativas** e confira, para cada task id do
   passo 1, que a lista não está vazia, que nenhum container está pausado ou reiniciando,
   que todo container em execução respondeu, que nenhum nó fora da lista respondeu e que
   ninguém executa a task:

   ```bash
   # <serviço>: qualquer um da lista do passo 2 em execução (por exemplo, worker-control)
   docker compose <os mesmos -f> exec -T <serviço> \
     celery -A workers.celery_app inspect active --json --timeout 10 > /tmp/celery-active.json
   python3 - /tmp/celery-active.json /tmp/celery-containers.txt '<task id>' <<'PY'
   import json, sys
   rows = [line.split() for line in open(sys.argv[2]) if line.strip()]
   if not rows or any(len(r) != 3 for r in rows):
       sys.exit("NÃO LIBERE: lista de containers vazia ou ilegível (confira diretório, -p e -f)")
   stuck = [r for r in rows if r[2] not in ("running", "exited", "dead")]
   if stuck:
       sys.exit(f"NÃO LIBERE: containers pausados ou em transição {stuck}")
   replies = json.load(open(sys.argv[1]))
   if not isinstance(replies, dict) or any(not isinstance(t, list) for t in replies.values()):
       sys.exit("NÃO LIBERE: resposta do inspect com erro ou em formato inesperado")
   containers = {r[1][:12] for r in rows if r[2] == "running"}
   answered = {node.split("@", 1)[1][:12] for node in replies}
   silent, unknown = containers - answered, answered - containers
   running = [n for n, tasks in replies.items() if any(t.get("id") == sys.argv[3] for t in tasks)]
   if silent or unknown or running:
       sys.exit(f"NÃO LIBERE: sem resposta={sorted(silent)} fora da lista={sorted(unknown)} executando={running}")
   print("todos os containers responderam e nenhum executa a task")
   PY
   ```

   Um container que não responde (ocupado num pool `solo`, travado, broker fora) não prova
   nada: espere e repita o passo 3. Um nó fora da lista indica outro host ou outra
   instalação no mesmo broker: complete a lista do passo 2. Não libere com base em quanto
   tempo o ticket está aberto.

4. **Só com a confirmação do passo 3**, libere pelos `id` anotados no passo 1, nunca por
   chave de recurso. Confira que o número de linhas afetadas é o de tickets daquela task:

   ```sql
   UPDATE engine_control_admissions
   SET released_at = UTC_TIMESTAMP()
   WHERE id IN ('<id 1>', '<id 2>') AND released_at IS NULL;
   ```

Depois, rode a operação de novo pelo painel.

## Manutenção paga, watchdog e reservas

Só uma operação que aplica um override pago de aquecimento grava uma "manutenção"
(`handles.maintenance` com `cleanup_required=true`) e assume o
`maintenance_operation_id` do pool: mínimo de réplicas maior que zero ou um `warm_until`.
Um `deploy`, `apply_profile`, `restart` ou `scale` com mínimo 0 e sem `warm_until` não grava
manutenção. Ele encerra os overrides anteriores, porque a política do perfil os substituiu
no Modal.

O watchdog encerra um override assim:

- **`warm_until` venceu:** restaura o autoscaler do perfil (min 0, `max_replicas` e
  `idle_timeout_seconds` do perfil). A engine continua ativa e a `version` não muda. A
  auditoria grava `engine.autoscaler_restored`.
- **Orçamento esgotado:** para o pool (`max=0`, `scaledown_window=2`) e pausa a engine.
  A auditoria grava `engine.pause`. Se a engine já estava pausada, grava
  `engine.autoscaler_stopped`. O mesmo vale quando a política do perfil não pode ser lida.
- **Mínimo sem `warm_until`:** só o orçamento encerra.
- **Falha do provider:** o watchdog grava `BUDGET_STOP_UNCONFIRMED` no `error` da operação,
  na parada e na restauração. Depois tenta de novo na passada seguinte.

As linhas de auditoria do watchdog usam `auth_method='cli'`, `actor_user_id` nulo e
`after.actor='watchdog'`. O watchdog não mexe num pool que uma operação na fila ou com lease
vivo ainda vai publicar, salvo quando o orçamento esgotou.

Uma parada feita enquanto o executor ainda pode agir não é definitiva: o executor pode
reaplicar o mínimo pago depois dela. Nesse caso a manutenção continua com
`cleanup_required=true`. O watchdog repete a parada (ou a restauração) e a confirma quando o
executor assenta:
- a operação terminou;
- a operação está em `needs_attention` e o executor saiu (`executor_exited`).

Lease vencido não basta: perder o heartbeat não para o executor nem uma chamada ao Modal que
ele já fez. Enquanto o executor não sai, a manutenção continua aberta e o watchdog não a
encerra. Um executor morto sem gravar `executor_exited` (processo encerrado à força) deixa a
manutenção aberta, como já acontece com a recuperação (`EXECUTOR_NOT_NEUTRALIZED`).

Uma operação em `needs_attention` mantém a reserva até a recuperação terminá-la.

**Reservas.** Uma operação terminada (`succeeded`, `failed`, `cancelled`) sem override aberto
libera o `reserved_usd`. O valor fica em `handles.reservation_released`. Um override aberto
mantém a reserva até terminar. `needs_attention` mantém a reserva. A liberação não confirma
custo: `cost_confirmed` continua falso. O gasto real do período vem do relatório do provider
(`provider_reported_usd`).

### Reparar linhas gravadas antes da correção

Até a correção, todo `deploy` pago deixava uma manutenção falsa e a reserva presa. O watchdog
então enviava `max_containers=0`/`scaledown_window=2` ao Modal e pausava a engine sem
auditoria. A correção para isso daqui em diante. As linhas antigas exigem um reparo único.

Antes do reparo, publique o código novo na API, no `worker-control` e no
`worker-control-watchdog`. Só assim nenhum processo antigo recria a manutenção. Não é preciso
redeploy do Modal para o código: nenhum arquivo alterado está em `SOURCE_FILES`.

O watchdog novo já limpa, na primeira passada, os ponteiros de operações com override
encerrado e libera a reserva delas. Por isso o dry-run feito depois do deploy pode listar
menos do que havia antes. Isso é esperado.

1. Veja o plano. Nada é gravado:

   ```bash
   docker compose exec -T api python -m shared.engine_control.repair --dry-run
   ```

   O JSON lista:
   - `clear_cleanup_required`: operações terminadas sem override de aquecimento;
   - `clear_maintenance_owner`: ponteiros para operações inexistentes ou com override encerrado;
   - `release_reservation`: reservas presas de operações terminadas;
   - `restore_autoscaler`: engines cuja última política o `expire_maintenance` antigo parou.
2. Aplique. O comando é idempotente: uma segunda execução lista tudo vazio, exceto
   `restore_autoscaler`, que é informativo:

   ```bash
   docker compose exec -T api python -m shared.engine_control.repair
   ```

   O reparo só altera SQL. Ele não chama o Modal e não muda `status` nem `version` das
   engines. Ele não toca overrides de aquecimento abertos, mesmo vencidos, porque encerrá-los
   exige uma chamada ao provider: o watchdog faz isso. Operações em `needs_attention` mantêm
   a reserva.
3. **Restaure o autoscaler no Modal.** Nas contas em que o `expire_maintenance` antigo rodou, o
   Modal pode continuar com `max_containers=0` e `scaledown_window=2`. Isso inclui todas as
   engines de `restore_autoscaler`. Em produção, até 2026-12-06: modal_1 a modal_4. Não confie
   em nenhum comportamento do Modal com `max=0`. Rode um `apply_profile` (ou um redeploy) de
   cada uma pelo painel: o decorator volta a aplicar `max_containers` e `scaledown_window` do
   perfil. Confira em runtime-status que `observed.policy.max` é igual ao `max_replicas` do
   perfil.
4. Se alguma engine ficou pausada pelo watchdog antigo e não foi reativada, reative-a pelo
   painel depois do passo 3.

## Re-registrar o host

Use após mudar manifests compose, serviços permitidos, imagens ou GPUs. É uma
rotação deliberada: o registro antigo é substituído por um token novo.

Com `--use-built-image`, confira antes de apagar o registro que cada serviço gerenciado
aparece no render padrão (`docker compose <os mesmos -f> config --services`) ou é o
`worker-live`; senão o registro recusa e o host fica sem registro até restaurar o backup
(veja abaixo).

```bash
systemctl stop ingestify-engine-host-agent
stamp=$(date +%Y%m%d%H%M%S)
cp -p /etc/ingestify/engine-host.json /etc/ingestify/engine-host.json.$stamp
cp -p secrets/engine_host_identities.json secrets/engine_host_identities.json.$stamp
rm /etc/ingestify/engine-host.json
# remova só a entrada deste host, mantendo modo e grupo do arquivo
python3 - <<'PY'
import json
path, host = "secrets/engine_host_identities.json", "SEU_HOST_ID"
with open(path, "r+") as f:  # reescreve no lugar: mesmo inode, modo e grupo
    data = json.load(f)
    data.pop(host, None)
    f.seek(0); f.write(json.dumps(data)); f.truncate()
PY
python3 scripts/register_engine_host.py <os mesmos argumentos do registro original>
systemctl start ingestify-engine-host-agent
```

Se o registro falhar (por exemplo, uma recusa do `--use-built-image`), restaure o anterior e
volte o agente: `cp -p /etc/ingestify/engine-host.json.$stamp /etc/ingestify/engine-host.json`,
`cp -p secrets/engine_host_identities.json.$stamp secrets/engine_host_identities.json` (o `cp`
sobre o arquivo existente mantém o inode montado na API) e
`systemctl start ingestify-engine-host-agent`.

Use exatamente os mesmos `--host-id`, `--api-url`, `--manifest`, `--service`
e `--gpu-uuid` do registro original (os perfis vinculados apontam para o
`host_id`; os valores anteriores estão no backup `/etc/ingestify/engine-host.json.$stamp`). O script valida o JSON, prepara o conteúdo num temporário
no mesmo diretório (fsync), guarda o conteúdo anterior em `<arquivo>.bak` e reescreve o
arquivo de identidades no lugar: mantém o
inode (a API o monta como arquivo único; um `mv`/rename deixaria o container
lendo a versão antiga), o modo e o grupo (por exemplo `0640 root:10001`). Se o
arquivo for novo, ele nasce `0600`; passe `--identities-group 10001` para criá-lo já
`0640` com o grupo da API, ou aplique o passo 4. Não edite esse arquivo com ferramentas que
substituem o arquivo (por exemplo `sed -i`). A API relê as identidades a cada requisição do host; não é preciso
reiniciá-la. Se o inventário do host mudou (GPU ou manifests), vincule de novo
o perfil de execução das engines locais (`PROFILE_INVENTORY_CHANGED`).

Se o registro falhar, ele não deixa arquivo pela metade: um `engine-host.json` criado nesta
execução é removido quando a identidade não chegou ao arquivo de identidades, e o rerun
passa. Nos outros casos o config fica e o erro diz o que fazer:
- a identidade já entrou no arquivo vivo: o config é a única cópia do token; o registro está
  feito, inicie o agente (depois de um erro de E/S, confira os dois arquivos antes);
- esta execução começou a reescrever o arquivo vivo e ele ficou com JSON inválido: restaure-o
  de `<arquivo>.bak` com `cp` (mantém o inode montado na API), remova o `engine-host.json` e
  rode de novo. Só nesse caso o `.bak` é desta execução;
- não deu para reler o arquivo de identidades: confira-o à mão, **sem** restaurar um backup
  antigo (ele revogaria os hosts registrados depois dele). Se o `host_id` estiver lá, o
  registro está feito; se não, remova o `engine-host.json` e rode de novo.

No re-registro do procedimento acima, a restauração dos `.$stamp` desfaz a rotação inteira
(config e identidades daquele momento); a orientação do erro vale para o registro novo.
`--identities-group` só vale para um arquivo novo.
