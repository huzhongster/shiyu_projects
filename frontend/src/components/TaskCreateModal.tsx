import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { taskApi, type TaskCreatePayload } from '../api/endpoints'
import { useToast } from '../hooks/useToast'
import { Modal } from './ui'
import { translateApiError } from '../i18n/errors'
import { useLabels } from '../i18n/labels'
import type { PmsPhase, Task, TeamMember } from '../api/types'

/** 线值：提交给后端的任务性质，不要翻译。显示文案走 `labels.nature`。 */
const NATURES = ['必须项', '关键项', '普通项']
const PRIORITIES = ['P0', 'P1', 'P2']

/**
 * 新增任务弹窗（仅 PM / ADMIN 可打开）。
 *
 * 刻意不提供状态字段：任务状态由「证据已上传 / 已批复 / 偏差豁免」推导，
 * 新任务从红灯起步，避免绕过业务规则直接造绿。
 */
export function TaskCreateModal({
  phases,
  members,
  onClose,
  onCreated,
}: {
  phases: PmsPhase[]
  members: TeamMember[]
  onClose: () => void
  onCreated: (task: Task) => void
}) {
  const toast = useToast()
  const { t } = useTranslation()
  const L = useLabels()
  const [busy, setBusy] = useState(false)

  const ownerRoles = Array.from(new Set(members.map((m) => m.role_code))).sort()

  const [form, setForm] = useState({
    wbs_code: '',
    phase_code: phases[0]?.phase_code ?? '',
    task_name: '',
    owner_role: ownerRoles[0] ?? '',
    task_nature: '普通项',
    priority: 'P2',
    key_points: '',
    input_desc: '',
    output_desc: '',
    support_roles: '',
    apobp_phase: '',
    apqp_element: '',
    milestone: '',
    due_date: '',
    start_week: '',
    end_week: '',
    deviation: false,
  })

  const set = <K extends keyof typeof form>(k: K, v: (typeof form)[K]) =>
    setForm((prev) => ({ ...prev, [k]: v }))

  const submit = async () => {
    // 前端先做一轮必填校验，给出即时反馈；服务端仍会二次校验
    if (!form.wbs_code.trim()) return toast.err(t('tasks.create.errWbs'))
    if (!form.task_name.trim()) return toast.err(t('tasks.create.errName'))
    if (!form.phase_code) return toast.err(t('tasks.create.errPhase'))
    if (!form.owner_role) return toast.err(t('tasks.create.errOwner'))

    const payload: TaskCreatePayload = {
      wbs_code: form.wbs_code.trim(),
      phase_code: form.phase_code,
      task_name: form.task_name.trim(),
      owner_role: form.owner_role,
      task_nature: form.task_nature,
      priority: form.priority,
      key_points: form.key_points,
      input_desc: form.input_desc,
      output_desc: form.output_desc,
      support_roles: form.support_roles,
      apqp_phase: form.apobp_phase,
      apqp_element: form.apqp_element,
      milestone: form.milestone,
      deviation: form.deviation,
      due_date: form.due_date || null,
    }

    const sw = form.start_week === '' ? null : Number(form.start_week)
    const ew = form.end_week === '' ? null : Number(form.end_week)
    if (sw != null || ew != null) {
      if (sw != null && (sw < 1 || sw > 80)) return toast.err(t('tasks.create.errStartWeek'))
      if (sw != null && ew != null && ew < sw) return toast.err(t('tasks.create.errEndWeek'))
      payload.schedule = { start_week: sw, end_week: ew }
    }

    setBusy(true)
    try {
      const created = await taskApi.create(payload)
      onCreated(created)
    } catch (e) {
      toast.err(t('tasks.create.title'), translateApiError(t, e, 'common.createFailed'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      title={t('tasks.create.title')}
      width={700}
      onClose={onClose}
      footer={
        <>
          <button className="fx-btn" onClick={onClose} disabled={busy}>
            {t('common.cancel')}
          </button>
          <button className="fx-btn primary" onClick={submit} disabled={busy} data-testid="task-create-submit">
            {busy ? t('common.submitting') : t('tasks.create.submit')}
          </button>
        </>
      }
    >
      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr', gap: 12 }}>
        <div className="fx-field">
          <label>
            {t('tasks.create.wbs')} *
          </label>
          <input
            className="fx-input"
            placeholder={t('tasks.create.phWbs')}
            value={form.wbs_code}
            onChange={(e) => set('wbs_code', e.target.value)}
            data-testid="task-create-wbs"
          />
        </div>
        <div className="fx-field">
          <label>
            {t('tasks.create.phase')} *
          </label>
          <select
            className="fx-select"
            value={form.phase_code}
            onChange={(e) => set('phase_code', e.target.value)}
          >
            {phases.map((p) => (
              <option key={p.phase_code} value={p.phase_code}>
                {t('tasks.create.phaseOption', { code: p.phase_code, name: p.phase_name })}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="fx-field">
        <label>
          {t('tasks.create.name')} *
        </label>
        <input
          className="fx-input"
          placeholder={t('tasks.create.phName')}
          value={form.task_name}
          onChange={(e) => set('task_name', e.target.value)}
          data-testid="task-create-name"
        />
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr 1fr', gap: 12 }}>
        <div className="fx-field">
          <label>
            {t('tasks.create.owner')} *
          </label>
          <select
            className="fx-select"
            value={form.owner_role}
            onChange={(e) => set('owner_role', e.target.value)}
          >
            {ownerRoles.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
        </div>
        <div className="fx-field">
          <label>{t('tasks.create.nature')}</label>
          <select
            className="fx-select"
            value={form.task_nature}
            onChange={(e) => set('task_nature', e.target.value)}
          >
            {NATURES.map((n) => (
              <option key={n} value={n}>
                {L.nature(n)}
              </option>
            ))}
          </select>
        </div>
        <div className="fx-field">
          <label>{t('tasks.create.priority')}</label>
          <select
            className="fx-select"
            value={form.priority}
            onChange={(e) => set('priority', e.target.value)}
          >
            {PRIORITIES.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </div>
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr 1fr', gap: 12 }}>
        <div className="fx-field">
          <label>{t('tasks.create.startWeek')}</label>
          <input
            className="fx-input"
            type="number"
            min={1}
            placeholder={t('tasks.create.phStartWeek')}
            value={form.start_week}
            onChange={(e) => set('start_week', e.target.value)}
          />
        </div>
        <div className="fx-field">
          <label>{t('tasks.create.endWeek')}</label>
          <input
            className="fx-input"
            type="number"
            min={1}
            placeholder={t('tasks.create.phEndWeek')}
            value={form.end_week}
            onChange={(e) => set('end_week', e.target.value)}
          />
        </div>
        <div className="fx-field">
          <label>{t('tasks.create.dueDate')}</label>
          <input
            className="fx-input"
            type="date"
            value={form.due_date}
            onChange={(e) => set('due_date', e.target.value)}
          />
        </div>
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr 1fr', gap: 12 }}>
        <div className="fx-field">
          <label>{t('tasks.create.supportRoles')}</label>
          <input
            className="fx-input"
            placeholder={t('tasks.create.phSupportRoles')}
            value={form.support_roles}
            onChange={(e) => set('support_roles', e.target.value)}
          />
        </div>
        <div className="fx-field">
          <label>{t('tasks.create.apqpPhase')}</label>
          <input
            className="fx-input"
            value={form.apobp_phase}
            onChange={(e) => set('apobp_phase', e.target.value)}
          />
        </div>
        <div className="fx-field">
          <label>{t('tasks.create.milestone')}</label>
          <input
            className="fx-input"
            placeholder={t('tasks.create.phMilestone')}
            value={form.milestone}
            onChange={(e) => set('milestone', e.target.value)}
          />
        </div>
      </div>

      <div className="fx-field">
        <label>{t('tasks.create.apqpElement')}</label>
        <input
          className="fx-input"
          value={form.apqp_element}
          onChange={(e) => set('apqp_element', e.target.value)}
        />
      </div>

      <div className="fx-field">
        <label>{t('tasks.create.keyPoints')}</label>
        <textarea
          className="fx-textarea"
          rows={2}
          value={form.key_points}
          onChange={(e) => set('key_points', e.target.value)}
        />
      </div>

      <div className="fx-grid" style={{ gridTemplateColumns: '1fr 1fr', gap: 12 }}>
        <div className="fx-field">
          <label>{t('tasks.create.input')}</label>
          <textarea
            className="fx-textarea"
            rows={2}
            value={form.input_desc}
            onChange={(e) => set('input_desc', e.target.value)}
          />
        </div>
        <div className="fx-field">
          <label>{t('tasks.create.output')}</label>
          <textarea
            className="fx-textarea"
            rows={2}
            value={form.output_desc}
            onChange={(e) => set('output_desc', e.target.value)}
          />
        </div>
      </div>

      <label style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 12.5 }}>
        <input
          type="checkbox"
          checked={form.deviation}
          onChange={(e) => set('deviation', e.target.checked)}
        />
        {t('tasks.create.deviation')}
      </label>

      <div className="fx-login-hint">{t('tasks.create.hint')}</div>
    </Modal>
  )
}
