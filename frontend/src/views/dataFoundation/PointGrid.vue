<template>
  <div class="df-grid">
    <div class="df-toolbar">
      <el-input
        v-model="keyword"
        class="df-toolbar__search"
        placeholder="按点位编码 / 中文含义 / 物理量 / 分类过滤"
        clearable
      />
      <el-switch v-model="onlyAnalyzable" active-text="仅可统计" />
      <span class="df-toolbar__hit">
        命中 <b>{{ matchedCount }}</b> / {{ totalCount }} 个点位
      </span>
      <el-button text class="df-toolbar__reset" @click="resetFilter">重置筛选</el-button>
    </div>

    <div v-if="loading" class="df-loading">
      <el-skeleton :rows="8" animated />
    </div>

    <template v-else>
      <section
        v-for="section in filteredSections"
        :key="section.deviceId"
        class="df-section"
        :style="sectionStyle(section)"
      >
        <header class="df-section__head">
          <div class="df-section__title">
            <h3>{{ section.deviceName }}</h3>
            <span class="df-section__code">{{ section.deviceId }}</span>
            <span class="df-section__kind">{{ section.meta.kindName }}</span>
          </div>
          <div class="df-section__stats">
            <span>点位 <b>{{ section.points.length }}</b></span>
            <span>可统计 <b>{{ section.analyzable }}</b></span>
            <span>读数合计 <b>{{ formatNumber(section.rowCount) }}</b></span>
          </div>
        </header>

        <el-alert
          v-if="section.error"
          class="df-section__error"
          type="error"
          :title="`${section.deviceId} 点位加载失败`"
          :description="section.error"
          show-icon
          :closable="false"
        />

        <div v-else-if="!section.visible.length" class="df-section__empty">
          当前筛选条件下该设备没有匹配点位
        </div>

        <div v-else class="df-blocks">
          <button
            v-for="point in section.visible"
            :key="point.paramCode"
            type="button"
            class="df-block"
            :class="{ 'df-block--skip': point.guard?.skip }"
            :title="`点击查看 ${point.propertyName || point.paramCode} 的时序曲线`"
            @click="emit('select', section, point)"
          >
            <span class="df-block__cn">
              {{ point.propertyName || '—' }}
              <i class="df-block__star" title="中文含义取自源 CSV 的 property_name，尚未人工确认">*</i>
            </span>
            <span class="df-block__code">{{ point.paramCode }}</span>
            <span class="df-block__tags">
              <el-tag size="small" effect="plain" type="info">
                {{ physicalQuantityText(point.physicalQuantity) }}
              </el-tag>
              <el-tag size="small" effect="plain" type="info">
                {{ valueModeText(point.valueMode) }}
              </el-tag>
              <el-tag size="small" :type="guardDisplay(point).type">
                {{ guardDisplay(point).label }}
              </el-tag>
            </span>
            <span class="df-block__meta">
              <span>单位 {{ unitLabel(point) }}</span>
              <span>读数 {{ formatNumber(statsNumber(point, 'count')) }}</span>
              <span>{{ observedRangeText(point) }}</span>
            </span>
          </button>
        </div>
      </section>

      <el-empty
        v-if="!matchedCount"
        description="没有匹配的点位，清空关键词或关闭「仅可统计」再试"
      />
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { unitText, type TsPoint } from '@/api/diecast'
import { guardDisplay, physicalQuantityText, valueModeText } from '@/config/diecast'
import {
  formatNumber,
  observedRangeText,
  statsNumber,
  type DeviceSection,
} from './shared'

/**
 * 设备类型 → 色带。让不同工位的点位卡片有可区分的视觉锚点，
 * 同时保持同一工位内卡片风格一致（颜色只做分区，不表示质量好坏）。
 */
