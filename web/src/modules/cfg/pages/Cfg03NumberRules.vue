<script setup lang="ts">
/**
 * CFG-03 自定义编号规则
 * 左：单号类型列表（含后端内置默认规则）；中：五段式规则编辑；右：实时编号预览。
 */
import { computed, onMounted, ref, watch } from 'vue'

import { useAppStore } from '@/app/store'
import { numberRulesApi } from '@/services/configApi'
import type { NumberRule } from '@/services/configApi'
import CfgButton from '../components/CfgButton.vue'
import CfgIcon from '../components/CfgIcon.vue'
import CfgLayout from '../components/CfgLayout.vue'
import CfgField from '../components/CfgField.vue'
import {
  DATE_PATTERN_OPTIONS,
  RESET_CYCLE_OPTIONS,
} from '../constants'
import { errorMessage, useAsyncData } from '../composables/useAsyncData'
import '@/modules/cfg/cfg.css'

const store = useAppStore()

const { data, loading, error, reload } = useAsyncData<NumberRule[]>(() => numberRulesApi.list(), [])

const selectedKey = ref('')
const form = ref({
  prefix: '',
  separator: '',
  datePattern: 'yyyyMMdd',
  digits: 4,
  resetCycle: 'DAY',
  enabled: true,
})
const saved = ref({ ...form.value })
const preview = ref('')
const previewing = ref(false)
const saving = ref(false)

const current = computed<NumberRule | undefined>(() => data.value.find((rule) => rule.ruleKey === selectedKey.value))
const dirty = computed(() => JSON.stringify(form.value) !== JSON.stringify(saved.value))

function select(rule: NumberRule): void {
  selectedKey.value = rule.ruleKey
  form.value = {
    prefix: String(rule.prefix ?? ''),
    separator: String(rule.separator ?? ''),
    datePattern: String(rule.datePattern ?? ''),
    digits: Number(rule.digits ?? 4),
    resetCycle: String(rule.resetCycle ?? 'DAY'),
    enabled: rule.enabled !== false,
  }
  saved.value = { ...form.value }
  preview.value = typeof rule.sample === 'string' ? rule.sample : ''
}

watch(
  data,
  (rules) => {
    if (rules.length === 0) return
    const exists = rules.some((rule) => rule.ruleKey === selectedKey.value)
    if (exists) return
    const first = rules[0]
    if (first) select(first)
  },
  { immediate: true },
)

/** 本地按规则拼一个示例单号（不依赖接口）。 */
function compose(): string {
  const now = new Date()
  const pad = (value: number, size: number): string => String(value).padStart(size, '0')
  const date = form.value.datePattern
    .replace('yyyy', String(now.getFullYear()))
    .replace('yy', pad(now.getFullYear() % 100, 2))
    .replace('MM', pad(now.getMonth() + 1, 2))
    .replace('dd', pad(now.getDate(), 2))
  return `${form.value.prefix}${date}${form.value.separator}${pad(1, Number(form.value.digits) || 1)}`
}

async function runPreview(): Promise<void> {
  if (!selectedKey.value) return
  previewing.value = true
  try {
    const value = await numberRulesApi.preview(selectedKey.value)
    preview.value = typeof value === 'string' ? value : compose()
  } catch (err) {
    preview.value = compose()
    store.notify(errorMessage(err), 'error')
  } finally {
    previewing.value = false
  }
}

async function save(): Promise<void> {
  if (!selectedKey.value) return
  saving.value = true
  try {
    await numberRulesApi.save({
      ruleKey: selectedKey.value,
      prefix: form.value.prefix,
      separator: form.value.separator,
      datePattern: form.value.datePattern,
      digits: Number(form.value.digits) || 1,
      resetCycle: form.value.resetCycle,
      enabled: form.value.enabled,
    })
    saved.value = { ...form.value }
    store.notify('编号规则已保存', 'success')
    await reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    saving.value = false
  }
}

onMounted(reload)
</script>

