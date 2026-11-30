import { createI18n } from 'vue-i18n'
import { appStore, setLanguage, type AppLanguage } from '@/store'

export type I18nLocale = 'zh-CN' | 'en-US'

/** 词条记录（与 `public/data/languages.json` 的 data 项一致）。 */
interface LanguageRecord {
  code?: string
  text_zh?: string
  text_en?: string
  sort?: number
}

/** 本地词条文件地址（随构建产物发布在 public 下）。 */
const LANGUAGE_JSON = 'data/languages.json'

// 将业务语言枚举映射为 vue-i18n 使用的 locale。
export const toI18nLocale = (language: AppLanguage): I18nLocale => (
  language === 'en' ? 'en-US' : 'zh-CN'
)

// 将词条列表组装为 vue-i18n 的消息结构。
const toMessages = (records: LanguageRecord[]) => records.reduce(
  (messages, record) => {
    if (!record.code) return messages
    messages['zh-CN'][record.code] = record.text_zh || record.text_en || record.code
    messages['en-US'][record.code] = record.text_en || record.text_zh || record.code
    return messages
  },
  {
    'zh-CN': {},
    'en-US': {},
  } as Record<I18nLocale, Record<string, string>>,
)

// 全局 i18n 实例，基础词条启动后从本地 JSON 合并。
export const i18n = createI18n({
  legacy: false,
  globalInjection: true,
  locale: toI18nLocale(appStore.language),
  fallbackLocale: 'zh-CN',
  messages: {
    'zh-CN': {},
    'en-US': {},
  },
})

// 切换 vue-i18n 当前语言。
const setI18nLanguage = (language: AppLanguage) => {
  i18n.global.locale.value = toI18nLocale(language)
}

// 读取本地词条文件。长城后端没有 `/api/languages`，词条只来自静态 JSON。
const loadI18nMessages = async () => {
  const base = import.meta.env.BASE_URL || '/'
  const response = await fetch(`${base}${LANGUAGE_JSON}`)
  if (!response.ok) {
    throw new Error(`词条文件加载失败: ${response.status} ${response.statusText}`)
  }

  const body: any = await response.json()
  const records: LanguageRecord[] = Array.isArray(body) ? body : (body?.data || [])
  const messages = toMessages(records)

  i18n.global.mergeLocaleMessage('zh-CN', messages['zh-CN'])
  i18n.global.mergeLocaleMessage('en-US', messages['en-US'])
}

let languageLoadPromise: Promise<void> | null = null

// 复用同一次词条加载，避免重复拉取。
const ensureI18nMessages = async () => {
  if (!languageLoadPromise) {
    languageLoadPromise = loadI18nMessages().catch((error) => {
      languageLoadPromise = null
      throw error
    })
  }
  await languageLoadPromise
}

// 应用业务语言：持久化选择、切换 vue-i18n locale、加载词条。
export const applyLanguage = async (language: AppLanguage) => {
  setLanguage(language)
  setI18nLanguage(language)

  try {
    await ensureI18nMessages()
  } catch (error) {
    console.error('[i18n] Failed to load messages:', error)
  }
}
