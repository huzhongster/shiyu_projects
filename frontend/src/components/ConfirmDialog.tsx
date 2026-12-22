import React from 'react'
import { useTranslation } from 'react-i18next'
import { Modal } from './ui'

/**
 * 危险操作二次确认。
 * 删除类操作一律经此确认，文案里明确说明后果与数据去向。
 */
export function ConfirmDialog({
  title,
  children,
  onConfirm,
  onCancel,
  confirmText,
  cancelText,
  danger = false,
  busy = false,
}: {
  title: React.ReactNode
  children: React.ReactNode
  onConfirm: () => void
  onCancel: () => void
  confirmText?: string
  cancelText?: string
  danger?: boolean
  busy?: boolean
}) {
  const { t } = useTranslation()
  return (
    <Modal
      title={title}
      width={520}
      onClose={onCancel}
      footer={
        <>
          <button className="fx-btn" onClick={onCancel} disabled={busy} data-testid="confirm-cancel">
            {cancelText ?? t('common.cancel')}
          </button>
          <button
            className={danger ? 'fx-btn danger' : 'fx-btn primary'}
            onClick={onConfirm}
            disabled={busy}
            data-testid="confirm-ok"
          >
            {busy ? t('common.processing') : (confirmText ?? t('common.confirm'))}
          </button>
        </>
      }
    >
      {children}
    </Modal>
  )
}
