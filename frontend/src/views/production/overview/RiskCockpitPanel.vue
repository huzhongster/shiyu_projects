<script setup lang="ts">
/**
 * 驾驶舱「风险与行动」区：把计划风险、重复故障和巡检告警放在同一屏，
 * 但不混算成一个总分——三个来源各自保留口径和跳转入口。
 */
import { useRouter } from 'vue-router'
import type { DtBoard, PlanBoard } from '@/api/production'
import type { InspectOverview } from '@/api/inspect'
import { LEVEL_META, SEVERITY_META } from '@/config/production'

const props = defineProps<{
  plan: PlanBoard | null
  downtime: DtBoard | null
  inspect: InspectOverview | null
  planLoading?: boolean
  downtimeLoading?: boolean
  inspectLoading?: boolean
}>()

const router = useRouter()

const open = (path: string) => {
  void router.push(path)
}

const inspectPending = () => props.inspect?.alarms?.byStatus?.['待处理']
const inspectLevels = () => props.inspect?.alarms?.byLevel || {}
const downSourceEmpty = () => props.downtime?.dataSources?.available === false
</script>

<template>
  <div class="cockpit-risk-grid">
    <section class="prod-panel">
      <div class="prod-panel__head">
        <div>
          <h3>计划风险</h3>
          <p>未到期风险按进度和计划结束时间外推；逾期为实际晚收尾</p>
        </div>
        <el-button link type="primary" @click="open('/production/plan')">计划详情</el-button>
      </div>

      <div class="cockpit-risk-grid__counts">
        <span>高风险 {{ plan?.risk?.counts?.high ?? '—' }}</span>
        <span>关注 {{ plan?.risk?.counts?.mid ?? '—' }}</span>
        <span>逾期 {{ plan?.risk?.counts?.overdue ?? '—' }}</span>
        <span>未到期 {{ plan?.risk?.openCount ?? '—' }}</span>
      </div>

      <ul v-if="plan?.risk?.items?.length" class="cockpit-risk-grid__list">
        <li v-for="item in plan.risk.items.slice(0, 5)" :key="item.orderCode">
          <div class="cockpit-risk-grid__line">
            <span class="mono">{{ item.orderCode }}</span>
            <el-tag
              size="small"
              effect="plain"
              :type="LEVEL_META[item.level]?.tag || 'info'"
            >
              {{ LEVEL_META[item.level]?.text || item.level }}
            </el-tag>
          </div>
          <p>{{ item.reason || '—' }}</p>
        </li>
      </ul>
      <el-empty
        v-else
        :image-size="44"
        :description="planLoading ? '正在读取风险工单…' : '当前没有未到期风险'"
      />
    </section>

    <section class="prod-panel">
      <div class="prod-panel__head">
        <div>
          <h3>重复故障</h3>
          <p>同工位同报警码重复发生，优先检查点检和备件策略</p>
        </div>
        <el-button link type="primary" @click="open('/production/downtime')">停机详情</el-button>
      </div>

      <el-alert
        v-if="!downtimeLoading && downSourceEmpty()"
        type="info"
        :closable="false"
        show-icon
        title="报警事件源为空"
      />
      <ul v-else-if="downtime?.repeat?.items?.length" class="cockpit-risk-grid__list">
        <li v-for="item in downtime.repeat.items.slice(0, 5)" :key="`${item.station}-${item.code}`">
          <div class="cockpit-risk-grid__line">
            <span class="mono">{{ item.station }} / {{ item.code }}</span>
            <el-tag
              size="small"
              effect="plain"
              :type="SEVERITY_META[item.severity]?.tag || 'info'"
            >
              {{ item.severityText || SEVERITY_META[item.severity]?.text || item.severity }}
            </el-tag>
          </div>
          <p>{{ item.name }} · {{ item.count }} 次 · 平均间隔 {{ item.avgGapHours }}h</p>
        </li>
      </ul>
      <el-empty
        v-else
        :image-size="44"
        :description="downtimeLoading ? '正在读取重复故障…' : '当前窗口没有重复故障'"
      />
    </section>

    <section class="prod-panel">
      <div class="prod-panel__head">
        <div>
          <h3>巡检告警（近24h）</h3>
          <p>巡检是 SQLite 中的检查发现，不是 MES 设备报警</p>
        </div>
        <el-button link type="primary" @click="open('/inspect/alarms')">告警台账</el-button>
      </div>

      <div class="cockpit-risk-grid__inspect">
        <div>
          <span>待处理</span>
          <strong>{{ inspectPending() ?? (inspectLoading ? '…' : '—') }}</strong>
        </div>
        <div>
          <span>红灯</span>
          <strong>{{ inspectLevels()['红灯'] ?? '—' }}</strong>
        </div>
        <div>
          <span>判异</span>
          <strong>{{ inspectLevels()['判异'] ?? '—' }}</strong>
        </div>
        <div>
          <span>预警</span>
          <strong>{{ inspectLevels()['预警'] ?? '—' }}</strong>
        </div>
      </div>

      <div class="cockpit-risk-grid__runs">
        <span>24h 执行 {{ inspect?.runs24h?.total ?? '—' }} 次</span>
        <span>命中 {{ inspect?.runs24h?.hits ?? '—' }}</span>
        <span>新增 {{ inspect?.runs24h?.newHits ?? '—' }}</span>
      </div>

      <div v-if="inspect?.lastRun" class="cockpit-risk-grid__last">
        最近执行：{{ inspect.lastRun.kindName }} · {{ inspect.lastRun.status }} · {{ inspect.lastRun.finishedAt || inspect.lastRun.startedAt || '—' }}
      </div>
      <el-empty
        v-else
        :image-size="44"
        :description="inspectLoading ? '正在读取巡检状态…' : '暂无巡检执行记录'"
      />
    </section>
  </div>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.cockpit-risk-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  min-width: 0;
}

.cockpit-risk-grid__counts {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-bottom: 8px;

  span {
    padding: 2px 7px;
    border: 1px solid #e3eaf2;
    border-radius: 999px;
    background: #f8fafc;
    color: #6b7785;
    font-size: 11px;
  }
}

.cockpit-risk-grid__list {
  margin: 0;
  padding: 0;
  list-style: none;

  li {
    padding: 7px 0;
    border-top: 1px dashed #edf1f5;

    &:first-child {
      border-top: 0;
      padding-top: 0;
    }
  }

  p {
    margin: 3px 0 0;
    color: #5e6c7a;
    font-size: 11px;
    line-height: 1.55;
  }
}

.cockpit-risk-grid__line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: #334252;
  font-size: 12px;
}

.cockpit-risk-grid__inspect {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;

  div {
    padding: 7px 8px;
    border: 1px solid #e6edf5;
    border-radius: 6px;
    background: #fbfdff;
  }

  span {
    display: block;
    color: #8a96a3;
    font-size: 10px;
  }

  strong {
    display: block;
    margin-top: 2px;
    color: #1f2d3d;
    font-family: var(--font-num, monospace);
    font-size: 18px;
  }
}

.cockpit-risk-grid__runs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  margin-top: 9px;
  color: #7a8794;
  font-size: 11px;
}

.cockpit-risk-grid__last {
  margin-top: 8px;
  color: #9aa4ad;
  font-size: 10px;
  line-height: 1.5;
}

@media (max-width: 1200px) {
  .cockpit-risk-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 760px) {
  .cockpit-risk-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .cockpit-risk-grid__inspect {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