<template>
  <CfgLayout page-id="CFG-03" :loading="loading" :error="error" @retry="reload">
    <template #head>
      <span class="cfg-muted">统一维护各类单号的生成规则；内置规则首次保存后即成为租户自定义规则。</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="refresh" @click="reload">刷新</CfgButton>
      <CfgButton variant="primary" icon="save" :disabled="!dirty || saving" :loading="saving" @click="save">保存规则</CfgButton>
    </template>

    <template #left>
      <div class="cfg-panel">
        <div class="cfg-panel__head">单号类型<span class="cfg-muted">{{ data.length }} 种</span></div>
        <div class="cfg-panel__body cfg-panel__body--tight">
          <div class="cfg-list">
            <button
              v-for="rule in data"
              :key="rule.ruleKey"
              type="button"
              class="cfg-list__item"
              :class="{ 'is-active': rule.ruleKey === selectedKey }"
              @click="select(rule)"
            >
              <span class="cfg-list__icon"><CfgIcon name="hash" :size="15" /></span>
              <span class="cfg-list__item-main">
                {{ rule.name || rule.ruleKey }}
                <span class="cfg-list__item-sub cfg-mono">{{ rule.ruleKey }}</span>
              </span>
              <span v-if="rule.inherited" class="cfg-list__badge">默认</span>
              <span v-else class="cfg-list__sample">{{ rule.sample }}</span>
            </button>
          </div>
        </div>
      </div>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">
        <span>{{ current?.name || selectedKey || '编号规则' }}</span>
        <span v-if="dirty" class="cfg-muted">有未保存的修改</span>
      </div>
      <div class="cfg-panel__body">
        <div v-if="!current" class="cfg-empty">请选择左侧的单号类型</div>
        <template v-else>
          <div class="cfg-inline" style="gap: var(--sp-4)">
            <CfgField label="① 前缀" hint="如 GD、SO，可留空">
              <input v-model="form.prefix" class="cfg-input" placeholder="GD" style="width: 140px" />
            </CfgField>
            <CfgField label="② 分隔符" hint="如 - 或 /，可留空">
              <input v-model="form.separator" class="cfg-input" placeholder="-" style="width: 100px" />
            </CfgField>
            <CfgField label="③ 日期段">
              <select v-model="form.datePattern" class="cfg-select" style="width: 220px">
                <option v-for="option in DATE_PATTERN_OPTIONS" :key="String(option.value)" :value="String(option.value)">
                  {{ option.label }}
                </option>
              </select>
            </CfgField>
          </div>
          <div class="cfg-inline" style="gap: var(--sp-4)">
            <CfgField label="④ 流水位数" hint="1 ~ 10 位，不足补 0">
              <input v-model.number="form.digits" class="cfg-input" type="number" min="1" max="10" style="width: 120px" />
            </CfgField>
            <CfgField label="⑤ 重置周期">
              <select v-model="form.resetCycle" class="cfg-select" style="width: 180px">
                <option v-for="option in RESET_CYCLE_OPTIONS" :key="String(option.value)" :value="String(option.value)">
                  {{ option.label }}
                </option>
              </select>
            </CfgField>
            <CfgField label="启用状态">
              <label class="cfg-check"><input v-model="form.enabled" type="checkbox" />启用该规则</label>
            </CfgField>
          </div>

          <div class="cfg-stack">
            <span class="cfg-field__label">规则预览</span>
            <div class="cfg-inline">
              <code class="cfg-mono cfg-strong" style="font-size: var(--fs-16)">{{ preview || compose() }}</code>
              <CfgButton variant="soft" size="sm" icon="refresh" :loading="previewing" @click="runPreview">取下一个编号</CfgButton>
            </div>
            <span class="cfg-field__hint">预览由后端 `/config/number-rules/preview` 实时生成，不会占用流水号。</span>
          </div>
        </template>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">当前规则</div>
        <div class="cfg-panel__body">
          <div class="cfg-row">
            <span class="cfg-kv__label">单号类型</span>
            <span class="cfg-kv__value cfg-mono">{{ selectedKey || '-' }}</span>
          </div>
          <div class="cfg-row">
            <span class="cfg-kv__label">数据来源</span>
            <span class="cfg-kv__value">{{ current?.inherited ? '后端内置默认' : '租户自定义' }}</span>
          </div>
          <div class="cfg-row">
            <span class="cfg-kv__label">示例单号</span>
            <span class="cfg-kv__value cfg-mono">{{ preview || current?.sample || '-' }}</span>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">规则说明</div>
        <div class="cfg-panel__body">
          <p class="cfg-muted" style="margin: 0; line-height: 1.7">
            编号 = 前缀 + 日期段 + 分隔符 + 流水号。<br />
            按天/月/年重置时，跨周期流水号从 1 重新开始；<br />
            选择「不重置」则全租户连续递增。
          </p>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
