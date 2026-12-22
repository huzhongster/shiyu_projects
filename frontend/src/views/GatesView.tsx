import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { gateApi, projectApi } from '../api/endpoints'
import { useAsync } from '../hooks/useAsync'
import { useToast } from '../hooks/useToast'
import { Card, ErrorBox, Loading, Modal, Tag, fmtDate } from '../components/ui'
import { useLabels } from '../i18n/labels'
import { translateApiError } from '../i18n/errors'
import type { Decision, GateActionItem, GateReview } from '../api/types'
import { useAuth } from '../hooks/useAuth'

const TONE: Record<string, 'green' | 'blue' | 'yellow' | 'red' | 'gray'> = {
  Go: 'green',
  'Conditional Go': 'yellow',
  'No-Go': 'red',
  待决策: 'gray',
}

export default function GatesView() {
  const { t } = useTranslation()
  const L = useLabels()
  const { user } = useAuth()
  const list = useAsync(() => gateApi.list(), [])
  const [code, setCode] = useState<string | null>(null)

  const items = list.data?.items ?? []
  const active = items.find((g) => g.code === code) ?? items[0] ?? null

  const canDecide = user?.permissions.includes('gate:decide') ?? false
  const canManage = user?.permissions.includes('gate:manage') ?? false

  if (list.loading) return <Loading text={t('gates.loading')} />
  if (list.error) return <ErrorBox message={list.error} onRetry={list.reload} />
  if (!active) return <Card title={t('gates.cardTitle')}><div className="fx-empty">{t('gates.empty')}</div></Card>

  return (
    <div className="fx-grid" style={{ gap: 14 }}>
      {/* gate selector */}
      <div className="fx-kpi-row">
        {items.map((g) => {
          const isActive = g.id === active.id
          return (
            <div
              key={g.id}
              className="fx-kpi"
              data-testid={`gate-card-${g.code}`}
              style={{
                cursor: 'pointer',
                borderColor: isActive ? 'var(--fx-brand-2)' : undefined,
                boxShadow: isActive ? '0 0 0 3px rgba(22,104,214,0.12)' : undefined,
              }}
              onClick={() => setCode(g.code)}
            >
              <div className="fx-kpi-label">
                <b>{g.code}</b> · {g.name}
              </div>
              <div className="fx-kpi-value" style={{ fontSize: 17 }}>
                {g.outcome ? L.decision(g.outcome, g.outcome) : L.gateStatus(g.status, g.status)}
              </div>
              <div className="fx-kpi-foot">
                {t('gates.kpiFoot', { d: fmtDate(g.review_date), n: g.pending_count })}
              </div>
              <div style={{ marginTop: 8, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {Object.entries(g.tally).map(([k, v]) => (
                  <Tag key={k} tone={TONE[k] ?? 'gray'}>
                    {L.decision(k, k)} {v}
                  </Tag>
                ))}
              </div>
            </div>
          )
        })}
      </div>

      <Card
        title={`${active.code} · ${active.name} —— ${active.transition}`}
        extra={
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <span className="fx-muted">{t('gates.chair', { v: active.chair })}</span>
            <Tag tone={active.status === '已完成' ? 'green' : 'blue'}>
              {L.gateStatus(active.status, active.status)}
            </Tag>
          </div>
        }
      >
        <div className="fx-stat-strip">
          <div className="item">
            <span className="k">{t('gates.stat.reviewDate')}</span>
            <span className="v">{fmtDate(active.review_date)}</span>
          </div>
          <div className="item">
            <span className="k">{t('gates.stat.outcome')}</span>
            <span className="v">
              {active.outcome ? L.decision(active.outcome, active.outcome) : t('gates.stat.undecided')}
            </span>
          </div>
          <div className="item">
            <span className="k">{t('gates.stat.pending')}</span>
            <span className="v">{active.pending_count}</span>
          </div>
          <div className="item">
            <span className="k">{t('gates.stat.actions')}</span>
            <span className="v">{active.actions.length}</span>
          </div>
          <div className="item">
            <span className="k">{t('gates.stat.blockers')}</span>
            <span className="v" style={{ color: 'var(--fx-red)' }}>
              {active.actions.filter((a) => a.is_blocker && a.status !== '闭环').length}
            </span>
          </div>
        </div>
        {active.outcome_summary ? (
          <p className="fx-muted" style={{ marginBottom: 0 }}>{active.outcome_summary}</p>
        ) : null}
      </Card>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr' }}>
        <DecisionsPanel gate={active} canDecide={canDecide} onChanged={list.reload} />
        <ActionsPanel gate={active} canManage={canManage} onChanged={list.reload} />
      </div>

      {canManage ? <FinalizePanel gate={active} onChanged={list.reload} /> : null}
    </div>
  )
}

/* ---------------- decisions ---------------- */

function DecisionsPanel({
  gate, canDecide, onChanged,
}: {
  gate: GateReview
  canDecide: boolean
  onChanged: () => void
}) {
  const toast = useToast()
  const { t } = useTranslation()
  const L = useLabels()
  const members = useAsync(() => projectApi.members(), [])
  const [editing, setEditing] = useState(false)
  const [memberCode, setMemberCode] = useState('')
  const [decision, setDecision] = useState<Decision>('Go')
  const [comments, setComments] = useState('')
  const [busy, setBusy] = useState(false)

  const committee = (members.data?.items ?? []).filter(
    (m) => m.group_name === 'pmc' || m.group_name === 'customer',
  )

  const submit = async () => {
    if (!memberCode) {
      toast.err(t('gates.decisions.errMember'))
      return
    }
    setBusy(true)
    try {
      await gateApi.submitDecision(gate.id, { member_code: memberCode, decision, comments })
      toast.ok(t('gates.decisions.ok'))
      setEditing(false)
      setComments('')
      onChanged()
    } catch (e) {
      toast.err(t('gates.decisions.fail'), translateApiError(t, e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card
      title={t('gates.decisions.title', { n: gate.decisions.length })}
      extra={
        canDecide && gate.status !== '已完成' ? (
          <button className="fx-btn sm" onClick={() => setEditing(true)}>
            {t('gates.decisions.add')}
          </button>
        ) : null
      }
      bodyStyle={{ padding: 0 }}
    >
      <div className="fx-table-wrap" style={{ maxHeight: 340 }}>
        <table className="fx-table">
          <thead>
            <tr>
              <th>{t('gates.decisions.colMember')}</th>
              <th style={{ width: 110 }}>{t('gates.decisions.colDecision')}</th>
              <th>{t('gates.decisions.colComments')}</th>
              <th style={{ width: 100 }}>{t('gates.decisions.colSubmitted')}</th>
            </tr>
          </thead>
          <tbody>
            {gate.decisions.length === 0 ? (
              <tr>
                <td colSpan={4} className="fx-muted" style={{ textAlign: 'center' }}>
                  {t('gates.decisions.empty')}
                </td>
              </tr>
            ) : (
              gate.decisions.map((d) => (
                <tr key={d.id}>
                  <td>
                    <b>{d.member_name}</b>
                    <div className="fx-muted">{d.member_title}</div>
                  </td>
                  <td>
                    <Tag tone={TONE[d.decision] ?? 'gray'}>{L.decision(d.decision, d.decision)}</Tag>
                  </td>
                  <td className="fx-muted">{d.comments || '—'}</td>
                  <td className="fx-muted">
                    {d.submitted_at ? fmtDate(d.submitted_at) : t('gates.decisions.pendingSubmit')}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {editing ? (
        <Modal
          title={t('gates.decisions.modalTitle', { code: gate.code })}
          onClose={() => setEditing(false)}
          footer={
            <>
              <button className="fx-btn" onClick={() => setEditing(false)}>{t('gates.decisions.cancel')}</button>
              <button className="fx-btn primary" disabled={busy} onClick={submit}>
                {t('gates.decisions.submit')}
              </button>
            </>
          }
        >
          <div className="fx-field">
            <label>{t('gates.decisions.member')}</label>
            <select className="fx-select" value={memberCode} onChange={(e) => setMemberCode(e.target.value)}>
              <option value="">{t('gates.decisions.memberPlaceholder')}</option>
              {committee.map((m) => (
                <option key={m.member_code} value={m.member_code}>
                  {m.name} · {m.title}
                  （{m.group_name === 'customer' ? t('gates.decisions.customer') : t('gates.decisions.pmc')}）
                </option>
              ))}
            </select>
          </div>
          <div className="fx-field">
            <label>{t('gates.decisions.decision')}</label>
            <select className="fx-select" value={decision} onChange={(e) => setDecision(e.target.value as Decision)}>
              <option value="Go">{L.decision('Go', 'Go')}</option>
              <option value="Conditional Go">{L.decision('Conditional Go', 'Conditional Go')}</option>
              <option value="No-Go">{L.decision('No-Go', 'No-Go')}</option>
            </select>
          </div>
          <div className="fx-field">
            <label>{t('gates.decisions.comments')}</label>
            <textarea
              className="fx-textarea"
              rows={3}
              value={comments}
              onChange={(e) => setComments(e.target.value)}
              placeholder={t('gates.decisions.commentsPlaceholder')}
            />
          </div>
        </Modal>
      ) : null}
    </Card>
  )
}

/* ---------------- actions ---------------- */

function ActionsPanel({
  gate, canManage, onChanged,
}: {
  gate: GateReview
  canManage: boolean
  onChanged: () => void
}) {
  const toast = useToast()
  const { t } = useTranslation()
  const L = useLabels()
  const [editing, setEditing] = useState<GateActionItem | 'new' | null>(null)
  const [form, setForm] = useState({
    content: '', owner_role: '', due_date: '', is_blocker: false, status: '未闭环', related_wbs: '',
  })
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (editing === 'new') {
      setForm({ content: '', owner_role: '', due_date: '', is_blocker: false, status: '未闭环', related_wbs: '' })
    } else if (editing) {
      setForm({
        content: editing.content,
        owner_role: editing.owner_role,
        due_date: editing.due_date ?? '',
        is_blocker: editing.is_blocker,
        status: editing.status,
        related_wbs: editing.related_wbs,
      })
    }
  }, [editing])

  const save = async () => {
    if (!form.content.trim() || !form.owner_role.trim()) {
      toast.err(t('gates.actions.errRequired'))
      return
    }
    setBusy(true)
    try {
      await gateApi.upsertAction(gate.id, {
        seq_no: editing && editing !== 'new' ? editing.seq_no : undefined,
        content: form.content,
        owner_role: form.owner_role,
        due_date: form.due_date || null,
        is_blocker: form.is_blocker,
        status: form.status,
        related_wbs: form.related_wbs,
      })
      toast.ok(t('gates.actions.ok'))
      setEditing(null)
      onChanged()
    } catch (e) {
      toast.err(t('gates.actions.saveFail'), translateApiError(t, e))
    } finally {
      setBusy(false)
    }
  }

  const remove = async (id: number) => {
    try {
      await gateApi.deleteAction(id)
      toast.ok(t('gates.actions.deleted'))
      onChanged()
    } catch (e) {
      toast.err(t('gates.actions.deleteFail'), translateApiError(t, e))
    }
  }

  const cycle = async (a: GateActionItem) => {
    const next = a.status === '未闭环' ? '进行中' : a.status === '进行中' ? '闭环' : '未闭环'
    try {
      await gateApi.updateAction(a.id, next)
      onChanged()
    } catch (e) {
      toast.err(t('gates.actions.updateFail'), translateApiError(t, e))
    }
  }

  return (
    <Card
      title={t('gates.actions.title', { n: gate.actions.length })}
      extra={
        canManage ? (
          <button className="fx-btn sm" onClick={() => setEditing('new')}>
            {t('gates.actions.add')}
          </button>
        ) : null
      }
      bodyStyle={{ padding: 0 }}
    >
      <div className="fx-table-wrap" style={{ maxHeight: 340 }}>
        <table className="fx-table">
          <thead>
            <tr>
              <th style={{ width: 40 }}>{t('gates.actions.colSeq')}</th>
              <th>{t('gates.actions.colContent')}</th>
              <th style={{ width: 66 }}>{t('gates.actions.colOwner')}</th>
              <th style={{ width: 88 }}>{t('gates.actions.colDue')}</th>
              <th style={{ width: 62 }}>{t('gates.actions.colBlocker')}</th>
              <th style={{ width: 66 }}>{t('gates.actions.colStatus')}</th>
              {canManage ? <th style={{ width: 96 }}>{t('gates.actions.colActions')}</th> : null}
            </tr>
          </thead>
          <tbody>
            {gate.actions.length === 0 ? (
              <tr>
                <td colSpan={canManage ? 7 : 6} className="fx-muted" style={{ textAlign: 'center' }}>
                  {t('gates.actions.empty')}
                </td>
              </tr>
            ) : (
              gate.actions.map((a) => (
                <tr key={a.id}>
                  <td>{a.seq_no}</td>
                  <td>
                    {a.content}
                    {a.related_wbs ? <div className="fx-muted fx-mono">{a.related_wbs}</div> : null}
                  </td>
                  <td>{a.owner_role}</td>
                  <td>{fmtDate(a.due_date)}</td>
                  <td>
                    {a.is_blocker ? <Tag tone="red">{t('gates.actions.blockerTag')}</Tag> : <span className="fx-muted">—</span>}
                  </td>
                  <td>
                    <Tag tone={a.status === '闭环' ? 'green' : a.status === '进行中' ? 'blue' : 'gray'}>
                      {L.gateAction(a.status, a.status)}
                    </Tag>
                  </td>
                  {canManage ? (
                    <td>
                      <div style={{ display: 'flex', gap: 4 }}>
                        <button className="fx-btn sm" onClick={() => cycle(a)} title={t('gates.actions.cycleTitle')}>
                          ⇄
                        </button>
                        <button className="fx-btn sm" onClick={() => setEditing(a)}>{t('gates.actions.editShort')}</button>
                        <button className="fx-btn sm danger" onClick={() => remove(a.id)}>{t('gates.actions.deleteShort')}</button>
                      </div>
                    </td>
                  ) : null}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {editing ? (
        <Modal
          title={
            editing === 'new'
              ? t('gates.actions.modalNew', { code: gate.code })
              : t('gates.actions.modalEdit', { n: editing.seq_no })
          }
          onClose={() => setEditing(null)}
          footer={
            <>
              <button className="fx-btn" onClick={() => setEditing(null)}>{t('gates.actions.cancel')}</button>
              <button className="fx-btn primary" disabled={busy} onClick={save}>{t('gates.actions.save')}</button>
            </>
          }
        >
          <div className="fx-field">
            <label>{t('gates.actions.content')}</label>
            <textarea
              className="fx-textarea"
              rows={3}
              value={form.content}
              onChange={(e) => setForm({ ...form, content: e.target.value })}
            />
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
            <div className="fx-field">
              <label>{t('gates.actions.owner')}</label>
              <input
                className="fx-input"
                value={form.owner_role}
                onChange={(e) => setForm({ ...form, owner_role: e.target.value })}
                placeholder={t('gates.actions.ownerPlaceholder')}
              />
            </div>
            <div className="fx-field">
              <label>{t('gates.actions.due')}</label>
              <input
                className="fx-input"
                type="date"
                value={form.due_date}
                onChange={(e) => setForm({ ...form, due_date: e.target.value })}
              />
            </div>
            <div className="fx-field">
              <label>{t('gates.actions.status')}</label>
              <select
                className="fx-select"
                value={form.status}
                onChange={(e) => setForm({ ...form, status: e.target.value })}
              >
                <option value="未闭环">{L.gateAction('未闭环', '未闭环')}</option>
                <option value="进行中">{L.gateAction('进行中', '进行中')}</option>
                <option value="闭环">{L.gateAction('闭环', '闭环')}</option>
              </select>
            </div>
            <div className="fx-field">
              <label>{t('gates.actions.relatedWbs')}</label>
              <input
                className="fx-input"
                value={form.related_wbs}
                onChange={(e) => setForm({ ...form, related_wbs: e.target.value })}
              />
            </div>
          </div>
          <label style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <input
              type="checkbox"
              checked={form.is_blocker}
              onChange={(e) => setForm({ ...form, is_blocker: e.target.checked })}
            />
            {t('gates.actions.blocker')}
          </label>
        </Modal>
      ) : null}
    </Card>
  )
}

/* ---------------- finalize ---------------- */

function FinalizePanel({ gate, onChanged }: { gate: GateReview; onChanged: () => void }) {
  const { t } = useTranslation()
  const toast = useToast()
  const [summary, setSummary] = useState('')
  const [busy, setBusy] = useState(false)

  const blockers = gate.actions.filter((a) => a.is_blocker && a.status !== '闭环')

  const run = async () => {
    setBusy(true)
    try {
      await gateApi.finalize(gate.id, summary)
      toast.ok(t('gates.finalize.ok'))
      setSummary('')
      onChanged()
    } catch (e) {
      toast.err(t('gates.finalize.fail'), translateApiError(t, e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card title={t('gates.finalize.title')}>
      <div className="fx-stat-strip" style={{ marginBottom: 12 }}>
        <div className="item">
          <span className="k">{t('gates.finalize.pending')}</span>
          <span className="v">{gate.pending_count}</span>
        </div>
        <div className="item">
          <span className="k">{t('gates.finalize.openBlockers')}</span>
          <span className="v" style={{ color: blockers.length ? 'var(--fx-red)' : 'var(--fx-green)' }}>
            {blockers.length}
          </span>
        </div>
      </div>

      {gate.pending_count > 0 ? (
        <div className="fx-login-hint">{t('gates.finalize.pendingHint', { n: gate.pending_count })}</div>
      ) : blockers.length > 0 ? (
        <div className="fx-login-hint">{t('gates.finalize.blockerHint')}</div>
      ) : (
        <div className="fx-login-hint">{t('gates.finalize.readyHint')}</div>
      )}

      <div className="fx-field" style={{ marginTop: 12 }}>
        <label>{t('gates.finalize.summary')}</label>
        <textarea
          className="fx-textarea"
          rows={3}
          value={summary}
          onChange={(e) => setSummary(e.target.value)}
          placeholder={t('gates.finalize.summaryPlaceholder')}
        />
      </div>
      <button
        className="fx-btn primary"
        style={{ marginTop: 10 }}
        disabled={busy || gate.status === '已完成' || gate.pending_count > 0}
        onClick={run}
      >
        {gate.status === '已完成' ? t('gates.finalize.done') : t('gates.finalize.run')}
      </button>
    </Card>
  )
}
