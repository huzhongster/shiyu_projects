<script setup lang="ts">
import { computed, nextTick, provide, ref, shallowRef, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { Expand, Fold, Plus } from '@element-plus/icons-vue'
import ServiceStatus from './components/header/ServiceStatus.vue'
import Menus from './components/header/menus.vue'
import LanguageSwitch from '@/components/LanguageSwitch.vue'
import { activeMenu } from '@/store'
import { SHOW_HISTORY_PANEL } from '@/config/menu'
import AskHistory from './components/askHistory.vue'
import type { MenuItem } from '@/types/system'
import { bus } from '@/utils/bus'

const isCollapsed = ref(false)
const headerActions = shallowRef<Component | null>(null)
const router = useRouter()
const { t, te } = useI18n()

// 子页面通过 provide 注入自定义头部操作区组件。
provide('setHeaderActions', (component: Component | null) => {
  headerActions.value = component
})

// 页面标题优先使用当前静态菜单的 i18n 文案，词条缺失时回退到中文名。
const pageTitle = computed(() => {
  const menu = activeMenu.value
  if (!menu) return t('ask.default_title')
  return menu.nameKey && te(menu.nameKey) ? t(menu.nameKey) : menu.name
})
const appTitle = computed(() => t('login.title'))

// 历史记录面板：历史会话接口真实存在，恒展示（不再由后端菜单控制）。
const showHistoryPanel = computed(() => SHOW_HISTORY_PANEL)

// 新建分析固定进入 /ask/index，并重置当前对话页。
const startNewAsk = async () => {
  await router.push('/ask/index')
  await nextTick()
  bus.emit('new-ask')
}

// 侧边栏菜单点击后进入对应静态路由。
const handleMenuClick = async (menu: MenuItem) => {
  await router.push(menu.path)
}

// 折叠或展开左侧菜单栏。
const toggleCollapse = () => {
  isCollapsed.value = !isCollapsed.value
}
</script>

<template>
  <div class="home-page">
    <aside class="home-sidebar" :class="{ collapsed: isCollapsed }">
      <div class="sidebar-brand">
        <img src="/images/logo.png" :alt="appTitle" class="brand-logo" />
        <span class="brand-text">{{ appTitle }}</span>
      </div>

      <el-button class="new-analysis-btn" type="danger" @click="startNewAsk">
        <el-icon><Plus /></el-icon>
        <span>{{ t('common.add') }}</span>
      </el-button>

      <section class="sidebar-body">
        <Menus @menu-click="handleMenuClick" />
        <AskHistory v-if="showHistoryPanel && !isCollapsed" class="history-panel" />
      </section>

      <div class="sidebar-footer">
        <ServiceStatus />
        <button class="collapse-btn" type="button" @click="toggleCollapse">
          <el-icon>
            <Expand v-if="isCollapsed" />
            <Fold v-else />
          </el-icon>
        </button>
      </div>
    </aside>

    <main class="content-panel">
      <header class="content-header">
        <h1>{{ pageTitle }}</h1>
        <div class="header-actions">
          <component :is="headerActions" v-if="headerActions" />
          <LanguageSwitch />
        </div>
      </header>

      <section class="content-body">
        <router-view v-slot="{ Component }">
          <component :is="Component" />
        </router-view>
      </section>
    </main>
  </div>
</template>

<style scoped lang="scss">
.home-page {
  width: 100%;
  height: 100%;
  display: flex;
  background: var(--bg-page);
  overflow: hidden;
}

.home-sidebar {
  width: 20rem;
  height: 100%;
  padding: 0 var(--spac-sm) var(--spac-sm);
  display: flex;
  flex-direction: column;
  background: var(--bg-white);
  border-right: 1px solid var(--border-color);
  color: var(--text-color);
  transition: width 0.22s ease;

  &.collapsed {
    width: calc(var(--home-btn-h) + (2 * var(--spac-sm)));
    align-items: center;

    .brand-text,
    .new-analysis-btn span {
      display: none;
    }

    .sidebar-body {
      align-items: center;
      overflow: visible;
      :deep(.menu-wrap) {
        .menu-group-title,
        .el-menu-item .menu-name {
          display: none;
        }
      }
    }
    .sidebar-footer {
      :deep(.user-entry .user-name){
        display: none;
      }
      .collapse-btn {
        transform: translateX(calc(100% + var(--spac-sm)));
      }
    }
  }
}

.sidebar-brand {
  height: var(--header-h);
  border-bottom: 1px solid var(--border-color);
  display: flex;
  align-items: center;
  gap: var(--spac-sm);
  flex: 0 0 auto;
}

.brand-logo {
  width: 2rem;
  height: 2rem;
  object-fit: contain;
  flex: 0 0 auto;
}

.brand-text {
  font-family: var(--font-family);
  font-size: var(--text-lg);
  font-weight: 700;
  letter-spacing: 0;
  display: -webkit-box;
  -webkit-line-clamp: 2; /* 控制行数：2 行 */
  -webkit-box-orient: vertical;
  text-overflow: ellipsis;
  overflow: hidden;
}

.new-analysis-btn {
  width: 100%;
  height: var(--home-btn-h);
  margin: var(--spac-sm) 0;
  border: 0;
  border-radius: var(--rounded-sm);
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--spac-xs);
  cursor: pointer;
  transition:
    background 0.2s ease,
    box-shadow 0.2s ease;
}

.sidebar-body {
  flex: 1;
  width: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.history-panel {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.sidebar-footer {
  position: relative;
  width: 100%;
  display: flex;
  gap: var(--spac-sm);
  padding-top: var(--spac-sm);
  border-top: 1px solid var(--border-color);
}

.collapse-btn {
  position: absolute;
  right: 0;
  width: var(--home-btn-h);
  height: var(--home-btn-h);
  border: 0;
  border-radius: var(--rounded-sm);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--text-secondary);
  background: var(--bg-muted);
  cursor: pointer;
  transition:
    color 0.2s ease,
    background 0.2s ease;

  &:hover {
    color: var(--primary-color);
    background: var(--primary-light)  ;
  }

  .el-icon {
    font-size: var(--text-2xl);
  }
}

.content-panel {
  flex: 1;
  min-width: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.content-header {
  height: var(--header-h);
  padding: 0 var(--spac-sm);
  border-bottom: 1px solid var(--border-color);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--spac-md);
  background: var(--bg-white);
  flex: 0 0 auto;

  h1 {
    min-width: 0;
    margin: 0;
    overflow: hidden;
    color: var(--text-title);
    font-size: var(--text-md);
    font-weight: 500;
    line-height: 1.4;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.header-actions {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: var(--spac-sm);
  flex: 0 0 auto;
}

.content-body {
  flex: 1;
  min-height: 0;
  background: var(--bg-page);
  overflow: hidden;
}
</style>
