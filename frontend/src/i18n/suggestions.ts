import { useTranslation } from 'react-i18next'
import zhAssistant from './locales/zh-CN/assistant'

/**
 * 后端推荐问题（`GET /api/v1/assistant/suggestions`）是后端文案，前端不能改动其内容
 * （它同时是要发给 `/assistant/ask` 的问题原文）。这里只做「显示层」映射：
 * 中文原文 → 词条 key，未知文本原样回显，后端新增词条也不会报错。
 */
const SUGGESTION_KEYS: Record<string, string> = Object.fromEntries(
  Object.entries(zhAssistant.suggestions).map(([k, v]) => [v, `assistant.suggestions.${k}`]),
)

/** 返回「显示用」的推荐问题文案；发送给接口的仍是后端原文。 */
export function useSuggestionLabel() {
  const { t } = useTranslation()
  return (raw: string): string => {
    const key = SUGGESTION_KEYS[raw]
    if (!key) return raw
    return (t as unknown as (k: string) => string)(key)
  }
}
