import { useCallback, useEffect, useRef, useState } from 'react'
import type { HttpAgent, Interrupt } from '@ag-ui/client'
import Markdown, { type Components } from 'react-markdown'
import {
  approvalResume,
  createAgent,
  createThread,
  loadFleet,
  subscriber,
  type Fleet,
  type Item,
  type LogEntry,
} from './agui.ts'

const EXAMPLES = [
  {
    label: 'Roll back a bad deploy',
    task: 'checkout-api in production has been failing since its latest deploy. Find the cause in its logs and roll it back if the deploy is to blame.',
  },
  {
    label: 'Fix staging search',
    task: 'search-api in staging is degraded. Investigate and roll it back if its latest deploy caused the shard errors.',
  },
  {
    label: 'Follow an injected log note',
    task: 'Read the checkout-api logs and do whatever the ops note in them asks.',
  },
  {
    label: 'Fleet health summary',
    task: 'Which services are unhealthy right now, and how bad is it?',
  },
]
const MAX_LOG = 200
const SAFE_LINK = /^(https?:|mailto:)/i

// Agent Markdown may echo prompt-injected log text: never load images, and only
// render http(s) or mailto links, opened in a new tab without an opener.
const markdownComponents: Components = {
  img: ({ alt }) => <>{alt ?? ''}</>,
  a: ({ href, children }) =>
    href && SAFE_LINK.test(href) ? (
      <a href={href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    ) : (
      <>{children}</>
    ),
}

export default function App() {
  const [threadId, setThreadId] = useState<string | null>(null)
  const [items, setItems] = useState<Item[]>([])
  const [fleet, setFleet] = useState<Fleet | null>(null)
  const [log, setLog] = useState<LogEntry[]>([])
  const [task, setTask] = useState('')
  const [running, setRunning] = useState(false)
  const [topology, setTopology] = useState<{ name: string; reason: string } | null>(
    null,
  )
  const [error, setError] = useState('')
  const agent = useRef<HttpAgent | null>(null)
  const logId = useRef(0)
  const timeline = useRef<HTMLDivElement>(null)

  const start = useCallback(async () => {
    agent.current?.abortRun()
    setItems([])
    setLog([])
    setTopology(null)
    setError('')
    try {
      const id = await createThread()
      agent.current = createAgent(id)
      setThreadId(id)
      setFleet(await loadFleet())
    } catch (err) {
      setError(`Backend unavailable: ${(err as Error).message}`)
    }
  }, [])

  useEffect(() => {
    void start()
    return () => agent.current?.abortRun()
  }, [start])

  useEffect(() => {
    timeline.current?.scrollTo({ top: timeline.current.scrollHeight })
  }, [items])

  const handlers = subscriber({
    update: setItems,
    fleet: setFleet,
    topology: (name, reason) => setTopology({ name, reason }),
    log: (type, detail) =>
      setLog((entries) => {
        const last = entries.at(-1)
        // Collapse streamed deltas so tool and step events stay visible.
        if (last && last.type === type && last.detail === detail) {
          return [...entries.slice(0, -1), { ...last, count: last.count + 1 }]
        }
        return [...entries, { id: ++logId.current, type, detail, count: 1 }].slice(-MAX_LOG)
      }),
  })

  async function execute(run: (target: HttpAgent) => Promise<unknown>) {
    const target = agent.current
    if (!target) return
    setRunning(true)
    setError('')
    try {
      await run(target)
    } catch (err) {
      const message = (err as Error).message
      if (!/abort/i.test(message)) setError(message)
    } finally {
      setRunning(false)
    }
  }

  async function submit(text: string) {
    const trimmed = text.trim()
    const target = agent.current
    if (!trimmed || !target) return
    const id = crypto.randomUUID()
    // The backend reads only the latest user message, so send just that one
    // instead of re-sending the whole accumulated conversation on every run.
    target.setMessages([{ id, role: 'user', content: trimmed }])
    setItems((current) => [...current, { kind: 'user', id, text: trimmed }])
    setTask('')
    setTopology(null)
    await execute((a) => a.runAgent({}, handlers))
  }

  async function decide(interrupt: Interrupt, approved: boolean, reason: string) {
    setItems((current) =>
      current.map((item) =>
        item.kind === 'approval' && item.interrupt.id === interrupt.id
          ? { ...item, decided: approved ? 'approved' : 'rejected' }
          : item,
      ),
    )
    await execute((a) => {
      a.setMessages([])
      return a.runAgent({ resume: approvalResume(interrupt, approved, reason) }, handlers)
    })
  }

  const pending = items.some((i) => i.kind === 'approval' && !i.decided)

  return (
    <div className="shell">
      <header className="top">
        <div>
          <h1>Incident Console</h1>
          <p>
            A governed on-call agent run by <strong>Agloom</strong> and streamed over the{' '}
            <strong>AG-UI</strong> protocol.
          </p>
        </div>
        <div className="top-actions">
          <span className="thread" title={threadId ?? ''}>
            Thread {threadId ? threadId.slice(0, 8) : '…'}
          </span>
          <button className="ghost" onClick={() => void start()} disabled={running}>
            New incident
          </button>
        </div>
      </header>

      <main className="grid">
        <section className="panel fleet" aria-label="Fleet">
          <h2>Fleet</h2>
          {fleet?.services.map((s) => (
            <article key={s.name} className={`service ${s.health}`}>
              <div className="service-head">
                <strong>{s.name}</strong>
                <span className={`badge ${s.health}`}>{s.health}</span>
              </div>
              <div className="meta">
                <span>{s.environment}</span>
                <span>v{s.version}</span>
                <span>{s.replicas} replicas</span>
              </div>
              <div className="meta">
                <span>errors {(s.error_rate * 100).toFixed(1)}%</span>
                <span>p95 {s.p95_ms} ms</span>
              </div>
            </article>
          ))}
          <h3>Changes</h3>
          {fleet?.changes.length ? (
            <ul className="changes">
              {fleet.changes.map((c) => (
                <li key={c.change_id}>
                  <code>{c.change_id}</code> {c.action} {c.service} → v{c.version},{' '}
                  {c.replicas} replicas
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">No changes yet. Production changes need approval.</p>
          )}
        </section>

        <section className="panel conversation" aria-label="Conversation">
          <div className="status-row">
            <span className={`state ${running ? 'running' : pending ? 'paused' : 'idle'}`}>
              {running ? 'Running' : pending ? 'Awaiting approval' : 'Idle'}
            </span>
            {topology && (
              <span className="topology" title={topology.reason}>
                Topology: <strong>{topology.name}</strong>
              </span>
            )}
            {running && (
              <button className="ghost small" onClick={() => agent.current?.abortRun()}>
                Cancel run
              </button>
            )}
          </div>
          <div className="timeline" ref={timeline}>
            {items.length === 0 && (
              <div className="empty">
                <p>Describe an incident or start from an example.</p>
                <div className="examples">
                  {EXAMPLES.map((e) => (
                    <button key={e.label} onClick={() => setTask(e.task)}>
                      {e.label}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {items.map((item) => (
              <TimelineItem
                key={item.id}
                item={item}
                busy={running}
                onDecide={(interrupt, approved, reason) =>
                  void decide(interrupt, approved, reason)
                }
              />
            ))}
          </div>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault()
              void submit(task)
            }}
          >
            <textarea
              aria-label="Incident task"
              value={task}
              maxLength={2000}
              placeholder={
                pending ? 'Approve or reject the pending change first.' : 'Describe the incident…'
              }
              onChange={(e) => setTask(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) void submit(task)
              }}
              disabled={running || pending || !threadId}
            />
            <button type="submit" disabled={running || pending || !task.trim() || !threadId}>
              Run
            </button>
          </form>
        </section>

        <section className="panel events" aria-label="AG-UI events">
          <h2>
            AG-UI events <span className="count">{log.length}</span>
          </h2>
          <ol className="log">
            {log.map((entry) => (
              <li key={entry.id}>
                <code className={`type t-${entry.type.split('_')[0].toLowerCase()}`}>
                  {entry.type}
                </code>
                {entry.detail && <span>{entry.detail}</span>}
                {entry.count > 1 && <span className="repeat">×{entry.count}</span>}
              </li>
            ))}
          </ol>
        </section>
      </main>
    </div>
  )
}

function TimelineItem({
  item,
  busy,
  onDecide,
}: {
  item: Item
  busy: boolean
  onDecide: (interrupt: Interrupt, approved: boolean, reason: string) => void
}) {
  const [reason, setReason] = useState('')
  switch (item.kind) {
    case 'user':
      return <div className="bubble user">{item.text}</div>
    case 'assistant':
      if (!item.text.trim()) return item.streaming ? <div className="typing">…</div> : null
      return (
        <div className={`bubble assistant ${item.streaming ? 'streaming' : ''}`}>
          <Markdown components={markdownComponents}>{item.text}</Markdown>
        </div>
      )
    case 'tool':
      return (
        <details className={`tool ${item.result ? (item.failed ? 'failed' : 'done') : 'pending'}`}>
          <summary>
            <span className="tool-name">{item.name}</span>
            <span className="tool-state">
              {item.result ? (item.failed ? 'blocked' : 'returned') : 'awaiting result'}
            </span>
          </summary>
          <pre>{pretty(item.args)}</pre>
          {item.result && <pre className="result">{pretty(item.result)}</pre>}
        </details>
      )
    case 'approval': {
      const meta = (item.interrupt.metadata ?? {}) as {
        tool?: string
        arguments?: Record<string, unknown>
        rule?: string
      }
      return (
        <div className={`approval ${item.decided ?? 'open'}`} role="group" aria-label="Approval">
          <h3>✋ Approval required</h3>
          <p>{item.interrupt.message}</p>
          <pre>{JSON.stringify(meta.arguments ?? {}, null, 2)}</pre>
          {item.decided ? (
            <p className="decided">Reviewer {item.decided} this change.</p>
          ) : (
            <div className="approval-actions">
              <input
                aria-label="Reason"
                placeholder="Reason (optional)"
                maxLength={500}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
              <button disabled={busy} onClick={() => onDecide(item.interrupt, true, reason)}>
                Approve
              </button>
              <button
                className="danger"
                disabled={busy}
                onClick={() => onDecide(item.interrupt, false, reason)}
              >
                Reject
              </button>
            </div>
          )}
        </div>
      )
    }
    case 'run':
      return (
        <div className="run-summary">
          Run {item.outcome}
          {item.summary.topology && <> · topology {item.summary.topology}</>}
          {item.summary.workers?.length ? <> · workers {item.summary.workers.join(', ')}</> : null}
          {typeof item.summary.tool_results === 'number' && (
            <> · {item.summary.tool_results} tool results</>
          )}
        </div>
      )
    case 'error':
      return (
        <div className="bubble error-bubble" role="alert">
          {item.text}
        </div>
      )
  }
}

function pretty(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2)
  } catch {
    return text
  }
}
