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
  background: var(--bg-white);
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);

  &__head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: var(--spac-sm);
    flex-wrap: wrap;
    padding-bottom: var(--spac-xs);
    border-bottom: 1px solid var(--border-color);
  }

  &__title {
    display: flex;
    align-items: baseline;
    gap: var(--spac-xs);
    min-width: 0;

    h3 {
      margin: 0;
      color: var(--text-title);
      font-size: var(--text-md);
      font-weight: 600;
    }
  }

  &__code {
    color: var(--text-grey);
    font-family: var(--font-family-mono);
    font-size: var(--text-sm);
  }

  &__kind {
    padding: 0 var(--spac-xs);
    color: var(--text-secondary);
    background: var(--bg-muted);
    border-radius: var(--rounded-xs);
    font-size: var(--text-2xs);
  }

  &__stats {
    display: flex;
    gap: var(--spac-base);
    color: var(--text-secondary);
    font-size: var(--text-sm);

    b {
      color: var(--text-title);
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
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
  padding: var(--spac-sm);
  text-align: left;
  background: var(--bg-white);
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-sm);
  cursor: pointer;
  transition:
    border-color 0.2s ease,
    box-shadow 0.2s ease,
    transform 0.2s ease;

  &:hover {
    border-color: var(--primary-color);
    box-shadow: var(--shadow-primary-hover);
    transform: translateY(-1px);
  }

  &:focus-visible {
    outline: 2px solid var(--primary-color);
    outline-offset: 1px;
  }

  &--skip {
    background: var(--bg-muted);
  }

  &__cn {
    color: var(--text-title);
    font-size: var(--text-sm);
    font-weight: 600;
    line-height: 1.35;
    word-break: break-all;
  }

  &__star {
    color: var(--orange-color);
    font-style: normal;
    font-weight: 400;
  }

  &__code {
    color: var(--text-secondary);
    font-family: var(--font-family-mono);
    font-size: var(--text-2xs);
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
  }

  &__meta {
    display: flex;
    flex-wrap: wrap;
    gap: 0.25rem var(--spac-xs);
    color: var(--text-grey);
    font-size: var(--text-2xs);
  }
}
</style>
