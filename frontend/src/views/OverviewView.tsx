import { useTranslation } from 'react-i18next'
import { projectApi, taskApi } from '../api/endpoints'
import { useAsync } from '../hooks/useAsync'
import { useLabels } from '../i18n/labels'
import { Card, ErrorBox, Kpi, Loading, Progress, SeverityBadge, StatusBadge, Tag, dayDeltaText, fmtDate } from '../components/ui'
import { useNavigate } from 'react-router-dom'

export default function OverviewView() {
  const { t } = useTranslation()
  const L = useLabels()
  const nav = useNavigate()
  const dash = useAsync(() => projectApi.dashboard(), [])
  const phases = useAsync(() => projectApi.phases(), [])
  const rules = useAsync(() => taskApi.rules(), [])

  if (dash.loading) return <Loading text={t('overview.loading')} />
  if (dash.error) return <ErrorBox message={dash.error} onRetry={dash.reload} />
  const d = dash.data!

  const ts = d.task_status
  const ls = d.launch_status

  return (
    <div className="fx-grid" style={{ gap: 16 }}>
      {/* project header */}
      <Card
        title={`${d.project.name} · ${d.project.project_code}`}
        extra={<Tag tone="blue">{t('overview.phaseTag', { phase: d.project.current_phase })}</Tag>}
      >
        <div className="fx-stat-strip">
          <div className="item">
            <span className="k">{t('overview.project.customer')}</span>
            <span className="v">{d.project.customer_name}</span>
          </div>
          <div className="item">
            <span className="k">{t('overview.project.plant')}</span>
            <span className="v">{d.project.plant}</span>
          </div>
          <div className="item">
            <span className="k">{t('overview.project.awardDate')}</span>
            <span className="v">{fmtDate(d.project.award_date)}</span>
          </div>
          <div className="item">
            <span className="k">{t('overview.project.sop')}</span>
            <span className="v">{fmtDate(d.project.sop_date)}</span>
          </div>
          <div className="item">
            <span className="k">{t('overview.project.rampFull')}</span>
            <span className="v">{fmtDate(d.project.ramp_full_date)}</span>
          </div>
          <div className="item">
            <span className="k">{t('overview.project.rampOee')}</span>
            <span className="v">{d.project.ramp_oee_target}</span>
          </div>
          <div className="item">
            <span className="k">{t('overview.project.launchWeek')}</span>
            <span className="v">
              {t('overview.launchWeek', {
                current: d.project.launch_week,
                total: d.project.launch_total_weeks,
              })}
            </span>
          </div>
          <div className="item">
            <span className="k">{t('overview.project.gateStatus')}</span>
            <span className="v">{L.gateStatus(d.project.gate_status, d.project.gate_status)}</span>
          </div>
        </div>
      </Card>

      {/* KPI */}
      <div className="fx-kpi-row">
        <Kpi label={t('overview.kpi.taskTotal')} value={ts.total} foot={t('overview.kpi.taskTotalFoot')} />
        <Kpi
          label={t('overview.kpi.greenRate')}
          value={`${ts.green_percent}%`}
          tone="green"
          foot={t('overview.kpi.greenRateFoot', { g: ts.绿, y: ts.黄, r: ts.红 })}
        />
        <Kpi label={t('overview.kpi.red')} value={ts.红} tone="red" foot={t('overview.kpi.redFoot')} />
        <Kpi label={t('overview.kpi.yellow')} value={ts.黄} tone="yellow" foot={t('overview.kpi.yellowFoot')} />
        <Kpi
          label={t('overview.kpi.launch')}
          value={ls.total}
          tone="brand"
          foot={t('overview.kpi.greenRateFoot', { g: ls.绿, y: ls.黄, r: ls.红 })}
        />
        <Kpi label={t('overview.kpi.phase3')} value={`${d.phase3_percent}%`} foot={t('overview.kpi.phase3Foot')} />
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1.15fr 1fr' }}>
        {/* phase progress */}
        <Card title={t('overview.phaseProgress')}>
          <div className="fx-grid" style={{ gap: 12 }}>
            {d.phase_progress.map((p) => (
              <div key={p.phase_label} className="fx-grid" style={{ gap: 5 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                  <span>{p.phase_label}</span>
                  <span className="fx-muted">{p.percent}%</span>
                </div>
                <Progress value={p.percent} />
              </div>
            ))}
          </div>

          <div style={{ marginTop: 18 }}>
            <div className="fx-card-title" style={{ marginBottom: 8 }}>{t('overview.milestones')}</div>
            <table className="fx-table">
              <thead>
                <tr>
                  <th>{t('overview.milestoneCol.code')}</th>
                  <th>{t('overview.milestoneCol.name')}</th>
                  <th>{t('overview.milestoneCol.owner')}</th>
                  <th>{t('overview.milestoneCol.status')}</th>
                </tr>
              </thead>
              <tbody>
                {d.milestones_tracker.map((m) => (
                  <tr key={m.name}>
                    <td>{m.icon}</td>
                    <td>{m.name}</td>
                    <td className="fx-muted">{m.window_text}</td>
                    <td>
                      <StatusBadge status={m.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>

        {/* gates + alerts */}
        <Card title={t('overview.gates')}>
          <table className="fx-table">
            <thead>
              <tr>
                <th>{t('overview.gateCol.gate')}</th>
                <th>{t('overview.gateCol.reviewDate')}</th>
                <th>{t('overview.gateCol.status')}</th>
                <th>{t('overview.gateCol.conclusion')}</th>
              </tr>
            </thead>
            <tbody>
              {d.gate_milestones.map((g) => (
                <tr key={g.code} className="fx-row-clickable" onClick={() => nav('/gates')}>
                  <td>
                    <b>{g.code}</b> <span className="fx-muted">{g.name}</span>
                  </td>
                  <td>{fmtDate(g.review_date)}</td>
                  <td>
                    <Tag tone={g.status === '已完成' ? 'green' : 'blue'}>{L.gateStatus(g.status, g.status)}</Tag>
                  </td>
                  <td>{g.outcome ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>

          <div className="fx-card-title" style={{ margin: '18px 0 8px', display: 'flex', alignItems: 'center' }}>
            {t('overview.alerts')}
            <button className="fx-btn sm" style={{ marginLeft: 'auto' }} onClick={() => nav('/alerts')}>
              {t('overview.alertsBtn')}
            </button>
          </div>
          <div className="fx-list">
            {d.alerts.length === 0 ? (
              <div className="fx-muted">{t('overview.noAlerts')}</div>
            ) : (
              d.alerts.map((a, i) => (
                <div key={a.id ?? i} className="fx-list-item fx-row-clickable" onClick={() => nav('/alerts')}>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <SeverityBadge level={a.severity ?? a.level} />
                    <b>{a.title}</b>
                    <span className="fx-muted" style={{ marginLeft: 'auto' }}>
                      {a.node_date ? `${a.node_date} · ${dayDeltaText(a.days_delta)}` : L.track(a.track, a.track)}
                    </span>
                  </div>
                  <div className="fx-muted" style={{ marginTop: 3 }}>{a.detail}</div>
                </div>
              ))
            )}
          </div>
        </Card>
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr' }}>
        {/* due this week */}
        <Card
          title={t('overview.dueThisWeek')}
          extra={
            <button className="fx-btn sm" onClick={() => nav('/tasks')}>
              {t('overview.viewAll')}
            </button>
          }
        >
          <table className="fx-table">
            <thead>
              <tr>
                <th>{t('overview.dueCol.wbs')}</th>
                <th>{t('overview.dueCol.task')}</th>
                <th>{t('overview.dueCol.owner')}</th>
                <th>{t('overview.dueCol.due')}</th>
                <th>{t('overview.dueCol.status')}</th>
              </tr>
            </thead>
            <tbody>
              {d.due_tasks.length === 0 ? (
                <tr>
                  <td colSpan={5} className="fx-muted" style={{ textAlign: 'center' }}>
                    {t('overview.noDue')}
                  </td>
                </tr>
              ) : (
                d.due_tasks.map((tk) => (
                  <tr key={tk.wbs_code}>
                    <td className="fx-mono">{tk.wbs_code}</td>
                    <td className="fx-ellipsis" title={tk.task_name}>{tk.task_name}</td>
                    <td>{tk.owner_role}</td>
                    <td>{fmtDate(tk.due_date)}</td>
                    <td>
                      <StatusBadge status={tk.status} />
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </Card>

        {/* phases mapping */}
        <Card title={t('overview.mapping')}>
          {phases.loading ? (
            <Loading />
          ) : (
            <table className="fx-table">
              <thead>
                <tr>
                  <th>{t('overview.mappingCol.pmsPhase')}</th>
                  <th>{t('overview.mappingCol.apqpPhase')}</th>
                  <th>{t('overview.mappingCol.tools')}</th>
                  <th>{t('overview.mappingCol.gateReview')}</th>
                </tr>
              </thead>
              <tbody>
                {(phases.data?.items ?? []).map((p) => (
                  <tr key={p.phase_code}>
                    <td>
                      <b>{p.phase_code}</b>
                      <div className="fx-muted">{p.phase_name}</div>
                    </td>
                    <td>
                      {p.apqp_phase}
                      <div className="fx-muted">{p.apqp_phase_name}</div>
                    </td>
                    <td className="fx-muted fx-ellipsis" title={p.apqp_tools}>{p.apqp_tools}</td>
                    <td>{p.gate_review}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      </div>

      {/* status rules */}
      <Card title={t('overview.statusRules')}>
        {rules.loading ? (
          <Loading />
        ) : (
          <>
            <p className="fx-muted" style={{ marginTop: 0 }}>{rules.data?.rule}</p>
            <table className="fx-table">
              <thead>
                <tr>
                  <th>{t('overview.ruleCol.status')}</th>
                  <th>{t('overview.ruleCol.values')}</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>{t('overview.ruleCol.status')}</td>
                  <td>{(rules.data?.statuses ?? []).map((s) => L.status(s, s)).join(' / ')}</td>
                </tr>
                <tr>
                  <td>{t('overview.ruleTaskNature')}</td>
                  <td>{(rules.data?.natures ?? []).map((n) => L.nature(n, n)).join(' / ')}</td>
                </tr>
                <tr>
                  <td>{t('overview.rulePriority')}</td>
                  <td>{(rules.data?.priorities ?? []).join(' / ')}</td>
                </tr>
              </tbody>
            </table>
          </>
        )}
      </Card>
    </div>
  )
}
