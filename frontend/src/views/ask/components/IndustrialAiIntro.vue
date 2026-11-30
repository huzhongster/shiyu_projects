<script setup lang="ts">
import { computed, onMounted, ref, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'
import { Clock, DataAnalysis, Document, OfficeBuilding, TrendCharts } from '@element-plus/icons-vue'
import { getIntroContent } from '@/api/intro'
import { MENU_ITEMS } from '@/config/menu'
import { appStore, setSelectedMenuPath } from '@/store'

interface IntroCardRecord {
  id: string
  title_zh?: string
  title_en?: string
  desc_zh?: string
  desc_en?: string
  titleKey?: string
  descKey?: string
  icon: string
  path: string
  query?: string
}

interface IntroContent {
  titleKey?: string
  descKey?: string
  cards: IntroCardRecord[]
}

const router = useRouter()
const { t, te } = useI18n()

// 静态介绍 JSON（`public/data/intro*.json`）作为兜底卡片来源。
const introContent = ref<IntroContent>({
  cards: [],
})

interface IntroDisplayCard extends IntroCardRecord {
  titleKey?: string
  descKey?: string
}

const iconMap: Record<string, Component> = {
  Document,
  document: Document,
  DataAnalysis,
  chart: DataAnalysis,
  TrendCharts,
  report: TrendCharts,
  OfficeBuilding,
  factory: OfficeBuilding,
  Clock,
  audit: Clock,
}
const elementIconMap = ElementPlusIconsVue as Record<string, Component>

const isEnglish = computed(() => appStore.language === 'en')

// 欢迎页自身不作为介绍卡片展示。
const INTRO_EXCLUDED_PATHS = new Set(['/ask/index', '/conversations'])

// 卡片直接由前端静态菜单生成（后端无菜单接口）。
const loggedInIntroCards = computed<IntroDisplayCard[]>(() => (
  MENU_ITEMS
    .filter((menu) => !INTRO_EXCLUDED_PATHS.has(menu.path))
    .map((menu) => ({
      id: menu.id,
      title_zh: menu.name_zh,
      title_en: menu.name_en,
      desc_zh: menu.desc_zh || menu.description || '',
      desc_en: menu.desc_en || menu.desc_zh || menu.description || '',
      icon: menu.icon,
      path: menu.path,
      query: menu.query,
      titleKey: menu.nameKey,
      descKey: menu.descKey,
    }))
))

// 卡片来源：静态菜单优先，缺失时回退到本地介绍 JSON。
const featureCards = computed<IntroDisplayCard[]>(() => (
  loggedInIntroCards.value.length ? loggedInIntroCards.value : introContent.value.cards
))
const emptyText = computed(() => t('ask.intro.empty_modules'))

// 获取卡片标题，动态菜单优先读取 i18n key，命中缺失时回退到静态字段。
const getCardTitle = (card: IntroDisplayCard) => {
  if (card.titleKey && te(card.titleKey)) return t(card.titleKey)
  return (isEnglish.value ? card.title_en : card.title_zh) || ''
}

// 获取卡片描述，动态菜单优先读取 i18n key，缺失时回退到原始字段。
const getCardDescription = (card: IntroDisplayCard) => {
  if (card.descKey && te(card.descKey)) {
    const desc = t(card.descKey)
    if (desc) return desc
  }
  return (isEnglish.value ? card.desc_en : card.desc_zh) || ''
}

// 获取卡片图标，支持业务别名和 Element Plus 原始图标名。
const getIcon = (icon: string) => iconMap[icon] || elementIconMap[icon] || Document

// 点击卡片进入对应分析入口。
const openCard = async (card: IntroDisplayCard) => {
  setSelectedMenuPath(card.path)
  await router.push(card.path)
}

// 加载静态兜底介绍内容（`public/data/intro-cards.json`，不走后端）。
// getIntroContent 内部已完成 data 解包，这里直接使用返回值，并把
// 后端/静态字段映射成组件内部的卡片结构。
const loadIntroContent = async () => {
  try {
    const res = await getIntroContent()
    if (res?.cards?.length) {
      introContent.value = {
        titleKey: res.titleKey,
        descKey: res.descKey,
        cards: res.cards.map((card) => ({
          id: card.id,
          titleKey: card.titleKey,
          descKey: card.descKey,
          icon: card.icon || 'Document',
          path: card.path || '/ask/index',
          query: card.query,
        })),
      }
    }
  } catch (error) {
    console.error('Failed to load intro content:', error)
  }
}

onMounted(() => {
  void loadIntroContent()
})
</script>

<template>
  <section class="industrial-ai-intro">
    <div class="intro-head">
      <div>
        <h1 v-html="t('ask.intro.title')"></h1>
      </div>
      <p class="intro-sub">{{ t('ask.intro.subtitle') }}</p>
      <p>{{ t('ask.intro.desc') }}</p>
    </div>

    <div class="feature-grid">
      <div
        v-for="card in featureCards"
        :key="card.id"
        class="feature-card"
        type="button"
        @click="openCard(card)"
      >
        <el-icon class="feature-icon">
          <component :is="getIcon(card.icon)" />
        </el-icon>
        <h2>{{ getCardTitle(card) }}</h2>
        <p>{{ getCardDescription(card) }}</p>
      </div>
    </div>
    <el-empty v-if="!featureCards.length" :description="emptyText" :image-size="88" />
  </section>
</template>

<style scoped lang="scss">
.industrial-ai-intro {
  width: 100%;
  margin: 0 auto;
  padding: var(--spac-sm) 0;
}

.intro-head {
  margin-bottom: var(--spac-base);
  text-align: center;

  h1 {
    display: inline-block;
    margin: 0;
    color: var(--text-title);
    font-size: var(--text-5xl);
    line-height: 1.28;
    font-weight: 700;
    letter-spacing: 2px;
  }

  .intro-sub {
    display: inline-block;
    padding: 2px 8px;
    font-size: var(--text-xs);
    letter-spacing: 2px;
    color: #ffffff;
    background-color: var(--primary-color);
    border-radius: var(--rounded-sm);
  }

  p {
    margin: var(--spac-base) 0 0;
    color: var(--text-secondary);
    font-size: var(--text-base);
    line-height: 1.5;
  }
}

.feature-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--spac-base);
}

.feature-card {
  border: 1px solid var(--border-color);
  padding: var(--spac-base);
  border-radius: var(--rounded-base);
  display: flex;
  flex-direction: column;
  gap: var(--spac-sm);
  background: var(--bg-white);
  cursor: pointer;
  transition:
    border-color 0.2s ease,
    box-shadow 0.2s ease,
    transform 0.2s ease;

  &:hover {
    border-color: var(--border-red);
    box-shadow: var(--shadow-primary-hover);
    transform: translateY(-1px);
  }

  .feature-icon {
    color: var(--primary-color);
    font-size: var(--text-3xl);
  }

  h2 {
    color: var(--text-title);
    font-size: var(--text-lg);
    font-weight: 700;
  }

  p {
    color: var(--text-secondary);
    font-size: var(--text-sm);
  }
}

@media (max-width: 760px) {
  .feature-grid {
    grid-template-columns: 1fr;
  }
}
</style>
