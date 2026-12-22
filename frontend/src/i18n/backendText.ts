/**
 * 后端固定句式 / 封闭取值的中文适配层。
 *
 * 后端目前只返回中文；前端请求已带 `Accept-Language` / `X-Locale`，
 * 待后端按语言返回后本文件可整体删除。
 * 原则：能按稳定 code 映射的优先按 code（告警 rule_code、邀请 scope、渠道），
 * 命中不了就原样显示后端中文——业务自由文本（任务名、会议主题、结论纪要）本就不翻译。
 */
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { keyExists, translate } from './index'

const CHANNEL_KEY: Record<string, string> = {
  飞书日历: 'backend.channel.feishu',
  邮件: 'backend.channel.email',
  'Teams 会议': 'backend.channel.teams',
}

const SCOPE_KEY: Record<string, string> = {
  team: 'backend.scope.team',
  all: 'backend.scope.all',
  launch_team: 'backend.scope.launch_team',
  launch_all: 'backend.scope.launch_all',
  pmc: 'backend.scope.pmc',
  custom: 'backend.scope.custom',
}

export function useBackendText() {
  const { t, i18n } = useTranslation()
  return useMemo(() => {
    const tr = t as unknown
    const ruleField = (code: string | null | undefined, field: 'label' | 'description'): string => {
      if (!code) return ''
      const key = `rules.${code}.${field}`
      return keyExists(key) ? translate(tr, key) : ''
    }
    const pick = (map: Record<string, string>, value?: string | null): string => {
      if (!value) return '—'
      const key = map[value]
      return key ? translate(tr, key) : value
    }
    return {
      /** 告警规则名：按 rule_code 映射，未收录的规则回退后端中文。 */
      ruleLabel: (code?: string | null, fallback = ''): string => ruleField(code, 'label') || fallback || (code ?? ''),
      /** 告警规则说明：同上。 */
      ruleDescription: (code?: string | null, fallback = ''): string =>
        ruleField(code, 'description') || fallback,
      /** 邀请渠道（飞书日历 / 邮件 / Teams 会议）。 */
      channel: (value?: string | null): string => pick(CHANNEL_KEY, value),
      /** 邀请范围码（team / all / launch_team / launch_all / pmc / custom）。 */
      scope: (value?: string | null): string => pick(SCOPE_KEY, value),
    }
  }, [t, i18n.language])
}

export type BackendText = ReturnType<typeof useBackendText>
