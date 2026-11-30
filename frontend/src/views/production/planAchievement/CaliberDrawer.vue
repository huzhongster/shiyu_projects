<script setup lang="ts">
/**
 * 口径与门禁抽屉（两页共用）。
 *
 * 这个抽屉承担的是「这个数字是怎么来的」这一层解释，所以**只做原文搬运**：
 * `formula` / `source` / `note` / `caveats` / `gates[].missing` 都不改写、不摘要。
 * 唯一做加工的排序是把 `blocked` 的门禁排在最前面 —— 那是用户最需要看到的。
 *
 * 门禁（gates）的展示规则沿用 OEE 页的做法：`status !== 'ready'` 时「当前值」
 * 一律显示 `—`，绝不用 `proxyValue` 顶替；同时给出「缺什么」与「怎么解锁」。
 */
import { computed } from 'vue'
import type { CaliberItem, DegradedItem, GateItem, PlanCaliber } from '@/api/production'
import { decimalText } from '@/config/production'

/**
 * 两页的 `caliber` 结构不同：计划页带 `planBasis / stationNaming / productiveWindow`，
 * 停机页只有 `items + classification`。抽屉只依赖公共部分，所以这里放宽成
 * 「有 items 即可」，避免为了复用抽屉而在页面里写 `as any`。
 */
export type CaliberLike = Partial<PlanCaliber> & Record<string, any>

const props = defineProps<{
  modelValue: boolean
  caliber: CaliberLike | null
  gates?: GateItem[]
  caveats?: string[]
  degraded?: DegradedItem[]
  /** 页面的标题文案，抽屉里作为小标题前缀。 */
  title?: string
}>()

const emit = defineEmits<{
  (event: 'update:modelValue', value: boolean): void
}>()

const visible = computed({
  get: () => props.modelValue,
  set: (value: boolean) => emit('update:modelValue', value),
})

/** 阻塞的排前面，其次是部分可用，最后是就绪。 */
const sortedGates = computed(() => {
  const order: Record<string, number> = { blocked: 0, partial: 1, ready: 2 }
  return [...(props.gates || [])].sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9))
})

const gateTag = (status: string) => {
  if (status === 'blocked') return 'danger'
  if (status === 'partial') return 'warning'
  return 'success'
}

/** 就绪的门禁可以显示值；其余一律 `—`（禁止代理值冒充实测）。 */
const gateValueText = (gate: GateItem) => {
  if (gate.status !== 'ready' || gate.value === null || gate.value === undefined) return '—'
  return decimalText(gate.value, 2)
}

const caliberItems = computed<CaliberItem[]>(() => props.caliber?.items || [])
const basisText = computed(() => {
  const basis = props.caliber?.planBasis
  if (!basis) return []
  return Object.entries(basis).map(([key, text]) => ({ key, text }))
})
</script>

