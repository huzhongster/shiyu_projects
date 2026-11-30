<script setup lang="ts">
/**
 * 驾驶舱「生产执行」区：复用计划详情页的趋势和瓶颈组件，
 * 下方补一个紧凑风险摘要，避免用户为了看风险再跳一次页面。
 */
import { useRouter } from 'vue-router'
import type { PlanBoard } from '@/api/production'
import { LEVEL_META } from '@/config/production'
import PlanTrend from '@/views/production/planAchievement/PlanTrend.vue'
import BottleneckPanel from '@/views/production/planAchievement/BottleneckPanel.vue'

const props = defineProps<{
  plan: PlanBoard | null
  loading?: boolean
}>()

const router = useRouter()

const openDetail = () => {
  void router.push('/production/plan')
}
</script>

<template>
  <div class="cockpit-plan">
    <PlanTrend
      class="cockpit-plan__trend"
      :trend="plan?.trend || []"
      :kpis="plan?.kpis || null"
      :loading="!!loading"
    />

    <div class="cockpit-plan__side">
      <BottleneckPanel
        :bottleneck="plan?.bottleneck || null"
        :loading="!!loading"
      />

      <section class="prod-panel cockpit-risk">
        <div class="prod-panel__head">
          <div>
            <h3>未到期风险</h3>
            <p>按当前进度和计划结束时间外推，不是人工标记</p>
          </div>
          <el-button link type="primary" @click="openDetail">查看全部</el-button>
        </div>

        <div class="cockpit-risk__counts">
          <span class="cockpit-risk__count cockpit-risk__count--high">
            高风险 {{ plan?.risk?.counts?.high ?? '—' }}
          </span>
          <span class="cockpit-risk__count cockpit-risk__count--mid">
            关注 {{ plan?.risk?.counts?.mid ?? '—' }}
          </span>
          <span class="cockpit-risk__count cockpit-risk__count--overdue">
            已逾期 {{ plan?.risk?.counts?.overdue ?? '—' }}
          </span>
          <span class="cockpit-risk__count">
            未到期 {{ plan?.risk?.openCount ?? '—' }}
          </span>
        </div>

        <ul v-if="plan?.risk?.items?.length" class="cockpit-risk__list">
          <li v-for="item in plan.risk.items.slice(0, 3)" :key="item.orderCode">
            <div class="cockpit-risk__line">
              <span class="mono">{{ item.orderCode }}</span>
              <el-tag
                size="small"
                effect="plain"
                :type="LEVEL_META[item.level]?.tag || 'info'"
              >
                {{ LEVEL_META[item.level]?.text || item.level }}
              </el-tag>
            </div>
            <p>{{ item.reason }}</p>
            <span class="cockpit-risk__meta">
              计划结束 {{ item.planEnd || '—' }} · 剩余 {{ item.remainingQty ?? '—' }}
            </span>
          </li>
        </ul>
        <el-empty
          v-else
          :image-size="46"
          :description="loading ? '正在读取风险工单…' : '当前窗口没有未到期风险'"
        />
      </section>
    </div>
  </div>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;

.cockpit-plan {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(300px, 1fr);
  gap: 12px;
  min-width: 0;
}

.cockpit-plan__trend,
.cockpit-plan__side {
  min-width: 0;
}

.cockpit-plan__side {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.cockpit-risk__counts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 2px 0 8px;
}

.cockpit-risk__count {
  padding: 2px 7px;
  border: 1px solid #e3eaf2;
  border-radius: 999px;
  background: #f8fafc;
  color: #6b7785;
  font-size: 11px;

  &--high {
    border-color: #f2c9c4;
    background: #fff4f2;
    color: #b74235;
  }

  &--mid {
    border-color: #f1dfb4;
    background: #fffaf0;
    color: #916b13;
  }

  &--overdue {
    border-color: #f2c9c4;
    background: #fff4f2;
    color: #b74235;
  }
}

.cockpit-risk__list {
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
    margin: 3px 0;
    color: #5e6c7a;
    font-size: 11px;
    line-height: 1.5;
  }
}

.cockpit-risk__line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: #334252;
  font-size: 12px;
}

.cockpit-risk__meta {
  color: #9aa4ad;
  font-size: 10px;
}

@media (max-width: 1100px) {
  .cockpit-plan {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
