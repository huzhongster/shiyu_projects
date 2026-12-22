import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { meetingApi, type MeetingPayload } from '../api/endpoints'
import { useAsync } from '../hooks/useAsync'
import { useToast } from '../hooks/useToast'
import { Card, ErrorBox, Loading, Modal, Tag, fmtDate, freshness } from '../components/ui'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { useLabels } from '../i18n/labels'
import { translateApiError } from '../i18n/errors'
import type { Meeting } from '../api/types'
import { useAuth } from '../hooks/useAuth'

const SCOPES = ['team', 'all', 'launch_team', 'launch_all', 'pmc']

const STATES = ['计划中', '待召开', '已召开', '已取消']

export default function MeetingsView() {
  const { t } = useTranslation()
  const L = useLabels()
  const toast = useToast()
  const { user } = useAuth()
  const [track, setTrack] = useState<'project' | 'launch' | ''>('')
  const meetings = useAsync(() => meetingApi.list(track || undefined), [track])
  const invitations = useAsync(() => meetingApi.invitations(), [])
  const [inviteFor, setInviteFor] = useState<Meeting | null>(null)

  const [editing, setEditing] = useState<Meeting | null>(null)
  const [creating, setCreating] = useState(false)
  const [deleting, setDeleting] = useState<Meeting | null>(null)
  const [busy, setBusy] = useState(false)

  const canCreate = user?.permissions.includes('meeting:create') ?? false
  const canDelete = user?.permissions.includes('meeting:delete') ?? false
  const canWrite = user?.permissions.includes('meeting:write') ?? false

  const doDelete = async () => {
    if (!deleting) return
    setBusy(true)
    try {
      await meetingApi.remove(deleting.id)
      toast.ok(
        t('meetings.toast.deleted', { title: deleting.title }),
        t('meetings.toast.deletedDetail'),
      )
      setDeleting(null)
      meetings.reload()
    } catch (e) {
      toast.err(t('meetings.toast.deleteFail'), translateApiError(t, e))
    } finally {
      setBusy(false)
    }
  }

  const stateTone = (state: string): 'gray' | 'blue' | 'red' | 'green' | 'yellow' => {
    if (state === '已取消') return 'red'
    if (state === '已召开') return 'gray'
    if (state === '待召开' || state === '即将召开') return 'blue'
    if (state === '待确认') return 'yellow'
    return 'green'
  }

  return (
    <div className="fx-meetings">
      <Card
        title={t('meetings.cardTitle')}
        extra={
          <div className="fx-toolbar">
            <select
              className="fx-select"
              value={track}
              onChange={(e) => setTrack(e.target.value as 'project' | 'launch' | '')}
            >
              <option value="">{t('meetings.allTracks')}</option>
              <option value="project">{t('meetings.trackOptionProject')}</option>
              <option value="launch">{t('meetings.trackOptionLaunch')}</option>
            </select>
            {canCreate ? (
              <button className="fx-btn sm primary" onClick={() => setCreating(true)}>
                {t('meetings.add')}
              </button>
            ) : null}
          </div>
        }
        bodyStyle={{ padding: 0 }}
      >
        {meetings.loading ? (
          <Loading text={t('meetings.loading')} />
        ) : meetings.error ? (
          <ErrorBox message={meetings.error} onRetry={meetings.reload} />
        ) : (
          <div className="fx-table-wrap" style={{ maxHeight: 'calc(100vh - 300px)' }}>
            <table className="fx-table fx-meetings-table">
              <thead>
                <tr>
                  <th style={{ width: 76 }}>{t('meetings.col.track')}</th>
                  <th>{t('meetings.col.subject')}</th>
                  <th style={{ width: 132 }}>{t('meetings.col.time')}</th>
                  <th style={{ width: 218 }}>{t('meetings.col.location')}</th>
                  <th style={{ width: 94 }}>{t('meetings.col.attendees')}</th>
                  <th style={{ width: 86 }}>{t('meetings.col.state')}</th>
                  <th style={{ width: 232 }}>{t('meetings.col.actions')}</th>
                </tr>
              </thead>
              <tbody>
                {(meetings.data?.items ?? []).length === 0 ? (
                  <tr>
                    <td colSpan={7} className="fx-muted" style={{ textAlign: 'center', padding: 24 }}>
                      {t('common.empty')}
                    </td>
                  </tr>
                ) : (
                  (meetings.data?.items ?? []).map((m) => (
                    <tr key={m.id}>
                      <td>
                        <Tag tone={m.track === 'project' ? 'blue' : 'green'}>
                          {t(`meetings.trackTag.${m.track === 'project' ? 'project' : 'launch'}`)}
                        </Tag>
                      </td>
                      <td>
                        <div className="fx-meeting-subject">
                          <div className="fx-meeting-headline">
                            <span className="fx-meeting-title">{m.title}</span>
                            {m.series ? (
                              <span className="fx-meeting-series">{m.series}</span>
                            ) : null}
                          </div>
                          <div className="fx-meeting-agenda" title={m.agenda}>
                            {m.agenda || '—'}
                          </div>
                        </div>
                      </td>
                      <td>
                        <div className="fx-meeting-date">{fmtDate(m.meeting_date)}</div>
                        {m.time_text ? (
                          <div className="fx-meeting-time fx-muted">{m.time_text}</div>
                        ) : null}
                      </td>
                      <td>
                        <div className="fx-meeting-location">{m.location || '—'}</div>
                      </td>
                      <td>{t('meetings.attendeesValue', { n: m.attendee_count })}</td>
                      <td>
                        <Tag tone={stateTone(m.state)}>
                          {L.meetingState(m.state, m.state)}
                        </Tag>
                      </td>
                      <td>
                        <div className="fx-meeting-actions">
                          <button className="fx-btn sm" onClick={() => setInviteFor(m)}>
                            {t('meetings.invite')}
                          </button>
                          {canWrite ? (
                            <button className="fx-btn sm" onClick={() => setEditing(m)}>
                              {t('meetings.edit')}
                            </button>
                          ) : null}
                          {canDelete ? (
                            <button className="fx-btn sm danger" onClick={() => setDeleting(m)}>
                              {t('meetings.delete')}
                            </button>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <div className="fx-meetings-lower">
        <Card
          title={t('meetings.invitationsTitle', { n: invitations.data?.items.length ?? 0 })}
          bodyStyle={{ padding: 0 }}
        >
          {invitations.loading ? (
            <Loading />
          ) : (
            <div className="fx-table-wrap" style={{ maxHeight: 360 }}>
              <table className="fx-table fx-invitations-table">
                <thead>
                  <tr>
                    <th>{t('meetings.inviteCol.meetingScope')}</th>
                    <th style={{ width: 76 }}>{t('meetings.inviteCol.count')}</th>
                    <th style={{ width: 108 }}>{t('meetings.inviteCol.sender')}</th>
                    <th style={{ width: 104 }}>{t('meetings.inviteCol.time')}</th>
                  </tr>
                </thead>
                <tbody>
                  {(invitations.data?.items ?? []).length === 0 ? (
                    <tr>
                      <td colSpan={4} className="fx-muted" style={{ textAlign: 'center', padding: 20 }}>
                        {t('meetings.invitationsEmpty')}
                      </td>
                    </tr>
                  ) : (
                    invitations.data!.items.map((iv) => (
                      <tr key={iv.id}>
                        <td>
                          <div className="fx-invitation-label">{iv.meeting_label}</div>
                          <div
                            className="fx-invitation-recipients fx-muted"
                            title={iv.recipients}
                          >
                            {iv.recipients}
                          </div>
                        </td>
                        <td>{iv.recipient_count}</td>
                        <td>{iv.sent_by}</td>
                        <td className="fx-muted">{freshness(iv.sent_at)}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card title={t('meetings.rhythmTitle')}>
          <div className="fx-rhythm-grid">
            {(meetings.data?.items ?? []).map((m) => (
              <div key={m.id} className="fx-rhythm-card">
                <div className="fx-rhythm-head">
                  <Tag tone={m.track === 'project' ? 'blue' : 'green'}>
                    {t(`meetings.trackTag.${m.track === 'project' ? 'project' : 'launch'}`)}
                  </Tag>
                  <b className="fx-rhythm-title">{m.title}</b>
                </div>
                <div className="fx-rhythm-schedule fx-muted">{m.schedule_text || '—'}</div>
                <div className="fx-rhythm-meta fx-muted">
                  {t('meetings.rhythmMeta', { v: m.attendee_scope, n: m.attendee_count })}
                </div>
              </div>
            ))}
          </div>
        </Card>
      </div>

      {inviteFor ? (
        <InviteModal
          meeting={inviteFor}
          onClose={() => setInviteFor(null)}
          onSent={() => {
            invitations.reload()
            toast.ok(t('meetings.toast.inviteSent'))
          }}
        />
      ) : null}

      {creating ? (
        <MeetingModal
          title={t('meetings.modal.createTitle')}
          onClose={() => setCreating(false)}
          onSaved={() => {
            setCreating(false)
            meetings.reload()
            toast.ok(t('meetings.toast.created'))
          }}
        />
      ) : null}

      {editing ? (
        <MeetingModal
          title={t('meetings.modal.editTitle', { title: editing.title })}
          initial={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            meetings.reload()
            toast.ok(t('meetings.toast.updated'))
          }}
        />
      ) : null}

      {deleting ? (
        <ConfirmDialog
          title={t('meetings.confirm.title')}
          danger
          busy={busy}
          confirmText={t('meetings.confirm.ok')}
          onCancel={() => setDeleting(null)}
          onConfirm={doDelete}
        >
          <div>
            {t('meetings.confirm.bodyPrefix')} <b>{deleting.title}</b>
            {deleting.meeting_date ? t('meetings.confirm.dateSuffix', { d: fmtDate(deleting.meeting_date) }) : ''}
          </div>
          <div className="fx-login-hint" style={{ marginTop: 10 }}>
            {t('meetings.confirm.hint')}
          </div>
        </ConfirmDialog>
      ) : null}
    </div>
  )
}

/* ---------------- create / edit modal ---------------- */

function MeetingModal({
  title, initial, onClose, onSaved,
}: {
  title: string
  initial?: Meeting
  onClose: () => void
  onSaved: () => void
}) {
  const toast = useToast()
  const { t } = useTranslation()
  const L = useLabels()
  const [busy, setBusy] = useState(false)
  const isEdit = Boolean(initial)

  const [form, setForm] = useState({
    title: initial?.title ?? '',
    track: (initial?.track ?? 'project') as 'project' | 'launch',
    series: initial?.series ?? '',
    schedule_text: initial?.schedule_text ?? '',
    location: initial?.location ?? '',
    meeting_date: initial?.meeting_date ?? '',
    time_text: initial?.time_text ?? '',
    agenda: initial?.agenda ?? '',
    attendee_count: String(initial?.attendee_count ?? 0),
    attendee_scope: initial?.attendee_scope ?? '',
    state: initial?.state ?? '计划中',
  })

  const set = <K extends keyof typeof form>(k: K, v: (typeof form)[K]) =>
    setForm((prev) => ({ ...prev, [k]: v }))

  const submit = async () => {
    if (!form.title.trim()) return toast.err(t('meetings.modal.errTitle'))

    const payload: MeetingPayload = {
      title: form.title.trim(),
      track: form.track,
      series: form.series,
      schedule_text: form.schedule_text,
      location: form.location,
      meeting_date: form.meeting_date || null,
      time_text: form.time_text,
      agenda: form.agenda,
      attendee_count: Number(form.attendee_count || 0),
      attendee_scope: form.attendee_scope,
      state: form.state,
    }

    setBusy(true)
    try {
      if (isEdit && initial) {
        await meetingApi.patch(initial.id, payload)
      } else {
        await meetingApi.create(payload)
      }
      onSaved()
    } catch (e) {
      toast.err(t('meetings.toast.saveFail'), translateApiError(t, e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      title={title}
      width={680}
      onClose={onClose}
      footer={
        <>
          <button className="fx-btn" onClick={onClose} disabled={busy}>{t('meetings.modal.cancel')}</button>
          <button className="fx-btn primary" onClick={submit} disabled={busy}>
            {busy ? t('meetings.modal.saving') : isEdit ? t('meetings.modal.save') : t('meetings.modal.createSubmit')}
          </button>
        </>
      }
    >
      <div className="fx-field">
        <label>{t('meetings.modal.title')}</label>
        <input className="fx-input" value={form.title} onChange={(e) => set('title', e.target.value)} />
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr 1fr', gap: 12 }}>
        <div className="fx-field">
          <label>{t('meetings.modal.track')}</label>
          <select className="fx-select" value={form.track} onChange={(e) => set('track', e.target.value as 'project' | 'launch')}>
            <option value="project">{t('meetings.trackOptionProject')}</option>
            <option value="launch">{t('meetings.trackOptionLaunch')}</option>
          </select>
        </div>
        <div className="fx-field">
          <label>{t('meetings.modal.series')}</label>
          <input className="fx-input" placeholder={t('meetings.modal.seriesPlaceholder')} value={form.series} onChange={(e) => set('series', e.target.value)} />
        </div>
        <div className="fx-field">
          <label>{t('meetings.modal.state')}</label>
          <select className="fx-select" value={form.state} onChange={(e) => set('state', e.target.value)}>
            {STATES.map((s) => (
              <option key={s} value={s}>{L.meetingState(s, s)}</option>
            ))}
          </select>
        </div>
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr 1fr', gap: 12 }}>
        <div className="fx-field">
          <label>{t('meetings.modal.date')}</label>
          <input className="fx-input" type="date" value={form.meeting_date} onChange={(e) => set('meeting_date', e.target.value)} />
        </div>
        <div className="fx-field">
          <label>{t('meetings.modal.timeText')}</label>
          <input className="fx-input" placeholder={t('meetings.modal.timePlaceholder')} value={form.time_text} onChange={(e) => set('time_text', e.target.value)} />
        </div>
        <div className="fx-field">
          <label>{t('meetings.modal.location')}</label>
          <input className="fx-input" value={form.location} onChange={(e) => set('location', e.target.value)} />
        </div>
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '2fr 1fr 1fr', gap: 12 }}>
        <div className="fx-field">
          <label>{t('meetings.modal.schedule')}</label>
          <input className="fx-input" placeholder={t('meetings.modal.schedulePlaceholder')} value={form.schedule_text} onChange={(e) => set('schedule_text', e.target.value)} />
        </div>
        <div className="fx-field">
          <label>{t('meetings.modal.scope')}</label>
          <input className="fx-input" placeholder={t('meetings.modal.scopePlaceholder')} value={form.attendee_scope} onChange={(e) => set('attendee_scope', e.target.value)} />
        </div>
        <div className="fx-field">
          <label>{t('meetings.modal.attendeeCount')}</label>
          <input className="fx-input" type="number" min={0} value={form.attendee_count} onChange={(e) => set('attendee_count', e.target.value)} />
        </div>
      </div>

      <div className="fx-field">
        <label>{t('meetings.modal.agenda')}</label>
        <textarea className="fx-textarea" rows={3} value={form.agenda} onChange={(e) => set('agenda', e.target.value)} />
      </div>
    </Modal>
  )
}

function InviteModal({
  meeting, onClose, onSent,
}: {
  meeting: Meeting
  onClose: () => void
  onSent: () => void
}) {
  const toast = useToast()
  const { t } = useTranslation()
  const tr = t as unknown as (k: string, p?: Record<string, unknown>) => string
  const [scope, setScope] = useState('team')
  const [preview, setPreview] = useState<{
    recipients: string[]
    recipient_labels?: string[]
    count: number
  } | null>(null)
  const [loadingPreview, setLoadingPreview] = useState(false)
  const [busy, setBusy] = useState(false)

  const loadPreview = async (s: string) => {
    setLoadingPreview(true)
    try {
      const res = await meetingApi.previewInvite(s)
      setPreview({
        recipients: res.recipients,
        recipient_labels: res.recipient_labels,
        count: res.count,
      })
    } catch (e) {
      toast.err(t('meetings.inviteModal.previewFail'), translateApiError(t, e))
    } finally {
      setLoadingPreview(false)
    }
  }

  useEffect(() => {
    void loadPreview(scope)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope])

  const send = async () => {
    setBusy(true)
    try {
      await meetingApi.sendInvite({
        meeting_id: meeting.id,
        meeting_label: meeting.title,
        scope,
        names: preview?.recipients ?? [],
      })
      onSent()
      onClose()
    } catch (e) {
      toast.err(t('meetings.inviteModal.sendFail'), translateApiError(t, e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      title={t('meetings.inviteModal.title', { v: meeting.title })}
      onClose={onClose}
      footer={
        <>
          <button className="fx-btn" onClick={onClose}>{t('meetings.inviteModal.cancel')}</button>
          <button className="fx-btn primary" disabled={busy || !preview?.count} onClick={send}>
            {busy ? t('meetings.inviteModal.sending') : t('meetings.inviteModal.send', { n: preview?.count ?? 0 })}
          </button>
        </>
      }
    >
      <div className="fx-field">
        <label>{t('meetings.inviteModal.scope')}</label>
        <select className="fx-select" value={scope} onChange={(e) => setScope(e.target.value)}>
          {SCOPES.map((s) => (
            <option key={s} value={s}>{tr(`meetings.scopeOption.${s}`)}</option>
          ))}
        </select>
      </div>

      <div className="fx-field">
        <label>
          {t('meetings.inviteModal.preview')}{' '}
          {loadingPreview ? <span className="fx-spinner" style={{ width: 11, height: 11 }} /> : null}
        </label>
        <div className="fx-list" style={{ maxHeight: 200, overflowY: 'auto' }}>
          {(preview?.recipients ?? []).length === 0 ? (
            <div className="fx-muted">{t('meetings.inviteModal.emptyRecipients')}</div>
          ) : (
            (preview!.recipient_labels ?? preview!.recipients).map((r, i) => (
              <div key={i} className="fx-list-item" style={{ padding: '5px 9px', fontSize: 12 }}>
                {r}
              </div>
            ))
          )}
        </div>
      </div>

      <div className="fx-login-hint">
        {t('meetings.inviteModal.hint')}
      </div>
    </Modal>
  )
}
