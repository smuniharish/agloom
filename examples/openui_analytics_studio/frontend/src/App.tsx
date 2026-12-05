import { useCallback, useEffect, useRef, useState } from 'react'
import { BuiltinActionType, Renderer, type ActionEvent, type OpenUIError } from '@openuidev/react-lang'
import { openuiChatLibrary, safeOpenUrl, ThemeProvider } from '@openuidev/react-ui'
import { createThread, loadThread, sendTurn, type Message, type StudioEvent } from './studio'

const THREAD_KEY = 'analytics-studio-thread'
const STARTERS = [
  'Give me the 2025 sales overview.',
  'Show EMEA revenue by product.',
  'Plot monthly revenue for Cirrus.',
  'Who are our top customers in North America?',
]

type Tool = { id: string; name: string; done: boolean }
type Run = { topology: string | null; tools: Tool[]; draft: string; error: string | null }

const idleRun: Run = { topology: null, tools: [], draft: '', error: null }

function AssistantReply({
  program,
  streaming,
  onAction,
}: {
  program: string
  streaming: boolean
  onAction: (event: ActionEvent) => void
}) {
  const [errors, setErrors] = useState<OpenUIError[]>([])
  const [empty, setEmpty] = useState(false)
  return (
    <div className="reply">
      {empty && !streaming ? (
        <pre className="raw" aria-label="Unrendered reply">{program}</pre>
      ) : (
        <Renderer
          response={program}
          library={openuiChatLibrary}
          isStreaming={streaming}
          onAction={onAction}
          onError={setErrors}
          onParseResult={(result) => setEmpty(!result?.root)}
        />
      )}
      {!streaming && errors.length > 0 && (
        <p className="warnings" title={errors.map((e) => e.message).join('\n')}>
          {errors.length} part{errors.length === 1 ? '' : 's'} of this reply could not be rendered
        </p>
      )}
    </div>
  )
}

