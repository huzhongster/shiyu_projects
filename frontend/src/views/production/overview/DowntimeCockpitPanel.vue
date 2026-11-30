<script setup lang="ts">
/**
 * 驾驶舱「停机与损失」区：复用停机详情页的趋势、分档和 Pareto 组件。
 *
 * 报警事件表为空时先亮明数据源状态；所有 KPI/图表保持 — 或空态，
 * 不把「没有数据源」渲染成「没有停机」。
 */
import type { DtBoard } from '@/api/production'
import { SEVERITY_META, durationText } from '@/config/production'
import DtTrend from '@/views/production/downtimeAnalysis/DtTrend.vue'
import BucketBars from '@/views/production/downtimeAnalysis/BucketBars.vue'
import ParetoPanel from '@/views/production/downtimeAnalysis/ParetoPanel.vue'

const props = defineProps<{
  board: DtBoard | null
  loading?: boolean
}>()

const hasSource = () => props.board?.dataSources?.available !== false
</script>

<template>
  <div class="cockpit-dt">
    <el-alert
      v-if="!loading && board && !hasSource()"
      class="cockpit-dt__alert"
      type="warning"
      :closable="false"
      show-icon
      title="报警事件源为空"
      :description="board.dataSources?.note || 'Pack_EquipmentAlarmLog / Pack_ButtonCallRecord 当前没有记录，停机、MTBF/MTTR 和损失折算显示 —。'"
    />

    <div class="cockpit-dt__top">
      <DtTrend
        :trend="board?.trend || []"
        :loading="!!loading"
        :empty="!loading && !hasSource()"
        :empty-text="hasSource() ? '所选窗口内没有停机事件' : '报警事件源为空，无法生成趋势'"
      />
      <BucketBars
        :buckets="board?.buckets || []"
        :loading="!!loading"
        :empty-text="hasSource() ? '所选窗口内没有停机事件' : '报警事件源为空，无法分档'"
      />
    </div>

    <div class="cockpit-dt__bottom">
      <ParetoPanel
        :pareto="board?.pareto || null"
        :loading="!!loading"
        :empty-text="hasSource() ? '所选窗口内没有停机事件' : '报警事件源为空，无法生成 Pareto'"
      />

      <section class="prod-panel cockpit-repeat">
        <div class="prod-panel__head">
          <div>
            <h3>重复故障</h3>
            <p>同工位同报警码 ≥3 次且平均间隔 ≤72h</p>
          </div>
          <span class="muted">{{ board?.repeat?.count ?? '—' }} 组</span>
        </div>

        <ul v-if="board?.repeat?.items?.length" class="cockpit-repeat__list">
          <li v-for="item in board.repeat.items.slice(0, 5)" :key="`${item.station}-${item.code}`">
            <div class="cockpit-repeat__line">
              <span class="mono">{{ item.station }} / {{ item.code }}</span>
              <el-tag
                size="small"
                effect="plain"
                :type="SEVERITY_META[item.severity]?.tag || 'info'"
              >
                {{ item.severityText || SEVERITY_META[item.severity]?.text || item.severity }}
              </el-tag>
            </div>
            <p>{{ item.name || item.groupName || '未命名故障' }}</p>
            <span class="cockpit-repeat__meta">
              {{ item.count }} 次 · 累计 {{ item.secText || durationText(item.sec) }} · 平均间隔 {{ item.avgGapHours }}h
            </span>
          </li>
        </ul>
        <el-empty
          v-else
          :image-size="46"
          :description="loading ? '正在读取重复故障…' : (hasSource() ? '当前窗口没有重复故障' : '报警事件源为空')"
        />
      </section>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.cockpit-dt {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.cockpit-dt__alert {
  margin: 0;
}

.cockpit-dt__top {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(280px, 1fr);
  gap: 12px;
  min-width: 0;
}

.cockpit-dt__bottom {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(280px, 1fr);
  gap: 12px;
  min-width: 0;
}

.cockpit-repeat__list {
  margin: 0;
  padding: 0;
  list-style: none;

  li {
    padding: 8px 0;
    border-top: 1px dashed #edf1f5;

    &:first-child {
      border-top: 0;
      padding-top: 0;
    }
  }

  p {
    margin: 3px 0;
    color: #5e6c7a;
    font-size: 11px;
    line-height: 1.5;
  }
}

.cockpit-repeat__line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: #334252;
  font-size: 12px;
}

.cockpit-repeat__meta {
  color: #9aa4ad;
  font-size: 10px;
}

@media (max-width: 1100px) {
  .cockpit-dt__top,
  .cockpit-dt__bottom {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
