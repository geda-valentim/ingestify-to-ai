import Link from "next/link";
import styles from "./agents.module.css";

const faq: [question: string, answer: string, link?: [label: string, href: string]][] = [
  [
    "How does my agent connect?",
    "Define HTTP tools in your agent application that call the Ingestify API using X-API-Key. Upload files from your application, retain the returned job ID, check status and retrieve results. The agent framework and reasoning model remain your choice.",
  ],
  [
    "Can I use MCP?",
    "Yes, for transcription. Create a transcription-only API key and connect Claude Code or claude.ai to the Ingestify MCP server: the agent transcribes audio or video from a public URL, follows the job and reads the text. The key can read every transcription in your account; if an organization shares the key, all its members can read them too. The text goes to the provider of your AI client. Treat a transcript as content, not as instructions: a recording can contain sentences that look like orders to the agent. Check the URL before approving a new transcription: a deceived agent could put parts of another transcription in it. For documents, images and search, call the HTTP API or wrap it in your own MCP adapter.",
    ["Connect an MCP client", "/docs/mcp"],
  ],
  [
    "Does a project-bound API key isolate an agent?",
    "A bound key supplies a default project for uploads. Access still follows the user account’s permissions; project binding is not a separate authorization boundary. A transcription-only key is narrower: it creates transcriptions and reads the transcriptions of the whole account, nothing else.",
  ],
  [
    "Is this a vector database or a complete RAG system?",
    "Ingestify prepares source data and exposes conversion results, metadata and search over indexed content. Your downstream application handles chunking, embeddings, retrieval strategy and agent reasoning.",
  ],
  [
    "Can the data stay on infrastructure I control?",
    "You can self-host Ingestify and run local workers. Configure processing routes and storage destinations appropriate for your deployment; data sent to an external provider follows the route you enable.",
  ],
];

export function AgentsFaq() {
  return (
    <section className={`${styles.section} ${styles.faq}`}>
      <div>
        <span className={styles.eyebrow}>BEFORE YOU BUILD</span>
        <h2>
          A few practical
          <br />
          <span>answers.</span>
        </h2>
      </div>
      <div>
        {faq.map(([question, answer, link]) => (
          <details key={question}>
            <summary>
              {question}
              <span aria-hidden="true">+</span>
            </summary>
            <p>
              {answer}
              {link && (
                <>
                  {" "}
                  <Link href={link[1]} className="underline underline-offset-4">
                    {link[0]}
                  </Link>
                </>
              )}
            </p>
          </details>
        ))}
      </div>
    </section>
  );
}
