import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { launchApi, taskApi } from '../api/endpoints'
import { useAsync } from '../hooks/useAsync'
import { useLabels } from '../i18n/labels'
import { Card, ErrorBox, Loading, StatusBadge, Tag, fmtDate } from '../components/ui'
import type { GanttBar, GanttResponse } from '../api/types'

const STATUS_COLOR: Record<string, string> = {
  绿: '#0e9f6e',
  黄: '#c9860a',
  红: '#d64545',
}

const PHASE_COLOR: Record<string, string> = {
  'Phase 1': '#1668d6',
  'Phase 2A': '#7a5af8',
  'Phase 2B': '#2f86e8',
  'Phase 3': '#0e9f6e',
  'Phase 4': '#c9860a',
}

type ColorMode = 'status' | 'phase'
type Track = 'project' | 'launch'

export default function GanttView() {
  const { t } = useTranslation()
  const L = useLabels()
  const [mode, setMode] = useState<ColorMode>('status')
  const [track, setTrack] = useState<Track>('project')
  const [hover, setHover] = useState<GanttBar | null>(null)

  const data = useAsync<GanttResponse>(
    () => (track === 'project' ? taskApi.gantt() : launchApi.gantt()),
    [track],
  )

  const g = data.data

  const weeks = useMemo(() => {
    if (!g) return [] as number[]
    const out: number[] = []
    for (let w = g.min_week; w <= g.max_week; w++) out.push(w)
    return out
  }, [g])

  const barColor = (b: GanttBar) =>
    mode === 'status'
      ? STATUS_COLOR[b.status] ?? '#8a94a8'
      : PHASE_COLOR[b.phase_code ?? ''] ?? '#8a94a8'

  if (data.loading) return <Loading text={t('gantt.loading')} />
  if (data.error) return <ErrorBox message={data.error} onRetry={data.reload} />
  if (!g) return null

  const LABEL_W = 260
  const CELL_W = 26
  const ROW_H = 31

  return (
    <div className="fx-grid" style={{ gap: 14 }}>
      <Card
        title={t('gantt.title', {
          track: track === 'project' ? t('gantt.trackProject') : t('gantt.trackLaunch'),
          min: g.min_week,
          max: g.max_week,
          n: g.bars.length,
        })}
        extra={
          <div className="fx-toolbar">
            <select className="fx-select" value={track} onChange={(e) => setTrack(e.target.value as Track)}>
              <option value="project">{t('gantt.trackProject')}</option>
              <option value="launch">{t('gantt.trackLaunch')}</option>
            </select>
            <select className="fx-select" value={mode} onChange={(e) => setMode(e.target.value as ColorMode)}>
              <option value="status">{t('gantt.colorByStatus')}</option>
              <option value="phase">{t('gantt.colorByPhase')}</option>
            </select>
          </div>
        }
        bodyStyle={{ padding: 12 }}
      >
        {hover ? (
          <div className="fx-login-hint" style={{ marginBottom: 10 }}>
            <b>{hover.wbs_code}</b> · {hover.task_name} — {hover.owner_role} · W{hover.start_week}–W{hover.end_week}
            {' · '}
            {t('gantt.statusLabel')} <StatusBadge status={hover.status} />
            {hover.plan_start ? ` · ${fmtDate(hover.plan_start)} ~ ${fmtDate(hover.plan_end)}` : ''}
          </div>
        ) : (
          <div className="fx-muted" style={{ marginBottom: 10, fontSize: 12 }}>
            {t('gantt.hint')}
          </div>
        )}

        <div className="fx-gantt" style={{ maxHeight: 'calc(100vh - 330px)' }}>
          <div className="fx-gantt-grid" style={{ gridTemplateColumns: `${LABEL_W}px repeat(${weeks.length}, ${CELL_W}px)` }}>
            {/* header row */}
            <div className="fx-gantt-head" style={{ position: 'sticky', left: 0, zIndex: 5 }}>{t('gantt.taskHead')}</div>
            {weeks.map((w) => (
              <div key={`h${w}`} className="fx-gantt-head">
                {w % 4 === 1 ? `W${w}` : ''}
              </div>
            ))}

            {/* body rows */}
            {g.bars.map((b) => {
              const startIdx = b.start_week - g.min_week
              const span = Math.max(1, b.end_week - b.start_week + 1)
              const left = startIdx * CELL_W
              const width = span * CELL_W - 3
              return (
                <div key={b.wbs_code} style={{ display: 'contents' }}>
                  <div
                    className="fx-gantt-label"
                    style={{ height: ROW_H }}
                    title={`${b.wbs_code} · ${b.task_name}`}
                  >
                    <span className="fx-mono" style={{ color: 'var(--fx-text-3)', marginRight: 6 }}>
                      {b.wbs_code}
                    </span>
                    <span className="fx-ellipsis" style={{ maxWidth: 170 }}>{b.task_name}</span>
                  </div>

                  {weeks.map((w, idx) => (
                    <div
                      key={`${b.wbs_code}-${w}`}
                      className="fx-gantt-cell"
                      style={{ height: ROW_H, gridColumn: idx + 2 }}
                    >
                      {idx === startIdx ? (
                        <div
                          className="fx-gantt-bar"
                          style={{ left: left - idx * CELL_W, width, background: barColor(b), top: 6 }}
                          title={`${b.wbs_code} ${b.task_name}`}
                          onMouseEnter={() => setHover(b)}
                          onMouseLeave={() => setHover(null)}
                        >
                          {b.is_milestone ? '◆ ' : ''}
                          {b.owner_role}
                        </div>
                      ) : null}
                    </div>
                  ))}
                </div>
              )
            })}
          </div>
        </div>

        {/* legend */}
        <div style={{ marginTop: 12, display: 'flex', gap: 16, flexWrap: 'wrap', fontSize: 12 }}>
          {mode === 'status'
            ? (['绿', '黄', '红'] as const).map((s) => (
                <span key={s} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <span style={{ width: 14, height: 10, borderRadius: 3, background: STATUS_COLOR[s], display: 'inline-block' }} />
                  {t('gantt.legendLight', { v: L.status(s, s) })}
                </span>
              ))
            : Object.entries(PHASE_COLOR).map(([k, v]) => (
                <span key={k} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <span style={{ width: 14, height: 10, borderRadius: 3, background: v, display: 'inline-block' }} />
                  {k}
                </span>
              ))}
          <span className="fx-muted">{t('gantt.milestoneHint')}</span>
        </div>
      </Card>

      <Card title={t('gantt.milestoneTitle')} bodyStyle={{ padding: 0 }}>
        <div className="fx-table-wrap" style={{ maxHeight: 300 }}>
          <table className="fx-table">
            <thead>
              <tr>
                <th style={{ width: 88 }}>{t('gantt.col.wbs')}</th>
                <th>{t('gantt.col.task')}</th>
                <th style={{ width: 70 }}>{t('gantt.col.owner')}</th>
                <th style={{ width: 100 }}>{t('gantt.col.window')}</th>
                <th style={{ width: 120 }}>{t('gantt.col.milestone')}</th>
                <th style={{ width: 56 }}>{t('gantt.col.status')}</th>
              </tr>
            </thead>
            <tbody>
              {g.bars.filter((b) => b.is_milestone).length === 0 ? (
                <tr>
                  <td colSpan={6} className="fx-muted" style={{ textAlign: 'center' }}>{t('gantt.milestoneEmpty')}</td>
                </tr>
              ) : (
                g.bars
                  .filter((b) => b.is_milestone)
                  .map((b) => (
                    <tr key={b.wbs_code}>
                      <td className="fx-mono">{b.wbs_code}</td>
                      <td className="fx-ellipsis" title={b.task_name}>{b.task_name}</td>
                      <td>{b.owner_role}</td>
                      <td>W{b.start_week}–W{b.end_week}</td>
                      <td>{b.milestone ? <Tag tone="blue">{b.milestone}</Tag> : '—'}</td>
                      <td><StatusBadge status={b.status} /></td>
                    </tr>
                  ))
              )}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  )
}
