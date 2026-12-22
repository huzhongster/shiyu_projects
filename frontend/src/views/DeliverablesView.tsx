import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { launchApi } from '../api/endpoints'
import { useAsync } from '../hooks/useAsync'
import { useToast } from '../hooks/useToast'
import { Card, Empty, ErrorBox, Kpi, Loading, Modal, StatusBadge, Tag } from '../components/ui'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { useLabels } from '../i18n/labels'
import { translateApiError } from '../i18n/errors'
import type { Deliverable, DeliverableStatus } from '../api/types'
import { useAuth } from '../hooks/useAuth'

const STATUSES: DeliverableStatus[] = ['绿', '黄', '红', '进行中', '待评审', '未开始']

export default function DeliverablesView() {
  const { t } = useTranslation()
  const L = useLabels()
  const toast = useToast()
  const { user } = useAuth()
  const [track, setTrack] = useState<'project' | 'launch' | ''>('')

  const [editing, setEditing] = useState<Deliverable | null>(null)
  const [creating, setCreating] = useState(false)
  const [deleting, setDeleting] = useState<Deliverable | null>(null)
  const [busy, setBusy] = useState(false)

  const list = useAsync(() => launchApi.deliverables(track || undefined), [track])
  const items = list.data?.items ?? []

  const canCreate = user?.permissions.includes('deliverable:create') ?? false
  const canDelete = user?.permissions.includes('deliverable:delete') ?? false
  const canWrite = user?.permissions.includes('deliverable:write') ?? false

  const counts = items.reduce<Record<string, number>>((acc, d) => {
    acc[d.status] = (acc[d.status] ?? 0) + 1
    return acc
  }, {})

  const doDelete = async () => {
    if (!deleting) return
    setBusy(true)
    try {
      await launchApi.removeDeliverable(deleting.id)
      toast.ok(t('deliverables.toast.deleted', { name: deleting.name }), t('deliverables.toast.deletedDetail'))
      setDeleting(null)
      list.reload()
    } catch (e) {
      toast.err(t('deliverables.toast.deleteFail'), translateApiError(t, e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fx-grid" style={{ gap: 14 }}>
      <div className="fx-kpi-row">
        <Kpi label={t('deliverables.kpi.total')} value={list.data?.total ?? '—'} tone="brand" />
        <Kpi
          label={t('deliverables.kpi.done')}
          value={(counts.绿 ?? 0) + (counts.黄 ?? 0)}
          tone="green"
          foot={t('deliverables.kpi.doneFoot')}
        />
        <Kpi label={t('deliverables.kpi.red')} value={counts.红 ?? 0} tone="red" />
        <Kpi label={t('deliverables.kpi.pendingReview')} value={counts.待评审 ?? 0} tone="yellow" />
        <Kpi label={t('deliverables.kpi.notStarted')} value={counts.未开始 ?? 0} />
      </div>

      <Card
        title={t('deliverables.cardTitle')}
        extra={
          <div className="fx-toolbar">
            <select className="fx-select" value={track} onChange={(e) => setTrack(e.target.value as 'project' | 'launch' | '')}>
              <option value="">{t('deliverables.allTracks')}</option>
              <option value="project">{t('deliverables.trackOptionProject')}</option>
              <option value="launch">{t('deliverables.trackOptionLaunch')}</option>
            </select>
            {canCreate ? (
              <button className="fx-btn sm primary" onClick={() => setCreating(true)} data-testid="deliverable-add">
                {t('deliverables.add')}
              </button>
            ) : null}
          </div>
        }
        bodyStyle={{ padding: 0 }}
      >
        {list.loading && !list.data ? (
          <Loading text={t('deliverables.loading')} />
        ) : list.error ? (
          <ErrorBox message={list.error} onRetry={list.reload} />
        ) : items.length === 0 ? (
          <Empty text={t('deliverables.empty')} />
        ) : (
          <div className="fx-table-wrap" style={{ maxHeight: 'calc(100vh - 380px)' }}>
            <table className="fx-table">
              <thead>
                <tr>
                  <th style={{ width: 70 }}>{t('deliverables.col.track')}</th>
                  <th style={{ width: 88 }}>{t('deliverables.col.wbs')}</th>
                  <th>{t('deliverables.col.name')}</th>
                  <th style={{ width: 70 }}>{t('deliverables.col.owner')}</th>
                  <th style={{ width: 150 }}>{t('deliverables.col.verification')}</th>
                  <th style={{ width: 110 }}>{t('deliverables.col.milestone')}</th>
                  <th style={{ width: 56 }}>{t('deliverables.col.status')}</th>
                  <th style={{ width: 170 }}>{t('deliverables.col.actions')}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((d) => (
                  <tr key={`${d.track}-${d.id}`}>
                    <td>
                      <Tag tone={d.track === 'project' ? 'blue' : 'green'}>
                        {d.track === 'project' ? t('deliverables.trackTag.project') : t('deliverables.trackTag.launch')}
                      </Tag>
                    </td>
                    <td className="fx-mono">{d.wbs_code}</td>
                    <td>{d.name}</td>
                    <td>{d.owner_role}</td>
                    <td className="fx-muted fx-ellipsis" title={d.verification}>{d.verification || '—'}</td>
                    <td className="fx-muted fx-ellipsis" title={d.milestone}>{d.milestone || '—'}</td>
                    <td>
                      <StatusBadge status={d.status} />
                    </td>
                    <td>
                      <div className="fx-toolbar">
                        <select
                          className="fx-select"
                          style={{ padding: '3px 6px', fontSize: 12 }}
                          value={d.status}
                          disabled={!canWrite}
                          onChange={async (e) => {
                            try {
                              await launchApi.patchDeliverable(d.id, { status: e.target.value as DeliverableStatus })
                              toast.ok(t('deliverables.toast.statusUpdated'))
                              list.reload()
                            } catch (err) {
                              toast.err(t('deliverables.toast.updateFail'), translateApiError(t, err))
                            }
                          }}
                        >
                          {STATUSES.map((s) => (
                            <option key={s} value={s}>
                              {L.deliverable(s, s)}
                            </option>
                          ))}
                        </select>
                        {canWrite ? (
                          <button className="fx-btn sm" onClick={() => setEditing(d)}>
                            {t('deliverables.edit')}
                          </button>
                        ) : null}
                        {canDelete ? (
                          <button className="fx-btn sm danger" onClick={() => setDeleting(d)}>
                            {t('deliverables.delete')}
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

      {creating ? (
        <DeliverableModal
          title={t('deliverables.modal.createTitle')}
          onClose={() => setCreating(false)}
          onSaved={() => {
            setCreating(false)
            list.reload()
            toast.ok(t('deliverables.toast.created'))
          }}
        />
      ) : null}

      {editing ? (
        <DeliverableModal
          title={t('deliverables.modal.editTitle', { name: editing.name })}
          initial={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            list.reload()
            toast.ok(t('deliverables.toast.updated'))
          }}
        />
      ) : null}

      {deleting ? (
        <ConfirmDialog
          title={t('deliverables.confirm.title')}
          danger
          busy={busy}
          confirmText={t('deliverables.confirm.ok')}
          onCancel={() => setDeleting(null)}
          onConfirm={doDelete}
        >
          <div>
            {t('deliverables.confirm.body')} <b>{deleting.name}</b>
            （{deleting.track === 'project' ? t('deliverables.trackOptionProject') : t('deliverables.trackOptionLaunch')}）
          </div>
          <div className="fx-login-hint" style={{ marginTop: 10 }}>
            {t('deliverables.confirm.hint')}
          </div>
        </ConfirmDialog>
      ) : null}
    </div>
  )
}

/* ---------------- create / edit modal ---------------- */

function DeliverableModal({
  title, initial, onClose, onSaved,
}: {
  title: string
  initial?: Deliverable
  onClose: () => void
  onSaved: () => void
}) {
  const toast = useToast()
  const { t } = useTranslation()
  const L = useLabels()
  const [busy, setBusy] = useState(false)
  const isEdit = Boolean(initial)

  const [form, setForm] = useState({
    name: initial?.name ?? '',
    owner_role: initial?.owner_role ?? 'PDL',
    track: (initial?.track ?? 'project') as 'project' | 'launch',
    wbs_code: initial?.wbs_code ?? '',
    verification: initial?.verification ?? '',
    milestone: initial?.milestone ?? '',
    status: (initial?.status ?? '未开始') as DeliverableStatus,
  })

  const set = <K extends keyof typeof form>(k: K, v: (typeof form)[K]) =>
    setForm((prev) => ({ ...prev, [k]: v }))

  const submit = async () => {
    if (!form.name.trim()) return toast.err(t('deliverables.modal.errName'))
    if (!form.owner_role.trim()) return toast.err(t('deliverables.modal.errOwner'))

    setBusy(true)
    try {
      if (isEdit && initial) {
        await launchApi.patchDeliverable(initial.id, {
          name: form.name.trim(),
          owner_role: form.owner_role.trim(),
          track: form.track,
          wbs_code: form.wbs_code,
          verification: form.verification,
          milestone: form.milestone,
          status: form.status,
        })
      } else {
        await launchApi.createDeliverable({
          name: form.name.trim(),
          owner_role: form.owner_role.trim(),
          track: form.track,
          wbs_code: form.wbs_code,
          verification: form.verification,
          milestone: form.milestone,
          status: form.status,
        })
      }
      onSaved()
    } catch (e) {
      toast.err(t('deliverables.toast.saveFail'), translateApiError(t, e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      title={title}
      width={640}
      onClose={onClose}
      footer={
        <>
          <button className="fx-btn" onClick={onClose} disabled={busy}>{t('deliverables.modal.cancel')}</button>
          <button className="fx-btn primary" onClick={submit} disabled={busy} data-testid="deliverable-save">
            {busy
              ? t('deliverables.modal.saving')
              : isEdit
                ? t('deliverables.modal.save')
                : t('deliverables.modal.createSubmit')}
          </button>
        </>
      }
    >
      <div className="fx-field">
        <label>{t('deliverables.modal.name')}</label>
        <input className="fx-input" value={form.name} onChange={(e) => set('name', e.target.value)} />
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr 1fr', gap: 12 }}>
        <div className="fx-field">
          <label>{t('deliverables.modal.owner')}</label>
          <input className="fx-input" value={form.owner_role} onChange={(e) => set('owner_role', e.target.value)} />
        </div>
        <div className="fx-field">
          <label>{t('deliverables.modal.track')}</label>
          <select className="fx-select" value={form.track} onChange={(e) => set('track', e.target.value as 'project' | 'launch')}>
            <option value="project">{t('deliverables.trackOptionProject')}</option>
            <option value="launch">{t('deliverables.trackOptionLaunch')}</option>
          </select>
        </div>
        <div className="fx-field">
          <label>{t('deliverables.modal.status')}</label>
          <select className="fx-select" value={form.status} onChange={(e) => set('status', e.target.value as DeliverableStatus)}>
            {STATUSES.map((s) => (
              <option key={s} value={s}>{L.deliverable(s, s)}</option>
            ))}
          </select>
        </div>
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr 1fr', gap: 12 }}>
        <div className="fx-field">
          <label>{t('deliverables.modal.wbs')}</label>
          <input className="fx-input" placeholder={t('deliverables.modal.phWbs')} value={form.wbs_code} onChange={(e) => set('wbs_code', e.target.value)} />
        </div>
        <div className="fx-field">
          <label>{t('deliverables.modal.verification')}</label>
          <input className="fx-input" placeholder={t('deliverables.modal.phVerification')} value={form.verification} onChange={(e) => set('verification', e.target.value)} />
        </div>
        <div className="fx-field">
          <label>{t('deliverables.modal.milestone')}</label>
          <input className="fx-input" placeholder={t('deliverables.modal.phMilestone')} value={form.milestone} onChange={(e) => set('milestone', e.target.value)} />
        </div>
      </div>
    </Modal>
  )
}
