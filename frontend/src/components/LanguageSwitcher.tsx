import { useTranslation } from 'react-i18next'
import { LOCALES } from '../i18n'
import { useLocale } from '../hooks/useLocale'

/**
 * 中 / EN 分段语言开关。放在顶栏用户信息之前。
 * 只有两个选项，不做下拉菜单与国旗。
 */
export default function LanguageSwitcher() {
  const { t } = useTranslation()
  const { locale, setLocale } = useLocale()

  return (
    <div
      className="fx-lang-switch"
      role="group"
      aria-label={t('app.language')}
      data-testid="lang-switch"
    >
      {LOCALES.map((l) => (
        <button
          key={l.code}
          type="button"
          className={`fx-lang-opt ${l.code === locale ? 'active' : ''}`}
          title={t('app.language')}
          aria-pressed={l.code === locale}
          data-testid={`lang-${l.code}`}
          onClick={() => {
            if (l.code !== locale) setLocale(l.code)
          }}
        >
          {/* 英文界面下用 ZH 而不是「中」，避免英文界面残留汉字 */}
          {l.code === 'zh' && locale === 'en' ? 'ZH' : l.short}
        </button>
      ))}
    </div>
  )
}
