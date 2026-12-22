import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { taskApi } from '../api/endpoints'
import { useAsync } from '../hooks/useAsync'
import { useLabels } from '../i18n/labels'
import { Card, ErrorBox, Loading, StatusBadge, Tag, fmtDate } from '../components/ui'
import type { DispatchGroup } from '../api/types'

export default function DispatchView() {
  const { t } = useTranslation()
  const dispatch = useAsync(() => taskApi.dispatch(), [])
  const [open, setOpen] = useState<string | null>(null)

  if (dispatch.loading) return <Loading text={t('dispatch.loading')} />
  if (dispatch.error) return <ErrorBox message={dispatch.error} onRetry={dispatch.reload} />

  const groups = dispatch.data!.groups

  return (
    <div className="fx-grid" style={{ gap: 14 }}>
      <Card title={t('dispatch.title', { n: dispatch.data!.total_owners })}>
        <div className="fx-kpi-row">
          {groups.map((g) => {
            const sc = g.status_counts
            const pct = g.total ? Math.round((sc.绿 / g.total) * 100) : 0
            return (
              <div
                key={g.owner_role}
                className="fx-kpi fx-row-clickable"
                style={{ cursor: 'pointer' }}
                onClick={() => setOpen(open === g.owner_role ? null : g.owner_role)}
              >
                <div className="fx-kpi-label">
                  {g.owner_role} · {g.owner_name}
                </div>
                <div className="fx-kpi-value">{g.total}</div>
                <div className="fx-kpi-foot">
                  {t('dispatch.countFoot', { g: sc.绿, y: sc.黄, r: sc.红, pct })}
                </div>
                <div style={{ marginTop: 8 }}>
                  <div className="fx-progress">
                    <span style={{ width: `${pct}%` }} />
                  </div>
                </div>
                <div className="fx-muted" style={{ marginTop: 6, fontSize: 11 }}>
                  {t('dispatch.phases', { list: g.phases.join(' / ') })}
                </div>
              </div>
            )
          })}
        </div>
      </Card>

      {groups.map((g) => (
        <OwnerPanel key={g.owner_role} group={g} open={open === g.owner_role} />
      ))}
    </div>
  )
}

function OwnerPanel({ group, open }: { group: DispatchGroup; open: boolean }) {
  const { t } = useTranslation()
  const L = useLabels()
  if (!open) return null
  return (
    <Card
      title={t('dispatch.detail', { role: group.owner_role, name: group.owner_name, n: group.tasks.length })}
      bodyStyle={{ padding: 0 }}
    >
      <div className="fx-table-wrap" style={{ maxHeight: 460 }}>
        <table className="fx-table">
          <thead>
            <tr>
              <th style={{ width: 88 }}>{t('dispatch.col.wbs')}</th>
              <th style={{ width: 76 }}>{t('dispatch.col.phase')}</th>
              <th>{t('dispatch.col.task')}</th>
              <th style={{ width: 62 }}>{t('dispatch.col.nature')}</th>
              <th style={{ width: 48 }}>{t('dispatch.col.priority')}</th>
              <th style={{ width: 92 }}>{t('dispatch.col.due')}</th>
              <th style={{ width: 56 }}>{t('dispatch.col.status')}</th>
            </tr>
          </thead>
          <tbody>
            {group.tasks.map((tk) => (
              <tr key={tk.id}>
                <td className="fx-mono">{tk.wbs_code}</td>
                <td className="fx-muted">{tk.phase_code}</td>
                <td className="fx-ellipsis" title={tk.task_name}>{tk.task_name}</td>
                <td>
                  <Tag tone={tk.task_nature === '必须项' ? 'red' : tk.task_nature === '关键项' ? 'yellow' : 'gray'}>
                    {L.nature(tk.task_nature, tk.task_nature)}
                  </Tag>
                </td>
                <td className="fx-muted">{tk.priority}</td>
                <td>{fmtDate(tk.due_date)}</td>
                <td>
                  <StatusBadge status={tk.status} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  )
}
