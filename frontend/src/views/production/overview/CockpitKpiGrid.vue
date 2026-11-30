<script setup lang="ts">
/**
 * KPI 卡片区：按计划 / 停机 / 质量 / 设备 / 风险分组。
 *
 * 默认只展开「计划执行」，其余组收起，避免首屏被 23 张卡铺满；
 * 每组折叠状态独立持久化，用户展开后刷新仍保留。
 *
 * 数值文案由 composable 统一格式化，这里只负责布局，不自行推导或补 0。
 */
import { reactive, watch } from 'vue'
import { ArrowDown, ArrowUp } from '@element-plus/icons-vue'
import HxKpi from '@/components/ui/HxKpi.vue'
import type { CockpitKpiGroup } from './useCockpitData'

const props = defineProps<{
  groups: CockpitKpiGroup[]
}>()

const DEFAULT_OPEN_KEY = 'plan'
const STORAGE_PREFIX = 'cockpit.kpi.v1.'
const openMap = reactive<Record<string, boolean>>({})

const storageKey = (key: string) => `${STORAGE_PREFIX}${key}`

const readOpen = (key: string): boolean => {
  try {
    const value = localStorage.getItem(storageKey(key))
    return value === null ? key === DEFAULT_OPEN_KEY : value === '1'
  } catch {
    return key === DEFAULT_OPEN_KEY
  }
}

// groups 是异步计算出来的，key 首次出现时初始化默认状态。
watch(
  () => props.groups.map((group) => group.key).join('|'),
  () => {
    props.groups.forEach((group) => {
      if (!(group.key in openMap)) openMap[group.key] = readOpen(group.key)
    })
  },
  { immediate: true },
)

const toggle = (key: string) => {
  openMap[key] = !openMap[key]
  try {
    localStorage.setItem(storageKey(key), openMap[key] ? '1' : '0')
  } catch {
    // 隐私模式下 localStorage 不可写，不影响本次交互
  }
}
</script>

<template>
  <div class="cockpit-kpi-groups">
    <section
      v-for="group in groups"
      :key="group.key"
      class="cockpit-kpi-group"
      :class="{ 'is-open': openMap[group.key] }"
    >
      <button
        type="button"
        class="cockpit-kpi-group__head"
        :aria-expanded="!!openMap[group.key]"
        @click="toggle(group.key)"
      >
        <span class="cockpit-kpi-group__mark" aria-hidden="true" />
        <h3>{{ group.title }}</h3>
        <span class="cockpit-kpi-group__count">{{ group.items.length }} 项</span>
        <span class="cockpit-kpi-group__toggle">
          {{ openMap[group.key] ? '收起' : '展开' }}
          <el-icon>
            <ArrowUp v-if="openMap[group.key]" />
            <ArrowDown v-else />
          </el-icon>
        </span>
      </button>

      <div v-if="openMap[group.key]" class="cockpit-kpi-grid">
        <HxKpi
          v-for="item in group.items"
          :key="item.label"
          class="cockpit-kpi"
          :label="item.label"
          :value="item.value"
          :unit="item.unit"
          :foot="item.foot"
          :tip="item.tip"
          :tone="item.tone"
          :loading="item.loading"
        />
      </div>
    </section>
  </div>
</template>

<style scoped lang="scss">
.cockpit-kpi-groups {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.cockpit-kpi-group {
  min-width: 0;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  background: #fff;
  overflow: hidden;
}

.cockpit-kpi-group__head {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 8px;
  padding: 12px 14px;
  border: 0;
  border-bottom: 1px solid transparent;
  background: #fff;
  text-align: left;
  cursor: pointer;
  transition: background 0.18s ease, border-color 0.18s ease;

  &:hover {
    background: #f5f9ff;
  }

  &:focus-visible {
    outline: 2px solid var(--c-primary);
    outline-offset: -2px;
  }
}

.cockpit-kpi-group.is-open .cockpit-kpi-group__head {
  border-bottom-color: var(--el-border-color-lighter);
}

.cockpit-kpi-group__mark {
  width: 3px;
  height: 14px;
  border-radius: 2px;
  background: var(--c-primary);
}

.cockpit-kpi-group__head h3 {
  margin: 0;
  color: #334252;
  font-size: 13px;
  font-weight: 600;
}

.cockpit-kpi-group__count {
  color: #9aa4ad;
  font-size: 11px;
}

.cockpit-kpi-group__toggle {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  margin-left: auto;
  color: #6b7785;
  font-size: 11px;
  white-space: nowrap;
}

.cockpit-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  min-width: 0;
  padding: 12px 14px 14px;
}

.cockpit-kpi-grid :deep(.kpi-card) {
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid #e6edf5;
  border-radius: 6px;
  background: #fbfdff;
  transition: border-color 0.18s ease, box-shadow 0.18s ease;

  &:hover {
    border-color: #b9d4ef;
    box-shadow: 0 4px 12px rgb(47 111 159 / 8%);
  }
}

.cockpit-kpi-grid :deep(.kpi-label) {
  color: #7a8794;
  font-size: 11px;
}

.cockpit-kpi-grid :deep(.kpi-value) {
  margin-top: 4px;
  color: #1f2d3d;
  font-size: 20px;
  font-weight: 650;
  line-height: 1.25;
}

.cockpit-kpi-grid :deep(.kpi-foot) {
  margin-top: 3px;
  min-height: 16px;
  color: #8a96a3;
  font-size: 10px;
  line-height: 1.4;
}

@media (max-width: 1280px) {
  .cockpit-kpi-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 1000px) {
  .cockpit-kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .cockpit-kpi-group__head {
    padding: 11px 12px;
  }

  .cockpit-kpi-grid {
    grid-template-columns: minmax(0, 1fr);
    padding: 10px 12px 12px;
  }
}
</style>