export default function App() {
  const [threadId, setThreadId] = useState<string | null>(null)
  const [messages, setMessages] = useState<Message[]>([])
  const [run, setRun] = useState<Run>(idleRun)
  const [busy, setBusy] = useState(false)
  const [input, setInput] = useState('')
  const [fatal, setFatal] = useState<string | null>(null)
  const abort = useRef<AbortController | null>(null)
  const lastQuestion = useRef<HTMLParagraphElement>(null)

  const startThread = useCallback(async () => {
    const id = await createThread()
    sessionStorage.setItem(THREAD_KEY, id)
    setThreadId(id)
    setMessages([])
    setRun(idleRun)
  }, [])

  useEffect(() => {
    const saved = sessionStorage.getItem(THREAD_KEY)
    ;(async () => {
      const history = saved ? await loadThread(saved) : null
      if (saved && history) {
        setThreadId(saved)
        setMessages(history)
      } else {
        await startThread()
      }
    })().catch((error: Error) => setFatal(error.message))
    return () => abort.current?.abort()
  }, [startThread])

  // Keep the latest question at the top so a long reply reads from its headline.
  useEffect(() => {
    lastQuestion.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [messages.length])

  const send = useCallback(
    async (content: string, context?: unknown) => {
      const text = content.trim()
      if (!threadId || busy || !text) return
      setBusy(true)
      setInput('')
      setMessages((current) => [...current, { role: 'user', content: text }])
      setRun({ ...idleRun })
      const controller = new AbortController()
      abort.current = controller
      let lastMessage = ''
      const onEvent = (event: StudioEvent) => {
        switch (event.type) {
          case 'topology':
            setRun((r) => ({ ...r, topology: event.topology }))
            break
          case 'tool_started':
            setRun((r) => ({ ...r, tools: [...r.tools, { id: event.id, name: event.name, done: false }] }))
            break
          case 'tool_finished':
            setRun((r) => ({ ...r, tools: r.tools.map((t) => (t.id === event.id ? { ...t, done: true } : t)) }))
            break
          case 'delta': {
            // Only the newest model message is the answer; earlier ones led to tool calls.
            const fresh = event.messageId !== lastMessage
            lastMessage = event.messageId
            setRun((r) => ({ ...r, draft: fresh ? event.text : r.draft + event.text }))
            break
          }
          case 'run_finished':
            setMessages((current) => [...current, { role: 'assistant', content: event.answer }])
            setRun((r) => ({ ...r, topology: event.topology ?? r.topology, draft: '' }))
            break
          case 'run_error':
            setRun((r) => ({ ...r, draft: '', error: event.message }))
            break
        }
      }
      try {
        await sendTurn(threadId, text, context, onEvent, controller.signal)
      } catch (error) {
        if (!controller.signal.aborted) {
          setRun((r) => ({ ...r, draft: '', error: (error as Error).message }))
        }
      } finally {
        setBusy(false)
      }
    },
    [threadId, busy],
  )

  const onAction = useCallback(
    (event: ActionEvent) => {
      if (event.type === BuiltinActionType.OpenUrl) {
        const url = String(event.params.url ?? '')
        if (/^https?:\/\//i.test(url)) safeOpenUrl(url)
        return
      }
      if (event.type === BuiltinActionType.ContinueConversation) {
        const context = event.params.context ?? event.formState
        void send(event.humanFriendlyMessage, context)
      }
    },
    [send],
  )

  const active = run.tools.length > 0 || run.topology !== null
  const lastUser = messages.map((m) => m.role).lastIndexOf('user')
  return (
    <ThemeProvider>
      <div className="shell">
        <header>
          <div>
            <h1>Analytics Studio</h1>
            <p>An Agloom agent queries the sales data with tools, then answers in OpenUI Lang.</p>
          </div>
          <button className="ghost" onClick={() => void startThread()} disabled={busy}>
            New conversation
          </button>
        </header>

        <main>
          <section className="conversation" aria-live="polite">
            {fatal && <p className="error">{fatal}</p>}
            {messages.length === 0 && !busy && (
              <div className="starters">
                <h2>Ask about 2025 sales</h2>
                <div>
                  {STARTERS.map((starter) => (
                    <button key={starter} className="starter" onClick={() => void send(starter)} disabled={!threadId}>
                      {starter}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {messages.map((message, index) =>
              message.role === 'user' ? (
                <p
                  key={index}
                  className="user"
                  ref={index === lastUser ? lastQuestion : undefined}
                >
                  {message.content}
                </p>
              ) : (
                <AssistantReply
                  key={index}
                  program={message.content}
                  streaming={false}
                  onAction={busy || index !== messages.length - 1 ? () => {} : onAction}
                />
              ),
            )}
            {busy && run.draft && <AssistantReply program={run.draft} streaming onAction={() => {}} />}
            {busy && !run.draft && <p className="thinking">{'Analysing\u2026'}</p>}
            {run.error && <p className="error" role="alert">{run.error}</p>}
          </section>

          <aside aria-label="Agent run">
            <h2>Agent run</h2>
            {!active && <p className="muted">Tool calls and the selected topology appear here.</p>}
            {run.topology && (
              <p>
                Topology <span className="pill">{run.topology}</span>
              </p>
            )}
            <ol className="tools">
              {run.tools.map((tool) => (
                <li key={tool.id} className={tool.done ? 'done' : 'running'}>
                  <code>{tool.name}</code>
                  <span>{tool.done ? 'done' : 'running'}</span>
                </li>
              ))}
            </ol>
          </aside>
        </main>

        <form
          className="composer"
          onSubmit={(event) => {
            event.preventDefault()
            void send(input)
          }}
        >
          <input
            aria-label="Ask a question"
            placeholder="Ask about revenue, products, regions, or customers"
            value={input}
            maxLength={2000}
            onChange={(event) => setInput(event.target.value)}
            disabled={!threadId || busy}
          />
          <button type="submit" disabled={!threadId || busy || !input.trim()}>
            Ask
          </button>
        </form>
      </div>
    </ThemeProvider>
  )
}
