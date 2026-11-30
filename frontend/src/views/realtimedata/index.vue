<script setup lang="ts">
/**
 * 产线实时数据壳。
 *
 * 原实现是一套 360° 环绕动画 + SVG 连线的「业务全景图」，数据来自
 * `public/data/realtimedata/index.json` 的 23 个条目（生产/质量/供应链），
 * 其中绝大多数在后端并不存在对应接口。
 *
 * 现在只保留 5 个**有真实接口**的入口，序号与卡片由 `config/diecast.ts` 静态定义，
 * 不再依赖任何本地 JSON 目录文件。
 *
 * 第 5 张卡片（`oee`）挂的是 `views/realtimedata/oee/`：展示 OEE 三要素、
 * 六大损失与停机来源。报警表为空时整值会带「代理/推断」标记，不能当实测。
 */
import { computed, defineAsyncComponent, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { ArrowLeft } from '@element-plus/icons-vue'
import { DIECAST_DEVICES, REALTIMEDATA_ITEMS } from '@/config/diecast'
import { realtimeView } from '@/store'

const { t, te } = useI18n()

const totalPoints = computed(() =>
  DIECAST_DEVICES.reduce((sum, device) => sum + (device.pointCount || 0), 0),
)

const APP_COMPONENTS: Record<string, Component> = {
  overview: defineAsyncComponent(() => import('./deviceOverview/index.vue')),
  equipment: defineAsyncComponent(() => import('./equipment/index.vue')),
  processControl: defineAsyncComponent(() => import('./processControl/index.vue')),
  qualityInspection: defineAsyncComponent(() => import('./qualityInspection/index.vue')),
  oee: defineAsyncComponent(() => import('./oee/index.vue')),
}

/** 空串表示停在入口卡片页。共享 ref 让子应用之间也能互相跳转（点位详情 → 规范限配置）。 */
const currentView = realtimeView

const currentItem = computed(() => (
  REALTIMEDATA_ITEMS.find((item) => item.id === currentView.value)
))

const currentComponent = computed(() => APP_COMPONENTS[currentView.value])

const getName = (item: typeof REALTIMEDATA_ITEMS[number]) => (
  item.nameKey && te(item.nameKey) ? t(item.nameKey) : item.name
)

const openItem = (id: string) => {
  currentView.value = id
}

const goBack = () => {
  currentView.value = ''
}
</script>

<template>
  <div class="rtd-page">
    <!-- 子应用 -->
    <template v-if="currentComponent">
      <div class="rtd-app-header">
        <el-button :icon="ArrowLeft" link @click="goBack">{{ t('common.back') }}</el-button>
        <span class="rtd-app-title">{{ currentItem ? getName(currentItem) : '' }}</span>
      </div>
      <div class="rtd-app-body">
        <component :is="currentComponent" />
      </div>
    </template>

    <!-- 入口卡片 -->
    <div v-else class="rtd-overview">
      <header class="rtd-head">
        <h2>电池包装配线</h2>
        <p>{{ DIECAST_DEVICES.length }} 台工位 · {{ totalPoints }} 个采集点位 · 时序数据与过程能力</p>
      </header>

      <div class="rtd-grid">
        <button
          v-for="item in REALTIMEDATA_ITEMS"
          :key="item.id"
          type="button"
          class="rtd-card"
          @click="openItem(item.id)"
        >
          <img class="rtd-card-img" :src="`./data/realtimedata/imgs/${item.img}`" :alt="item.name">
          <div class="rtd-card-body">
            <h3>{{ getName(item) }}</h3>
            <p>{{ item.desc }}</p>
          </div>
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
.rtd-page {
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.rtd-app-header {
  display: flex;
  align-items: center;
  gap: var(--spac-xs);
  padding: var(--spac-xs) var(--spac-base);
  border-bottom: 1px solid var(--border-color);

  .rtd-app-title {
    font-size: var(--text-base);
    font-weight: 600;
    color: var(--text-color);
  }
}

.rtd-app-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

.rtd-overview {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: var(--spac-base);
}

.rtd-head {
  margin-bottom: var(--spac-base);

  h2 {
    margin: 0 0 var(--spac-2xs);
    font-size: var(--text-lg);
    color: var(--text-color);
  }

  p {
    margin: 0;
    font-size: var(--text-sm);
    color: var(--text-secondary);
  }
}

.rtd-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: var(--spac-base);
}

.rtd-card {
  display: flex;
  align-items: center;
  gap: var(--spac-sm);
  padding: var(--spac-sm);
  border: 1px solid var(--border-color);
  border-radius: var(--rounded-md);
  background: var(--bg-page);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.2s, box-shadow 0.2s;

  &:hover {
    border-color: var(--primary-color);
    box-shadow: 0 4px 16px rgb(0 0 0 / 8%);
  }

  .rtd-card-img {
    width: 56px;
    height: 56px;
    flex: none;
    object-fit: contain;
  }

  .rtd-card-body {
    min-width: 0;

    h3 {
      margin: 0 0 4px;
      font-size: var(--text-base);
      color: var(--text-color);
    }

    p {
      margin: 0;
      font-size: var(--text-xs);
      line-height: 1.5;
      color: var(--text-secondary);
    }
  }
}
</style>
