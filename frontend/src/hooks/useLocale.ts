import { useCallback } from 'react'
import { useTranslation } from 'react-i18next'
import { applyLocale, toI18nLocale, type Locale } from '../i18n'

/**
 * 当前界面语言。
 * `useTranslation()` 订阅了 languageChanged，切换语言会触发使用它的组件重渲染。
 */
export function useLocale() {
  const { i18n } = useTranslation()
  const locale: Locale = toI18nLocale(i18n.language)
  const setLocale = useCallback((code: string) => applyLocale(code), [])
  return { locale, isEn: locale === 'en', setLocale }
}
