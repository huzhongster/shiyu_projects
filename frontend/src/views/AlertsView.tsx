import { useCallback, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { alertApi } from '../api/endpoints'
import type { AlertEntry, RealtimeEvent } from '../api/types'
import { Card, ErrorBox, Kpi, Loading, SeverityBadge, Tag, dayDeltaText, fmtDate } from '../components/ui'
import { useAsync } from '../hooks/useAsync'
import { useAuth } from '../hooks/useAuth'
import { useRealtime } from '../hooks/useRealtime'
import { useToast } from '../hooks/useToast'
import { useLabels } from '../i18n/labels'
import { useBackendText } from '../i18n/backendText'
import { translateApiError } from '../i18n/errors'

const SEVERITY_OPTIONS = ['', '高', '中', '低']
const STATUS_OPTIONS = ['', '未处理', '已忽略', '已解决']

export default function AlertsView() {
  const { t } = useTranslation()
  const L = useLabels()
  const bt = useBackendText()
  const { user } = useAuth()
  const toast = useToast()

  const [severity, setSeverity] = useState('')
  const [status, setStatus] = useState('')
  const [track, setTrack] = useState('')
  const [ruleCode, setRuleCode] = useState('')
  const [busy, setBusy] = useState(false)

  const canScan = user?.role_code === 'PM' || user?.role_code === 'ADMIN'
  const canAck = canScan || ['PSL', 'PDL', 'PML', 'PPL', 'PQL', 'PMC'].includes(user?.role_code ?? '')

  const list = useAsync(
    () =>
      alertApi.list({
        severity: severity || undefined,
        status: status || undefined,
        track: track || undefined,
        rule_code: ruleCode || undefined,
      }),
    [severity, status, track, ruleCode],
  )
  const summary = useAsync(() => alertApi.summary(), [])
  const rules = useAsync(() => alertApi.rules(), [])

  const refresh = useCallback(() => {
    list.reload()
    summary.reload()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const onEvent = useCallback(
    (e: RealtimeEvent) => {
      if (e.type === 'alerts.scanned' || e.type === 'alert.updated') {
        list.reload()
        summary.reload()
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  )
  const { status: streamStatus } = useRealtime({ onEvent })

  const runScan = async () => {
    setBusy(true)
    try {
      const res = await alertApi.scan(false)
      toast.ok(
        t('alerts.scanOk'),
        t('alerts.scanOkDetail', { c: res.created, u: res.updated, r: res.resolved, t: res.total_active }),
      )
      refresh()
    } catch (e) {
      toast.err(t('alerts.scanFail'), translateApiError(t, e))
    } finally {
      setBusy(false)
    }
  }

  const ack = async (row: AlertEntry, next: string) => {
    try {
      await alertApi.ack(row.id, next)
      toast.ok(t('alerts.ackOk'), t('alerts.ackOkDetail', { title: row.title, next: L.alertStatus(next, next) }))
      refresh()
    } catch (e) {
      toast.err(t('alerts.ackFail'), translateApiError(t, e))
    }
  }

  const s = summary.data
  const items = list.data?.items ?? []

  return (
    <div className="fx-grid" style={{ gap: 14 }}>
      <div className="fx-kpi-row">
        <Kpi
          label={t('alerts.kpi.realtime')}
          value={
            streamStatus === 'open'
              ? t('app.sseConnected')
              : streamStatus === 'connecting'
                ? t('app.sseConnecting')
                : t('app.sseOffline')
          }
          tone={streamStatus === 'open' ? 'green' : 'yellow'}
          foot={t('alerts.kpi.realtimeFoot')}
        />
        <Kpi label={t('alerts.kpi.active')} value={s?.active ?? '—'} foot={t('alerts.kpi.activeFoot')} />
        <Kpi label={t('alerts.kpi.open')} value={s?.open ?? '—'} tone="red" />
        <Kpi
          label={t('alerts.kpi.high')}
          value={s?.by_severity?.高 ?? 0}
          tone="red"
          foot={t('alerts.kpi.highFoot', { m: s?.by_severity?.中 ?? 0, l: s?.by_severity?.低 ?? 0 })}
        />
        <Kpi label={t('alerts.kpi.ignored')} value={s?.ignored ?? '—'} />
        <Kpi label={t('alerts.kpi.resolved')} value={s?.resolved ?? '—'} tone="green" />
      </div>

      <Card
        title={t('alerts.title')}
        extra={
          <>
            <Tag tone="blue">{t('alerts.ruleCount', { n: rules.data?.items.length ?? 0 })}</Tag>
            {canScan ? (
              <button className="fx-btn sm" disabled={busy} onClick={runScan}>
                {busy ? t('alerts.scanning') : t('alerts.scanNow')}
              </button>
            ) : null}
          </>
        }
      >
        <div className="fx-quick" style={{ marginBottom: 12, flexWrap: 'wrap', gap: 8 }}>
          <label>
            {t('alerts.filter.severity')}
            <select className="fx-input" value={severity} onChange={(e) => setSeverity(e.target.value)}>
              {SEVERITY_OPTIONS.map((v) => (
                <option key={v} value={v}>
                  {v === '' ? t('alerts.filter.all') : L.severity(v, v)}
                </option>
              ))}
            </select>
          </label>
          <label>
            {t('alerts.filter.status')}
            <select className="fx-input" value={status} onChange={(e) => setStatus(e.target.value)}>
              {STATUS_OPTIONS.map((v) => (
                <option key={v} value={v}>
                  {v === '' ? t('alerts.filter.statusDefault') : L.alertStatus(v, v)}
                </option>
              ))}
            </select>
          </label>
          <label>
            {t('alerts.filter.track')}
            <select className="fx-input" value={track} onChange={(e) => setTrack(e.target.value)}>
              <option value="">{t('alerts.filter.all')}</option>
              <option value="project">{L.track('project')}</option>
              <option value="launch">{L.track('launch')}</option>
            </select>
          </label>
          <label>
            {t('alerts.filter.rule')}
            <select className="fx-input" value={ruleCode} onChange={(e) => setRuleCode(e.target.value)}>
              <option value="">{t('alerts.filter.all')}</option>
              {(rules.data?.items ?? []).map((r) => (
                <option key={r.rule_code} value={r.rule_code}>{bt.ruleLabel(r.rule_code, r.label)}</option>
              ))}
            </select>
          </label>
          <button className="fx-btn sm" onClick={refresh}>{t('common.refresh')}</button>
        </div>

        {list.loading ? (
          <Loading text={t('alerts.loading')} />
        ) : list.error ? (
          <ErrorBox message={list.error} onRetry={list.reload} />
        ) : (
          <div className="fx-table-wrap">
            <table className="fx-table">
              <thead>
                <tr>
                  <th style={{ width: 52 }}>{t('alerts.col.severity')}</th>
                  <th style={{ width: 160 }}>{t('alerts.col.rule')}</th>
                  <th>{t('alerts.col.content')}</th>
                  <th style={{ width: 100 }}>{t('alerts.col.node')}</th>
                  <th style={{ width: 110 }}>{t('alerts.col.delta')}</th>
                  <th style={{ width: 64 }}>{t('alerts.col.owner')}</th>
                  <th style={{ width: 76 }}>{t('alerts.col.status')}</th>
                  <th style={{ width: 150 }}>{t('alerts.col.actions')}</th>
                </tr>
              </thead>
              <tbody>
                {items.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="fx-muted" style={{ textAlign: 'center' }}>
                      {t('alerts.empty')}
                    </td>
                  </tr>
                ) : (
                  items.map((a) => (
                    <tr key={a.id}>
                      <td><SeverityBadge level={a.severity ?? a.level} /></td>
                      <td className="fx-ellipsis" title={a.rule_code ?? ''}>
                        {a.rule_code ? bt.ruleLabel(a.rule_code, a.rule_code) : '—'}
                        <div className="fx-muted">{L.track(a.track, a.track)}</div>
                      </td>
                      <td>
                        <b>{a.title}</b>
                        <div className="fx-muted fx-ellipsis" title={a.detail}>{a.detail}</div>
                      </td>
                      <td>{fmtDate(a.node_date)}</td>
                      <td className={a.days_delta !== null && a.days_delta < 0 ? '' : 'fx-muted'}>
                        {dayDeltaText(a.days_delta)}
                      </td>
                      <td>{a.owner_role ?? '—'}</td>
                      <td>
                        <Tag tone={a.status === '未处理' ? 'red' : a.status === '已解决' ? 'green' : 'gray'}>
                          {L.alertStatus(a.status, a.status)}
                        </Tag>
                      </td>
                      <td>
                        {canAck ? (
                          <div style={{ display: 'flex', gap: 6 }}>
                            {a.status !== '已忽略' ? (
                              <button className="fx-btn sm" onClick={() => ack(a, '已忽略')}>{t('alerts.act.ignore')}</button>
                            ) : null}
                            {a.status !== '已解决' ? (
                              <button className="fx-btn sm" onClick={() => ack(a, '已解决')}>{t('alerts.act.resolve')}</button>
                            ) : null}
                            {a.status !== '未处理' ? (
                              <button className="fx-btn sm" onClick={() => ack(a, '未处理')}>{t('alerts.act.restore')}</button>
                            ) : null}
                          </div>
                        ) : (
                          <span className="fx-muted">—</span>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        )}
        <div className="fx-muted" style={{ marginTop: 8 }}>
          {t('alerts.footer', { n: list.data?.total ?? 0 })}
        </div>
      </Card>

      <Card title={t('alerts.rulesTitle')}>
        <div className="fx-table-wrap">
          <table className="fx-table">
            <thead>
              <tr>
                <th style={{ width: 200 }}>{t('alerts.ruleCol.rule')}</th>
                <th style={{ width: 80 }}>{t('alerts.ruleCol.category')}</th>
                <th style={{ width: 80 }}>{t('alerts.ruleCol.track')}</th>
                <th>{t('alerts.ruleCol.condition')}</th>
                <th style={{ width: 90 }}>{t('alerts.ruleCol.hits')}</th>
              </tr>
            </thead>
            <tbody>
              {(rules.data?.items ?? []).map((r) => (
                <tr key={r.rule_code}>
                  <td><b>{bt.ruleLabel(r.rule_code, r.label)}</b><div className="fx-muted fx-mono">{r.rule_code}</div></td>
                  <td>{L.ruleCategory(r.category, r.category)}</td>
                  <td>{L.track(r.track, r.track)}</td>
                  <td className="fx-muted">{bt.ruleDescription(r.rule_code, r.description)}</td>
                  <td>{s?.by_rule?.[r.rule_code] ?? 0}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  )
}