<template>
  <el-drawer v-model="visible" :size="'58%'" :destroy-on-close="false">
    <template #header>
      <div class="cd-head">
        <h3>口径与数据门禁</h3>
        <span class="muted">{{ title || '' }} · 指标怎么算、缺什么、怎么解锁</span>
      </div>
    </template>

    <div class="cd-body">
      <!-- 指标口径 -->
      <section class="cd-section">
        <h4>指标口径</h4>
        <el-table :data="caliberItems" size="small" class="cd-table">
          <el-table-column label="指标" prop="label" min-width="120" />
          <el-table-column label="公式" prop="formula" min-width="240" />
          <el-table-column label="数据源" prop="source" min-width="200" />
          <el-table-column label="说明" min-width="260">
            <template #default="{ row }">
              <span class="muted">{{ row.note || '—' }}</span>
            </template>
          </el-table-column>
          <template #empty>
            <div class="prod-empty">没有口径数据</div>
          </template>
        </el-table>
      </section>

      <!-- 计划量口径 -->
      <section v-if="basisText.length" class="cd-section">
        <h4>计划量口径（切换口径会改变工位计划量与差额可比性）</h4>
        <div v-for="item in basisText" :key="item.key" class="cd-basis">
          <span class="cd-basis-key">{{ item.key }}</span>
          <span>{{ item.text }}</span>
        </div>
      </section>

      <!-- 工位命名差异 -->
      <section v-if="caliber?.stationNaming" class="cd-section">
        <h4>工位命名：库内名 vs 方案文档名</h4>
        <p class="cd-note">{{ caliber.stationNaming.source }}</p>
        <el-table :data="caliber.stationNaming.differs" size="small" class="cd-table">
          <el-table-column label="工位号" prop="code" width="100" />
          <el-table-column label="库内名（页面使用）" prop="db" min-width="140" />
          <el-table-column label="方案文档名" prop="doc" min-width="140" />
        </el-table>
        <p class="cd-note">{{ caliber.stationNaming.note }}</p>
      </section>

      <!-- 生产日 / 班次 -->
      <section v-if="caliber?.productiveWindow" class="cd-section">
        <h4>时间口径</h4>
        <p class="cd-note">{{ caliber.productiveWindow }}</p>
        <p v-if="caliber?.shiftDefinition?.note" class="cd-note">
          {{ caliber.shiftDefinition.note }}
          <template v-if="caliber.shiftDefinition.workMinutesPerDay">
            （每日作业 {{ decimalText(caliber.shiftDefinition.workMinutesPerDay) }} 分钟）
          </template>
        </p>
      </section>

      <!-- 门禁 -->
      <section v-if="sortedGates.length" class="cd-section">
        <h4>数据门禁</h4>
        <div v-for="gate in sortedGates" :key="gate.id" class="cd-gate" :class="gate.status">
          <div class="cd-gate-head">
            <span class="cd-gate-name">{{ gate.name }}</span>
            <el-tag size="small" effect="plain" :type="gateTag(gate.status)">{{ gate.statusText }}</el-tag>
            <span class="cd-gate-value">
              <span v-if="gateValueText(gate) === '—'" class="prod-dash">—</span>
              <span v-else class="mono">{{ gateValueText(gate) }}</span>
            </span>
          </div>
          <div class="cd-gate-row"><b>公式</b><span>{{ gate.formula }}</span></div>
          <div class="cd-gate-row"><b>需要</b><span>{{ gate.needs }}</span></div>
          <div v-if="gate.have?.length" class="cd-gate-row">
            <b>已有</b>
            <ul><li v-for="(line, i) in gate.have" :key="i">{{ line }}</li></ul>
          </div>
          <div v-if="gate.missing?.length" class="cd-gate-row missing">
            <b>缺什么</b>
            <ul><li v-for="(line, i) in gate.missing" :key="i">{{ line }}</li></ul>
          </div>
          <div v-if="gate.unlock?.length" class="cd-gate-row unlock">
            <b>怎么解锁</b>
            <ul><li v-for="(line, i) in gate.unlock" :key="i">{{ line }}</li></ul>
          </div>
          <div v-if="gate.caveats?.length" class="cd-gate-row">
            <b>注意</b>
            <ul><li v-for="(line, i) in gate.caveats" :key="i">{{ line }}</li></ul>
          </div>
        </div>
      </section>

      <!-- 降级 -->
      <section v-if="degraded?.length" class="cd-section">
        <h4>降级提示</h4>
        <el-alert
          v-for="(item, index) in degraded"
          :key="index"
          type="warning"
          :closable="false"
          show-icon
          class="cd-alert"
          :title="`${item.section}：${item.message}`"
          :description="item.hint || ''"
        />
      </section>

      <!-- 已知局限 -->
      <section v-if="caveats?.length" class="cd-section">
        <h4>已知局限</h4>
        <ul class="cd-caveats">
          <li v-for="(line, index) in caveats" :key="index">{{ line }}</li>
        </ul>
      </section>
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.cd-head {
  display: flex;
  align-items: baseline;
  gap: 10px;

  h3 {
    margin: 0;
    font-size: 15px;
    color: #1f2d3d;
  }
}

.cd-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.cd-section {
  h4 {
    margin: 0 0 8px;
    font-size: 13px;
    font-weight: 600;
    color: #1f2d3d;
  }
}

.cd-table {
  width: 100%;

  :deep(.cell) {
    font-size: 12px;
    line-height: 1.6;
  }
}

.cd-note {
  margin: 4px 0;
  font-size: 12px;
  line-height: 1.7;
  color: #6b7785;
}

.cd-basis {
  display: flex;
  gap: 8px;
  margin-bottom: 6px;
  font-size: 12px;
  line-height: 1.7;
  color: #44505c;
}

.cd-basis-key {
  flex: none;
  min-width: 44px;
  font-family: var(--font-num, monospace);
  font-weight: 600;
  color: #2f6f9f;
}

.cd-gate {
  margin-bottom: 10px;
  padding: 10px 12px;
  border: 1px solid #eef2f7;
  border-left: 3px solid #cbd5e0;
  border-radius: 5px;

  &.blocked {
    border-left-color: #c0392b;
    background: #fdfafa;
  }

  &.partial {
    border-left-color: #d48a17;
    background: #fffdf7;
  }

  &.ready {
    border-left-color: #2f855a;
  }
}

.cd-gate-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.cd-gate-name {
  flex: 1;
  font-size: 12px;
  font-weight: 600;
  color: #1f2d3d;
}

.cd-gate-value {
  font-size: 14px;
  font-weight: 700;
  color: #2f6f9f;
}

.cd-gate-row {
  display: flex;
  gap: 8px;
  margin-top: 4px;
  font-size: 11px;
  line-height: 1.65;
  color: #6b7785;

  b {
    flex: none;
    width: 52px;
    color: #9aa4ad;
    font-weight: 600;
  }

  ul {
    margin: 0;
    padding-left: 14px;
  }

  &.missing b {
    color: #c0392b;
  }

  &.unlock b {
    color: #2f855a;
  }
}

.cd-alert {
  margin-bottom: 6px;
}

.cd-caveats {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.8;
  color: #6b7785;
}
</style>
