import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { launchApi, type LaunchTaskPayload } from '../api/endpoints'
import { useAsync } from '../hooks/useAsync'
import { useToast } from '../hooks/useToast'
import { Card, ErrorBox, Kpi, Loading, Modal, StatusBadge, Tag } from '../components/ui'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { useLabels } from '../i18n/labels'
import { translateApiError } from '../i18n/errors'
import type { LaunchTask, Nature, Priority, Status } from '../api/types'
import { useAuth } from '../hooks/useAuth'

const NATURES = ['必须项', '关键项', '普通项']
const PRIORITIES = ['P0', 'P1', 'P2']
const STATUSES: Status[] = ['绿', '黄', '红']

export default function LaunchView() {
  const { t } = useTranslation()
  const L = useLabels()
  const toast = useToast()
  const { user } = useAuth()
  const [statusFilter, setStatusFilter] = useState<Status | ''>('')
  const [ownerFilter, setOwnerFilter] = useState('')
  const [tab, setTab] = useState<'list' | 'dispatch'>('list')

  const [editing, setEditing] = useState<LaunchTask | null>(null)
  const [creating, setCreating] = useState(false)
  const [deleting, setDeleting] = useState<LaunchTask | null>(null)
  const [busy, setBusy] = useState(false)

  const list = useAsync(
    () => launchApi.tasks({ status: statusFilter || undefined, owner_role: ownerFilter || undefined }),
    [statusFilter, ownerFilter],
  )
  const dispatch = useAsync(() => launchApi.dispatch(), [])

  const canCreate = user?.permissions.includes('launch:create') ?? false
  const canDelete = user?.permissions.includes('launch:delete') ?? false
  const canWrite = user?.permissions.includes('launch:write') ?? false

  const counts = list.data?.status_counts

  const doDelete = async () => {
    if (!deleting) return
    setBusy(true)
    try {
      await launchApi.removeTask(deleting.id)
      toast.ok(t('launch.toast.deleted', { wbs: deleting.wbs_code }), t('launch.toast.deletedDetail'))
      setDeleting(null)
      list.reload()
      dispatch.reload()
    } catch (e) {
      toast.err(t('launch.toast.deleteFail'), translateApiError(t, e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fx-grid" style={{ gap: 14 }}>
      <div className="fx-kpi-row">
        <Kpi label={t('launch.kpi.total')} value={counts?.total ?? '—'} tone="brand" foot={t('launch.kpi.totalFoot')} />
        <Kpi label={t('launch.kpi.green')} value={counts?.绿 ?? '—'} tone="green" />
        <Kpi label={t('launch.kpi.yellow')} value={counts?.黄 ?? '—'} tone="yellow" />
        <Kpi label={t('launch.kpi.red')} value={counts?.红 ?? '—'} tone="red" />
        <Kpi label={t('launch.kpi.owners')} value={dispatch.data?.total_owners ?? '—'} foot={t('launch.kpi.ownersFoot')} />
      </div>

      <div className="fx-tabs">
        <button className={`fx-tab ${tab === 'list' ? 'active' : ''}`} onClick={() => setTab('list')}>
          {t('launch.tab.list')}
        </button>
        <button className={`fx-tab ${tab === 'dispatch' ? 'active' : ''}`} onClick={() => setTab('dispatch')}>
          {t('launch.tab.dispatch')}
        </button>
      </div>

      {tab === 'list' ? (
        <Card
          title={t('launch.cardList')}
          extra={
            <div className="fx-toolbar">
              <select className="fx-select" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value as Status | '')}>
                <option value="">{t('launch.filter.allStatus')}</option>
                <option value="绿">{L.status('绿', '绿')}</option>
                <option value="黄">{L.status('黄', '黄')}</option>
                <option value="红">{L.status('红', '红')}</option>
              </select>
              <select className="fx-select" value={ownerFilter} onChange={(e) => setOwnerFilter(e.target.value)}>
                <option value="">{t('launch.filter.allOwners')}</option>
                {(dispatch.data?.groups ?? []).map((g) => (
                  <option key={g.owner_role} value={g.owner_role}>
                    {g.owner_role}
                  </option>
                ))}
              </select>
              {canCreate ? (
                <button className="fx-btn sm primary" onClick={() => setCreating(true)} data-testid="launch-add">
                  {t('launch.filter.add')}
                </button>
              ) : null}
            </div>
          }
          bodyStyle={{ padding: 0 }}
        >
          {list.loading && !list.data ? (
            <Loading text={t('launch.loading')} />
          ) : list.error ? (
            <ErrorBox message={list.error} onRetry={list.reload} />
          ) : (
            <div className="fx-table-wrap" style={{ maxHeight: 'calc(100vh - 400px)' }}>
              <table className="fx-table">
                <thead>
                  <tr>
                    <th style={{ width: 88 }}>{t('launch.col.wbs')}</th>
                    <th>{t('launch.col.task')}</th>
                    <th style={{ width: 70 }}>{t('launch.col.owner')}</th>
                    <th style={{ width: 96 }}>{t('launch.col.window')}</th>
                    <th style={{ width: 62 }}>{t('launch.col.nature')}</th>
                    <th style={{ width: 48 }}>{t('launch.col.priority')}</th>
                    <th style={{ width: 110 }}>{t('launch.col.milestone')}</th>
                    <th style={{ width: 56 }}>{t('launch.col.status')}</th>
                    <th style={{ width: 170 }}>{t('launch.col.actions')}</th>
                  </tr>
                </thead>
                <tbody>
                  {(list.data?.items ?? []).map((tk) => (
                    <tr key={tk.id}>
                      <td className="fx-mono">{tk.wbs_code}</td>
                      <td className="fx-ellipsis" title={tk.task_name}>{tk.task_name}</td>
                      <td>{tk.owner_role}</td>
                      <td>{tk.week_window || `W${tk.start_week}–W${tk.end_week}`}</td>
                      <td className="fx-muted">{L.nature(tk.task_nature, tk.task_nature)}</td>
                      <td>
                        <Tag tone={tk.priority === 'P0' ? 'red' : tk.priority === 'P1' ? 'yellow' : 'gray'}>
                          {tk.priority}
                        </Tag>
                      </td>
                      <td className="fx-muted fx-ellipsis" title={tk.milestone}>{tk.milestone || '—'}</td>
                      <td>
                        <StatusBadge status={tk.status} />
                      </td>
                      <td>
                        <div className="fx-toolbar">
                          <select
                            className="fx-select"
                            style={{ padding: '3px 6px', fontSize: 12 }}
                            value={tk.status}
                            disabled={!canWrite}
                            onChange={async (e) => {
                              const next = e.target.value as Status
                              try {
                                await launchApi.updateStatus(tk.id, next)
                                toast.ok(t('launch.toast.statusUpdated', { wbs: tk.wbs_code, v: L.status(next, next) }))
                                list.reload()
                              } catch (err) {
                                toast.err(t('launch.toast.updateFail'), translateApiError(t, err))
                              }
                            }}
                          >
                            {STATUSES.map((s) => (
                              <option key={s} value={s}>{L.status(s, s)}</option>
                            ))}
                          </select>
                          {canWrite ? (
                            <button className="fx-btn sm" onClick={() => setEditing(tk)}>
                              {t('launch.edit')}
                            </button>
                          ) : null}
                          {canDelete ? (
                            <button className="fx-btn sm danger" onClick={() => setDeleting(tk)}>
                              {t('launch.delete')}
                            </button>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      ) : (
        <Card title={t('launch.cardDispatch')} bodyStyle={{ padding: 0 }}>
          {dispatch.loading ? (
            <Loading text={t('launch.loading')} />
          ) : dispatch.error ? (
            <ErrorBox message={dispatch.error} onRetry={dispatch.reload} />
          ) : (
            <div className="fx-table-wrap">
              <table className="fx-table">
                <thead>
                  <tr>
                    <th style={{ width: 90 }}>{t('launch.dispatchCol.owner')}</th>
                    <th style={{ width: 70 }}>{t('launch.dispatchCol.count')}</th>
                    <th style={{ width: 170 }}>{t('launch.dispatchCol.ratio')}</th>
                    <th>{t('launch.dispatchCol.tasks')}</th>
                  </tr>
                </thead>
                <tbody>
                  {(dispatch.data?.groups ?? []).map((g) => (
                    <tr key={g.owner_role}>
                      <td>
                        <b>{g.owner_role}</b>
                      </td>
                      <td>{g.total}</td>
                      <td>
                        <span style={{ color: 'var(--fx-green)' }}>{g.status_counts.绿}</span>
                        {' / '}
                        <span style={{ color: 'var(--fx-yellow)' }}>{g.status_counts.黄}</span>
                        {' / '}
                        <span style={{ color: 'var(--fx-red)' }}>{g.status_counts.红}</span>
                      </td>
                      <td>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
                          {g.tasks.map((tk) => (
                            <Tag key={tk.id} tone={tk.status === '绿' ? 'green' : tk.status === '黄' ? 'yellow' : 'red'}>
                              {tk.wbs_code}
                            </Tag>
                          ))}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      {creating ? (
        <LaunchTaskModal
          title={t('launch.modal.createTitle')}
          onClose={() => setCreating(false)}
          onSaved={() => {
            setCreating(false)
            list.reload()
            dispatch.reload()
            toast.ok(t('launch.toast.created'))
          }}
        />
      ) : null}

      {editing ? (
        <LaunchTaskModal
          title={t('launch.modal.editTitle', { wbs: editing.wbs_code })}
          initial={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            list.reload()
            dispatch.reload()
            toast.ok(t('launch.toast.updated'))
          }}
        />
      ) : null}

      {deleting ? (
        <ConfirmDialog
          title={t('launch.confirm.title')}
          danger
          busy={busy}
          confirmText={t('launch.confirm.ok')}
          onCancel={() => setDeleting(null)}
          onConfirm={doDelete}
        >
          <div>
            {t('launch.confirm.body')} <b>{deleting.wbs_code}</b> — {deleting.task_name}
          </div>
          <div className="fx-login-hint" style={{ marginTop: 10 }}>
            {t('launch.confirm.hint')}
          </div>
        </ConfirmDialog>
      ) : null}
    </div>
  )
}

/* ---------------- create / edit modal ---------------- */

function LaunchTaskModal({
  title, initial, onClose, onSaved,
}: {
  title: string
  initial?: LaunchTask
  onClose: () => void
  onSaved: () => void
}) {
  const toast = useToast()
  const { t } = useTranslation()
  const L = useLabels()
  const [busy, setBusy] = useState(false)
  const isEdit = Boolean(initial)

  const [form, setForm] = useState({
    wbs_code: initial?.wbs_code ?? '',
    task_name: initial?.task_name ?? '',
    owner_role: initial?.owner_role ?? 'PML',
    task_nature: initial?.task_nature ?? '普通项',
    priority: initial?.priority ?? 'P2',
    status: initial?.status ?? ('红' as Status),
    milestone: initial?.milestone && initial.milestone !== '—' ? initial.milestone : '',
    start_week: initial ? String(initial.start_week) : '1',
    end_week: initial ? String(initial.end_week) : '1',
  })

  const set = <K extends keyof typeof form>(k: K, v: (typeof form)[K]) =>
    setForm((prev) => ({ ...prev, [k]: v }))

  const submit = async () => {
    if (!form.wbs_code.trim()) return toast.err(t('launch.modal.errWbs'))
    if (!form.task_name.trim()) return toast.err(t('launch.modal.errName'))
    if (!form.owner_role.trim()) return toast.err(t('launch.modal.errOwner'))

    const sw = Number(form.start_week || 1)
    const ew = Number(form.end_week || sw)
    if (sw < 1) return toast.err(t('launch.modal.errStartWeek'))
    if (ew < sw) return toast.err(t('launch.modal.errEndWeek'))

    const payload: LaunchTaskPayload = {
      wbs_code: form.wbs_code.trim(),
      task_name: form.task_name.trim(),
      owner_role: form.owner_role.trim(),
      task_nature: form.task_nature,
      priority: form.priority,
      status: form.status,
      milestone: form.milestone,
      start_week: sw,
      end_week: ew,
      week_window: `W${sw}-W${ew}`,
    }

    setBusy(true)
    try {
      if (isEdit && initial) {
        await launchApi.patchTask(initial.id, payload)
      } else {
        await launchApi.createTask(payload)
      }
      onSaved()
    } catch (e) {
      toast.err(t('launch.toast.saveFail'), translateApiError(t, e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      title={title}
      width={660}
      onClose={onClose}
      footer={
        <>
          <button className="fx-btn" onClick={onClose} disabled={busy}>{t('launch.modal.cancel')}</button>
          <button className="fx-btn primary" onClick={submit} disabled={busy} data-testid="launch-save">
            {busy
              ? t('launch.modal.saving')
              : isEdit
                ? t('launch.modal.save')
                : t('launch.modal.createSubmit')}
          </button>
        </>
      }
    >
      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 2fr', gap: 12 }}>
        <div className="fx-field">
          <label>{t('launch.modal.wbs')}</label>
          <input className="fx-input" value={form.wbs_code} onChange={(e) => set('wbs_code', e.target.value)} />
        </div>
        <div className="fx-field">
          <label>{t('launch.modal.name')}</label>
          <input className="fx-input" value={form.task_name} onChange={(e) => set('task_name', e.target.value)} />
        </div>
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr 1fr 1fr', gap: 12 }}>
        <div className="fx-field">
          <label>{t('launch.modal.owner')}</label>
          <input className="fx-input" value={form.owner_role} onChange={(e) => set('owner_role', e.target.value)} />
        </div>
        <div className="fx-field">
          <label>{t('launch.modal.nature')}</label>
          <select className="fx-select" value={form.task_nature} onChange={(e) => set('task_nature', e.target.value as Nature)}>
            {NATURES.map((n) => (
              <option key={n} value={n}>{L.nature(n, n)}</option>
            ))}
          </select>
        </div>
        <div className="fx-field">
          <label>{t('launch.modal.priority')}</label>
          <select className="fx-select" value={form.priority} onChange={(e) => set('priority', e.target.value as Priority)}>
            {PRIORITIES.map((p) => (
              <option key={p} value={p}>{p}</option>
            ))}
          </select>
        </div>
        <div className="fx-field">
          <label>{t('launch.modal.status')}</label>
          <select className="fx-select" value={form.status} onChange={(e) => set('status', e.target.value as Status)}>
            {STATUSES.map((s) => (
              <option key={s} value={s}>{L.status(s, s)}</option>
            ))}
          </select>
        </div>
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr 2fr', gap: 12 }}>
        <div className="fx-field">
          <label>{t('launch.modal.startWeek')}</label>
          <input className="fx-input" type="number" min={1} value={form.start_week} onChange={(e) => set('start_week', e.target.value)} />
        </div>
        <div className="fx-field">
          <label>{t('launch.modal.endWeek')}</label>
          <input className="fx-input" type="number" min={1} value={form.end_week} onChange={(e) => set('end_week', e.target.value)} />
        </div>
        <div className="fx-field">
          <label>{t('launch.modal.milestone')}</label>
          <input className="fx-input" placeholder={t('launch.modal.phMilestone')} value={form.milestone} onChange={(e) => set('milestone', e.target.value)} />
        </div>
      </div>

      <div className="fx-login-hint">
        {t('launch.modal.hint')}
      </div>
    </Modal>
  )
}
