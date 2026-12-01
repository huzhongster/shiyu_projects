<script setup lang="ts">
/**
 * SYS-12 大模型配置
 *
 * 一套租户级的大模型接入参数（服务商 / Base URL / 模型 / API Key），
 * 供后续「AI 助手、报工语义解析、工单排产建议」等能力读取。
 *
 * 交互约定：
 * - 密钥**只上行不下行**：接口只回 `******` 与尾号，输入框永远不回填；
 *   留空 = 不修改，填新值 = 覆盖。
 * - 「测试连接」用的是**当前表单值**（含未保存的草稿），页面会明确提示
 *   `persisted` 状态，避免把草稿测试结果误当成已保存配置的健康度。
 * - 后端把连通性失败拆成 `connect / auth / notfound / model / server` 阶段，
 *   右侧结果卡按阶段给出排查建议，而不是笼统的「测试失败」。
 */
import { computed, onMounted, reactive, ref } from 'vue'

import { useAppStore } from '@/app/store'
import AppTag from '@/components/ui/AppTag.vue'
import AiAgentAvatar from '@/components/ai/AiAgentAvatar.vue'
import { openAiDock } from '@/components/ai/aiDock'
import { aiConfigApi, STAGE_ADVICE } from '@/services/aiConfigApi'
import type { AiConfig, AiConfigPayload, AiProviderPreset, AiTestResult } from '@/services/aiConfigApi'
import { errorMessage, useAsyncData } from '@/modules/cfg/composables/useAsyncData'
import CfgButton from '@/modules/cfg/components/CfgButton.vue'
import CfgField from '@/modules/cfg/components/CfgField.vue'
import CfgIcon from '@/modules/cfg/components/CfgIcon.vue'
import CfgLayout from '@/modules/cfg/components/CfgLayout.vue'
import '@/modules/cfg/cfg.css'
import '@/modules/sys/sys.css'

const store = useAppStore()

const EMPTY: AiConfig = {
  id: null,
  provider: 'custom',
  providerName: '自定义 / OpenAI 兼容',
  baseUrl: '',
  model: '',
  enabled: false,
  temperature: 0.3,
  maxTokens: 1024,
  timeoutSec: 30,
  remark: null,
  apiKeySet: false,
  apiKeyMasked: '',
  apiKeyHint: null,
  configured: false,
  cryptoAvailable: true,
  providers: [],
  stageLabels: {},
  lastTestAt: null,
  lastTestOk: null,
  lastTestStage: null,
  lastTestStageLabel: null,
  lastTestMessage: null,
  lastTestLatencyMs: null,
  createdAt: null,
  updatedAt: null,
}

const state = useAsyncData<AiConfig>(() => aiConfigApi.detail(), EMPTY)

const form = reactive({
  provider: 'custom',
  baseUrl: '',
  model: '',
  apiKey: '',
  enabled: false,
  temperature: 0.3,
  maxTokens: 1024,
  timeoutSec: 30,
})

const saving = ref(false)
const testing = ref(false)
const secretVisible = ref(false)
const confirmingClear = ref(false)
const result = ref<AiTestResult | null>(null)
const resultError = ref('')
/** 保存时的表单指纹，用于判断是否有未保存修改 */
const snapshot = ref('')

/** 头像入口：直接展开全局的智能问数对话框（就在本页，校验一下配置完能不能用）。 */
function openDock(): void {
  openAiDock()
}

const config = computed(() => state.data.value)
const loading = computed(() => state.loading.value)
const errorText = computed(() => state.error.value)

const providers = computed<AiProviderPreset[]>(() => config.value.providers)
const activePreset = computed<AiProviderPreset | undefined>(() =>
  providers.value.find((item) => item.code === form.provider) ?? providers.value[providers.value.length - 1],
)
const keyRequired = computed(() => activePreset.value?.keyRequired ?? true)
const keyPlaceholder = computed(() =>
  config.value.apiKeySet
    ? `已保存（尾号 ${config.value.apiKeyHint || '****'}），留空表示不修改`
    : '粘贴服务商控制台生成的 API Key',
)

