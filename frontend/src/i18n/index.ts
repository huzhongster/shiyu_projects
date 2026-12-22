/**
 * i18n 运行时。
 *
 * 约定（与 ontology_project 的分层方案对齐）：
 * - 应用级语言只有 `'zh' | 'en'`，持久化在 `localStorage['appLanguage']`；
 * - 编译期字典按页面分文件，zh 为基准、en 用 `MessageSchema` 强制同构；
 * - `fallbackLng: 'zh'`：英文缺词时回落中文，而不是显示 key；
 * - 不做浏览器语言探测：首次进入一律中文，之后只记住用户选择；
 *   `?lang=zh|en` 供深链 / E2E 显式指定；用户切换时若 URL 带 lang 则同步更新，避免刷新被打回。
 */
import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import zhCN from './locales/zh-CN'
import enUS from './locales/en-US'

export type Locale = 'zh' | 'en'

export const STORAGE_KEY = 'appLanguage'
/** 旧版本（Vue POC）写过的 key，仅读取一次做迁移。 */
const LEGACY_KEY = 'app-language'

export const LOCALES: { code: Locale; short: string; label: string }[] = [
  { code: 'zh', short: '中', label: '中文' },
  { code: 'en', short: 'EN', label: 'English' },
]

export function normalizeLocale(raw: unknown): Locale | '' {
  const s = String(raw ?? '').trim().toLowerCase()
  if (s === 'en' || s === 'en-us' || s === 'en_us' || s === 'english') return 'en'
  if (s === 'zh' || s === 'zh-cn' || s === 'zh_cn' || s === 'chinese') return 'zh'
  return ''
}

function readStorage(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

function writeStorage(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    /* 隐私模式 / 配额满：忽略，语言仅本次会话有效 */
  }
}

function fromQuery(): Locale | '' {
  if (typeof window === 'undefined') return ''
  return normalizeLocale(new URLSearchParams(window.location.search).get('lang'))
}

export function detectLocale(): Locale {
  const query = fromQuery()
  if (query) return query
  return (
    normalizeLocale(readStorage(STORAGE_KEY)) ||
    normalizeLocale(readStorage(LEGACY_KEY)) ||
    'zh'
  )
}

export const toI18nLocale = (code: unknown): Locale => (normalizeLocale(code) === 'en' ? 'en' : 'zh')

/** 同步 `<html lang>`：英文用 `en`，中文用 `zh-CN`（CSS 排版微调靠它生效）。 */
function syncDocumentLang(code: Locale): void {
  if (typeof document !== 'undefined') {
    document.documentElement.lang = code === 'en' ? 'en' : 'zh-CN'
  }
}

export function currentLocale(): Locale {
  return toI18nLocale(i18n.language)
}

/** 切换语言：同步 i18next、localStorage、`<html lang>`、URL 中的 `?lang`。 */
export function applyLocale(code: string): Locale {
  const next = toI18nLocale(code)
  void i18n.changeLanguage(next)
  writeStorage(STORAGE_KEY, next)
  try {
    window.localStorage.removeItem(LEGACY_KEY)
  } catch {
    /* ignore */
  }
  syncDocumentLang(next)
  if (typeof window !== 'undefined') {
    const url = new URL(window.location.href)
    if (url.searchParams.has('lang')) {
      url.searchParams.set('lang', next)
      window.history.replaceState(window.history.state, '', url.toString())
    }
  }
  return next
}

export type Interpolation = Record<string, string | number>

/** 非组件代码 / 动态 key 用；组件内优先 `useTranslation()`。 */
export function tGlobal(key: string, params?: Interpolation): string {
  const tr = i18n.t as unknown as (k: string, p?: Interpolation) => string
  return tr(key, params)
}

/** 组件内动态 key 用（typed `t` 只接受字面量）。 */
export function translate(
  t: unknown,
  key: string,
  params?: Interpolation,
): string {
  const tr = t as (k: string, p?: Interpolation) => string
  return tr(key, params)
}

export function keyExists(key: string): boolean {
  const exists = i18n.exists as unknown as (k: string) => boolean
  return exists(key)
}

/**
 * 稳定枚举码 → 词条；未定义时回退到调用方给的展示文案（通常是后端中文）。
 * 这是「后端内容适配层」的核心：code 优先，中文兜底。
 */
export function enumLabel(scope: string, code: string | null | undefined, fallback = ''): string {
  if (code == null || code === '') return fallback || '—'
  const key = `${scope}.${code}`
  return keyExists(key) ? tGlobal(key) : fallback || String(code)
}

export const statusLabel = (code: string | null | undefined, fallback = ''): string =>
  enumLabel('labels.status', code, fallback)

void i18n.use(initReactI18next).init({
  resources: {
    zh: { translation: zhCN },
    en: { translation: enUS },
  },
  lng: detectLocale(),
  fallbackLng: 'zh',
  defaultNS: 'translation',
  interpolation: { escapeValue: false },
  returnNull: false,
  saveMissing: false,
  react: { useSuspense: false },
})

// 首屏（含刷新后从 localStorage 读回英文）也要让 `<html lang>` 与界面一致，
// 否则英文排版微调与无障碍朗读都会落在中文设置上。注意这里不写 localStorage，
// 避免把“默认中文”误记成用户显式选择。
syncDocumentLang(detectLocale())

export default i18n
