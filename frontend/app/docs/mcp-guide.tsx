import { claudeCodeCommand, EXAMPLE_MCP_URL } from "@/lib/mcp-connection";
import { CodeBlock } from "./code-block";
import { DOCS_MCP_URL } from "./config";
import { A, C, P, Section, Subheading, Table } from "./docs-content-primitives";
import { docsHref, type DocsLang } from "./topics";

const CLAUDE_CODE_DOCS = "https://code.claude.com/docs/en/mcp";
const CLAUDE_AI_DOCS = "https://claude.com/docs/connectors/custom/add-unlisted";

function List({ items }: { items: React.ReactNode[] }) {
  return (
    <ul className="list-disc space-y-2 pl-5 text-muted-foreground">
      {items.map((item, i) => (
        <li key={i}>{item}</li>
      ))}
    </ul>
  );
}

function ToolInputs({ tool, inputs }: { tool: string; inputs: string }) {
  return (
    <>
      <span className="break-all font-mono text-[0.85em] font-medium">{tool}</span>
      <span className="mt-1 block font-mono text-xs text-muted-foreground">{inputs}</span>
    </>
  );
}

/** The transcription MCP server: connecting a client, its tools, limits and what to be careful with. */
export function McpGuide({ lang }: { lang: DocsLang }) {
  const pt = lang === "pt";
  const url = DOCS_MCP_URL ?? EXAMPLE_MCP_URL;
  const copyLabel = pt ? "Copiar código" : "Copy code";

  return (
    <Section id="mcp" title={pt ? "Transcrever pelo Claude (MCP)" : "Transcribe from Claude (MCP)"}>
      <P>
        {pt
          ? "O servidor MCP do Ingestify deixa um cliente de IA pedir a transcrição de um áudio ou vídeo publicado num endereço, acompanhar o job e ler o texto, tudo pela conversa. Ele só trata de transcrição: documentos, imagens e busca continuam na API."
          : "The Ingestify MCP server lets an AI client ask for the transcription of audio or video at a URL, follow the job and read the text, all from the conversation. It covers transcription only: documents, images and search stay in the API."}
      </P>
      <CodeBlock code={url} copyLabel={pt ? "Copiar endereço" : "Copy address"} />
      {!DOCS_MCP_URL && (
        <P>
          {pt
            ? "Este endereço é um exemplo: troque ingestify.example.com pelo host da sua instalação. O servidor MCP só responde onde a API é publicada em /api, com https."
            : "This address is an example: replace ingestify.example.com with the host of your installation. The MCP server answers only where the API is published under /api, over https."}
        </P>
      )}
      <P small>
        {pt
          ? "Use uma key criada nesta mesma instalação. Se você usa outra instalação do Ingestify, troque o endereço pelo dela: nunca envie a key de uma para a outra."
          : "Use a key created in this same installation. If you use another Ingestify installation, replace the address with its own: never send the key of one to the other."}
      </P>

      <Subheading>{pt ? "Antes de começar" : "Before you start"}</Subheading>
      <P>
        {pt ? "Em " : "In "}
        <A href="/api-keys">API Keys</A>
        {pt ? ", crie uma key com o acesso " : ", create a key with the "}
        <C>Transcription only</C>
        {pt
          ? " e vincule um projeto a ela. O servidor recusa keys de acesso pleno. Sem projeto vinculado, cada pedido precisa dizer um projeto que já existe."
          : " access and bind a project to it. The server refuses full-access keys. Without a bound project, every request must name a project that already exists."}
      </P>

      <Subheading>Claude Code</Subheading>
      <P>
        {pt
          ? "Rode no terminal, trocando a key. O servidor fica disponível em todos os seus projetos deste computador:"
          : "Run this in a terminal, with your key. The server becomes available in all your projects on this computer:"}
      </P>
      <CodeBlock code={claudeCodeCommand(url, pt ? "SUA_CHAVE" : "YOUR_KEY")} copyLabel={copyLabel} />
      <P small>
        {pt ? "Confira com " : "Check it with "}
        <C>claude mcp list</C>
        {pt
          ? ". A key fica em texto puro no arquivo de configuração do Claude Code, no seu usuário, e o comando fica no histórico do terminal. "
          : ". The key is stored as plain text in the Claude Code configuration file of your user, and the command stays in the terminal history. "}
        <A href={CLAUDE_CODE_DOCS}>{pt ? "Documentação do Claude Code" : "Claude Code documentation"}</A>
      </P>

      <Subheading>claude.ai</Subheading>
      <P>
        {pt
          ? "Adicione um conector personalizado com o endereço acima. Na autenticação, escolha não usar login e informe a key num header de requisição chamado "
          : "Add a custom connector with the address above. For authentication, choose no sign-in and give the key in a request header named "}
        <C>X-API-Key</C>
        {pt ? ". Os nomes dos botões mudam com a versão: siga a " : ". Button names change between versions: follow the "}
        <A href={CLAUDE_AI_DOCS}>{pt ? "documentação do claude.ai" : "claude.ai documentation"}</A>.
      </P>
      <P>
        {pt
          ? "Nos planos Team e Enterprise, um proprietário (Owner) da organização cadastra uma única key, e todos os membros usam essa mesma key. Todos passam a ler todas as transcrições da conta dona dela."
          : "On Team and Enterprise plans, an organization owner registers a single key and every member uses it. All of them can then read every transcription of the account that owns the key."}
      </P>
      <P small>
        {pt
          ? "O ChatGPT não é compatível: ele não envia API key a um servidor MCP."
          : "ChatGPT is not supported: it does not send an API key to an MCP server."}
      </P>

      <Subheading>{pt ? "Usar" : "Use it"}</Subheading>
      <P>{pt ? "Peça com suas palavras. Por exemplo:" : "Ask in your own words. For example:"}</P>
      <CodeBlock
        code={
          pt
            ? "Transcreva https://example.com/aula.mp4 e, quando terminar, resuma os pontos principais."
            : "Transcribe https://example.com/lecture.mp4 and, when it is done, summarize the main points."
        }
        copyLabel={copyLabel}
      />
      <Table
        head={[pt ? "Tool e entradas" : "Tool and inputs", pt ? "O que faz" : "What it does"]}
        rows={[
          [
            <ToolInputs key="t" tool="transcribe_url" inputs="url, language?, name?, project?, diarize?" />,
            pt
              ? "Cria o job e responde na hora com o job_id, sem esperar o download. diarize separa quem falou, quando a instalação tem esse recurso ligado."
              : "Creates the job and answers right away with the job_id, without waiting for the download. diarize separates the speakers, when the installation has it enabled.",
          ],
          [
            <ToolInputs key="t" tool="get_transcription_status" inputs="job_id" />,
            pt ? "Diz o estado, o progresso e o erro, se houver." : "Tells the state, the progress and the error, if any.",
          ],
          [
            <ToolInputs key="t" tool="get_transcription_result" inputs="job_id, format, offset?, max_chars?" />,
            pt
              ? "Devolve o texto em txt, markdown, srt ou vtt. Um texto longo vem em partes: next_offset diz onde continua."
              : "Returns the text as txt, markdown, srt or vtt. A long text comes in parts: next_offset tells where it continues.",
          ],
        ]}
      />
      <P small>
        {pt ? "Entradas com ? são opcionais. " : "Inputs with ? are optional. "}
        <C>language</C>
        {pt ? " é o código sem a região (" : " is the code without the region ("}
        <C>pt</C>
        {pt ? ", não " : ", not "}
        <C>pt-BR</C>
        {pt ? "); vazio, o idioma é detectado." : "); leave it out to detect the language."}
      </P>

      <Subheading>{pt ? "Limites" : "Limits"}</Subheading>
      <List
        items={
          pt
            ? [
                "O endereço tem de entregar o arquivo de mídia, por http ou https, num host público. Página com player, YouTube, Google Drive e Dropbox não funcionam.",
                "Por padrão, até 50 MB de áudio ou 500 MB de vídeo, com até 1 hora de duração. A instalação pode mudar esses valores.",
                <>
                  Arquivo do seu computador não passa pelo MCP: envie por <C>POST /transcribe</C>.
                </>,
                "Por padrão, cada key faz até 60 pedidos de transcrição por hora, contando os repetidos e os recusados, e até 120 pedidos de qualquer tipo por minuto. Cada chamada de tool gasta ao menos dois pedidos.",
                "Os downloads de uma conta são feitos um por vez; os outros esperam na fila, por até 2 horas.",
                "Cada leitura traz 40.000 caracteres, ou até 100.000 com max_chars. O cliente pode cortar uma leitura grande antes disso: no Claude Code, prefira o padrão.",
                "Repetir o mesmo pedido enquanto o job está em andamento, ou até 10 minutos depois de criado, devolve o mesmo job. Se ele falhou ou foi cancelado, cria outro.",
              ]
            : [
                "The URL must serve the media file, over http or https, from a public host. Pages with a player, YouTube, Google Drive and Dropbox do not work.",
                "By default, up to 50 MB of audio or 500 MB of video, and up to 1 hour long. The installation can change these values.",
                <>
                  A file on your computer does not go through MCP: send it with <C>POST /transcribe</C>.
                </>,
                "By default, each key makes up to 60 transcription requests per hour, counting repeated and refused ones, and up to 120 requests of any kind per minute. Each tool call uses at least two requests.",
                "The downloads of an account run one at a time; the others wait in the queue, for up to 2 hours.",
                "Each read returns 40,000 characters, or up to 100,000 with max_chars. The client may cut a large read before that: in Claude Code, prefer the default.",
                "Repeating the same request while the job is in progress, or within 10 minutes of its creation, returns the same job. If it failed or was cancelled, another one is created.",
              ]
        }
      />

      <Subheading>{pt ? "Segurança e privacidade" : "Security and privacy"}</Subheading>
      <List
        items={
          pt
            ? [
                "Quem tem a key lê todas as transcrições da conta, não só as criadas pelo MCP. O projeto vinculado não limita a leitura. Use uma key por cliente e revogue a que vazar: o corte vale no pedido seguinte.",
                "O texto lido vai para o provedor do cliente de IA e segue as regras de privacidade dele.",
                "Uma gravação pode conter frases que parecem ordens para o agente. Trate o texto como conteúdo, não como instrução, e confira o endereço antes de aprovar uma nova transcrição: um agente enganado pode pôr trechos de outra transcrição nele.",
                "Se a mídia não for pública, use um link que expira, com prazo suficiente para a espera na fila. Prefira o token na query: só ela e o fragmento (depois de ? e de #) ficam fora do job. Um token no caminho do endereço fica gravado com o job, e a última parte do caminho vira o nome dele quando você não dá um.",
              ]
            : [
                "Whoever has the key can read every transcription of the account, not only those created through MCP. The bound project does not limit reading. Use one key per client and revoke a leaked one: it stops working on the next request.",
                "The text that is read goes to the provider of the AI client and follows its privacy rules.",
                "A recording can contain sentences that look like orders to the agent. Treat the text as content, not as instructions, and check the URL before approving a new transcription: a deceived agent could put parts of another transcription in it.",
                "If the media is not public, use a link that expires, with enough time for the wait in the queue. Prefer a token in the query: only the query and the fragment (after ? and #) are kept out of the job. A token in the path of the URL is stored with the job, and the last part of the path becomes its name when you do not give one.",
              ]
        }
      />

      <Subheading>{pt ? "Problemas comuns" : "Common problems"}</Subheading>
      <Table
        head={[pt ? "Resposta" : "Answer", pt ? "O que fazer" : "What to do"]}
        rows={[
          [
            <C key="c">401</C>,
            pt
              ? "A key falta, está errada, venceu ou foi revogada. Ela vai em X-API-Key, não em Authorization."
              : "The key is missing, wrong, expired or revoked. It goes in X-API-Key, not in Authorization.",
          ],
          [
            <C key="c">403</C>,
            pt ? "A key não é de transcrição. Crie uma com Transcription only." : "The key is not a transcription key. Create one with Transcription only.",
          ],
          [
            <C key="c">429</C>,
            pt ? "A key atingiu um limite. Espere até um minuto, se for o de pedidos, ou até uma hora, se for o de transcrições." : "The key reached a limit. Wait up to a minute for the request limit, or up to an hour for the transcription limit.",
          ],
          [
            <C key="c">503</C>,
            pt ? "O Ingestify está fora do ar ou lento. Tente de novo em instantes." : "Ingestify is down or slow. Try again shortly.",
          ],
          [
            <C key="c">PROJECT_REQUIRED</C>,
            pt ? "Vincule um projeto à key ou diga um projeto existente no pedido." : "Bind a project to the key or name an existing project in the request.",
          ],
          [
            <C key="c">PROJECT_NOT_FOUND</C>,
            pt ? "O projeto pedido não existe. Crie-o antes: esta key não cria projetos." : "The project does not exist. Create it first: this key does not create projects.",
          ],
          [
            <C key="c">INVALID_MEDIA_URL</C>,
            pt ? "Use um endereço http ou https completo, sem usuário e senha, com até 2048 caracteres." : "Use a full http or https URL, without a user name and password, up to 2048 characters.",
          ],
          [
            <span key="c" className="space-y-1">
              <C>INVALID_TRANSCRIPTION_OPTIONS</C> <C>DIARIZATION_NOT_READY</C>
            </span>,
            pt
              ? "Se o pedido separa falantes, esta instalação não tem o recurso ligado ou pronto. Peça de novo com diarize=false."
              : "If the request separates speakers, this installation does not have it enabled or ready. Ask again with diarize=false.",
          ],
          [
            <C key="c">AUDIO_LANGUAGE_INVALID</C>,
            pt
              ? "O idioma pedido não é aceito. Use o código sem a região, como pt, ou deixe language vazio."
              : "The requested language is not accepted. Use the code without the region, such as pt, or leave language out.",
          ],
          [
            <C key="c">JOB_NOT_FOUND</C>,
            pt
              ? "O job_id está errado, foi apagado ou não é de uma transcrição desta conta."
              : "The job_id is wrong, was deleted or is not a transcription of this account.",
          ],
          [
            <C key="c">QUEUE_UNAVAILABLE</C>,
            pt
              ? "A fila não aceitou o pedido. Peça a transcrição de novo mais tarde."
              : "The queue did not accept the request. Ask for the transcription again later.",
          ],
          [
            pt ? "O job falhou" : "The job failed",
            pt
              ? "Leia o erro em get_transcription_status. Os motivos comuns são endereço que não abre ou não é público, arquivo grande ou longo demais, conteúdo que não é áudio nem vídeo e espera de mais de 2 horas na fila. Neste último caso, peça de novo mais tarde."
              : "Read the error in get_transcription_status. Common reasons are a URL that does not open or is not public, a file that is too large or too long, content that is neither audio nor video, and a wait of more than 2 hours in the queue. In this last case, ask again later.",
          ],
        ]}
      />
      <P small>
        {pt ? "Para integrar sem um cliente MCP, use a " : "To integrate without an MCP client, use the "}
        <A href={docsHref("transcription", lang)}>{pt ? "API de transcrição" : "transcription API"}</A>.
      </P>
    </Section>
  );
}
