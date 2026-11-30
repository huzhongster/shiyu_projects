<script setup lang="ts">
/**
 * 停机明细抽屉。
 *
 * 口径提醒必须写在头部：这里的「时长」是单条报警的 `EndTime − StartTime`，
 * 同一工位并行的多条报警会各自成行、各自计时，加起来会大于区间并集。所以抽屉
 * 底部同时给出「本页合计」与「逐条累加，非去重」的说明，避免用户拿它去核对
 * KPI 卡的 `mergedUnplannedSeconds`。
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import type { DtEvent } from '@/api/production'
import { getDowntimeEvents } from '@/api/production'
import { SEVERITY_META, durationText, numberText } from '@/config/production'
import { useRequestGuard } from '../useRequestGuard.js'

const props = defineProps<{
  modelValue: boolean
  start?: string
  stop?: string
  anchor?: 'auto' | 'now'
  /** 打开时预置的工位筛选（点击工位行时传入）。 */
  station?: string
  /** 当前设备目录（由父页从看板/设备接口动态传入，不再写死旧四工位）。 */
  stations?: Array<{ code: string; name: string }>
}>()

const emit = defineEmits<{ (event: 'update:modelValue', value: boolean): void }>()

const filters = ref({ station: '', kind: '', severity: '', group: '', code: '' })
const rows = ref<DtEvent[]>([])
const total = ref(0)
const page = ref(1)
const size = ref(50)
const loading = ref(false)
const errorText = ref('')

const GROUPS = ['MAN', 'MAC', 'MAT', 'MET', 'ENV', 'MEA', 'PWR']
const KINDS = [
  { value: '', label: '全部性质' },
  { value: 'unplanned', label: '非计划' },
  { value: 'planned', label: '计划' },
]

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

const pageSec = computed(() => rows.value.reduce((acc, row) => acc + (row.sec || 0), 0))

/** 翻页/改筛选都会重查，旧响应可能后到 —— 只认最后一个。 */
const guard = useRequestGuard()
/** 打开抽屉时重置筛选会触发下面那个 watcher，用它排掉那次多余的请求。 */
let opening = false
/** 报警码防抖定时器。 */
let codeTimer: ReturnType<typeof setTimeout> | null = null

const load = async () => {
  const token = guard.begin()
  loading.value = true
  errorText.value = ''
  try {
    const result = await getDowntimeEvents({
      start: props.start,
      stop: props.stop,
      anchor: props.anchor || 'auto',
      station: filters.value.station || undefined,
      kind: (filters.value.kind || undefined) as any,
      severity: (filters.value.severity || undefined) as any,
      group: filters.value.group || undefined,
      code: filters.value.code.trim() || undefined,
      page: page.value,
      size: size.value,
    })
    if (!guard.isCurrent(token)) return
    rows.value = result.items || []
    total.value = result.meta?.total || 0
  } catch (err: any) {
    if (!guard.isCurrent(token)) return
    rows.value = []
    total.value = 0
    errorText.value = err?.body?.error?.hint || err?.body?.error?.message || err?.msg || '加载失败'
  } finally {
    if (guard.isCurrent(token)) loading.value = false
  }
}

/** 打开时重置到第一页，并带入点击行的工位。 */
watch(
  () => props.modelValue,
  (open) => {
    if (!open) return
    opening = true
    filters.value = { station: props.station || '', kind: '', severity: '', group: '', code: '' }
    page.value = 1
    load()
    // 等这一轮 watcher 跑完再解锁，否则重置筛选会再发一次多余的请求。
    nextTick(() => {
      opening = false
    })
  },
)

/**
 * 筛选变化 → 回第一页重查。
 *
 * **下拉类立即查，手输的报警码防抖 300 ms**：以前是一个 deep watcher 管全部，
 * 于是 `MAC_CV_FAULT` 每敲一个字母就发一次请求，表格跟着闪 12 次，
 * 而且最后一个响应不一定是最后一个请求。
 */
watch(
  filters,
  (next, prev) => {
    if (!props.modelValue || opening) return
    if (codeTimer) {
      clearTimeout(codeTimer)
      codeTimer = null
    }
    const onlyCode = next.code !== prev.code
      && next.station === prev.station
      && next.kind === prev.kind
      && next.severity === prev.severity
      && next.group === prev.group
    if (onlyCode) {
      codeTimer = setTimeout(() => {
        codeTimer = null
        if (!props.modelValue) return
        page.value = 1
        load()
      }, 300)
      return
    }
    // 任何筛选变化都回到第一页，否则会出现「第 5 页只剩 1 条」的错觉。
    page.value = 1
    load()
  },
  { deep: true },
)

onBeforeUnmount(() => {
  if (codeTimer) clearTimeout(codeTimer)
  guard.invalidate()
})

const changePage = (value: number) => {
  page.value = value
  load()
}

const changeSize = (value: number) => {
  size.value = value
  page.value = 1
  load()
}
</script>

