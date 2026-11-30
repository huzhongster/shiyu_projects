<script setup lang="ts">
import { computed, ref, watch, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'
import {
  Bell,
  ChatDotRound,
  Clock,
  DataAnalysis,
  Document,
  Files,
  Grid,
  Guide,
  Lock,
  Menu as MenuIcon,
  OfficeBuilding,
  Search,
  Tickets,
  TrendCharts,
  UserFilled,
} from '@element-plus/icons-vue'
import { menuGroupOptions } from '@/config/menu'
import { appStore, setSelectedMenuPath, visibleMenus } from '@/store'
import type { MenuItem } from '@/types/system'

interface MenuGroup {
  key: string
  label: string
  menus: MenuItem[]
}

const route = useRoute()
const { t, te } = useI18n()
const emit = defineEmits<{
  (e: 'menu-click', menu: MenuItem): void
}>()

// 只作为权限开关使用、不在侧边栏菜单区重复展示的菜单编码。
const HIDDEN_MENU_CODES = new Set(['conversations'])
const expandedGroupKeys = ref<string[]>([menuGroupOptions[0].value])

// 判断菜单是否需要展示在侧边栏菜单区。
const isMenuShownInSidebar = (menu: MenuItem) => !HIDDEN_MENU_CODES.has(menu.code)

// 子页/会话路由回落到所属一级菜单，避免高亮和页头标题在详情页丢失。
// 与 `router/index.js` 的 afterEach 保持同一套路径映射。
const normalizeMenuPath = (path: string) => {
  if (path.startsWith('/ask')) return '/ask/index'
  if (path.startsWith('/production')) return '/production/index'
  if (path.startsWith('/inspect')) return '/inspect/plan'
  return path
}

// 读取菜单名的 i18n 文案；词条缺失时回退到静态中文名，避免把 key 直接渲染出去。
const getMenuName = (menu: MenuItem) => (
  menu.nameKey && te(menu.nameKey) ? t(menu.nameKey) : menu.name
)

// 分组顺序、key、label 均由 menuGroupOptions 决定：核心功能 / 系统管理。
// 按菜单的 menu_group 精确匹配，不兜底；未匹配到任何分组的菜单不会出现在侧边栏。
const treeMenus = computed<MenuGroup[]>(() => {
  const menus = visibleMenus.value.filter(isMenuShownInSidebar)

  return menuGroupOptions
    .map((option) => ({
      key: option.value,
      label: t(option.i18nKey) === option.i18nKey ? option.label : t(option.i18nKey),
      menus: menus.filter((menu) => menu.menu_group === option.value),
    }))
    .filter((group) => group.menus.length > 0)
})

const flatMenus = computed(() => treeMenus.value.flatMap((group) => group.menus))

const getMenuIndex = (menu: MenuItem) => menu.path

const menuIndexMap = computed(() => (
  new Map(flatMenus.value.map((menu) => [getMenuIndex(menu), menu]))
))

// 路由变化时同步当前选中路径，用于菜单高亮。
watch(
  () => route.path,
  (path) => {
    setSelectedMenuPath(normalizeMenuPath(path))
  },
  { immediate: true },
)

// 点击菜单时先同步高亮状态，再交给父组件执行路由跳转。
const handleMenuClick = (menu: MenuItem) => {
  if (menu.hasPermission === false) return
  setSelectedMenuPath(menu.path)
  emit('menu-click', menu)
}

// 判断菜单是否为当前路由对应菜单。
const isActiveMenu = (menu: MenuItem) => {
  return appStore.selectedMenuPath === menu.path
}

const activeMenuIndex = computed(() => {
  const currentMenu = flatMenus.value.find(isActiveMenu)
  return currentMenu ? getMenuIndex(currentMenu) : appStore.selectedMenuPath
})

const handleMenuSelect = (index: string) => {
  const menu = menuIndexMap.value.get(index)
  if (menu) handleMenuClick(menu)
}

// 默认只展开核心功能；若当前路由属于系统管理，自动展开对应分组以露出选中项。
watch(
  () => flatMenus.value.find(isActiveMenu),
  (menu) => {
    if (!menu) return
    const groupKey = menu.menu_group
    if (!groupKey) return
    if (!expandedGroupKeys.value.includes(groupKey)) {
      expandedGroupKeys.value = [...expandedGroupKeys.value, groupKey]
    }
  },
  { immediate: true },
)

// 后端 icon 字段到 Element Plus 图标组件的常用映射。
const iconMap: Record<string, Component> = {
  chat: ChatDotRound,
  document: Document,
  chart: DataAnalysis,
  report: TrendCharts,
  factory: OfficeBuilding,
  users: UserFilled,
  shield: Lock,
  menu: MenuIcon,
  audit: Tickets,
  global: Guide,
  alert: Bell,
  search: Search,
  history: Clock,
  team: UserFilled,
  user: UserFilled,
  'file-text': Files,
}

const elementIconMap = ElementPlusIconsVue as Record<string, Component>

// 获取菜单图标，先查业务映射，再查 Element Plus 原始图标名。
const getIcon = (icon: string) => {
  return iconMap[icon] || elementIconMap[icon] || Grid
}
</script>

<template>
  <el-collapse v-model="expandedGroupKeys" class="menu-wrap">
    <el-collapse-item
      v-for="group in treeMenus"
      :key="group.key"
      :name="group.key"
    >
      <template #title>
        <span class="menu-group-title">{{ group.label }}</span>
      </template>

      <el-menu
        class="menu-list"
        mode="vertical"
        :default-active="activeMenuIndex"
        @select="handleMenuSelect"
      >
        <el-menu-item
          v-for="menu in group.menus"
          :key="menu.id"
          :index="getMenuIndex(menu)"
          :disabled="menu.hasPermission === false"
          :title="getMenuName(menu)"
          :class="{ 'ai-chat-menu': menu.id === 'ai_chat' }"
        >
          <el-icon class="menu-icon">
            <component :is="getIcon(menu.icon)" />
          </el-icon>
          <template #title>
            <span class="menu-name">{{ getMenuName(menu) }}</span>
          </template>
        </el-menu-item>
      </el-menu>
    </el-collapse-item>
  </el-collapse>
</template>

<style scoped lang="scss">
.menu-wrap {
  --el-collapse-header-height: var(--home-btn-h) !important;
  --el-menu-item-height: var(--home-btn-h) !important;
  width: 100%;
  border: 0;

  :deep(.el-collapse-item__header) {
    border-bottom: 0;
    border-radius: var(--rounded-sm);
    padding: 0 var(--spac-sm);
    color: var(--text-grey);
    background: transparent;
    font-size: var(--text-xs);
    font-weight: 400;
    transition:
      color 0.2s ease,
      background 0.2s ease;

    &:hover {
      color: var(--primary-color);
      background: var(--primary-light);
    }
  }

  :deep(.el-collapse-item__arrow) {
    font-size: var(--text-base);
  }

  :deep(.el-collapse-item__wrap) {
    border-bottom: none;
  }

  :deep(.el-collapse-item__content) {
    padding-bottom: 0;
  }
}

.menu-list {
  width: 100%;
  min-height: 0;
  border-right: 0;
  background: transparent;

  :deep(.el-menu-item) {
    margin: var(--spac-2xs) 0;
    border-radius: var(--rounded-sm);
    padding: 0 var(--spac-xs) !important;
    background: transparent;
    &:hover,
    &.is-active {
      color: var(--primary-color);
      background: var(--primary-light);
    }

    &.is-disabled {
      cursor: not-allowed;
      opacity: 0.5;
    }
  }
}

.menu-icon {
  width: var(--spac-md);
  flex: 0 0 auto;
  font-size: var(--text-lg);
}

.menu-group-title {
  min-width: 0;
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.menu-name {
  min-width: 0;
  font-size: 13px;
  font-weight: 500;
  line-height: 1.25;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ai-chat-menu {
  .menu-name {
    font-size: 14px;
    font-weight: 700;
  }
}
</style>
