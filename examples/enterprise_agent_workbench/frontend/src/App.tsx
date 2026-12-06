import { useEffect, useState } from 'react'
import SupportApp from './chatbot/SupportApp'
import KnowledgeApp from './knowledge/KnowledgeApp'
import RcaApp from './rca/RcaApp'

const areas = [
  { id: 'knowledge', label: 'Knowledge', title: 'Knowledge Desk', className: 'area-knowledge', Screen: KnowledgeApp },
  { id: 'support', label: 'Customer support', title: 'Customer Care · QA Assistant', className: 'area-support', Screen: SupportApp },
  { id: 'rca', label: 'Incident RCA', title: 'RCA Generator · Incident intelligence', className: 'area-rca', Screen: RcaApp },
] as const

type AreaId = (typeof areas)[number]['id']

function areaFromHash(): AreaId {
  const id = window.location.hash.slice(1)
  return areas.find((area) => area.id === id)?.id ?? 'knowledge'
}

export default function App() {
  const [active, setActive] = useState<AreaId>(areaFromHash)

  useEffect(() => {
    const onHashChange = () => setActive(areaFromHash())
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])

  useEffect(() => {
    const area = areas.find((item) => item.id === active)
    document.title = area ? `${area.title} · Enterprise Agent Workbench` : 'Enterprise Agent Workbench'
  }, [active])

  return (
    <>
      <nav className="workbench-nav" aria-label="Workbench areas">
        <span className="workbench-brand">Enterprise Agent Workbench</span>
        <div className="workbench-tabs" role="tablist">
          {areas.map((area) => (
            <a
              key={area.id}
              id={`tab-${area.id}`}
              role="tab"
              href={`#${area.id}`}
              aria-selected={active === area.id}
              aria-controls={`panel-${area.id}`}
              className={active === area.id ? 'active' : undefined}
            >
              {area.label}
            </a>
          ))}
        </div>
      </nav>
      {areas.map(({ id, className, Screen }) => (
        <section
          key={id}
          id={`panel-${id}`}
          role="tabpanel"
          aria-labelledby={`tab-${id}`}
          className={`workbench-area ${className}`}
          hidden={active !== id}
        >
          <Screen />
        </section>
      ))}
    </>
  )
}