import { useCallback, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { projectApi } from '../api/endpoints'
import { useAsync } from '../hooks/useAsync'
import { useRealtime } from '../hooks/useRealtime'
import { useLabels } from '../i18n/labels'
import { Card, ErrorBox, Kpi, Loading, SeverityBadge, StatusBadge, Tag, dayDeltaText, fmtDate, freshness } from '../components/ui'
import type { RealtimeEvent } from '../api/types'

export default function DashboardView() {
  const { t } = useTranslation()
  const L = useLabels()
  const dash = useAsync(() => projectApi.dashboard(), [])
  const kpi = useAsync(() => projectApi.kpi(), [])
  const [feed, setFeed] = useState<RealtimeEvent[]>([])

  const onEvent = useCallback((e: RealtimeEvent) => {
    setFeed((prev) => [e, ...prev].slice(0, 40))
    // Any task/gate mutation changes aggregates — refresh the panels.
    if (e.type.startsWith('task.') || e.type.startsWith('gate.')) {
      dash.reload()
      kpi.reload()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const { status, eventCount } = useRealtime({ onEvent })

  if (dash.loading) return <Loading text={t('dashboard.loading')} />
  if (dash.error) return <ErrorBox message={dash.error} onRetry={dash.reload} />
  const d = dash.data!
  const ts = d.task_status
  const ls = d.launch_status
  const k = kpi.data

  return (
    <div className="fx-grid" style={{ gap: 14 }}>
      <div className="fx-kpi-row">
        <Kpi
          label={t('dashboard.kpi.realtime')}
          value={
            status === 'open'
              ? t('dashboard.kpi.connected')
              : status === 'connecting'
                ? t('dashboard.kpi.connecting')
                : t('dashboard.kpi.offline')
          }
          tone={status === 'open' ? 'green' : 'yellow'}
          foot={t('dashboard.kpi.eventsFoot', { n: eventCount })}
        />
        <Kpi label={t('dashboard.kpi.taskTotal')} value={ts.total} />
        <Kpi
          label={t('dashboard.kpi.greenRate')}
          value={`${ts.green_percent}%`}
          tone="green"
          foot={t('dashboard.kpi.greenFoot', { g: ts.绿, y: ts.黄, r: ts.红 })}
        />
        <Kpi label={t('dashboard.kpi.red')} value={ts.红} tone="red" />
        <Kpi
          label={t('dashboard.kpi.launchTotal')}
          value={ls.total}
          tone="brand"
          foot={t('dashboard.kpi.greenFoot', { g: ls.绿, y: ls.黄, r: ls.红 })}
        />
        <Kpi label={t('dashboard.kpi.phase3')} value={`${d.phase3_percent}%`} />
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1.1fr' }}>
        <Card
          title={t('dashboard.events.title')}
          extra={<Tag tone="blue">{t('dashboard.events.heartbeat')}</Tag>}
          bodyStyle={{ padding: 12 }}
        >
          {feed.length === 0 ? (
            <div className="fx-muted" style={{ padding: '20px 0', textAlign: 'center' }}>
              {t('dashboard.events.empty')}
            </div>
          ) : (
            <div className="fx-table-wrap" style={{ maxHeight: 420 }}>
              <table className="fx-table">
                <thead>
                  <tr>
                    <th style={{ width: 130 }}>{t('dashboard.events.colType')}</th>
                    <th>{t('dashboard.events.colSummary')}</th>
                    <th style={{ width: 70 }}>{t('dashboard.events.colTime')}</th>
                  </tr>
                </thead>
                <tbody>
                  {feed.map((e, i) => (
                    <tr key={i}>
                      <td className="fx-mono">{e.type}</td>
                      <td className="fx-ellipsis" title={e.type}>
                        {summarize(e, L)}
                      </td>
                      <td className="fx-muted">{freshness(new Date(e.ts).toISOString())}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card title={t('dashboard.workload.title')}>
          {k ? (
            <table className="fx-table">
              <thead>
                <tr>
                  <th style={{ width: 70 }}>{t('dashboard.workload.owner')}</th>
                  <th style={{ width: 80 }}>{t('dashboard.workload.tasks')}</th>
                  <th>{t('dashboard.workload.share')}</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(k.owner_workload)
                  .sort((a, b) => b[1] - a[1])
                  .map(([role, n]) => {
                    const pct = k.total_tasks ? Math.round((n / k.total_tasks) * 100) : 0
                    return (
                      <tr key={role}>
                        <td><b>{role}</b></td>
                        <td>{n}</td>
                        <td>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <div className="fx-progress" style={{ flex: 1 }}>
                              <span style={{ width: `${pct}%` }} />
                            </div>
                            <span className="fx-muted">{pct}%</span>
                          </div>
                        </td>
                      </tr>
                    )
                  })}
              </tbody>
            </table>
          ) : (
            <Loading />
          )}
        </Card>
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr' }}>
        <Card title={t('dashboard.due.title')} bodyStyle={{ padding: 0 }}>
          <div className="fx-table-wrap" style={{ maxHeight: 320 }}>
            <table className="fx-table">
              <thead>
                <tr>
                  <th style={{ width: 88 }}>{t('dashboard.due.wbs')}</th>
                  <th>{t('dashboard.due.task')}</th>
                  <th style={{ width: 70 }}>{t('dashboard.due.owner')}</th>
                  <th style={{ width: 92 }}>{t('dashboard.due.due')}</th>
                  <th style={{ width: 56 }}>{t('dashboard.due.status')}</th>
                </tr>
              </thead>
              <tbody>
                {d.due_tasks.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="fx-muted" style={{ textAlign: 'center' }}>{t('dashboard.due.empty')}</td>
                  </tr>
                ) : (
                  d.due_tasks.map((tk) => (
                    <tr key={tk.wbs_code}>
                      <td className="fx-mono">{tk.wbs_code}</td>
                      <td className="fx-ellipsis" title={tk.task_name}>{tk.task_name}</td>
                      <td>{tk.owner_role}</td>
                      <td>{fmtDate(tk.due_date)}</td>
                      <td><StatusBadge status={tk.status} /></td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </Card>

        <Card title={t('dashboard.alerts.title')}>
          <div className="fx-list">
            {d.alerts.length === 0 ? (
              <div className="fx-muted">{t('dashboard.alerts.empty')}</div>
            ) : (
              d.alerts.map((a, i) => (
                <div key={a.id ?? i} className="fx-list-item" style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
                  <SeverityBadge level={a.severity ?? a.level} />
                  <div>
                    <b>{a.title}</b>
                    <div className="fx-muted">{a.detail}</div>
                  </div>
                  <span className="fx-muted" style={{ marginLeft: 'auto', whiteSpace: 'nowrap' }}>
                    {a.node_date ? `${a.node_date} · ${dayDeltaText(a.days_delta)}` : L.track(a.track, a.track)}
                  </span>
                </div>
              ))
            )}
          </div>
        </Card>
      </div>
    </div>
  )
}

function summarize(e: RealtimeEvent, L: ReturnType<typeof useLabels>): string {
  const d = e.data as Record<string, unknown>
  const bits: string[] = []
  const pickLabel = (v: unknown): string => {
    const s = String(v ?? '')
    if (!s) return ''
    return (
      L.status(s, '') ||
      L.gateAction(s, '') ||
      L.deliverable(s, '') ||
      L.alertStatus(s, '') ||
      L.meetingState(s, '') ||
      L.decision(s, '') ||
      s
    )
  }
  // 只展示与语言无关的编号/枚举/操作人；不直接拼后端的自由文本（可能是中文）
  for (const key of [
    'wbs_code', 'code', 'gate_code', 'member_code', 'owner_role',
    'operator', 'outcome', 'track', 'recipient_count', 'seq_no',
  ]) {
    if (d[key] != null && d[key] !== '') bits.push(`${key}=${String(d[key])}`)
  }
  for (const key of ['previous_status', 'status', 'decision']) {
    if (d[key] != null && d[key] !== '') {
      const label = pickLabel(d[key])
      if (label) bits.push(`${key}=${label}`)
    }
  }
  return bits.length ? bits.join(' · ') : e.type
}