const DEVICE_ACCENTS: Record<string, { main: string; soft: string; border: string; deep: string }> = {
  loading: { main: '#3b82f6', soft: '#eef5ff', border: '#bfdbfe', deep: '#1d4ed8' },
  glue: { main: '#f59e0b', soft: '#fff8e8', border: '#fde68a', deep: '#b45309' },
  glue_welding: { main: '#d97706', soft: '#fff7ea', border: '#fcd9a1', deep: '#9a3412' },
  welding: { main: '#ef4444', soft: '#fff1f1', border: '#fecaca', deep: '#b91c1c' },
  assembly: { main: '#6366f1', soft: '#f1f3ff', border: '#c7d2fe', deep: '#4338ca' },
  tightening: { main: '#8b5cf6', soft: '#f7f2ff', border: '#ddd6fe', deep: '#6d28d9' },
  cleaning: { main: '#06b6d4', soft: '#ecfeff', border: '#a5f3fc', deep: '#0e7490' },
  inspection: { main: '#10b981', soft: '#effcf6', border: '#a7f3d0', deep: '#047857' },
  test: { main: '#ec4899', soft: '#fff2f8', border: '#fbcfe8', deep: '#be185d' },
  leak_test: { main: '#0ea5e9', soft: '#eff9ff', border: '#bae6fd', deep: '#0369a1' },
  eol_test: { main: '#f97316', soft: '#fff4ea', border: '#fed7aa', deep: '#c2410c' },
  station: { main: '#409eff', soft: '#eef5ff', border: '#c6e2ff', deep: '#337ecc' },
  default: { main: '#409eff', soft: '#eef5ff', border: '#c6e2ff', deep: '#337ecc' },
}

const sectionStyle = (section: DeviceSection) => {
  const accent = DEVICE_ACCENTS[section.meta.kind] || DEVICE_ACCENTS.default
  return {
    '--df-accent': accent.main,
    '--df-accent-soft': accent.soft,
    '--df-accent-border': accent.border,
    '--df-accent-deep': accent.deep,
  }
}

/**
 * 第一级视图：4 台设备 / 78 个采集点位的方块网格。
 *
 * 每块展示「中文含义（propertyName）+ 点位编码 + 物理量/取值形态/可分析性 + 单位/读数/观测区间」。
 * 点一下进入第二级曲线视图。本组件不发任何请求，数据来自父级 `sections`。
 */

const props = defineProps<{
  sections: DeviceSection[]
  loading: boolean
}>()

const emit = defineEmits<{
  (event: 'select', section: DeviceSection, point: TsPoint): void
}>()

const keyword = ref('')
const onlyAnalyzable = ref(false)

/** 单位文案：`unit` 未确认（字典 `unitSource=pending`）时带 `*`，没有则回退候选单位。 */
const unitLabel = (point: TsPoint): string => {
  const text = unitText(point.unit) || point.unitCandidate || ''
  if (!text) return '—'
  const base = text.replace(/\*$/, '')
  const confirmed = typeof point.unit === 'object' && point.unit?.confirmed === true
  return confirmed ? base : `${base}*`
}

const matchKeyword = (point: TsPoint, needle: string): boolean => {
  if (!needle) return true
  const haystack = [
    point.paramCode,
    point.propertyName,
    point.physicalQuantity,
    point.category,
    point.dataType,
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase()
  return haystack.includes(needle)
}

const filteredSections = computed(() => {
  const needle = keyword.value.trim().toLowerCase()
  return props.sections.map((section) => {
    const visible = section.points.filter((point) => {
      if (onlyAnalyzable.value && point.guard?.skip) return false
      return matchKeyword(point, needle)
    })
    return { ...section, visible }
  })
})

const matchedCount = computed(() =>
  filteredSections.value.reduce((sum, section) => sum + section.visible.length, 0),
)

const totalCount = computed(() =>
  props.sections.reduce((sum, section) => sum + section.points.length, 0),
)

const resetFilter = () => {
  keyword.value = ''
  onlyAnalyzable.value = false
}
</script>

<style scoped lang="scss">
.df-grid {
  display: flex;
  flex-direction: column;
  gap: var(--spac-base);
}

.df-toolbar {
  display: flex;
  align-items: center;
  gap: var(--spac-sm);
  flex-wrap: wrap;
  padding: var(--spac-sm) var(--spac-base);
  background: var(--bg-white);
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);

  &__search {
    width: 22rem;
    max-width: 100%;
  }

  &__hit {
    margin-left: auto;
    color: var(--text-secondary);
    font-size: var(--text-sm);

    b {
      color: var(--text-title);
    }
  }

  &__reset {
    flex: 0 0 auto;
  }
}

.df-loading {
  padding: var(--spac-base);
  background: var(--bg-white);
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);
}

