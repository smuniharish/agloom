import { useEffect, useMemo, useRef, useState } from 'react'
import { renderSafeMarkdown } from './markdown'
import {
  explore,
  fetchCatalogue,
  type Catalogue,
  type ExplorerRequest,
  type Outcome,
  type Progress,
  type TopologyId,
  type TopologyInfo,
} from './explorerApi'

type Mode = 'auto' | 'explicit'
type Phase = 'idle' | 'running' | 'done'
type Comparison = Outcome & { id: number; task: string }
/** A one-line plain-text preview of a Markdown answer. */
function plainText(markdown: string): string {
  return markdown
    .replace(/[*_`#>]+/g, '')
    .replace(/^\s*[-+]\s+/gm, '')
    .replace(/\s+/g, ' ')
    .trim()
}

function preview(markdown: string): string {
  const text = plainText(markdown)
  return text.length > 120 ? `${text.slice(0, 119).trimEnd()}…` : text
}

type RunStatus = 'running' | 'completed' | 'failed' | 'cancelled'

const STATUS_LABELS: Record<RunStatus, string> = {
  running: 'Running',
  completed: 'Completed',
  failed: 'Failed',
  cancelled: 'Cancelled',
}

const WORKER_TOPOLOGIES_HINT = 'Uses the three demo workers: order_analyst, policy_reviewer and writer.'

function seconds(ms: number): string {
  return `${(ms / 1000).toFixed(1)} s`
}

function Markdown({ text }: { text: string }) {
  const [html, setHtml] = useState('')
  useEffect(() => {
    let live = true
    renderSafeMarkdown(text).then((value) => live && setHtml(value))
    return () => {
      live = false
    }
  }, [text])
  // renderSafeMarkdown sanitizes with DOMPurify and drops remote content.
  return <div className="markdown" dangerouslySetInnerHTML={{ __html: html }} />
}

function Flow({ steps }: { steps: string[] }) {
  return (
    <ol className="flow" aria-label="Execution flow">
      {steps.map((step, index) => (
        <li key={`${step}-${index}`}>{step}</li>
      ))}
    </ol>
  )
}

function selectionLabel(outcome: Outcome): string {
  const selected = outcome.selected
  if (selected.mode === 'direct') return 'direct'
  return selected.topology ?? 'not selected'
}

export default function Explorer() {
  const [catalogue, setCatalogue] = useState<Catalogue | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [mode, setMode] = useState<Mode>('auto')
  const [topology, setTopology] = useState<TopologyId>('react')
  const [candidates, setCandidates] = useState<TopologyId[]>([])
  const [composition, setComposition] = useState<TopologyId[]>(['react', 'reflection'])
  const [useWorkers, setUseWorkers] = useState(true)
  const [maxReflections, setMaxReflections] = useState(1)
  const [maxHandoffs, setMaxHandoffs] = useState(4)
  const [task, setTask] = useState('')
  const [phase, setPhase] = useState<Phase>('idle')
  const [progress, setProgress] = useState<Progress[]>([])
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [cancelled, setCancelled] = useState(false)
  const [history, setHistory] = useState<Comparison[]>([])
  const abortRef = useRef<AbortController | null>(null)
  const counter = useRef(0)

  useEffect(() => {
    fetchCatalogue()
      .then((value) => {
        setCatalogue(value)
        setMode(value.default_mode)
        setComposition(value.hybrid.default)
        setTask(value.auto_example)
      })
      .catch((reason: unknown) =>
        setLoadError(reason instanceof Error ? reason.message : 'The catalogue is unavailable.'),
      )
    return () => abortRef.current?.abort()
  }, [])

  const info = useMemo(
    () => catalogue?.topologies.find((item) => item.id === topology) ?? null,
    [catalogue, topology],
  )

  const hybridPossible =
    mode === 'explicit' ? topology === 'hybrid' : candidates.length === 0 || candidates.includes('hybrid')
  const workersRelevant =
    mode === 'auto' ||
    Boolean(info?.requires_workers) ||
    (topology === 'hybrid' &&
      composition.some((id) => catalogue?.topologies.find((t) => t.id === id)?.requires_workers))

  if (loadError) {
    return (
      <div className="panel explorer-empty" role="alert">
        <h2>Topology explorer unavailable</h2>
        <p>{loadError}</p>
      </div>
    )
  }
  if (!catalogue) {
    return (
      <div className="panel" aria-busy="true">
        Loading the topology catalogue…
      </div>
    )
  }

  const pick = (item: TopologyInfo) => {
    setMode('explicit')
    setTopology(item.id)
    setTask(item.example)
  }

  const toggleCandidate = (id: TopologyId) =>
    setCandidates((current) =>
      current.includes(id) ? current.filter((value) => value !== id) : [...current, id],
    )

  const setSlot = (index: number, value: string) =>
    setComposition((current) => {
      const next = [...current]
      if (value) next[index] = value as TopologyId
      else next.splice(index, 1)
      return next.filter(Boolean)
    })

  const run = async () => {
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    const request: ExplorerRequest = {
      task,
      mode,
      use_workers: useWorkers,
      max_reflections: maxReflections,
      max_handoffs: maxHandoffs,
      ...(mode === 'explicit' ? { topology } : { candidates }),
      ...(hybridPossible ? { composition } : {}),
    }
    setPhase('running')
    setProgress([])
    setOutcome(null)
    setError(null)
    setCancelled(false)
    try {
      await explore(
        request,
        (record) => {
          if (record.type === 'progress') setProgress((items) => [...items, record])
          else {
            setOutcome(record)
            counter.current += 1
            setHistory((items) => [{ ...record, id: counter.current, task }, ...items].slice(0, 20))
          }
        },
        controller.signal,
      )
    } catch (reason) {
      if (controller.signal.aborted) {
        setCancelled(true)
        setError('The run was cancelled.')
      }
      else setError(reason instanceof Error ? reason.message : 'The run failed.')
    } finally {
      if (abortRef.current === controller) abortRef.current = null
      setPhase('done')
    }
  }

  const running = phase === 'running'
  const usesTopology = (name: TopologyId) =>
    topology === name || (topology === 'hybrid' && composition.includes(name))
  const status: RunStatus = running
    ? 'running'
    : cancelled
      ? 'cancelled'
      : (outcome?.status ?? 'failed')
  const nonHybrid = catalogue.topologies.filter((item) => item.id !== 'hybrid')

  return (
    <div className="explorer">
      <section className="panel" aria-labelledby="explorer-title">
        <div className="section-head">
          <div>
            <h2 id="explorer-title">Execution topology</h2>
            <p className="muted">
              Every option below comes from the backend catalogue, which is built from Agloom's
              public <code>TopologyName</code> enum.
            </p>
          </div>
          <div className="segmented" role="radiogroup" aria-label="Selection mode">
            <button
              type="button"
              role="radio"
              aria-checked={mode === 'auto'}
              className={mode === 'auto' ? 'active' : ''}
              onClick={() => setMode('auto')}
            >
              Automatic
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={mode === 'explicit'}
              className={mode === 'explicit' ? 'active' : ''}
              onClick={() => setMode('explicit')}
            >
              Explicit
            </button>
          </div>
        </div>

        {mode === 'auto' ? (
          <div className="auto-box">
            <p>
              Agloom analyses the task and its available tools, then chooses{' '}
              <strong>{catalogue.direct.title}</strong> or one topology.{' '}
              {catalogue.direct.summary}
            </p>
            <fieldset className="chips">
              <legend>Allow-list (optional; empty allows every topology and Direct)</legend>
              {catalogue.topologies.map((item) => (
                <label key={item.id} className={candidates.includes(item.id) ? 'chip on' : 'chip'}>
                  <input
                    type="checkbox"
                    checked={candidates.includes(item.id)}
                    onChange={() => toggleCandidate(item.id)}
                  />
                  {item.title}
                </label>
              ))}
            </fieldset>
          </div>
        ) : null}

        <div className="topology-grid" role="list" aria-label="Topologies">
          {catalogue.topologies.map((item) => {
            const selected = mode === 'explicit' && topology === item.id
            return (
              <button
                type="button"
                role="listitem"
                key={item.id}
                data-topology={item.id}
                aria-pressed={selected}
                className={selected ? 'topology selected' : 'topology'}
                onClick={() => pick(item)}
              >
                <span className="topology-title">
                  {item.title}
                  {item.requires_workers && <span className="tag">workers</span>}
                </span>
                <span className="topology-summary">{item.summary}</span>
              </button>
            )
          })}
        </div>
      </section>

      <section className="panel" aria-label="Run configuration">
        {mode === 'explicit' && info ? (
          <div className="detail">
            <h3>{info.title}</h3>
            <p>{info.summary}</p>
            <p className="muted">Best for: {info.best_for}</p>
            <Flow steps={topology === 'hybrid' ? ['Request', ...composition, 'Answer'] : info.flow} />
          </div>
        ) : (
          <div className="detail">
            <h3>Automatic selection</h3>
            <p className="muted">
              The result shows which mode and topology Agloom chose, and why.
            </p>
          </div>
        )}

        <div className="options">
          {workersRelevant && (
            <label className="switch">
              <input
                type="checkbox"
                checked={useWorkers}
                onChange={(event) => setUseWorkers(event.target.checked)}
              />
              <span>
                Configure demo workers
                <small>{WORKER_TOPOLOGIES_HINT} Without them, explicit worker topologies are rejected.</small>
              </span>
            </label>
          )}
          {hybridPossible && (
            <fieldset className="composition">
              <legend>Hybrid composition (runs in order, {catalogue.hybrid.min}–{catalogue.hybrid.max} steps)</legend>
              {Array.from({ length: catalogue.hybrid.max }, (_, index) => (
                <select
                  key={index}
                  aria-label={`Hybrid step ${index + 1}`}
                  value={composition[index] ?? ''}
                  disabled={index > composition.length}
                  onChange={(event) => setSlot(index, event.target.value)}
                >
                  <option value="">{index < catalogue.hybrid.min ? 'Choose…' : '—'}</option>
                  {nonHybrid.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.title}
                    </option>
                  ))}
                </select>
              ))}
            </fieldset>
          )}
          {(mode === 'auto' || usesTopology('reflection')) && (
            <label className="number">
              Reflection rounds
              <input
                type="number"
                min={1}
                max={3}
                value={maxReflections}
                onChange={(event) => setMaxReflections(Number(event.target.value) || 1)}
              />
            </label>
          )}
          {(mode === 'auto' || usesTopology('supervisor') || usesTopology('swarm')) && (
            <label className="number">
              Max handoffs
              <input
                type="number"
                min={1}
                max={8}
                value={maxHandoffs}
                onChange={(event) => setMaxHandoffs(Number(event.target.value) || 1)}
              />
            </label>
          )}
        </div>

        <label className="task">
          <span>Task</span>
          <textarea
            value={task}
            maxLength={2000}
            rows={3}
            onChange={(event) => setTask(event.target.value)}
            placeholder="Describe a task for the agent"
          />
        </label>
        <div className="actions">
          <button type="button" className="primary" disabled={running || !task.trim()} onClick={run}>
            {running ? 'Running…' : mode === 'auto' ? 'Run with automatic selection' : `Run with ${info?.title}`}
          </button>
          {running && (
            <button type="button" onClick={() => abortRef.current?.abort()}>
              Cancel
            </button>
          )}
          {mode === 'explicit' && info && task !== info.example && (
            <button type="button" className="link" onClick={() => setTask(info.example)}>
              Use example task
            </button>
          )}
        </div>
      </section>

      {(phase !== 'idle' || error) && (
        <section className="panel result" aria-live="polite" aria-label="Execution">
          <div className="section-head">
            <h2>Execution</h2>
            <span className={`state ${status}`}>{STATUS_LABELS[status]}</span>
          </div>
          {error && <p className="error">{error}</p>}
          {progress.length > 0 && (
            <ol className="progress">
              {progress.map((item, index) => (
                <li key={index} className={item.kind}>
                  <span>{item.label}</span>
                  <time>{seconds(item.elapsed_ms)}</time>
                </li>
              ))}
            </ol>
          )}
          {outcome && (
            <>
              <dl className="facts">
                <div>
                  <dt>Requested</dt>
                  <dd>
                    {outcome.requested.mode === 'explicit'
                      ? `explicit · ${outcome.requested.topology}`
                      : outcome.requested.candidates.length
                        ? `automatic · ${outcome.requested.candidates.join(', ')}`
                        : 'automatic · any'}
                  </dd>
                </div>
                <div>
                  <dt>Executed</dt>
                  <dd data-testid="executed-topology">{selectionLabel(outcome)}</dd>
                </div>
                <div>
                  <dt>Workers</dt>
                  <dd>{outcome.workers.length ? outcome.workers.join(', ') : '—'}</dd>
                </div>
                <div>
                  <dt>Tool calls</dt>
                  <dd>{outcome.tool_calls}</dd>
                </div>
                <div>
                  <dt>Duration</dt>
                  <dd>{seconds(outcome.duration_ms)}</dd>
                </div>
              </dl>
              {outcome.selected.reason && (
                <p className="muted reason">Selection reason: {outcome.selected.reason}</p>
              )}
              {outcome.type === 'result' ? (
                <Markdown text={outcome.answer} />
              ) : (
                <p className="error">{outcome.message}</p>
              )}
            </>
          )}
        </section>
      )}

      {history.length > 0 && (
        <section className="panel" aria-labelledby="compare-title">
          <div className="section-head">
            <h2 id="compare-title">Compare runs</h2>
            <button type="button" className="link" onClick={() => setHistory([])}>
              Clear
            </button>
          </div>
          <div className="table-wrap">
            <table className="compare">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Requested</th>
                  <th>Executed</th>
                  <th>Status</th>
                  <th>Workers</th>
                  <th>Tools</th>
                  <th>Duration</th>
                  <th>Answer</th>
                </tr>
              </thead>
              <tbody>
                {history.map((item) => (
                  <tr key={item.id}>
                    <td>{item.id}</td>
                    <td>{item.requested.mode === 'explicit' ? item.requested.topology : 'automatic'}</td>
                    <td>{selectionLabel(item)}</td>
                    <td>
                      <span className={`state ${item.status}`}>{item.status}</span>
                    </td>
                    <td>{item.workers.length}</td>
                    <td>{item.tool_calls}</td>
                    <td>{seconds(item.duration_ms)}</td>
                    <td className="excerpt" title={plainText(item.type === 'result' ? item.answer : item.message)}>
                      {preview(item.type === 'result' ? item.answer : item.message)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  )
}