<template>
  <el-drawer v-model="visible" title="停机明细" size="70%" append-to-body>
    <div class="ev-bar">
      <el-select v-model="filters.station" size="small" placeholder="全线" style="width: 120px">
        <el-option label="全线" value="" />
        <el-option
          v-for="item in (stations || [])"
          :key="item.code"
          :label="item.name ? `${item.name}（${item.code}）` : item.code"
          :value="item.code"
        />
      </el-select>
      <el-select v-model="filters.kind" size="small" style="width: 108px">
        <el-option v-for="item in KINDS" :key="item.value" :label="item.label" :value="item.value" />
      </el-select>
      <el-select v-model="filters.severity" size="small" placeholder="严重度" style="width: 108px">
        <el-option label="全部严重度" value="" />
        <el-option
          v-for="(meta, key) in SEVERITY_META"
          :key="key"
          :label="meta.text"
          :value="key"
        />
      </el-select>
      <el-select v-model="filters.group" size="small" placeholder="大类" style="width: 96px">
        <el-option label="全部大类" value="" />
        <el-option v-for="group in GROUPS" :key="group" :label="group" :value="group" />
      </el-select>
      <el-input
        v-model="filters.code"
        size="small"
        placeholder="报警码，如 MAC_CV_FAULT"
        clearable
        style="width: 190px"
      />
      <span class="filter-spacer" />
      <span class="muted ev-total">
        <!-- 加载中不要显示「共 0 条」—— 那会被读成「真的没有报警」。 -->
        <template v-if="loading">加载中…</template>
        <template v-else>共 {{ numberText(total) }} 条 · 本页 {{ durationText(pageSec) }}</template>
      </span>
    </div>

    <el-alert
      v-if="errorText"
      type="error"
      :closable="false"
      show-icon
      :title="errorText"
      class="ev-alert"
    />

    <el-table v-loading="loading" :data="rows" size="small" row-key="startAt" border>
      <el-table-column label="开始" width="132">
        <template #default="{ row }"><span class="mono ev-time">{{ row.startAt }}</span></template>
      </el-table-column>
      <el-table-column label="结束" width="132">
        <template #default="{ row }"><span class="mono ev-time">{{ row.endAt }}</span></template>
      </el-table-column>
      <el-table-column label="工位" width="72">
        <template #default="{ row }"><span class="mono">{{ row.station }}</span></template>
      </el-table-column>
      <el-table-column label="报警码" min-width="164">
        <template #default="{ row }">
          <div class="mono ev-code">{{ row.code }}</div>
          <div class="muted ev-name">{{ row.name }}</div>
        </template>
      </el-table-column>
      <el-table-column label="大类" width="76">
        <template #default="{ row }">
          <span class="muted">{{ row.groupName }}</span>
        </template>
      </el-table-column>
      <el-table-column label="性质" width="70" align="center">
        <template #default="{ row }">
          <el-tag :type="row.planned ? 'info' : 'warning'" size="small" effect="plain">
            {{ row.planned ? '计划' : '非计划' }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="严重度" width="70" align="center">
        <template #default="{ row }">
          <el-tag :type="SEVERITY_META[row.severity]?.tag || 'info'" size="small" effect="plain">
            {{ row.severityText }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column label="时长" width="82" align="right">
        <template #default="{ row }">
          <span class="mono">{{ row.secText || durationText(row.sec) }}</span>
        </template>
      </el-table-column>
      <el-table-column label="分档" width="94">
        <template #default="{ row }">
          <span class="muted ev-name">{{ row.bucketName }}</span>
        </template>
      </el-table-column>
      <el-table-column label="生产日" width="88">
        <template #default="{ row }"><span class="mono ev-time">{{ row.prodDay }}</span></template>
      </el-table-column>

      <template #empty>
        <div v-if="!loading" class="prod-empty">当前筛选下没有报警</div>
      </template>
    </el-table>

    <div class="ev-foot">
      <span class="muted ev-foot__note">
        逐条累加，未做区间去重（同工位并行报警会各算一次）；对账请用 KPI 卡的「合并非计划」
      </span>
      <el-pagination
        v-model:current-page="page"
        v-model:page-size="size"
        :total="total"
        :page-sizes="[20, 50, 100, 200]"
        layout="sizes, prev, pager, next"
        small
        background
        @current-change="changePage"
        @size-change="changeSize"
      />
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.ev-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.ev-total {
  font-size: 12px;
}

.ev-alert {
  margin-bottom: 10px;

  :deep(.el-alert__title) {
    font-size: 12px;
    line-height: 1.7;
    word-break: break-word;
  }
}

.ev-time {
  font-size: 11px;
}

.ev-code {
  color: #1f2d3d;
  font-size: 12px;
}

.ev-name {
  font-size: 11px;
  line-height: 1.5;
}

.ev-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 10px;

  &__note {
    font-size: 11px;
    line-height: 1.6;
  }
}
</style>
