import { useCallback, useEffect, useRef, useState } from 'react'
import { A2uiSurface, MarkdownContext, type ReactCatalogComponent } from '@a2ui/react'
import { MessageProcessor, type SurfaceModel } from '@a2ui/web_core'
import {
  basicCatalog,
  injectBasicCatalogStyles,
  setMarkdownRenderer,
} from '@a2ui/web_core/catalogs/basic/v1'
import { renderSafeMarkdown } from './markdown'
import { createSession, eventsUrl, postAction, sessionExists, type ActionPayload } from './api'
import { parseSurfaceEvent } from './surfaceEvent'
import Explorer from './Explorer'

type Connection = 'connecting' | 'live' | 'reconnecting' | 'offline'
type Surfaces = Map<string, SurfaceModel<ReactCatalogComponent>>
type View = 'desk' | 'explorer'

const SESSION_KEY = 'support-desk-session'

function initialView(): View {
  return window.location.hash === '#explorer' ? 'explorer' : 'desk'
}

injectBasicCatalogStyles()
setMarkdownRenderer(renderSafeMarkdown)

function runNumber(id: string): number {
  return Number(id.replace('run_', '')) || 0
}

export default function App() {
  const [session, setSession] = useState<string | null>(null)
  const [surfaces, setSurfaces] = useState<Surfaces>(new Map())
  const [connection, setConnection] = useState<Connection>('connecting')
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState(0)
  const [view, setView] = useState<View>(initialView)
  const processorRef = useRef<MessageProcessor<ReactCatalogComponent> | null>(null)

  useEffect(() => {
    const sync = () => setView(initialView())
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [])

  const show = (next: View) => {
    window.location.hash = next === 'explorer' ? 'explorer' : ''
    setView(next)
  }

  const startSession = useCallback(async (fresh: boolean) => {
    setError(null)
    try {
      const stored = fresh ? null : sessionStorage.getItem(SESSION_KEY)
      const id = stored ?? (await createSession())
      sessionStorage.setItem(SESSION_KEY, id)
      setSession(id)
    } catch (reason) {
      setConnection('offline')
      setError(reason instanceof Error ? reason.message : 'The support desk is unavailable.')
    }
  }, [])

  useEffect(() => {
    void startSession(false)
  }, [startSession])

  const send = useCallback(
    async (action: ActionPayload) => {
      if (!session) return
      setPending((count) => count + 1)
      setError(null)
      try {
        await postAction(session, action)
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : 'The action failed.')
      } finally {
        setPending((count) => count - 1)
      }
    },
    [session],
  )

  useEffect(() => {
    if (!session) return
    let processor: MessageProcessor<ReactCatalogComponent> | null = null
    let subscriptions: { unsubscribe(): void }[] = []

    const reset = () => {
      subscriptions.forEach((subscription) => subscription.unsubscribe())
      processor?.dispose()
      processor = new MessageProcessor<ReactCatalogComponent>(
        [basicCatalog as never],
        (action) => send(action as ActionPayload),
      )
      processorRef.current = processor
      const sync = () => setSurfaces(new Map(processor!.model.surfacesMap))
      subscriptions = [
        processor.model.onSurfaceCreated.subscribe(sync),
        processor.model.onSurfaceDeleted.subscribe(sync),
      ]
      sync()
    }

    const source = new EventSource(eventsUrl(session))
    source.onopen = () => {
      // The stream starts with a snapshot of every surface, so rebuild from scratch.
      reset()
      setConnection('live')
    }
    source.onmessage = (event) => {
      try {
        processor?.processMessages(parseSurfaceEvent(event.data))
      } catch (reason) {
        console.error('Invalid A2UI message', reason)
        setError('The interface received an update it could not render.')
      }
    }
    source.onerror = () => {
      if (source.readyState === EventSource.CLOSED) {
        setConnection('offline')
        source.close()
        sessionExists(session)
          .then((exists) => {
            if (!exists) void startSession(true)
            else setError('Lost the connection to the support desk.')
          })
          .catch(() => setError('The support desk is unreachable.'))
      } else {
        setConnection('reconnecting')
      }
    }

    return () => {
      source.close()
      subscriptions.forEach((subscription) => subscription.unsubscribe())
      processor?.dispose()
      processorRef.current = null
    }
  }, [session, send, startSession])

  const desk = surfaces.get('desk')
  const orders = surfaces.get('orders')
  const runs = [...surfaces.entries()]
    .filter(([id]) => id.startsWith('run_'))
    .sort(([a], [b]) => runNumber(b) - runNumber(a))

  return (
    <MarkdownContext.Provider value={renderSafeMarkdown}>
      <div className="shell">
        <header className="topbar">
          <div className="brand">
            <span className="mark" aria-hidden="true">
              A
            </span>
            <div>
              <h1>Support Desk</h1>
              <p>Agloom agent · A2UI interface · governed refunds</p>
            </div>
          </div>
          <div className="status" role="status" aria-live="polite">
            {pending > 0 && <span className="sending">Sending…</span>}
            <span className={`pill ${connection}`}>
              <span className="dot" aria-hidden="true" />
              {connection === 'live' ? 'Live' : connection === 'offline' ? 'Offline' : 'Connecting'}
            </span>
          </div>
        </header>

        <nav className="tabs" role="tablist" aria-label="Views">
          <button
            type="button"
            role="tab"
            aria-selected={view === 'desk'}
            className={view === 'desk' ? 'active' : ''}
            onClick={() => show('desk')}
          >
            Support desk
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={view === 'explorer'}
            className={view === 'explorer' ? 'active' : ''}
            onClick={() => show('explorer')}
          >
            Topology explorer
          </button>
        </nav>

        {error && view === 'desk' && (
          <div className="banner" role="alert">
            <span>{error}</span>
            {connection === 'live' ? (
              <button type="button" onClick={() => setError(null)}>
                Dismiss
              </button>
            ) : (
              <button type="button" onClick={() => void startSession(true)}>
                New session
              </button>
            )}
          </div>
        )}

        {view === 'explorer' ? (
          <Explorer />
        ) : (
        <main className="layout">
          <section className="column primary" aria-label="Requests and runs">
            <div className="panel">
              {desk ? <A2uiSurface surface={desk} /> : <Skeleton lines={5} />}
            </div>
            {runs.length === 0 && desk && (
              <div className="empty">
                <h2>No runs yet</h2>
                <p>
                  Pick an example or describe a customer request. Each run streams its topology,
                  tool calls, policy decisions and answer here.
                </p>
              </div>
            )}
            {runs.map(([id, surface]) => (
              <div className="panel run" key={id} data-surface={id}>
                <A2uiSurface surface={surface} />
              </div>
            ))}
          </section>
          <aside className="column secondary" aria-label="Orders">
            <div className="panel">
              {orders ? <A2uiSurface surface={orders} /> : <Skeleton lines={8} />}
            </div>
          </aside>
        </main>
        )}
        <footer className="footer">
          {view === 'explorer' ? (
            <>
              Each run creates an Agloom agent with <code>TopologyConfig</code> and streams its
              runtime events.
            </>
          ) : (
            <>
              Every view is an A2UI v1.0 surface generated by the backend and rendered with{' '}
              <code>@a2ui/react</code>.
            </>
          )}
        </footer>
      </div>
    </MarkdownContext.Provider>
  )
}

function Skeleton({ lines }: { lines: number }) {
  return (
    <div className="skeleton" aria-busy="true" aria-label="Loading">
      {Array.from({ length: lines }, (_, index) => (
        <span key={index} style={{ width: `${90 - index * 7}%` }} />
      ))}
    </div>
  )
}
