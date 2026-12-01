<script setup lang="ts">
/**
 * CFG-08 移动端卡片
 * 配置移动端首页展示哪些卡片、可用操作与外观；右侧为手机预览。
 *
 * 后端 `POST /config/mobile-cards` 只接受 `fields / actions / style` 三个字段，
 * 且按 `entity` upsert 第一条记录（`cards` 字段会被丢弃）。
 */
import { computed, onMounted, ref, watch } from 'vue'

import { PRODUCT_NAME } from '@/app/brand'
import { useAppStore } from '@/app/store'
import { mobileCardsApi } from '@/services/configApi'
import type { MobileCardConfig } from '@/services/configApi'
import CfgAction from '../components/CfgAction.vue'
import CfgButton from '../components/CfgButton.vue'
import CfgLayout from '../components/CfgLayout.vue'
import CfgField from '../components/CfgField.vue'
import {
  ENTITY_OPTIONS,
  MOBILE_CARD_OPTIONS,
  mobileCardLabel,
} from '../constants'
import { errorMessage, useAsyncData } from '../composables/useAsyncData'
import '@/modules/cfg/cfg.css'

const store = useAppStore()

const ACTION_OPTIONS = [
  { value: 'start', label: '开工' },
  { value: 'report', label: '报工' },
  { value: 'finish', label: '完工' },
  { value: 'scan', label: '扫码' },
  { value: 'pause', label: '暂停' },
] as const

const THEME_OPTIONS = [
  { value: 'blue', label: '标准蓝' },
  { value: 'green', label: '生产绿' },
  { value: 'orange', label: '警示橙' },
  { value: 'dark', label: '暗色' },
] as const

const entity = ref('work_order')
const selectedFields = ref<string[]>([])
const actions = ref<string[]>([])
const theme = ref('blue')
const compact = ref(false)
const recordId = ref<number | null>(null)

const cards = useAsyncData<MobileCardConfig[]>(
  () => mobileCardsApi.list({ entity: entity.value }),
  [],
)
const saving = ref(false)
const dirty = ref(false)

const current = computed<MobileCardConfig | undefined>(() => cards.data.value[0])

function parseArray(value: unknown): string[] {
  return Array.isArray(value) ? value.map(String) : []
}

function parseStyle(value: unknown): { theme: string; compact: boolean } {
  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>
    return { theme: String(record.theme ?? 'blue'), compact: Boolean(record.compact) }
  }
  return { theme: 'blue', compact: false }
}

function apply(record: MobileCardConfig | undefined): void {
  recordId.value = record?.id ?? null
  selectedFields.value = parseArray(record?.fields)
  actions.value = parseArray(record?.actions)
  const style = parseStyle(record?.style)
  theme.value = style.theme
  compact.value = style.compact
  dirty.value = false
}

watch(
  cards.data,
  (list) => apply(list[0]),
  { immediate: true },
)

watch(entity, () => {
  void cards.reload()
})

function touch(): void {
  dirty.value = true
}

function isChecked(key: string): boolean {
  return selectedFields.value.includes(key)
}

function toggleCard(key: string, checked: boolean): void {
  selectedFields.value = checked
    ? [...selectedFields.value.filter((item) => item !== key), key]
    : selectedFields.value.filter((item) => item !== key)
  touch()
}

function toggleAction(key: string, checked: boolean): void {
  actions.value = checked
    ? [...actions.value.filter((item) => item !== key), key]
    : actions.value.filter((item) => item !== key)
  touch()
}

function moveCard(index: number, offset: number): void {
  const target = index + offset
  if (target < 0 || target >= selectedFields.value.length) return
  const list = [...selectedFields.value]
  const moved = list[index]
  const swap = list[target]
  if (moved === undefined || swap === undefined) return
  list[index] = swap
  list[target] = moved
  selectedFields.value = list
  touch()
}

async function submit(): Promise<void> {
  if (selectedFields.value.length === 0) {
    store.notify('请至少选择一个卡片', 'warning')
    return
  }
  saving.value = true
  try {
    const payload: Record<string, unknown> = {
      entity: entity.value,
      fields: selectedFields.value,
      actions: actions.value,
      style: { theme: theme.value, compact: compact.value },
    }
    if (recordId.value) payload.id = recordId.value
    await mobileCardsApi.save(payload)
    dirty.value = false
    store.notify('移动端卡片已保存', 'success')
    await cards.reload()
  } catch (err) {
    store.notify(errorMessage(err), 'error')
  } finally {
    saving.value = false
  }
}

function resetDefault(): void {
  selectedFields.value = ['TO_REPORT', 'MY_TODAY', 'NOTICE']
  actions.value = ['start', 'report']
  theme.value = 'blue'
  compact.value = false
  touch()
}

const previewCards = computed(() => selectedFields.value.map((key) => ({ key, label: mobileCardLabel(key) })))

onMounted(() => {
  void cards.reload()
})
</script>