/** 表单维度是否参数齐备（含未保存的编辑），与后端的 configured 口径一致。 */
const formReady = computed(() => {
  if (!form.baseUrl.trim() || !form.model.trim()) return false
  if (!keyRequired.value) return true
  return Boolean(form.apiKey.trim()) || config.value.apiKeySet
})

/** 后端返回的是无时区 ISO 串，转成「YYYY-MM-DD HH:mm」便于阅读。 */
function fmtTime(value?: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (input: number): string => String(input).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

function fingerprint(): string {
  return JSON.stringify({
    provider: form.provider,
    baseUrl: form.baseUrl.trim(),
    model: form.model.trim(),
    apiKey: form.apiKey,
    enabled: form.enabled,
    temperature: Number(form.temperature),
    maxTokens: Number(form.maxTokens),
    timeoutSec: Number(form.timeoutSec),
  })
}

const dirty = computed(() => fingerprint() !== snapshot.value)

function syncForm(data: AiConfig): void {
  form.provider = data.provider || 'custom'
  form.baseUrl = data.baseUrl || ''
  form.model = data.model || ''
  form.apiKey = ''
  form.enabled = Boolean(data.enabled)
  form.temperature = Number(data.temperature ?? 0.3)
  form.maxTokens = Number(data.maxTokens ?? 1024)
  form.timeoutSec = Number(data.timeoutSec ?? 30)
  snapshot.value = fingerprint()
}

async function reload(): Promise<void> {
  await state.reload()
  if (!state.error.value) syncForm(state.data.value)
}

function applyPreset(preset: AiProviderPreset): void {
  const previous = activePreset.value
  form.provider = preset.code
  if (preset.baseUrl) form.baseUrl = preset.baseUrl
  const reusable = !form.model.trim() || form.model === previous?.defaultModel
  if (preset.defaultModel && reusable) form.model = preset.defaultModel
}

function selectProvider(code: string): void {
  const preset = providers.value.find((item) => item.code === code)
  if (preset) applyPreset(preset)
  else form.provider = code
}

function buildPayload(): AiConfigPayload {
  const payload: AiConfigPayload = {
    provider: form.provider,
    baseUrl: form.baseUrl.trim(),
    model: form.model.trim(),
    enabled: form.enabled,
    temperature: Number(form.temperature),
    maxTokens: Number(form.maxTokens),
    timeoutSec: Number(form.timeoutSec),
  }
  const key = form.apiKey.trim()
  if (key && key !== config.value.apiKeyMasked) payload.apiKey = key
  return payload
}

async function save(extra?: Partial<AiConfigPayload>): Promise<boolean> {
  if (saving.value) return false
  saving.value = true
  confirmingClear.value = false
  try {
    const data = await aiConfigApi.save({ ...buildPayload(), ...extra })
    state.data.value = data
    syncForm(data)
    store.notify('大模型配置已保存', 'success')
    return true
  } catch (err) {
    store.notify(errorMessage(err), 'error')
    return false
  } finally {
    saving.value = false
  }
}

async function clearKey(): Promise<void> {
  if (!confirmingClear.value) {
    confirmingClear.value = true
    return
  }
  if (form.enabled) {
    confirmingClear.value = false
    store.notify('请先关闭「启用大模型能力」，再清除已保存的密钥', 'warning')
    return
  }
  const ok = await save({ clearApiKey: true })
  confirmingClear.value = false
  if (ok) store.notify('已清除保存的 API Key', 'info')
}

async function runTest(): Promise<void> {
  if (testing.value) return
  testing.value = true
  resultError.value = ''
  try {
    const data = await aiConfigApi.test({
      provider: form.provider,
      baseUrl: form.baseUrl.trim(),
      model: form.model.trim(),
      apiKey: form.apiKey.trim() || undefined,
      timeoutSec: Number(form.timeoutSec),
    })
    result.value = data
    if (data.persisted) {
      state.data.value = {
        ...state.data.value,
        lastTestAt: data.checkedAt,
        lastTestOk: data.ok,
        lastTestStage: data.stage,
        lastTestStageLabel: data.stageLabel,
        lastTestMessage: data.message,
        lastTestLatencyMs: data.latencyMs,
      }
    }
    store.notify(data.ok ? '连通性测试通过' : `测试未通过：${data.stageLabel}`, data.ok ? 'success' : 'warning')
  } catch (err) {
    result.value = null
    resultError.value = errorMessage(err)
    store.notify(resultError.value, 'error')
  } finally {
    testing.value = false
  }
}

function stageTone(stage: string | null): 'done' | 'delay' | 'warning' | 'idle' {
  if (stage === 'ok') return 'done'
  if (stage === 'auth' || stage === 'connect') return 'delay'
  if (stage === 'notfound' || stage === 'model' || stage === 'server') return 'warning'
  return 'idle'
}

const advice = computed(() => (result.value ? STAGE_ADVICE[result.value.stage] ?? '' : ''))
const shownModels = computed(() => (result.value ? result.value.models.slice(0, 12) : []))
const hiddenModelCount = computed(() =>
  result.value ? Math.max(0, result.value.modelCount - shownModels.value.length) : 0,
)

function copyDiagnosis(): void {
  const current = result.value
  if (!current) return
  const text = [
    `阶段：${current.stageLabel}（${current.stage}）`,
    `结果：${current.ok ? '通过' : '未通过'}`,
    `地址：${form.baseUrl.trim()}`,
    `模型：${form.model.trim() || '未填写'}`,
    `端点：${current.endpoint || '-'} · HTTP ${current.httpStatus ?? '-'}`,
    `耗时：${current.latencyMs}ms · 尝试 ${current.attempts} 次`,
    `信息：${current.message}`,
  ].join('\n')
  void navigator.clipboard?.writeText(text).then(
    () => store.notify('诊断信息已复制', 'success'),
    () => store.notify('复制失败，请手动选择文本', 'warning'),
  )
}

onMounted(() => {
  void reload()
})
</script>

<template>
  <CfgLayout page-id="SYS-12" :loading="loading" :error="errorText" @retry="reload">
    <template #head>
      <AppTag :tone="config.enabled ? 'done' : 'idle'" dot>
        {{ config.enabled ? '已启用' : '未启用' }}
      </AppTag>
      <AppTag :tone="formReady ? 'done' : 'warning'" size="sm">
        {{ formReady ? '参数齐备' : '参数不完整' }}
      </AppTag>
      <span class="cfg-muted">
        {{ activePreset?.name || config.providerName }}
        <template v-if="form.model"> · {{ form.model }}</template>
        <template v-if="config.apiKeyHint"> · 密钥尾号 {{ config.apiKeyHint }}</template>
      </span>
      <span v-if="dirty" class="cfg-muted">· 有未保存的修改</span>
    </template>

    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" :disabled="saving || testing" @click="reload">
        刷新
      </CfgButton>
      <CfgButton
        variant="soft"
        icon="power"
        :loading="testing"
        :disabled="saving"
        data-testid="ai-test"
        @click="runTest"
      >
        测试连接
      </CfgButton>
      <CfgButton
        variant="primary"
        icon="save"
        :loading="saving"
        :disabled="!dirty && Boolean(config.id)"
        data-testid="ai-save"
        @click="save()"
      >
        保存
      </CfgButton>
    </template>

    <div class="cfg-stack">
      <div v-if="!config.cryptoAvailable" class="cfg-alert">
        服务端未安装 <code class="cfg-mono">cryptography</code>，密钥将以明文落库。
        请先在部署环境补齐依赖（<code class="cfg-mono">pip install cryptography</code>）再录入密钥。
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          服务商预设
          <span class="cfg-muted">点选后自动填入接口地址与默认模型，仍可手工修改</span>
        </div>
        <div class="cfg-panel__body">
          <div class="sys-ai-presets">
            <button
              v-for="preset in providers"
              :key="preset.code"
              type="button"
              class="sys-ai-preset"
              :class="{ 'is-active': form.provider === preset.code }"
              :data-testid="`ai-preset-${preset.code}`"
              @click="applyPreset(preset)"
            >
              <span class="sys-ai-preset__name">{{ preset.name }}</span>
              <span class="sys-ai-preset__meta">
                {{ preset.keyRequired ? '需 API Key' : '免密钥' }}
              </span>
            </button>
          </div>
          <div v-if="activePreset?.hint" class="cfg-field__hint">
            {{ activePreset.hint }}
            <a
              v-if="activePreset.docsUrl"
              class="cfg-link"
              :href="activePreset.docsUrl"
              target="_blank"
              rel="noreferrer"
            >
              {{ activePreset.keyRequired ? '获取 API Key' : '查看安装说明' }}
            </a>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">
          接入参数
          <span class="cfg-muted">一租户一份配置，保存后立即对全部业务生效</span>
        </div>
        <div class="cfg-panel__body">
          <div class="sys-ai-form">
            <CfgField label="服务商">
              <select
                class="cfg-select"
                :value="form.provider"
                data-testid="ai-provider"
                @change="selectProvider(($event.target as HTMLSelectElement).value)"
              >
                <option v-for="preset in providers" :key="preset.code" :value="preset.code">
                  {{ preset.name }}
                </option>
              </select>
            </CfgField>

            <CfgField
              label="模型名"
              required
              :hint="activePreset?.defaultModel ? `默认 ${activePreset.defaultModel}` : '按服务商文档填写模型 ID'"
            >
              <input
                v-model="form.model"
                class="cfg-input cfg-mono"
                list="ai-model-options"
                :placeholder="activePreset?.defaultModel || '如 deepseek-chat'"
                autocomplete="off"
                data-testid="ai-model"
              />
              <datalist id="ai-model-options">
                <option v-for="name in shownModels" :key="name" :value="name" />
              </datalist>
            </CfgField>

            <CfgField
              label="接口地址（Base URL）"
              required
              class="sys-ai-form__wide"
              hint="需要包含版本段（如 /v1）；本地 Ollama 填 http://127.0.0.1:11434/v1"
            >
              <input
                v-model="form.baseUrl"
                class="cfg-input cfg-mono"
                :placeholder="activePreset?.baseUrl || 'https://example.com/v1'"
                autocomplete="off"
                spellcheck="false"
                data-testid="ai-baseurl"
              />
            </CfgField>

            <CfgField
              label="API Key"
              class="sys-ai-form__wide"
              :required="keyRequired"
              :hint="keyPlaceholder"
            >
              <div class="sys-ai-secret">
                <input
                  v-model="form.apiKey"
                  class="cfg-input cfg-mono"
                  :type="secretVisible ? 'text' : 'password'"
                  :placeholder="config.apiKeySet ? '留空则不修改' : 'sk-…'"
                  autocomplete="off"
                  spellcheck="false"
                  data-testid="ai-apikey"
                />
                <button
                  type="button"
                  class="sys-ai-secret__eye"
                  :aria-label="secretVisible ? '隐藏密钥' : '显示密钥'"
                  @click="secretVisible = !secretVisible"
                >
                  <CfgIcon :name="secretVisible ? 'close' : 'edit'" :size="14" />
                </button>
              </div>
              <div v-if="config.apiKeySet" class="cfg-inline" style="margin-top: var(--sp-2)">
                <AppTag tone="neutral" size="sm">已保存 · 尾号 {{ config.apiKeyHint || '****' }}</AppTag>
                <CfgButton
                  v-if="!confirmingClear"
                  variant="ghost"
                  size="sm"
                  icon="trash"
                  @click="clearKey"
                >
                  清除密钥
                </CfgButton>
                <template v-else>
                  <span class="cfg-muted">确认清除已保存的密钥？</span>
                  <CfgButton variant="danger" size="sm" :loading="saving" @click="clearKey">
                    确认清除
                  </CfgButton>
                  <CfgButton variant="ghost" size="sm" @click="confirmingClear = false">取消</CfgButton>
                </template>
              </div>
            </CfgField>
          </div>

          <div class="sys-ai-switch">
            <div>
              <div class="cfg-strong">启用大模型能力</div>
              <div class="cfg-field__hint">
                关闭后配置仍然保留，但业务侧不会调用；启用前必须填写地址、模型与密钥。
              </div>
            </div>
            <div class="sys-ai-switch__side">
              <button
                class="sys-ai-agent"
                :class="{ 'is-off': !form.enabled }"
                type="button"
                aria-label="打开智能问数对话框"
                data-testid="ai-open-dock"
                @click="openDock"
              >
                <span class="sys-ai-agent__float">
                  <AiAgentAvatar :size="40" :muted="!form.enabled" />
                </span>
                <span class="sys-ai-agent__tip">问问智能客服</span>
              </button>
              <button
                type="button"
                class="sys-switch"
                :class="{ 'is-on': form.enabled }"
                aria-label="启用大模型能力"
                data-testid="ai-enabled"
                @click="form.enabled = !form.enabled"
              />
            </div>
          </div>

          <details class="sys-ai-advanced">
            <summary>高级参数</summary>
            <div class="sys-ai-form" style="margin-top: var(--sp-3)">
              <CfgField label="Temperature" hint="0 更稳定，1 更发散；建议 0.2 ~ 0.5">
                <input v-model.number="form.temperature" class="cfg-input" type="number" min="0" max="2" step="0.1" />
              </CfgField>
              <CfgField label="最大输出 Token" hint="单次回复上限，1 ~ 32768">
                <input v-model.number="form.maxTokens" class="cfg-input" type="number" min="1" max="32768" step="1" />
              </CfgField>
              <CfgField label="请求超时（秒）" hint="1 ~ 120；生产环境建议不小于 30">
                <input v-model.number="form.timeoutSec" class="cfg-input" type="number" min="1" max="120" step="1" />
              </CfgField>
            </div>
          </details>

          <div class="cfg-inline" style="margin-top: var(--sp-4); gap: var(--sp-2)">
            <CfgButton variant="primary" icon="save" :loading="saving" @click="save()">保存配置</CfgButton>
            <CfgButton variant="soft" icon="power" :loading="testing" @click="runTest">测试连接</CfgButton>
            <CfgButton
              variant="ghost"
              icon="reset"
              :disabled="!dirty || saving"
              @click="syncForm(config)"
            >
              撤销修改
            </CfgButton>
          </div>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">
          <span>连通性测试</span>
          <CfgButton
            v-if="result"
            variant="ghost"
            size="sm"
            icon="copy"
            @click="copyDiagnosis"
          >
            复制诊断
          </CfgButton>
        </div>
        <div class="cfg-panel__body">
          <div v-if="resultError" class="cfg-alert">{{ resultError }}</div>
          <div v-else-if="!result" class="cfg-empty">
            还没有测试结果<br />
            点击「测试连接」按当前表单值发起一次探测
          </div>
          <div v-else class="sys-ai-result" :class="result.ok ? 'sys-ai-result--ok' : 'sys-ai-result--bad'">
            <div class="sys-ai-result__head">
              <AppTag :tone="result.ok ? 'done' : 'delay'" dot>
                {{ result.ok ? '连接正常' : '未通过' }}
              </AppTag>
              <AppTag tone="neutral" size="sm">{{ result.stageLabel }}</AppTag>
              <span class="cfg-mono cfg-muted" style="margin-left: auto">{{ result.latencyMs }}ms</span>
            </div>
            <div class="sys-ai-result__message">{{ result.message }}</div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">端点</span>
              <span class="cfg-kv__value cfg-mono">{{ result.endpoint || '—' }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">HTTP</span>
              <span class="cfg-kv__value cfg-mono">{{ result.httpStatus ?? '—' }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">探测次数</span>
              <span class="cfg-kv__value">{{ result.attempts }}</span>
            </div>
            <div v-if="shownModels.length" class="sys-ai-models">
              <AppTag v-for="name in shownModels" :key="name" tone="neutral" size="sm">{{ name }}</AppTag>
              <AppTag v-if="hiddenModelCount" tone="neutral" size="sm">+{{ hiddenModelCount }}</AppTag>
            </div>
            <div v-if="advice" class="cfg-field__hint">{{ advice }}</div>
            <div class="cfg-field__hint">
              {{
                result.persisted
                  ? '本次测试的地址/模型/密钥与已保存配置一致，结果已记录。'
                  : '本次测试使用的是未保存（或与库内不同）的草稿值，不会写入配置状态。'
              }}
            </div>
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">上次测试</div>
        <div class="cfg-panel__body">
          <template v-if="config.lastTestAt">
            <div class="cfg-kv">
              <span class="cfg-kv__label">结果</span>
              <span class="cfg-kv__value">
                <AppTag :tone="stageTone(config.lastTestStage)" size="sm">
                  {{ config.lastTestOk ? '通过' : '未通过' }} · {{ config.lastTestStageLabel || '未知阶段' }}
                </AppTag>
              </span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">时间</span>
              <span class="cfg-kv__value cfg-mono">{{ fmtTime(config.lastTestAt) }}</span>
            </div>
            <div class="cfg-kv">
              <span class="cfg-kv__label">耗时</span>
              <span class="cfg-kv__value">{{ config.lastTestLatencyMs ?? '—' }} ms</span>
            </div>
            <div v-if="config.lastTestMessage" class="cfg-field__hint">{{ config.lastTestMessage }}</div>
          </template>
          <div v-else class="cfg-empty">尚未记录过测试结果</div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">密钥与安全</div>
        <div class="cfg-panel__body">
          <div class="cfg-kv">
            <span class="cfg-kv__label">存储方式</span>
            <span class="cfg-kv__value">
              <AppTag :tone="config.cryptoAvailable ? 'done' : 'warning'" size="sm">
                {{ config.cryptoAvailable ? 'Fernet 加密入库' : '明文（缺依赖）' }}
              </AppTag>
            </span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">密钥状态</span>
            <span class="cfg-kv__value">
              {{ config.apiKeySet ? `已保存 · 尾号 ${config.apiKeyHint || '****'}` : '未保存' }}
            </span>
          </div>
          <div class="cfg-kv">
            <span class="cfg-kv__label">最近更新</span>
            <span class="cfg-kv__value cfg-mono">{{ fmtTime(config.updatedAt) }}</span>
          </div>
          <div class="cfg-field__hint" style="margin-top: var(--sp-2)">
            接口与审计日志都不会回显明文密钥；密钥只在保存时上行一次，页面刷新后需重新粘贴才会覆盖。
          </div>
        </div>
      </div>

      <div class="cfg-panel">
        <div class="cfg-panel__head">能用来做什么</div>
        <div class="cfg-panel__body">
          <div class="cfg-list">
            <div class="cfg-list__item">
              <span class="cfg-list__item-main">
                智能问数（已上线）
                <span class="cfg-list__item-sub">
                  右下角 ✦ 对话窗口里用自然语言问数，能直接查询本租户的报表数据
                </span>
              </span>
            </div>
            <div class="cfg-list__item">
              <span class="cfg-list__item-main">
                工单智能排产
                <span class="cfg-list__item-sub">按交期、设备负荷给出建议顺序</span>
              </span>
            </div>
            <div class="cfg-list__item">
              <span class="cfg-list__item-main">
                报工语音/文本解析
                <span class="cfg-list__item-sub">「3 号机 A 件做了 120 个」直接生成报工单</span>
              </span>
            </div>
            <div class="cfg-list__item">
              <span class="cfg-list__item-main">
                质量异常归因
                <span class="cfg-list__item-sub">汇总历史不良与工序参数，给出可能原因</span>
              </span>
            </div>
          </div>
          <div class="cfg-field__hint" style="margin-top: var(--sp-2)">
            以上能力按需开启；配置完成并通过测试后，业务侧即可读取
            <code class="cfg-mono">resolve</code> 返回的调用参数。
          </div>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
