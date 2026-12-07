import { useCallback, useEffect, useRef, useState } from 'react'
import { BuiltinActionType, Renderer, type ActionEvent, type OpenUIError } from '@openuidev/react-lang'
import { openuiChatLibrary, safeOpenUrl, ThemeProvider } from '@openuidev/react-ui'
import type { HttpAgent } from '@ag-ui/client'
import { createAgent, createThread, loadThread, subscriber, type Message } from './agui'

const THREAD_KEY = 'analytics-desk-thread'
const STARTERS = [
  'Give me the 2025 sales overview.',
  'Show EMEA revenue by product.',
  'Plot monthly revenue for Cirrus.',
  'Who are our top customers in North America?',
]

type Tool = { id: string; name: string; done: boolean }
type Run = {
  topology: string | null
  tools: Tool[]
  draft: string
  error: string | null
  events: Record<string, number>
}

const idleRun: Run = { topology: null, tools: [], draft: '', error: null, events: {} }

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
  const agent = useRef<HttpAgent | null>(null)
  const lastQuestion = useRef<HTMLParagraphElement>(null)

  const startThread = useCallback(async () => {
    const id = await createThread()
    sessionStorage.setItem(THREAD_KEY, id)
    agent.current?.abortRun()
    agent.current = createAgent(id)
    setThreadId(id)
    setMessages([])
    setRun(idleRun)
  }, [])

  useEffect(() => {
    const saved = sessionStorage.getItem(THREAD_KEY)
    ;(async () => {
      const history = saved ? await loadThread(saved) : null
      if (saved && history) {
        agent.current = createAgent(saved)
        setThreadId(saved)
        setMessages(history)
      } else {
        await startThread()
      }
    })().catch((error: Error) => setFatal(error.message))
    return () => agent.current?.abortRun()
  }, [startThread])

  // Keep the latest question at the top so a long reply reads from its headline.
  useEffect(() => {
    lastQuestion.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }, [messages.length])

  const send = useCallback(
    async (content: string, context?: unknown) => {
      const text = content.trim()
      const target = agent.current
      if (!threadId || !target || busy || !text) return
      setBusy(true)
      setInput('')
      setMessages((current) => [...current, { role: 'user', content: text }])
      setRun({ ...idleRun })
      // The desk keeps history server-side and reads only the newest user
      // message, so send just that instead of the accumulated conversation.
      target.setMessages([{ id: crypto.randomUUID(), role: 'user', content: text }])
      const handlers = subscriber({
        event: (type) =>
          setRun((r) => ({ ...r, events: { ...r.events, [type]: (r.events[type] ?? 0) + 1 } })),
        topology: (topology) => setRun((r) => ({ ...r, topology })),
        toolStarted: (id, name) =>
          setRun((r) => ({ ...r, tools: [...r.tools, { id, name, done: false }] })),
        toolFinished: (id) =>
          setRun((r) => ({ ...r, tools: r.tools.map((t) => (t.id === id ? { ...t, done: true } : t)) })),
        // Each new text message replaces the draft; only the last one is the answer.
        draft: (draft) => setRun((r) => ({ ...r, draft })),
        answer: (program) => {
          setMessages((current) => [...current, { role: 'assistant', content: program }])
          setRun((r) => ({ ...r, draft: '' }))
        },
        error: (message) => setRun((r) => ({ ...r, draft: '', error: message })),
      })
      try {
        await target.runAgent({ forwardedProps: context ? { context } : {} }, handlers)
      } catch (error) {
        const message = (error as Error).message
        if (!/abort/i.test(message)) setRun((r) => ({ ...r, draft: '', error: message }))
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
            <h1>Analytics Desk</h1>
            <p>An Agloom agent streams over AG-UI; its answers are OpenUI Lang rendered as UI.</p>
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
            {Object.keys(run.events).length > 0 && (
              <>
                <h2 className="events-title">AG-UI events</h2>
                <ul className="events">
                  {Object.entries(run.events).map(([type, count]) => (
                    <li key={type}>
                      <code>{type}</code> <span>{'\u00d7'}{count}</span>
                    </li>
                  ))}
                </ul>
              </>
            )}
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
