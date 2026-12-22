import React from 'react'
import { useTranslation } from 'react-i18next'
import { useLabels } from '../i18n/labels'
import { currentLocale, tGlobal } from '../i18n'

const STATUS_CLASS: Record<string, string> = {
  绿: 'st-green',
  黄: 'st-yellow',
  红: 'st-red',
  green: 'st-green',
  yellow: 'st-yellow',
  red: 'st-red',
}

export function StatusBadge({ status }: { status?: string | null }) {
  const L = useLabels()
  const cls = STATUS_CLASS[status ?? ''] ?? 'st-gray'
  return <span className={`fx-badge ${cls}`}>{status ? L.deliverable(status, status) : '—'}</span>
}

export function Tag({
  children,
  tone = 'gray',
}: {
  children: React.ReactNode
  tone?: 'gray' | 'blue' | 'green' | 'yellow' | 'red'
}) {
  return <span className={`fx-badge st-${tone}`}>{children}</span>
}

/**
 * 告警级别 → 徽章色调。
 *
 * 后端扫描引擎写出的级别是「高 / 中 / 低」；历史数据里出现过「红 / 黄」，
 * 这里一并兼容，避免再出现「所有告警都是灰徽章」的问题。
 */
export function severityTone(level?: string | null): 'red' | 'yellow' | 'gray' {
  switch (level) {
    case '高':
    case '红':
      return 'red'
    case '中':
    case '黄':
      return 'yellow'
    default:
      return 'gray'
  }
}

export function SeverityBadge({ level }: { level?: string | null }) {
  const L = useLabels()
  const s = level ?? '低'
  return <span className={`fx-badge st-${severityTone(s)}`}>{L.severity(s, s)}</span>
}

/** 告警状态 → 徽章色调。 */
export function statusTone(status?: string | null): 'red' | 'yellow' | 'green' | 'gray' {
  switch (status) {
    case '未处理':
      return 'red'
    case '已忽略':
      return 'gray'
    case '已解决':
      return 'green'
    default:
      return 'gray'
  }
}

/** 相对关键节点日期的天数 → 可读描述（纯函数，按当前语言取词条）。 */
export function dayDeltaText(days?: number | null): string {
  if (days === null || days === undefined) return tGlobal('common.none')
  if (days < 0) return tGlobal('common.dayDelta.overdue', { n: Math.abs(days) })
  if (days === 0) return tGlobal('common.dayDelta.today')
  return tGlobal('common.dayDelta.remaining', { n: days })
}

export function Card({
  title,
  extra,
  children,
  bodyStyle,
  style,
}: {
  title?: React.ReactNode
  extra?: React.ReactNode
  children: React.ReactNode
  bodyStyle?: React.CSSProperties
  style?: React.CSSProperties
}) {
  return (
    <section className="fx-card" style={style}>
      {title || extra ? (
        <div className="fx-card-head">
          <span className="fx-card-title">{title}</span>
          <span style={{ marginLeft: 'auto', display: 'flex', gap: 8, alignItems: 'center' }}>{extra}</span>
        </div>
      ) : null}
      <div className="fx-card-body" style={bodyStyle}>
        {children}
      </div>
    </section>
  )
}

export function Kpi({
  label,
  value,
  foot,
  tone,
}: {
  label: string
  value: React.ReactNode
  foot?: React.ReactNode
  tone?: 'green' | 'yellow' | 'red' | 'brand'
}) {
  const color =
    tone === 'green' ? 'var(--fx-green)' : tone === 'yellow' ? 'var(--fx-yellow)' : tone === 'red' ? 'var(--fx-red)' : tone === 'brand' ? 'var(--fx-brand)' : undefined
  return (
    <div className="fx-kpi">
      <div className="fx-kpi-label">{label}</div>
      <div className="fx-kpi-value" style={{ color }}>{value}</div>
      {foot ? <div className="fx-kpi-foot">{foot}</div> : null}
    </div>
  )
}

export function Loading({ text }: { text?: string }) {
  const { t } = useTranslation()
  return (
    <div className="fx-loading">
      <span className="fx-spinner" />
      {text ?? t('common.loading')}
    </div>
  )
}

export function ErrorBox({ message, onRetry }: { message: string; onRetry?: () => void }) {
  const { t } = useTranslation()
  return (
    <div className="fx-error">
      <div>{message}</div>
      {onRetry ? (
        <button className="fx-btn sm" style={{ marginTop: 10 }} onClick={onRetry} data-testid="retry-btn">
          {t('common.retry')}
        </button>
      ) : null}
    </div>
  )
}

export function Empty({ text }: { text?: string }) {
  const { t } = useTranslation()
  return <div className="fx-empty">{text ?? t('common.empty')}</div>
}

export function Modal({
  title,
  children,
  footer,
  onClose,
  width,
}: {
  title: React.ReactNode
  children: React.ReactNode
  footer?: React.ReactNode
  onClose: () => void
  width?: number
}) {
  const { t } = useTranslation()
  return (
    <div className="fx-modal-mask" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="fx-modal" style={width ? { width } : undefined}>
        <div className="fx-modal-head">
          <span>{title}</span>
          <button className="fx-btn sm" style={{ marginLeft: 'auto' }} onClick={onClose} data-testid="modal-close">
            {t('common.close')}
          </button>
        </div>
        <div className="fx-modal-body">{children}</div>
        {footer ? <div className="fx-modal-foot">{footer}</div> : null}
      </div>
    </div>
  )
}

export function Progress({ value }: { value: number }) {
  const v = Math.max(0, Math.min(100, Math.round(value)))
  return (
    <div className="fx-progress" title={`${v}%`}>
      <span style={{ width: `${v}%` }} />
    </div>
  )
}

/** 相对时间（刚刚 / N 分钟前 / …），按当前语言取词条。 */
export function freshness(iso?: string | null): string {
  if (!iso) return tGlobal('common.none')
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const diff = Date.now() - d.getTime()
  const day = 86400000
  if (diff < 60000) return tGlobal('common.freshness.justNow')
  if (diff < 3600000) return tGlobal('common.freshness.minutes', { n: Math.floor(diff / 60000) })
  if (diff < day) return tGlobal('common.freshness.hours', { n: Math.floor(diff / 3600000) })
  if (diff < day * 30) return tGlobal('common.freshness.days', { n: Math.floor(diff / day) })
  return d.toLocaleDateString(currentLocale() === 'en' ? 'en-US' : 'zh-CN')
}

export function fmtDate(v?: string | null): string {
  if (!v) return '—'
  const d = new Date(v)
  if (Number.isNaN(d.getTime())) return v
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
