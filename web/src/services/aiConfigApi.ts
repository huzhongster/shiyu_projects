/**
 * SYS-12 大模型接入配置（`system` 模块）。
 *
 * - `GET  /api/v1/ai-config`         读取当前租户的接入配置（密钥只回 `******` + 尾号）
 * - `PUT  /api/v1/ai-config`         保存配置（`apiKey` 传 `******` 表示保持不变）
 * - `POST /api/v1/ai-config/test`    连通性测试，允许提交**未保存的草稿值**
 * - `GET  /api/v1/ai-config/resolve` 供业务侧取用调用参数（不含密钥）
 *
 * 这里**不做离线降级**：没有真实密钥时任何"演示成功"都是误导，
 * 页面在接口不可达时直接给出错误提示。
 */

import { http } from './http'

/** 常用服务商预设编码；后端目录若有新增，页面仍按 `code` 渲染。 */
export type AiProviderCode = 'deepseek' | 'qwen' | 'kimi' | 'openai' | 'ollama' | 'custom'

export interface AiProviderPreset {
  code: string
  name: string
  baseUrl: string
  defaultModel: string
  keyRequired: boolean
  docsUrl: string
  hint: string
}

/** 连通性测试的阶段：每一段对应一类可执行的排查建议。 */
export type AiTestStage = 'validate' | 'connect' | 'auth' | 'notfound' | 'model' | 'server' | 'ok'

export interface AiConfig {
  id: number | null
  provider: string
  providerName: string
  baseUrl: string
  model: string
  enabled: boolean
  temperature: number
  maxTokens: number
  timeoutSec: number
  remark: string | null
  /** 库内是否已存密钥（不返回明文） */
  apiKeySet: boolean
  /** 掩码占位 `******`，未配置时为空串 */
  apiKeyMasked: string
  /** 密钥尾号，便于用户确认是哪一把 */
  apiKeyHint: string | null
  /** Base URL + 模型 + 密钥齐备 */
  configured: boolean
  /** 服务端是否具备加密能力（缺 cryptography 时为 false） */
  cryptoAvailable: boolean
  providers: AiProviderPreset[]
  stageLabels: Record<string, string>
  lastTestAt: string | null
  lastTestOk: boolean | null
  lastTestStage: string | null
  lastTestStageLabel: string | null
  lastTestMessage: string | null
  lastTestLatencyMs: number | null
  createdAt: string | null
  updatedAt: string | null
}

export interface AiConfigPayload {
  provider: string
  baseUrl: string
  model: string
  /** 留空或 `******` 表示沿用已保存的密钥 */
  apiKey?: string
  enabled: boolean
  temperature?: number
  maxTokens?: number
  timeoutSec?: number
  remark?: string | null
  clearApiKey?: boolean
}

export interface AiTestPayload {
  provider?: string
  baseUrl?: string
  model?: string
  apiKey?: string
  timeoutSec?: number
}

export interface AiTestResult {
  ok: boolean
  stage: AiTestStage
  stageLabel: string
  endpoint: string | null
  httpStatus: number | null
  models: string[]
  modelCount: number
  attempts: number
  latencyMs: number
  message: string
  /** 测试目标与库内一致时，后端会回写「上次测试」状态 */
  persisted: boolean
  checkedAt: string
}

export interface AiResolved {
  configured: boolean
  enabled?: boolean
  provider?: string
  baseUrl?: string
  model?: string
  temperature?: number
  maxTokens?: number
  timeoutSec?: number
  apiKeySet?: boolean
  updatedAt?: string | null
}

/** 阶段 → 排查建议（右侧结果卡展示）。 */
export const STAGE_ADVICE: Record<string, string> = {
  validate: '先补齐接口地址、模型名与 API Key。',
  connect: '确认 Base URL 可以访问：内网服务需保证后端出站可达，代理需放行该域名。',
  auth: 'API Key 不正确或已过期，请到服务商控制台重新生成。',
  notfound: '地址不对：Base URL 需要包含版本段（如 /v1），不要带 /chat/completions。',
  model: '模型名不在账号可用范围内，请从返回的模型清单里选择。',
  server: '服务商返回了非预期状态，稍后重试或查看服务商状态页。',
  ok: '配置可用，开启开关后即可在业务中被调用。',
}

export const aiConfigApi = {
  detail: (): Promise<AiConfig> => http.get<AiConfig>('/ai-config'),
  save: (payload: AiConfigPayload): Promise<AiConfig> =>
    http.put<AiConfig>('/ai-config', payload),
  test: (payload: AiTestPayload): Promise<AiTestResult> =>
    http.post<AiTestResult>('/ai-config/test', payload),
  resolve: (): Promise<AiResolved> => http.get<AiResolved>('/ai-config/resolve'),
}
