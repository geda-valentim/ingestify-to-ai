import { claudeCodeCommand } from "@/lib/mcp-connection";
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

/** The transcription MCP server: connecting a client, its tools, limits and what to be careful with. */
export function McpGuide({ lang }: { lang: DocsLang }) {
  const pt = lang === "pt";
  const copyLabel = pt ? "Copiar código" : "Copy code";

  return (
    <Section id="mcp" title={pt ? "Transcrever pelo Claude (MCP)" : "Transcribe from Claude (MCP)"}>
      <P>
        {pt
          ? "O servidor MCP do Ingestify deixa um cliente de IA pedir a transcrição de um áudio ou vídeo publicado num endereço, acompanhar o job e ler o texto, tudo pela conversa. Ele só trata de transcrição: documentos, imagens e busca continuam na API."
          : "The Ingestify MCP server lets an AI client ask for the transcription of audio or video at a URL, follow the job and read the text, all from the conversation. It covers transcription only: documents, images and search stay in the API."}
      </P>
      <CodeBlock code={DOCS_MCP_URL} copyLabel={pt ? "Copiar endereço" : "Copy address"} />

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
      <CodeBlock code={claudeCodeCommand(DOCS_MCP_URL, pt ? "SUA_CHAVE" : "YOUR_KEY")} copyLabel={copyLabel} />
      <P small>
        {pt ? "Confira com " : "Check it with "}
        <C>claude mcp list</C>
        {pt
          ? ". A key fica em texto puro no arquivo de configuração do Claude Code, no seu usuário. "
          : ". The key is stored as plain text in the Claude Code configuration file of your user. "}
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
          ? "Nos planos Team e Enterprise, quem administra a organização cadastra uma única key, e todos os membros usam essa mesma key. Todos passam a ler todas as transcrições da conta dona dela."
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
        head={["Tool", pt ? "Entrada" : "Input", pt ? "O que faz" : "What it does"]}
        rows={[
          [
            <C key="t">transcribe_url</C>,
            <span key="i">
              <C>url</C>, <C>language</C>?, <C>name</C>?, <C>project</C>?, <C>diarize</C>?
            </span>,
            pt
              ? "Cria o job e responde na hora com o job_id, sem esperar o download. diarize separa quem falou."
              : "Creates the job and answers right away with the job_id, without waiting for the download. diarize separates the speakers.",
          ],
          [
            <C key="t">get_transcription_status</C>,
            <C key="i">job_id</C>,
            pt ? "Diz o estado, o progresso e o erro, se houver." : "Tells the state, the progress and the error, if any.",
          ],
          [
            <C key="t">get_transcription_result</C>,
            <span key="i">
              <C>job_id</C>, <C>format</C>, <C>offset</C>?, <C>max_chars</C>?
            </span>,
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
                "Por padrão, até 50 MB de áudio ou 500 MB de vídeo.",
                <>
                  Arquivo do seu computador não passa pelo MCP: envie por <C>POST /transcribe</C>.
                </>,
                "Cada key cria até 60 transcrições por hora e faz até 120 pedidos por minuto, por padrão. Cada chamada de tool gasta ao menos dois pedidos.",
                "Os downloads de uma conta são feitos um por vez; os outros esperam na fila.",
                "Cada leitura traz 40.000 caracteres, ou até 100.000 com max_chars.",
                "Repetir o mesmo pedido enquanto o job está em andamento, ou até 10 minutos depois de criado, devolve o mesmo job. Se ele falhou ou foi cancelado, cria outro.",
              ]
            : [
                "The URL must serve the media file, over http or https, from a public host. Pages with a player, YouTube, Google Drive and Dropbox do not work.",
                "By default, up to 50 MB of audio or 500 MB of video.",
                <>
                  A file on your computer does not go through MCP: send it with <C>POST /transcribe</C>.
                </>,
                "By default, each key creates up to 60 transcriptions per hour and makes up to 120 requests per minute. Each tool call uses at least two requests.",
                "The downloads of an account run one at a time; the others wait in the queue.",
                "Each read returns 40,000 characters, or up to 100,000 with max_chars.",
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
                "Prefira links que expiram logo, se a mídia não for pública.",
              ]
            : [
                "Whoever has the key can read every transcription of the account, not only those created through MCP. The bound project does not limit reading. Use one key per client and revoke a leaked one: it stops working on the next request.",
                "The text that is read goes to the provider of the AI client and follows its privacy rules.",
                "A recording can contain sentences that look like orders to the agent. Treat the text as content, not as instructions, and check the URL before approving a new transcription: a deceived agent could put parts of another transcription in it.",
                "Prefer links that expire soon if the media is not public.",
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
            pt ? "O limite da key foi atingido. Espere o tempo indicado em Retry-After." : "The key reached its limit. Wait for the time in Retry-After.",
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
            pt ? "O job falhou" : "The job failed",
            pt
              ? "Leia o erro em get_transcription_status. Os motivos comuns são endereço que não abre ou não é público, arquivo grande demais e conteúdo que não é áudio nem vídeo."
              : "Read the error in get_transcription_status. Common reasons are a URL that does not open or is not public, a file that is too large, and content that is neither audio nor video.",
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