<template>
  <CfgLayout page-id="CFG-08" :loading="cards.loading.value" :error="cards.error.value" @retry="cards.reload">
    <template #head>
      <select v-model="entity" class="cfg-select" style="width: 180px">
        <option v-for="option in ENTITY_OPTIONS" :key="String(option.value)" :value="String(option.value)">
          {{ option.label }}
        </option>
      </select>
      <span v-if="current" class="cfg-muted">已存在配置 #{{ current.id }}</span>
      <span v-else class="cfg-muted">该实体尚未配置，将新建</span>
      <span v-if="dirty" class="cfg-muted">有未保存的修改</span>
    </template>
    <template #head-actions>
      <CfgButton variant="ghost" icon="reset" @click="resetDefault">恢复推荐默认</CfgButton>
      <CfgButton variant="primary" icon="save" :loading="saving" @click="submit">保存配置</CfgButton>
    </template>

    <div class="cfg-panel">
      <div class="cfg-panel__head">展示卡片<span class="cfg-muted">按顺序展示，越靠前越显眼</span></div>
      <div class="cfg-panel__body">
        <div class="cfg-stack">
          <div v-for="option in MOBILE_CARD_OPTIONS" :key="String(option.value)" class="cfg-row">
            <label class="cfg-check">
              <input
                type="checkbox"
                :checked="isChecked(String(option.value))"
                @change="toggleCard(String(option.value), ($event.target as HTMLInputElement).checked)"
              />
              {{ option.label }}
            </label>
            <span class="cfg-mono cfg-muted">{{ option.value }}</span>
          </div>
        </div>
        <div v-if="selectedFields.length" class="cfg-stack" style="margin-top: var(--sp-4)">
          <span class="cfg-field__label">展示顺序</span>
          <div class="cfg-list">
            <div v-for="(key, index) in selectedFields" :key="key" class="cfg-list__item">
              <span class="cfg-list__rank">{{ index + 1 }}</span>
              <span class="cfg-list__item-main">{{ mobileCardLabel(key) }}</span>
              <span class="cfg-inline" style="gap: var(--sp-2)">
                <CfgAction tone="neutral" icon="arrow-up" :disabled="index === 0" @click="moveCard(index, -1)">上移</CfgAction>
                <CfgAction tone="neutral" icon="arrow-down" :disabled="index === selectedFields.length - 1" @click="moveCard(index, 1)">下移</CfgAction>
                <CfgAction tone="danger" icon="close" @click="toggleCard(key, false)">移除</CfgAction>
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">可用操作</div>
      <div class="cfg-panel__body">
        <div class="cfg-inline" style="gap: var(--sp-4)">
          <label v-for="option in ACTION_OPTIONS" :key="option.value" class="cfg-check">
            <input
              type="checkbox"
              :checked="actions.includes(option.value)"
              @change="toggleAction(option.value, ($event.target as HTMLInputElement).checked)"
            />
            {{ option.label }}
          </label>
        </div>
        <span class="cfg-field__hint">勾选后，工人可在移动端卡片上直接执行这些操作。</span>
      </div>
    </div>

    <div class="cfg-panel">
      <div class="cfg-panel__head">外观样式</div>
      <div class="cfg-panel__body">
        <div class="cfg-inline" style="gap: var(--sp-4); align-items: flex-end">
          <CfgField label="主题色">
            <select v-model="theme" class="cfg-select" style="width: 160px" @change="touch">
              <option v-for="option in THEME_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
            </select>
          </CfgField>
          <label class="cfg-check" style="padding-bottom: var(--sp-2)">
            <input v-model="compact" type="checkbox" @change="touch" />紧凑模式
          </label>
        </div>
      </div>
    </div>

    <template #right>
      <div class="cfg-panel">
        <div class="cfg-panel__head">移动端预览<span class="cfg-muted">375 × 667</span></div>
        <div class="cfg-panel__body">
          <div class="cfg-phone" :class="`cfg-phone--${theme}`" :style="compact ? 'font-size: 12px' : ''">
            <div class="cfg-phone__bar">{{ PRODUCT_NAME }}</div>
            <div class="cfg-phone__body">
              <div v-if="previewCards.length === 0" class="cfg-empty" style="padding: var(--sp-5) 0">未选择卡片</div>
              <div v-for="card in previewCards" :key="card.key" class="cfg-phone__card">
                <span class="cfg-phone__card-title">{{ card.label }}</span>
                <span class="cfg-phone__card-value">{{ card.key === 'NOTICE' || card.key === 'SOP' ? '查看详情 ›' : '0' }}</span>
              </div>
            </div>
            <div v-if="actions.length" class="cfg-phone__actions">
              <span v-for="key in actions" :key="key" class="cfg-phone__action">
                {{ ACTION_OPTIONS.find((item) => item.value === key)?.label ?? key }}
              </span>
            </div>
          </div>
        </div>
      </div>
      <div class="cfg-panel">
        <div class="cfg-panel__head">保存的 JSON</div>
        <div class="cfg-panel__body">
          <pre class="cfg-mono" style="margin: 0; white-space: pre-wrap; word-break: break-all">{{ JSON.stringify({ entity, fields: selectedFields, actions, style: { theme, compact } }, null, 2) }}</pre>
        </div>
      </div>
    </template>
  </CfgLayout>
</template>
