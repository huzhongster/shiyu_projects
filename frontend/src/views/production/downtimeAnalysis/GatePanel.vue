<script setup lang="ts">
/**
 * 数据就绪度门禁（预测性维护 5 项）。
 *
 * 这 5 项（健康分 / RUL / 预警准确率 / 工单闭环率 / 参数漂移）在本库**算不出来**：
 * 没有振动 / 温度 / 电流时序，也没有维修工单表。按既定原则「算不出来的指标不做
 * 代理指标」，页面策略是：
 *
 * - 只有 `status === 'ready'` 且后端真给了 `value` 才显示值；其余一律 `—`。
 *   `proxyValue` **永不显示** —— 代理值一旦上屏就会被当成实测。
 *   这条规则与 `CaliberDrawer` 必须一致，两边不一致时用户会先信其中一个。
 * - 缺什么（`missing[]`）与怎么解锁（`unlock[]`）必须读得到
 * - 状态只显示「阻塞 / 部分就绪 / 就绪」，不做百分比进度条
 */
import { computed } from 'vue'
import type { GateItem } from '@/api/production'
import { decimalText } from '@/config/production'

const props = defineProps<{
  gates: GateItem[]
  loading?: boolean
}>()

const ORDER: Record<string, number> = { blocked: 0, partial: 1, ready: 2 }

const TAG: Record<string, 'danger' | 'warning' | 'success'> = {
  blocked: 'danger',
  partial: 'warning',
  ready: 'success',
}

const rows = computed(() =>
  [...(props.gates || [])].sort((a, b) => (ORDER[a.status] ?? 9) - (ORDER[b.status] ?? 9)),
)

const blockedCount = computed(() => rows.value.filter((row) => row.status === 'blocked').length)

/** 就绪的门禁可以显示值；其余一律 `—`（禁止代理值冒充实测）。与 CaliberDrawer 同一条规则。 */
const gateValueText = (gate: GateItem) => {
  if (gate.status !== 'ready' || gate.value === null || gate.value === undefined) return '—'
  return decimalText(gate.value, 2)
}
</script>

<template>
  <section class="prod-panel">
    <div class="prod-panel__head">
      <div>
        <h3>数据就绪度门禁</h3>
        <p>
          算不出来的指标不估算、不给代理值：只说明缺什么数据、怎么解锁。当前
          <template v-if="loading">—</template>
          <template v-else>{{ blockedCount }} / {{ rows.length }} 项阻塞</template>
        </p>
      </div>
    </div>

    <el-collapse v-if="loading || rows.length" class="gt-list">
      <el-collapse-item v-for="gate in rows" :key="gate.id" :name="gate.id">
        <template #title>
          <div class="gt-head">
            <span class="gt-head__name">{{ gate.name }}</span>
            <span
              class="gt-head__value mono"
              :class="gateValueText(gate) === '—' ? 'prod-dash' : ''"
            >{{ gateValueText(gate) }}</span>
            <el-tag :type="TAG[gate.status] || 'info'" size="small" effect="plain">
              {{ gate.statusText }}
            </el-tag>
            <span class="gt-head__source muted">{{ gate.sourceText }}</span>
          </div>
        </template>

        <div class="gt-body">
          <p class="gt-line"><span class="gt-line__label muted">算法口径</span>{{ gate.formula }}</p>
          <p class="gt-line"><span class="gt-line__label muted">需要</span>{{ gate.needs }}</p>

          <div v-if="gate.have?.length" class="gt-block">
            <span class="gt-block__title">现有</span>
            <ul>
              <li v-for="item in gate.have" :key="item">{{ item }}</li>
            </ul>
          </div>
          <div v-if="gate.missing?.length" class="gt-block gt-block--bad">
            <span class="gt-block__title">缺什么</span>
            <ul>
              <li v-for="item in gate.missing" :key="item">{{ item }}</li>
            </ul>
          </div>
          <div v-if="gate.unlock?.length" class="gt-block gt-block--ok">
            <span class="gt-block__title">怎么解锁</span>
            <ul>
              <li v-for="item in gate.unlock" :key="item">{{ item }}</li>
            </ul>
          </div>
          <ul v-if="gate.caveats?.length" class="gt-caveats">
            <li v-for="item in gate.caveats" :key="item">{{ item }}</li>
          </ul>
        </div>
      </el-collapse-item>
    </el-collapse>

    <div v-else class="prod-empty">当前没有门禁项</div>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.gt-list {
  border-top: none;

  :deep(.el-collapse-item__header) {
    height: auto;
    padding: 6px 0;
    line-height: 1.6;
  }

  :deep(.el-collapse-item__content) {
    padding-bottom: 10px;
  }
}

.gt-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
  font-size: 12px;

  &__name {
    font-weight: 600;
    color: #1f2d3d;
  }

  &__value {
    font-size: 13px;
  }

  &__source {
    font-size: 11px;
  }
}

.gt-body {
  padding-left: 2px;
}

.gt-line {
  display: flex;
  gap: 8px;
  margin: 0 0 4px;
  font-size: 12px;
  line-height: 1.7;
  color: #4a5662;

  &__label {
    flex: 0 0 60px;
    font-size: 11px;
  }
}

.gt-block {
  margin-top: 6px;
  padding: 6px 8px;
  border-radius: 4px;
  background: #f6f8fb;
  font-size: 12px;
  line-height: 1.7;

  &__title {
    font-weight: 600;
    color: #1f2d3d;
  }

  ul {
    margin: 2px 0 0;
    padding-left: 16px;
    color: #4a5662;
  }

  &--bad {
    background: #fdf3f2;
  }

  &--ok {
    background: #f2f8f3;
  }
}

.gt-caveats {
  margin: 6px 0 0;
  padding-left: 16px;
  font-size: 11px;
  line-height: 1.7;
  color: #8a6d3b;
}
</style>
