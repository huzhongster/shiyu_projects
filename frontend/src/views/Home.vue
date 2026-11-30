<script setup lang="ts">
import { computed, nextTick, provide, ref, shallowRef, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { Expand, Fold, Plus } from '@element-plus/icons-vue'
import ServiceStatus from './components/header/ServiceStatus.vue'
import Menus from './components/header/menus.vue'
import AskHistory from '@/views/ask/components/AskHistory.vue'
import LanguageSwitch from '@/components/LanguageSwitch.vue'
import { activeMenu } from '@/store'
import { chat, refreshSessions, remove, rename } from '@/store/chat'
import type { MenuItem } from '@/types/system'
import { bus } from '@/utils/bus'

const isCollapsed = ref(false)
const headerActions = shallowRef<Component | null>(null)
const router = useRouter()
const route = useRoute()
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

// 新建分析固定进入 /ask/index，并重置当前对话页。
// `force` 让「新对话」按钮在已经停在空会话上时也能真的开出一个新会话：
// 否则按钮没有任何可见反馈，看起来像坏了。
const startNewAsk = async () => {
  await router.push('/ask/index')
  await nextTick()
  bus.emit('new-ask', { force: true })
}

// 侧边栏菜单点击后进入对应静态路由。
const handleMenuClick = async (menu: MenuItem) => {
  await router.push(menu.path)
}

/* ── 对话历史（挂在左侧栏菜单下方） ─────────────────────────── */

// 只在驾驶舱（`/ask*`）页面露出会话列表：其它页面的左侧栏留给导航。
const showHistory = computed(() => route.path.startsWith('/ask'))

const refreshHistory = async () => {
  await refreshSessions()
}

// 点历史会话：会话 id 进 URL，由 `/ask/index.vue` 的 route watcher 负责加载。
const openConversation = async (threadId: string) => {
  if (!threadId) return
  await router.push(`/ask/${threadId}`)
}

const renameConversation = async (threadId: string, title: string) => {
  try {
    await rename(threadId, title)
  } catch {
    // 失败时列表保持原样，错误由全局提示承担
    await refreshSessions()
  }
}

const deleteConversation = async (threadId: string) => {
  const wasActive = chat.threadId === threadId
  try {
    await remove(threadId)
  } finally {
    if (!wasActive) await refreshSessions()
  }
  // 删的是当前会话时 store 已经换了新 threadId，URL 还停在旧 id 上 —— 同步过去。
  if (wasActive && chat.threadId) await router.replace(`/ask/${chat.threadId}`)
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
        <!-- 左上角品牌：不用图片，避免带着长城的 logo 资源一起发布 -->
        <span class="brand-mark" aria-hidden="true">HX</span>
        <span class="brand-text" :title="appTitle">{{ appTitle }}</span>
      </div>

      <el-button class="new-analysis-btn" type="danger" @click="startNewAsk">
        <el-icon><Plus /></el-icon>
        <span>{{ t('common.add') }}</span>
      </el-button>

      <section class="sidebar-body">
        <Menus @menu-click="handleMenuClick" />

        <!-- 对话历史 / 会话搜索：接在菜单（最后一项是「数据底座」）下面 -->
        <AskHistory
          v-if="showHistory && !isCollapsed"
          :sessions="chat.sessions"
          :active-id="chat.threadId"
          :loading="chat.sessionsLoading"
          @new="startNewAsk"
          @open="openConversation"
          @refresh="refreshHistory"
          @rename="renameConversation"
          @delete="deleteConversation"
        />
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
  min-height: 0;
  display: flex;
  background: var(--bg-page);
  overflow: hidden;
}

.home-sidebar {
  /* 12rem：把更多横向空间留给右侧内容；菜单文字按 13/14px 收紧 */
  width: 12rem;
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

.brand-mark {
  width: 2rem;
  height: 2rem;
  border-radius: var(--rounded-sm);
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--primary-color, #d93a2b);
  color: var(--text-white, #fff);
  font-family: var(--font-family);
  font-size: var(--text-sm, 0.875rem);
  font-weight: 700;
  letter-spacing: 0.02em;
}

.brand-text {
  min-width: 0;
  font-family: var(--font-family);
  /* 12rem 侧栏下 18/17px 会把品牌名挤断；14px 两行内显示完整名称 */
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0;
  line-height: 1.25;
  display: -webkit-box;
  -webkit-line-clamp: 2;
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
  /*
   * 菜单 + 对话历史共用这一栏：正常情况下历史列表自己滚；
   * 窗口特别矮时整栏可以竖滚，避免历史区被压成 0 高度点不到。
   */
  overflow-x: hidden;
  overflow-y: auto;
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
