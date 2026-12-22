import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { projectApi, taskApi } from '../api/endpoints'
import { useAsync, useDebounced } from '../hooks/useAsync'
import { useToast } from '../hooks/useToast'
import {
  Card, Empty, ErrorBox, Loading, Modal, StatusBadge, Tag, fmtDate, freshness,
} from '../components/ui'
import { useLabels } from '../i18n/labels'
import { translateApiError } from '../i18n/errors'
import type { Status, TaskDetail } from '../api/types'
import { useAuth } from '../hooks/useAuth'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { TaskCreateModal } from '../components/TaskCreateModal'

const STATUS_FILTERS: (Status | '')[] = ['', '绿', '黄', '红']
const NATURES = ['', '必须项', '关键项', '普通项']
const PRIORITIES = ['', 'P0', 'P1', 'P2']

export default function TasksView() {
  const { t } = useTranslation()
  const L = useLabels()
  const toast = useToast()
  const { user } = useAuth()
  const [status, setStatus] = useState<Status | ''>('')
  const [phase, setPhase] = useState('')
  const [owner, setOwner] = useState('')
  const [nature, setNature] = useState('')
  const [priority, setPriority] = useState('')
  const [keyword, setKeyword] = useState('')
  const q = useDebounced(keyword, 300)

  const [detailId, setDetailId] = useState<number | null>(null)
  const [creating, setCreating] = useState(false)
  const [deleting, setDeleting] = useState<{ id: number; wbs: string; name: string } | null>(null)
  const [busy, setBusy] = useState(false)

  const list = useAsync(
    () => taskApi.list({ status: status || undefined, phase_code: phase || undefined, owner_role: owner || undefined, nature: nature || undefined, priority: priority || undefined, keyword: q || undefined }),
    [status, phase, owner, nature, priority, q],
  )
  const phases = useAsync(() => projectApi.phases(), [])
  const owners = useAsync(() => projectApi.members(), [])

  const canWriteAny = user?.permissions.includes('task:write:any') ?? false
  const canCreate = user?.permissions.includes('task:create') ?? false
  const canDelete = user?.permissions.includes('task:delete') ?? false

  const rows = list.data?.items ?? []

  const reset = () => {
    setStatus('')
    setPhase('')
    setOwner('')
    setNature('')
    setPriority('')
    setKeyword('')
  }

  const doDelete = async () => {
    if (!deleting) return
    setBusy(true)
    try {
      await taskApi.remove(deleting.id)
      toast.ok(t('tasks.toast.deleted', { wbs: deleting.wbs }), t('tasks.toast.deletedDetail'))
      setDeleting(null)
      list.reload()
    } catch (e) {
      toast.err(t('tasks.toast.deleteFail'), translateApiError(t, e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fx-grid" style={{ gap: 14 }}>
      <Card
        title={t('tasks.filter.title')}
        extra={
          <div className="fx-toolbar">
            <button className="fx-btn sm" onClick={reset}>
              {t('common.reset')}
            </button>
            {canCreate ? (
              <button className="fx-btn sm primary" onClick={() => setCreating(true)} data-testid="task-add">
                {t('tasks.filter.add')}
              </button>
            ) : null}
          </div>
        }
      >
        <div className="fx-toolbar">
          <input
            className="fx-input"
            style={{ minWidth: 220 }}
            placeholder={t('tasks.filter.searchPlaceholder')}
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
          />
          <select className="fx-select" value={status} onChange={(e) => setStatus(e.target.value as Status | '')}>
            {STATUS_FILTERS.map((s) => (
              <option key={s || 'all'} value={s}>
                {s ? t('tasks.filter.statusOption', { v: L.status(s, s) }) : t('tasks.filter.allStatus')}
              </option>
            ))}
          </select>
          <select className="fx-select" value={phase} onChange={(e) => setPhase(e.target.value)}>
            <option value="">{t('tasks.filter.allPhases')}</option>
            {(phases.data?.items ?? []).map((p) => (
              <option key={p.phase_code} value={p.phase_code}>
                {p.phase_code}
              </option>
            ))}
          </select>
          <select className="fx-select" value={owner} onChange={(e) => setOwner(e.target.value)}>
            <option value="">{t('tasks.filter.allOwners')}</option>
            {(owners.data?.items ?? []).map((m) => (
              <option key={m.member_code} value={m.role_code}>
                {m.role_code} · {m.name}
              </option>
            ))}
          </select>
          <select className="fx-select" value={nature} onChange={(e) => setNature(e.target.value)}>
            {NATURES.map((n) => (
              <option key={n || 'all'} value={n}>
                {n ? L.nature(n, n) : t('tasks.filter.allNatures')}
              </option>
            ))}
          </select>
          <select className="fx-select" value={priority} onChange={(e) => setPriority(e.target.value)}>
            {PRIORITIES.map((p) => (
              <option key={p || 'all'} value={p}>
                {p || t('tasks.filter.allPriorities')}
              </option>
            ))}
          </select>

          <div className="fx-spacer" style={{ flex: 1 }} />
          {list.data ? (
            <div className="fx-stat-strip">
              <div className="item">
                <span className="k">{t('tasks.filter.hits')}</span>
                <span className="v">{list.data.total}</span>
              </div>
              <div className="item">
                <span className="k">{t('tasks.filter.ratio')}</span>
                <span className="v">
                  <span style={{ color: 'var(--fx-green)' }}>{list.data.status_counts.绿}</span>
                  {' / '}
                  <span style={{ color: 'var(--fx-yellow)' }}>{list.data.status_counts.黄}</span>
                  {' / '}
                  <span style={{ color: 'var(--fx-red)' }}>{list.data.status_counts.红}</span>
                </span>
              </div>
            </div>
          ) : null}
          {list.loading ? (
            <span className="fx-inline-loading"><span className="fx-spinner" />{t('tasks.filter.refreshing')}</span>
          ) : null}
        </div>
      </Card>

      <Card title={t('tasks.listTitle', { n: rows.length })} bodyStyle={{ padding: 0 }}>
        {list.loading && !list.data ? (
          <Loading />
        ) : list.error ? (
          <ErrorBox message={list.error} onRetry={list.reload} />
        ) : rows.length === 0 ? (
          <Empty text={t('tasks.listEmpty')} />
        ) : (
          <div className="fx-table-wrap" style={{ maxHeight: 'calc(100vh - 320px)' }}>
            <table className="fx-table">
              <thead>
                <tr>
                  <th style={{ width: 88 }}>{t('tasks.col.wbs')}</th>
                  <th style={{ width: 76 }}>{t('tasks.col.phase')}</th>
                  <th>{t('tasks.col.task')}</th>
                  <th style={{ width: 70 }}>{t('tasks.col.owner')}</th>
                  <th style={{ width: 62 }}>{t('tasks.col.nature')}</th>
                  <th style={{ width: 48 }}>{t('tasks.col.priority')}</th>
                  <th style={{ width: 92 }}>{t('tasks.col.due')}</th>
                  <th style={{ width: 62 }}>{t('tasks.col.evidence')}</th>
                  <th style={{ width: 62 }}>{t('tasks.col.approved')}</th>
                  <th style={{ width: 56 }}>{t('tasks.col.status')}</th>
                  <th style={{ width: 96 }}>{t('tasks.col.actions')}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((tk) => (
                  <tr key={tk.id} className="fx-row-clickable" onClick={() => setDetailId(tk.id)}>
                    <td className="fx-mono">{tk.wbs_code}</td>
                    <td className="fx-muted">{tk.phase_code}</td>
                    <td className="fx-ellipsis" title={tk.task_name}>{tk.task_name}</td>
                    <td>{tk.owner_role}</td>
                    <td className="fx-muted">{L.nature(tk.task_nature, tk.task_nature)}</td>
                    <td>
                      <Tag tone={tk.priority === 'P0' ? 'red' : tk.priority === 'P1' ? 'yellow' : 'gray'}>
                        {tk.priority}
                      </Tag>
                    </td>
                    <td>{fmtDate(tk.due_date)}</td>
                    <td>
                      {tk.evidence_uploaded ? t('backend.yesNo.yes') : <span className="fx-muted">{t('backend.yesNo.no')}</span>}
                    </td>
                    <td>{tk.approved ? t('backend.yesNo.yes') : <span className="fx-muted">{t('backend.yesNo.no')}</span>}</td>
                    <td>
                      <StatusBadge status={tk.status} />
                    </td>
                    <td onClick={(e) => e.stopPropagation()}>
                      {canDelete ? (
                        <button
                          className="fx-btn sm danger"
                          onClick={() =>
                            setDeleting({ id: tk.id, wbs: tk.wbs_code, name: tk.task_name })
                          }
                        >
                          {t('tasks.delete')}
                        </button>
                      ) : (
                        <span className="fx-muted">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {detailId != null ? (
        <TaskDetailModal
          id={detailId}
          canWriteAny={canWriteAny}
          canDelete={canDelete}
          roleCode={user?.role_code ?? ''}
          onClose={() => setDetailId(null)}
          onRequestDelete={(wbs, name) => {
            setDetailId(null)
            setDeleting({ id: detailId, wbs, name })
          }}
          onSaved={() => {
            list.reload()
            toast.ok(t('tasks.toast.updated'))
          }}
        />
      ) : null}

      {creating ? (
        <TaskCreateModal
          phases={phases.data?.items ?? []}
          members={owners.data?.items ?? []}
          onClose={() => setCreating(false)}
          onCreated={(tk) => {
            setCreating(false)
            list.reload()
            toast.ok(t('tasks.toast.created', { wbs: tk.wbs_code }), t('tasks.toast.createdDetail'))
          }}
        />
      ) : null}

      {deleting ? (
        <ConfirmDialog
          title={t('tasks.confirm.title')}
          danger
          busy={busy}
          confirmText={t('tasks.confirm.ok')}
          onCancel={() => setDeleting(null)}
          onConfirm={doDelete}
        >
          <div>
            {t('tasks.confirm.body')} <b>{deleting.wbs}</b> — {deleting.name}
          </div>
          <div className="fx-login-hint" style={{ marginTop: 10 }}>
            {t('tasks.confirm.hint')}
          </div>
        </ConfirmDialog>
      ) : null}
    </div>
  )
}

/* ---------------- detail modal ---------------- */

function TaskDetailModal({
  id, canWriteAny, canDelete, roleCode, onClose, onSaved, onRequestDelete,
}: {
  id: number
  canWriteAny: boolean
  canDelete: boolean
  roleCode: string
  onClose: () => void
  onSaved: () => void
  onRequestDelete: (wbs: string, name: string) => void
}) {
  const { t: tr } = useTranslation()
  const L = useLabels()
  const toast = useToast()
  const detail = useAsync(() => taskApi.detail(id), [id])
  const [busy, setBusy] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const t: TaskDetail | null = detail.data
  const writable = canWriteAny || (t ? t.owner_role === roleCode : false)

  const mutate = async (fn: () => Promise<unknown>, okMsg: string) => {
    setBusy(true)
    try {
      await fn()
      toast.ok(okMsg)
      detail.reload()
      onSaved()
    } catch (e) {
      toast.err(tr('tasks.toast.opFail'), translateApiError(tr, e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      title={t ? `${t.wbs_code} · ${t.task_name}` : tr('tasks.detail.title')}
      onClose={onClose}
      width={760}
      footer={
        <>
          {canDelete && t ? (
            <button
              className="fx-btn danger"
              disabled={busy}
              style={{ marginRight: 'auto' }}
              onClick={() => onRequestDelete(t.wbs_code, t.task_name)}
            >
              {tr('tasks.detail.deleteTask')}
            </button>
          ) : null}
          <button className="fx-btn" onClick={onClose}>{tr('tasks.detail.close')}</button>
          {writable && t ? (
            <>
              <button
                className="fx-btn"
                disabled={busy}
                onClick={() => mutate(() => taskApi.updateStatus(t.id, { evidence_uploaded: !t.evidence_uploaded }), tr('tasks.detail.evidenceUpdated'))}
              >
                {t.evidence_uploaded ? tr('tasks.detail.evidenceOff') : tr('tasks.detail.evidenceOn')}
              </button>
              <button
                className="fx-btn primary"
                disabled={busy}
                onClick={() => mutate(() => taskApi.updateStatus(t.id, { approved: !t.approved }), tr('tasks.detail.approveUpdated'))}
              >
                {t.approved ? tr('tasks.detail.approveOff') : tr('tasks.detail.approveOn')}
              </button>
            </>
          ) : null}
        </>
      }
    >
      {detail.loading ? (
        <Loading />
      ) : detail.error ? (
        <ErrorBox message={detail.error} onRetry={detail.reload} />
      ) : t ? (
        <>
          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
            <StatusBadge status={t.status} />
            <Tag tone="blue">{t.phase_code}</Tag>
            <Tag>{t.owner_role} · {t.support_roles}</Tag>
            <Tag tone={t.priority === 'P0' ? 'red' : 'gray'}>{t.priority}</Tag>
            <Tag>{L.nature(t.task_nature, t.task_nature)}</Tag>
            {t.deviation ? <Tag tone="yellow">{tr('tasks.detail.deviation')}</Tag> : null}
          </div>

          {!writable ? (
            <div className="fx-login-hint">
              {tr('tasks.detail.readonlyHint', { role: roleCode, owner: t.owner_role })}
            </div>
          ) : null}

          <table className="fx-table">
            <tbody>
              <tr><th style={{ width: 110 }}>{tr('tasks.detail.keyPoints')}</th><td>{t.key_points || '—'}</td></tr>
              <tr><th>{tr('tasks.detail.input')}</th><td>{t.input_desc || '—'}</td></tr>
              <tr><th>{tr('tasks.detail.output')}</th><td>{t.output_desc || '—'}</td></tr>
              <tr><th>APQP</th><td>{t.apqp_phase} / {t.apqp_element}</td></tr>
              <tr><th>{tr('tasks.detail.milestone')}</th><td>{t.milestone || '—'}</td></tr>
              <tr><th>{tr('tasks.detail.dueDate')}</th><td>{fmtDate(t.due_date)}</td></tr>
              {t.schedule ? (
                <tr>
                  <th>{tr('tasks.detail.schedule')}</th>
                  <td>
                    {tr('tasks.detail.scheduleValue', {
                      start: t.schedule.start_week,
                      end: t.schedule.end_week,
                      weeks: t.schedule.duration_weeks,
                    })}
                    <span className="fx-muted"> · {fmtDate(t.schedule.plan_start)} ~ {fmtDate(t.schedule.plan_end)}</span>
                  </td>
                </tr>
              ) : null}
              <tr>
                <th>{tr('tasks.detail.evidenceApproval')}</th>
                <td>
                  {tr('tasks.detail.evidenceState', {
                    v: t.evidence_uploaded ? tr('tasks.detail.uploaded') : tr('tasks.detail.notUploaded'),
                  })}
                  {' · '}
                  {tr('tasks.detail.approveState', {
                    v: t.approved ? tr('tasks.detail.approved') : tr('tasks.detail.notApproved'),
                  })}
                </td>
              </tr>
            </tbody>
          </table>

          {/* evidence */}
          <div>
            <div className="fx-card-title" style={{ marginBottom: 8 }}>
              {tr('tasks.detail.evidenceTitle', { n: t.evidences.length })}
            </div>
            {t.evidences.length === 0 ? (
              <div className="fx-muted">{tr('tasks.detail.evidenceEmpty')}</div>
            ) : (
              <div className="fx-list">
                {t.evidences.map((ev) => (
                  <div key={ev.id} className="fx-list-item" style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    <span className="fx-mono">{ev.file_name}</span>
                    <span className="fx-muted">{(ev.size_bytes / 1024).toFixed(1)} KB</span>
                    <span className="fx-muted">{ev.uploaded_by} · {freshness(ev.created_at)}</span>
                    {writable ? (
                      <button
                        className="fx-btn sm danger"
                        style={{ marginLeft: 'auto' }}
                        disabled={busy}
                        onClick={() => mutate(() => taskApi.deleteEvidence(ev.id), tr('tasks.detail.evidenceDeleted'))}
                      >
                        {tr('tasks.delete')}
                      </button>
                    ) : null}
                  </div>
                ))}
              </div>
            )}

            {writable ? (
              <div style={{ marginTop: 10, display: 'flex', gap: 8, alignItems: 'center' }}>
                <input
                  ref={fileRef}
                  type="file"
                  style={{ display: 'none' }}
                  onChange={(e) => {
                    const f = e.target.files?.[0]
                    if (!f) return
                    void mutate(() => taskApi.uploadEvidence(t.id, f), tr('tasks.detail.uploadedFile', { name: f.name }))
                    e.target.value = ''
                  }}
                />
                <button className="fx-btn sm" disabled={busy} onClick={() => fileRef.current?.click()}>
                  {tr('tasks.detail.uploadBtn')}
                </button>
                <span className="fx-muted">{tr('tasks.detail.uploadHint')}</span>
              </div>
            ) : null}
          </div>

          {/* history */}
          <div>
            <div className="fx-card-title" style={{ marginBottom: 8 }}>
              {tr('tasks.detail.historyTitle', { n: t.history.length })}
            </div>
            {t.history.length === 0 ? (
              <div className="fx-muted">{tr('tasks.detail.historyEmpty')}</div>
            ) : (
              <table className="fx-table">
                <thead>
                  <tr>
                    <th>{tr('tasks.detail.historyField')}</th>
                    <th>{tr('tasks.detail.historyOld')}</th>
                    <th>{tr('tasks.detail.historyNew')}</th>
                    <th>{tr('tasks.detail.historyOperator')}</th>
                    <th>{tr('tasks.detail.historyTime')}</th>
                  </tr>
                </thead>
                <tbody>
                  {t.history.map((h, i) => (
                    <tr key={i}>
                      <td>{L.historyField(h.field, h.field)}</td>
                      <td className="fx-muted">{h.old_value || '—'}</td>
                      <td>{h.new_value || '—'}</td>
                      <td>{h.operator}</td>
                      <td className="fx-muted">{freshness(h.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      ) : null}
    </Modal>
  )
}
