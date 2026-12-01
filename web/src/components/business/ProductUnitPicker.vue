<script setup lang="ts">
/**
 * 产品辅单位选择器（F-2 前端收口）
 *
 * 按 `productId` 读取该产品的单位换算表（`GET /products/{id}/units`，模块级缓存，
 * 同一页面上多行选同一物料只发一次请求）：
 * - 只有主单位 → 不渲染下拉，只显示主单位名，且**永不**向父级回传 `unitId`
 *   （避免给后端塞一个恒等换算，污染 `input_unit_id` 统计）。
 * - 配了辅单位 → 渲染下拉，`null` 表示按主单位录入。
 *
 * 数值语义：产品的 `qty` 一律按「录入单位」录入，后端用 `UnitConverter.snapshot`
 * 换算成主单位数量落库（BR-UOM-003），前端不自己做乘法。
 */
import { computed, ref, watch } from 'vue'

import { masterApi } from '@/services/masterApi'
import type { ProductUnitRow } from '@/services/masterTypes'

const props = withDefaults(
  defineProps<{
    productId: string | number | null | undefined
    modelValue?: string | number | null
    disabled?: boolean
    /** 主单位名兜底（单位表尚未加载时展示） */
    fallbackUnitName?: string | null
  }>(),
  { modelValue: null, disabled: false, fallbackUnitName: null },
)
const emit = defineEmits<{ 'update:modelValue': [value: number | null] }>()

const cache = new Map<number, ProductUnitRow[]>()
const inflight = new Map<number, Promise<ProductUnitRow[]>>()

const rows = ref<ProductUnitRow[]>([])
const loading = ref(false)

function normalize(id: string | number | null | undefined): number {
  const value = Number(id ?? 0)
  return Number.isFinite(value) && value > 0 ? value : 0
}

async function load(productId: number): Promise<ProductUnitRow[]> {
  const cached = cache.get(productId)
  if (cached) return cached
  const pending = inflight.get(productId)
  if (pending) return pending
  const task = masterApi
    .productUnits(productId)
    .then((data) => {
      const list = (data ?? [])
        .filter((row) => !row.status || row.status === 'ACTIVE')
        .slice()
        .sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0))
      cache.set(productId, list)
      return list
    })
    .catch(() => [] as ProductUnitRow[])
    .finally(() => {
      inflight.delete(productId)
    })
  inflight.set(productId, task)
  return task
}

const base = computed(() => rows.value.find((row) => row.isBase) ?? null)
const aux = computed(() => rows.value.filter((row) => !row.isBase))
const baseName = computed(() => base.value?.unitName || props.fallbackUnitName || '主单位')
/** 只有配了辅单位才需要用户选，否则保持 null（主单位） */
const showSelect = computed(() => aux.value.length > 0)

function label(row: ProductUnitRow): string {
  const rate = Number(row.rate ?? 1)
  const name = row.unitName || row.unitCode || `单位${row.unitId}`
  if (!Number.isFinite(rate) || rate === 1) return name
  return `${name}（1${name}=${rate}${baseName.value}）`
}

const current = computed(() => (props.modelValue == null || props.modelValue === '' ? '' : Number(props.modelValue)))

async function sync(productId: number): Promise<void> {
  if (!productId) {
    rows.value = []
    return
  }
  loading.value = true
  try {
    rows.value = await load(productId)
  } finally {
    loading.value = false
  }
  if (!rows.value.length) return
  const allowed = new Set(aux.value.map((row) => row.unitId))
  if (current.value !== '' && !allowed.has(current.value)) emit('update:modelValue', null)
}

function onChange(event: Event): void {
  const raw = (event.target as HTMLSelectElement).value
  emit('update:modelValue', raw === '' ? null : Number(raw))
}

watch(() => normalize(props.productId), (id) => void sync(id), { immediate: true })
</script>

<template>
  <div class="unit-picker">
    <select
      v-if="showSelect"
      class="cfg-select"
      :disabled="disabled || loading"
      :value="current === '' ? '' : String(current)"
      :title="`录入单位（主单位 ${baseName}）`"
      @change="onChange"
    >
      <option value="">{{ baseName }}</option>
      <option v-for="row in aux" :key="row.unitId" :value="String(row.unitId)">
        {{ label(row) }}
      </option>
    </select>
    <span v-else class="unit-picker__base cfg-muted">{{ baseName }}</span>
  </div>
</template>

<style scoped>
.unit-picker {
  display: flex;
  align-items: center;
  min-width: 0;
  /* 在 flex 行（收货/发货明细）里固定宽度，在 grid 单元格里被拉伸 */
  flex: 0 0 132px;
}

.unit-picker__base {
  font-size: 12px;
  white-space: nowrap;
}
</style>