.df-section {
  margin-bottom: var(--spac-md);
  padding: var(--spac-base);
  background: linear-gradient(180deg, var(--df-accent-soft, #eef5ff) 0, #fff 5.5rem);
  border: 1px solid var(--df-accent-border, var(--border-color));
  border-radius: var(--rounded-md);
  box-shadow: 0 3px 14px rgb(23 32 51 / 5%);

  &__head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: var(--spac-sm);
    flex-wrap: wrap;
    padding-bottom: var(--spac-xs);
    border-bottom: 1px solid var(--df-accent-border, var(--border-color));
  }

  &__title {
    display: flex;
    align-items: baseline;
    gap: var(--spac-xs);
    min-width: 0;

    h3 {
      margin: 0;
      padding-left: 8px;
      border-left: 3px solid var(--df-accent, var(--primary-color));
      color: var(--text-title);
      font-size: var(--text-md);
      font-weight: 700;
      line-height: 1.25;
    }
  }

  &__code {
    color: var(--df-accent-deep, var(--text-grey));
    font-family: var(--font-family-mono);
    font-size: var(--text-sm);
    font-weight: 600;
  }

  &__kind {
    padding: 1px 7px;
    color: var(--df-accent-deep, var(--text-secondary));
    background: var(--df-accent-soft, var(--bg-muted));
    border: 1px solid var(--df-accent-border, transparent);
    border-radius: var(--rounded-xs);
    font-size: var(--text-2xs);
    font-weight: 600;
  }

  &__stats {
    display: flex;
    gap: var(--spac-base);
    color: var(--text-secondary);
    font-size: var(--text-sm);

    b {
      color: var(--df-accent-deep, var(--text-title));
    }
  }

  &__error {
    margin-top: var(--spac-sm);
  }

  &__empty {
    padding: var(--spac-md) 0;
    color: var(--text-grey);
    font-size: var(--text-sm);
    text-align: center;
  }
}

.df-blocks {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(13rem, 1fr));
  gap: var(--spac-sm);
  margin-top: var(--spac-sm);
}

.df-block {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
  padding: 12px 13px 11px;
  text-align: left;
  background: linear-gradient(145deg, #fff 0%, var(--df-accent-soft, #eef5ff) 100%);
  border: 1px solid var(--df-accent-border, var(--border-color));
  border-left: 4px solid var(--df-accent, var(--primary-color));
  border-radius: 8px;
  box-shadow: 0 4px 14px rgb(23 32 51 / 6%);
  cursor: pointer;
  overflow: hidden;
  transition:
    border-color 0.2s ease,
    box-shadow 0.2s ease,
    transform 0.2s ease;

  &:hover {
    border-color: var(--df-accent, var(--primary-color));
    box-shadow:
      0 10px 24px rgb(23 32 51 / 12%),
      0 0 0 3px var(--df-accent-soft, #eef5ff);
    transform: translateY(-2px);
  }

  &:focus-visible {
    outline: 3px solid var(--df-accent-border, var(--primary-color));
    outline-offset: 2px;
  }

  &--skip {
    background: #f6f7f9;
    border-left-color: #b1b3b8;
    opacity: 0.78;
  }

  &__cn {
    color: var(--df-accent-deep, var(--text-title));
    font-size: var(--text-sm);
    font-weight: 700;
    line-height: 1.35;
    word-break: break-all;
  }

  &__star {
    color: var(--orange-color);
    font-style: normal;
    font-weight: 400;
  }

  &__code {
    display: inline-flex;
    width: fit-content;
    max-width: 100%;
    padding: 1px 6px;
    color: var(--df-accent-deep, var(--text-secondary));
    background: rgb(255 255 255 / 72%);
    border: 1px solid var(--df-accent-border, var(--border-color));
    border-radius: 999px;
    font-family: var(--font-family-mono);
    font-size: var(--text-2xs);
    font-weight: 600;
    word-break: break-all;
  }

  &__tags {
    display: flex;
    flex-wrap: wrap;
    gap: 0.25rem;

    :deep(.el-tag) {
      height: 1.35rem;
      padding: 0 0.3rem;
      font-size: var(--text-2xs);
    }

    :deep(.el-tag--info) {
      color: var(--df-accent-deep, var(--text-secondary));
      background: rgb(255 255 255 / 70%);
      border-color: var(--df-accent-border, var(--border-color));
    }
  }

  &__meta {
    display: flex;
    flex-wrap: wrap;
    gap: 0.25rem var(--spac-xs);
    color: var(--df-accent-deep, var(--text-grey));
    font-size: var(--text-2xs);
    opacity: 0.78;
  }
}
</style>
