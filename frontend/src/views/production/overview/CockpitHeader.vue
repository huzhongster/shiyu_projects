<script setup lang="ts">
/**
 * 驾驶舱顶部工具条：周期切换、数据锚点、刷新和三个详情页快捷入口。
 *
 * 周期按钮是页面唯一的时间筛选入口；切换后 URL 查询参数由父级 composable
 * 同步，浏览器前进/后退也能回到对应周期。
 */
import { useRouter } from 'vue-router'
import { DataAnalysis, Odometer, Refresh, Timer } from '@element-plus/icons-vue'
import type { ProdAnchor } from '@/api/production'
import type { CockpitPeriod, CockpitPeriodKey } from './useCockpitData'

defineProps<{
  period: CockpitPeriodKey
  periods: CockpitPeriod[]
  anchor: ProdAnchor | null
  loading?: boolean
  lastLoadedAt?: string
}>()

const emit = defineEmits<{
  (e: 'select', key: CockpitPeriodKey): void
  (e: 'refresh'): void
}>()

const router = useRouter()

const open = (path: string) => {
  void router.push(path)
}
</script>

<template>
  <header class="cockpit-toolbar">
    <div class="cockpit-toolbar__top">
      <div class="cockpit-toolbar__title">
        <h2>生产报告</h2>
        <p>电池包装配线 · AI智能运营驾驶舱</p>
      </div>

      <div class="cockpit-toolbar__actions">
        <el-button
          size="small"
          type="primary"
          plain
          :icon="Odometer"
          @click="open('/production/plan')"
        >
          计划达成
        </el-button>
        <el-button
          size="small"
          type="primary"
          plain
          :icon="Timer"
          @click="open('/production/downtime')"
        >
          停机分析
        </el-button>
        <el-button
          size="small"
          type="primary"
          plain
          :icon="DataAnalysis"
          @click="open('/production/quality')"
        >
          质量运营
        </el-button>
        <el-button
          size="small"
          type="primary"
          :icon="Refresh"
          :loading="loading"
          @click="emit('refresh')"
        >
          刷新
        </el-button>
      </div>
    </div>

    <div class="cockpit-toolbar__bottom">
      <div class="cockpit-periods" role="tablist" aria-label="生产报告周期">
        <button
          v-for="item in periods"
          :key="item.key"
          type="button"
          class="cockpit-period"
          :class="{ 'is-active': item.key === period }"
          role="tab"
          :aria-selected="item.key === period"
          @click="emit('select', item.key)"
        >
          {{ item.label }}
        </button>
      </div>

      <div class="cockpit-toolbar__meta">
        <el-tag v-if="anchor?.is_stale" type="warning" effect="plain" size="small">
          数据滞后 {{ anchor.lag_text }}
        </el-tag>
        <span v-if="anchor" class="cockpit-toolbar__asof">
          数据截至 {{ anchor.at }}
        </span>
        <span v-if="lastLoadedAt" class="cockpit-toolbar__loaded">
          页面更新 {{ lastLoadedAt }}
        </span>
      </div>
    </div>
  </header>
</template>

<style scoped lang="scss">
.cockpit-toolbar {
  flex: 0 0 auto;
  padding: 12px 16px 10px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  background: #fff;
}

.cockpit-toolbar__top,
.cockpit-toolbar__bottom {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 16px;
}

.cockpit-toolbar__title {
  min-width: 0;

  h2 {
    margin: 0;
    color: #1f2d3d;
    font-size: 18px;
    font-weight: 650;
    letter-spacing: 0.01em;
  }

  p {
    margin: 2px 0 0;
    color: #6b7785;
    font-size: 12px;
  }
}

.cockpit-toolbar__actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.cockpit-toolbar__bottom {
  margin-top: 10px;
}

.cockpit-periods {
  display: inline-flex;
  padding: 3px;
  border: 1px solid #dbe5f0;
  border-radius: 999px;
  background: #f5f8fc;
}

.cockpit-period {
  min-width: 74px;
  padding: 5px 13px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: #5f6b78;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.18s ease, color 0.18s ease, box-shadow 0.18s ease;

  &:hover {
    color: var(--c-primary);
    background: #eaf3ff;
  }

  &.is-active {
    color: #fff;
    background: var(--c-primary);
    box-shadow: 0 2px 8px rgb(64 158 255 / 28%);
  }
}

.cockpit-toolbar__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 10px;
  color: #7a8794;
  font-size: 12px;
}

.cockpit-toolbar__asof {
  font-variant-numeric: tabular-nums;
}

.cockpit-toolbar__loaded {
  color: #9aa4ad;
}

@media (max-width: 720px) {
  .cockpit-toolbar {
    padding: 10px 12px 8px;
  }

  .cockpit-toolbar__top {
    align-items: flex-start;
  }

  .cockpit-toolbar__actions {
    width: 100%;
  }

  .cockpit-period {
    min-width: 0;
    flex: 1;
    padding-inline: 8px;
  }

  .cockpit-periods {
    width: 100%;
  }
}
</style>
