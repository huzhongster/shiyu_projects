import React, { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useAuth } from '../hooks/useAuth'
import { translateApiError } from '../i18n/errors'
import LanguageSwitcher from '../components/LanguageSwitcher'

const DEMO_ACCOUNTS = [
  { u: 'fan.shuling', key: 'login.demoPm' },
  { u: 'zhang.hao', key: 'login.demoPsl' },
  { u: 'li.wenbo', key: 'login.demoPdl' },
  { u: 'admin', key: 'login.demoAdmin' },
] as const

export default function LoginPage() {
  const { t } = useTranslation()
  const { login } = useAuth()
  const [username, setUsername] = useState('fan.shuling')
  const [password, setPassword] = useState('Faurecia@2026')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<unknown>(null)

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setBusy(true)
    setErr(null)
    try {
      await login(username.trim(), password)
    } catch (ex) {
      setErr(ex)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fx-login">
      <div style={{ position: 'fixed', top: 18, right: 24 }}>
        <LanguageSwitcher />
      </div>
      <form className="fx-login-card" onSubmit={submit}>
        <div className="fx-login-head">
          <span className="fx-brand-mark" style={{ width: 44, height: 44, fontSize: 16 }}>
            FX
          </span>
          <div className="fx-login-title">{t('login.title')}</div>
          <div className="fx-login-sub">{t('login.sub')}</div>
        </div>
        <div className="fx-login-body">
          <div className="fx-field">
            <label htmlFor="fx-user">{t('login.user')}</label>
            <input
              id="fx-user"
              className="fx-input"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              autoComplete="username"
              placeholder={t('login.userPlaceholder')}
              data-testid="login-user"
            />
          </div>
          <div className="fx-field">
            <label htmlFor="fx-pass">{t('login.password')}</label>
            <input
              id="fx-pass"
              className="fx-input"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
              data-testid="login-pass"
            />
          </div>

          {err ? (
            <div className="fx-error" style={{ padding: 0, textAlign: 'left' }} data-testid="login-error">
              {translateApiError(t, err, 'login.failed')}
            </div>
          ) : null}

          <button
            className="fx-btn primary"
            type="submit"
            disabled={busy}
            style={{ justifyContent: 'center' }}
            data-testid="login-submit"
          >
            {busy ? <span className="fx-spinner" style={{ width: 14, height: 14 }} /> : null}
            {busy ? t('login.submitting') : t('login.submit')}
          </button>

          <div className="fx-login-hint">
            <div style={{ fontWeight: 600, marginBottom: 4 }}>{t('login.demoTitle')}</div>
            {DEMO_ACCOUNTS.map((a) => (
              <div key={a.u}>
                <a
                  href="#"
                  onClick={(e) => {
                    e.preventDefault()
                    setUsername(a.u)
                    setPassword(a.u === 'admin' ? 'Admin@2026' : 'Faurecia@2026')
                  }}
                >
                  {t(a.key)}
                </a>
              </div>
            ))}
            <div style={{ marginTop: 6, color: 'var(--fx-text-3)' }}>{t('login.demoHint')}</div>
          </div>
        </div>
      </form>
    </div>
  )
}
