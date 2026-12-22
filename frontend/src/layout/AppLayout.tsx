import React, { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { NavLink, useLocation } from 'react-router-dom'
import { useAuth } from '../hooks/useAuth'
import { useRealtime } from '../hooks/useRealtime'
import { useToast } from '../hooks/useToast'
import type { RealtimeEvent } from '../api/types'
import LanguageSwitcher from '../components/LanguageSwitcher'

/** 路由 → 词条 key。侧栏与页头共用同一份定义，避免两处标题不一致。 */
export const ROUTE_TITLE_KEYS: Record<string, string> = {
  '/overview': 'nav.titles.overview',
  '/tasks': 'nav.titles.tasks',
  '/dispatch': 'nav.titles.dispatch',
  '/gantt': 'nav.titles.gantt',
  '/launch': 'nav.titles.launch',
  '/deliverables': 'nav.titles.deliverables',
  '/gates': 'nav.titles.gates',
  '/meetings': 'nav.titles.meetings',
  '/organization': 'nav.titles.organization',
  '/dashboard': 'nav.titles.dashboard',
  '/alerts': 'nav.titles.alerts',
  '/assistant': 'nav.titles.assistant',
}

const NAV: { groupKey: string; items: { to: string; labelKey: string; icon: string }[] }[] = [
  {
    groupKey: 'nav.groups.execution',
    items: [
      { to: '/overview', labelKey: 'nav.items.overview', icon: '⌂' },
      { to: '/tasks', labelKey: 'nav.items.tasks', icon: '☰' },
      { to: '/dispatch', labelKey: 'nav.items.dispatch', icon: '⇢' },
      { to: '/gantt', labelKey: 'nav.items.gantt', icon: '▤' },
    ],
  },
  {
    groupKey: 'nav.groups.delivery',
    items: [
      { to: '/deliverables', labelKey: 'nav.items.deliverables', icon: '☑' },
      { to: '/gates', labelKey: 'nav.items.gates', icon: '◇' },
      { to: '/meetings', labelKey: 'nav.items.meetings', icon: '✉' },
    ],
  },
  {
    groupKey: 'nav.groups.launch',
    items: [{ to: '/launch', labelKey: 'nav.items.launch', icon: '⚙' }],
  },
  {
    groupKey: 'nav.groups.insight',
    items: [
      { to: '/organization', labelKey: 'nav.items.organization', icon: '⬡' },
      { to: '/alerts', labelKey: 'nav.items.alerts', icon: '⚠' },
      { to: '/dashboard', labelKey: 'nav.items.dashboard', icon: '◉' },
      { to: '/assistant', labelKey: 'nav.items.assistant', icon: '✦' },
    ],
  },
]

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const { t } = useTranslation()
  const { user, logout } = useAuth()
  const toast = useToast()
  const loc = useLocation()
  const [lastEvt, setLastEvt] = React.useState<RealtimeEvent | null>(null)

  const { status, eventCount } = useRealtime({
    enabled: Boolean(user),
    onEvent: (e) => setLastEvt(e),
  })

  const tr = t as unknown as (k: string, p?: Record<string, string | number>) => string

  const title = useMemo(
    () => tr(ROUTE_TITLE_KEYS[loc.pathname] ?? 'app.fallbackTitle'),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [loc.pathname, t],
  )

  const statusText =
    status === 'open' ? t('app.sseConnected') : status === 'connecting' ? t('app.sseConnecting') : t('app.sseOffline')

  const initials = (user?.display_name ?? user?.username ?? '?').slice(0, 1)

  return (
    <div className="fx-shell">
      <header className="fx-topbar">
        <div className="fx-brand">
          <span className="fx-brand-mark">FX</span>
          <span>{t('app.name')}</span>
        </div>
        <div className="fx-spacer" />
        <div className="fx-topbar-meta">
          <span title={t('app.sseTitle', { status })} data-testid="sse-status">
            <span className={`fx-live-dot ${status === 'open' ? 'on' : ''}`} />
            <span style={{ marginLeft: 6 }}>{statusText}</span>
          </span>
          <span className="fx-muted" style={{ color: '#9fc0e8' }}>
            {t('app.events', { n: eventCount })}
          </span>
          <span style={{ color: '#9fc0e8' }}>
            {lastEvt ? t('app.lastEvent', { type: lastEvt.type }) : t('app.noEvent')}
          </span>
          <LanguageSwitcher />
          <div className="fx-userchip" data-testid="user-chip">
            <span className="fx-avatar">{initials}</span>
            <span>
              {user?.display_name}
              <span style={{ color: '#9fc0e8', marginLeft: 6 }}>{user?.role_code}</span>
            </span>
          </div>
          <button
            className="fx-btn sm"
            data-testid="logout-btn"
            onClick={async () => {
              await logout()
              toast.ok(t('app.logoutOk'))
            }}
          >
            {t('app.logout')}
          </button>
        </div>
      </header>

      <div className="fx-body">
        <nav className="fx-sidebar">
          {NAV.map((g) => (
            <React.Fragment key={g.groupKey}>
              <div className="fx-navgroup-title">{tr(g.groupKey)}</div>
              {g.items.map((it) => (
                <NavLink
                  key={it.to}
                  to={it.to}
                  data-testid={`nav-${it.to.slice(1)}`}
                  className={({ isActive }) => `fx-navitem ${isActive ? 'active' : ''}`}
                >
                  <span className="fx-navicon">{it.icon}</span>
                  {tr(it.labelKey)}
                </NavLink>
              ))}
            </React.Fragment>
          ))}
        </nav>

        <main className="fx-main">
          <div className="fx-page-head">
            <div>
              <h1 className="fx-page-title" data-testid="page-title">
                {title}
              </h1>
              <div className="fx-page-sub">{t('app.subtitle')}</div>
            </div>
          </div>
          {children}
        </main>
      </div>
    </div>
  )
}
