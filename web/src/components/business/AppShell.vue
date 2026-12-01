<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { storeToRefs } from 'pinia'
import DevMockControls from '@/app/DevMockControls.vue'
import { navigation } from '@/app/navigation'
import { filterNavigationByPermission } from '@/app/permissions'
import { useAppStore } from '@/app/store'
import AiChatDock from '@/components/ai/AiChatDock.vue'
import AlertPopupHost from '@/components/business/AlertPopupHost.vue'
import { startAlertPolling, stopAlertPolling } from '@/app/alerts'
import { useBreadcrumbs } from '@/composables/useBreadcrumbs'
import { useTerm } from '@/composables/useTerm'
import { useToast } from '@/composables/useToast'
import { currentLoginUser, logout } from '@/services/auth'
import { RENEW_PATH, getAccount } from '@/services/billingApi'
import { request } from '@/services/http'
import { notificationsApi, tenantApi } from '@/services/sysApi'
import { offlineMode } from '@/services/resilient'
import {
  accountState,
  formatExpire,
  isBlocked,
  setAccountState,
} from '@/stores/account'
import { currentUser, isAdmin } from '@/stores/session'
import type { NavigationItem } from '@/types/navigation'

const route = useRoute()
const router = useRouter()
const store = useAppStore()
const toast = useToast()
const term = useTerm()
const { collapsed, factoryName, userName, unreadCount } = storeToRefs(store)
const expanded = ref<string[]>([])
const mobileOpen = ref(false)
const userMenuOpen = ref(false)
const signingOut = ref(false)

/**
 * 侧栏菜单 = 静态导航 ∩ 当前角色权限。
 *
 * 无权限的叶子直接**不渲染**（不是置灰）：灰着的入口只会诱使用户去点，点完还得
 * 吃一个「无权限」提示。分组内的叶子全被裁掉时，分组标题也一并隐藏。
 */
const menuItems = computed(() => filterNavigationByPermission(navigation))

/** 会话里的姓名优先；接口还没回来时退回演示名，避免头部空一块 */
const displayName = computed(() => currentUser.value?.name || userName.value)
const displayInitial = computed(() => displayName.value.slice(-2) || 'U')

/**
 * 当前角色：用户经常不知道自己“以什么身份在看”，切换账号前尤其需要确认。
 * 管理员不列角色码（R1 之类的码对内没意义），非管理员直接显示角色码。
 */
const roleLabel = computed(() => {
  if (isAdmin.value) return '管理员'
  const codes = currentUser.value?.roleCodes ?? []
  return codes.length > 0 ? codes.join(' / ') : ''
})

/**
 * 退出登录：先尽力通知后端作废令牌（失败也不拦），再清本地令牌与会话，
 * 最后回到 SH-01。清完立刻跳走，避免残留页面对已作废令牌继续发请求。
 */
async function signOut(redirectTo?: string): Promise<void> {
  signingOut.value = true
  try {
    await request('POST', '/auth/logout', { retryOnAuth: false, timeoutMs: 3000 })
  } catch {
    // 令牌可能已过期，忽略即可
  } finally {
    logout()
    userMenuOpen.value = false
    signingOut.value = false
    store.userName = '未登录'
    await router.replace(redirectTo ? { name: 'SH-01', query: { redirect: redirectTo } } : { name: 'SH-01' })
  }
}

/**
 * 切换账号：同退出登录，但把当前页当作回跳地址带到登录页。
 *
 * 注意开发环境下 `logout()` 会把记住的演示账号清成空串（不是删键），
 * 否则 `ensureLogin()` 会拿内置 admin 把用户静默登回去——这正是
 * 「点了退出却还在登录态」假象的来源，改动时别把这两行删了。
 */
async function switchAccount(): Promise<void> {
  const redirect = route.fullPath && route.fullPath !== '/' ? route.fullPath : undefined
  await signOut(redirect)
}

function openProfileMenu(): void {
  userMenuOpen.value = false
  void router.push('/sh/SH-05')
}

/** 面包屑：文案来自 route.meta.breadcrumbs，路径由 useBreadcrumbs 反查得出 */
const breadcrumbs = useBreadcrumbs()
const flush = computed(
  () => ['L', 'R', 'B'].includes(String(route.meta.pageKind)) && !route.meta.padded,
)
const showContentHeader = computed(() => route.meta.contentHeader !== false)
const isOffline = computed(() => offlineMode.value)

function retryOnline(): void {
  window.location.reload()
}

/* ------------------------------------------------------------------ 账号有效期 */
const expiry = computed(() => accountState.value)
const expiryBlocked = computed(() => expiry.value.state === 'EXPIRED' || isBlocked.value)
const showExpiryBanner = computed(
  () => expiryBlocked.value || expiry.value.state === 'SOON',
)
const expiryDate = computed(() => formatExpire(expiry.value.expireAt))

function goRenew(): void {
  if (route.path === RENEW_PATH) return
  void router.push(RENEW_PATH)
}

/** 外壳启动时拉一次真实状态；接口不可达就保留登录响应里的值 */
async function refreshExpiry(): Promise<void> {
  try {
    setAccountState(await getAccount())
  } catch {
    // 未登录 / 离线：登录响应已经写过一次状态，无需额外提示
  }
}

function isGroupActive(item: NavigationItem): boolean {
  return item.children?.some((child) => child.path === route.path) ?? false
}

/**
 * 菜单文案取词。一级分组用 `group.<id>` 键，叶子节点直接用页面 ID；
 * 后端 `TERM_PAGES` 没有对应键时 `menu()` 自动回落原始文案。
 */
function menuLabel(item: NavigationItem): string {
  const key = item.children || item.id === 'home' ? `group.${item.id}` : item.id
  return term.menu(key, item.label)
}

function toggleGroup(item: NavigationItem): void {
  if (!item.children) {
    if (item.path) void router.push(item.path)
    return
  }
  if (expanded.value.includes(item.id)) {
    expanded.value = expanded.value.filter((id) => id !== item.id)
    return
  }
  expanded.value = [...expanded.value, item.id].slice(-2)
}

function openItem(item: NavigationItem): void {
  if (!item.path) return
  mobileOpen.value = false
  if (item.id === 'KIO-01' || item.id === 'SCR-01') {
    window.open(item.path, '_blank', 'noopener,noreferrer')
    return
  }
  void router.push(item.path)
}

function onGlobalKeydown(event: KeyboardEvent): void {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    toast.info('全局搜索入口已就绪，等待 SH-03 模块注册')
  }
}

watch(() => route.path, () => {
  const parent = menuItems.value.find((item) => isGroupActive(item))
  if (parent && !expanded.value.includes(parent.id)) expanded.value = [...expanded.value, parent.id].slice(-2)
  mobileOpen.value = false
}, { immediate: true })

/** 头部未读角标：登录后拉一次真实值，失败就保持 0，不要凭空显示一个数字 */
async function refreshUnread(): Promise<void> {
  try {
    const { count } = await notificationsApi.unreadCount()
    store.unreadCount = Number(count) || 0
  } catch {
    store.unreadCount = 0
  }
}

/**
 * 侧栏工厂名：登录后拉 `GET /tenant` 覆盖默认演示品牌。
 *
 * 自助开户之后同一个前端要服务多个工厂，如果这里继续显示内置的
 * 「草莓工业示范工厂」，新建工厂的管理员第一眼看到的就是别人的厂名。
 *
 * 两段取值：① 登录态里已经有 `tenantName`（后端 `_with_tenant` 补齐，任何角色都能
 * 拿到）→ 直接用；② 没有才去调 `GET /tenant`（该接口需要 `system:*` 权限，车间
 * 工人会被 403，所以只能当兜底）。都取不到就保留默认品牌名，不至于空标题。
 */
async function refreshTenantName(): Promise<void> {
  const fromSession = (currentLoginUser()?.tenantName ?? '').trim()
  if (fromSession) {
    store.factoryName = fromSession
    return
  }
  try {
    const info = await tenantApi.overview()
    const name = (info?.name ?? '').trim()
    if (name) store.factoryName = name
  } catch {
    /* 忽略：保留默认品牌名 */
  }
}

/** 消息中心 = SYS-06 通知收件箱（SH-05 只是脚手架占位页，不能跳那里） */
function openNotifications(): void {
  void router.push('/sys/SYS-06')
}

onMounted(() => document.addEventListener('keydown', onGlobalKeydown))
onBeforeUnmount(() => document.removeEventListener('keydown', onGlobalKeydown))
onMounted(() => {
  void refreshExpiry()
  void refreshUnread()
  void refreshTenantName()
  /* 全局告警弹窗：轮询未读通知，非 INFO 级别直接弹右下角 */
  startAlertPolling()
})
onBeforeUnmount(() => stopAlertPolling())
</script>

<template>
  <div class="app-shell" :class="{ 'is-collapsed': collapsed, 'is-mobile-open': mobileOpen }">
    <button v-if="mobileOpen" class="app-shell__mobile-mask" type="button" aria-label="关闭菜单" @click="mobileOpen = false" />
    <aside class="app-sider">
      <button class="app-sider__factory" type="button" :title="factoryName" @click="router.push('/sys/SYS-01')">
        <span class="app-sider__logo" aria-hidden="true" />
        <span class="app-sider__factory-name">{{ factoryName }}</span>
      </button>
      <nav class="app-sider__nav" aria-label="主菜单">
        <div v-for="item in menuItems" :key="item.id" class="nav-group" :class="{ 'is-active': isGroupActive(item), 'is-expanded': expanded.includes(item.id) }">
          <button class="nav-item nav-item--primary" type="button" :title="collapsed ? menuLabel(item) : undefined" :aria-expanded="item.children ? expanded.includes(item.id) : undefined" @click="toggleGroup(item)">
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><rect x="4" y="4" width="6" height="6" rx="1" /><rect x="14" y="4" width="6" height="6" rx="1" /><rect x="4" y="14" width="6" height="6" rx="1" /><rect x="14" y="14" width="6" height="6" rx="1" /></svg>
            <span class="nav-item__label">{{ menuLabel(item) }}</span>
            <span v-if="item.children" class="nav-item__arrow" aria-hidden="true">›</span>
          </button>
          <div v-if="item.children" class="nav-children">
            <button
              v-for="child in item.children"
              :key="child.id"
              class="nav-item nav-item--child"
              :class="{ 'is-current': child.path === route.path }"
              type="button"
              @click="openItem(child)"
            >
              <span class="nav-item__label">{{ menuLabel(child) }}</span>
              <span v-if="child.badge" class="nav-item__badge num">{{ child.badge > 99 ? '99+' : child.badge }}</span>
            </button>
          </div>
        </div>
      </nav>
      <button class="app-sider__collapse" type="button" :aria-label="collapsed ? '展开侧栏' : '收起侧栏'" @click="store.toggleSider">
        <span aria-hidden="true">{{ collapsed ? '»' : '«' }}</span><span class="nav-item__label">收起侧栏</span>
      </button>
    </aside>

    <div class="app-main">
      <header class="app-header">
        <button class="app-header__menu" type="button" aria-label="打开菜单" @click="mobileOpen = true">☰</button>
        <nav class="app-breadcrumb" aria-label="面包屑">
          <template v-for="(item, index) in breadcrumbs" :key="`${item.label}-${index}`">
            <span v-if="index > 0" class="app-breadcrumb__separator" aria-hidden="true">&gt;</span>
            <RouterLink v-if="item.path" class="app-breadcrumb__link" :to="item.path">{{ item.label }}</RouterLink>
            <span
              v-else
              class="app-breadcrumb__text"
              :class="{ 'is-current': item.current }"
              :aria-current="item.current ? 'page' : undefined"
            >{{ item.label }}</span>
          </template>
        </nav>
        <div class="app-header__actions">
          <button
            v-if="isOffline"
            class="app-header__offline"
            type="button"
            title="未连接到后端接口，当前为本地演示数据；点击重试"
            @click="retryOnline"
          >
            <span class="app-header__offline-dot" aria-hidden="true" />离线演示数据
          </button>
          <DevMockControls />
          <button class="app-header__search" type="button" @click="toast.info('全局搜索入口已就绪，等待 SH-03 模块注册')">
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m16 16 4 4" /></svg>
            <span>搜索</span><kbd>Ctrl K</kbd>
          </button>
          <button
            class="app-header__icon"
            type="button"
            :aria-label="unreadCount > 0 ? `消息中心（${unreadCount} 条未读）` : '消息中心'"
            :title="unreadCount > 0 ? `消息中心 · ${unreadCount} 条未读` : '消息中心'"
            @click="openNotifications"
          >
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9ZM10 21h4" stroke-linecap="round" stroke-linejoin="round" /></svg>
            <span v-if="unreadCount > 0" class="app-header__unread" />
          </button>
          <div class="app-header__user-wrap">
            <button
              class="app-header__user"
              type="button"
              :aria-expanded="userMenuOpen"
              aria-haspopup="menu"
              data-testid="user-menu-trigger"
              @click="userMenuOpen = !userMenuOpen"
            >
              <span class="app-header__avatar">{{ displayInitial }}</span>
              <span class="app-header__username">{{ displayName }}</span><span aria-hidden="true">⌄</span>
            </button>
            <button
              v-if="userMenuOpen"
              class="app-header__user-mask"
              type="button"
              aria-label="关闭个人菜单"
              @click="userMenuOpen = false"
            />
            <div v-if="userMenuOpen" class="app-header__user-menu" role="menu">
              <p class="app-header__user-menu__head">
                <strong>{{ displayName }}</strong>
                <span>{{ currentUser?.account || '演示账号' }}<template v-if="roleLabel"> · {{ roleLabel }}</template></span>
              </p>
              <button class="app-header__user-menu__item" type="button" role="menuitem" @click="openProfileMenu">
                个人菜单与消息
              </button>
              <button
                class="app-header__user-menu__item"
                type="button"
                role="menuitem"
                @click="toast.info(`当前有 ${unreadCount} 条未读消息`)"
              >
                未读消息 <b>{{ unreadCount }}</b>
              </button>
              <button
                class="app-header__user-menu__item"
                type="button"
                role="menuitem"
                :disabled="signingOut"
                @click="switchAccount()"
              >
                切换账号
              </button>
              <button
                class="app-header__user-menu__item app-header__user-menu__item--danger"
                type="button"
                role="menuitem"
                :disabled="signingOut"
                data-testid="logout"
                @click="signOut()"
              >
                {{ signingOut ? '正在退出…' : '退出登录' }}
              </button>
            </div>
          </div>
        </div>
      </header>
      <div
        v-if="showExpiryBanner"
        class="app-expiry"
        :class="{ 'is-blocked': expiryBlocked }"
        role="status"
      >
        <span class="app-expiry__dot" aria-hidden="true" />
        <span class="app-expiry__text">
          <template v-if="expiryBlocked">
            账号已到期（{{ expiryDate }}），业务功能已暂停使用，续费后立即恢复。
          </template>
          <template v-else>
            账号将于 {{ expiryDate }} 到期，仅剩 {{ expiry.daysLeft }} 天，请及时续费。
          </template>
        </span>
        <button
          v-if="route.path !== RENEW_PATH"
          class="app-expiry__action"
          type="button"
          @click="goRenew"
        >
          {{ expiryBlocked ? '立即续费' : '去续费' }}
        </button>
      </div>
      <div v-if="showContentHeader" class="app-content-title">
        <strong>{{ route.meta.title }}</strong>
      </div>
      <main class="app-content" :class="{ 'app-content--flush': flush }">
        <RouterView />
      </main>
    </div>
    <!-- 全局只挂一个：切页面不丢对话上下文 -->
    <AiChatDock />
    <!-- 全局只挂一个：风险告警右下角弹窗栈 -->
    <AlertPopupHost />
  </div>
</template>

<style scoped>
.app-shell {
  display: grid;
  grid-template-columns: var(--sidebar-w) minmax(0, 1fr);
  width: 100%;
  height: 100vh;
  overflow: hidden;
}

.app-sider {
  display: flex;
  flex-direction: column;
  width: var(--sidebar-w);
  height: 100vh;
  overflow-y: auto;
  color: var(--sidebar-text);
  background: var(--sidebar-bg);
  transition: width var(--dur-base) var(--ease-standard);
}

.app-sider__factory {
  display: flex;
  align-items: center;
  flex: 0 0 var(--header-h);
  gap: var(--sp-2);
  padding: 0 var(--sp-4);
  border: 0;
  color: var(--text-on-brand);
  background: transparent;
  text-align: left;
}

.app-sider__logo {
  flex: 0 0 var(--icon-lg);
  height: var(--icon-lg);
  border: 1px solid var(--brand-500);
  border-radius: var(--r-xs);
  background: var(--brand-500);
}

.app-sider__factory-name {
  overflow: hidden;
  font-size: var(--fs-13);
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.app-sider__nav {
  flex: 1;
  padding: var(--sp-2) 0;
}

.nav-group {
  margin-bottom: var(--sp-1);
}

.nav-item {
  display: flex;
  align-items: center;
  width: 100%;
  border: 0;
  color: var(--sidebar-text);
  background: transparent;
  text-align: left;
}

.nav-item--primary {
  gap: var(--sp-2);
  height: var(--ctl-h-lg);
  padding: 0 var(--sp-4);
  font-size: var(--fs-14);
}

.nav-item--child {
  height: 36px;
  padding: 0 var(--sp-4) 0 48px;
  font-size: var(--fs-13);
}

.nav-item:hover,
.nav-group.is-active > .nav-item--primary {
  color: var(--text-on-brand);
  background: var(--sidebar-hover);
}

.nav-item--child.is-current {
  width: calc(100% - 16px);
  height: var(--ctl-h);
  padding-left: 36px;
  margin: 2px var(--sp-2);
  border-radius: var(--r-nav);
  color: var(--text-on-brand);
  background: var(--brand-500);
  font-weight: 500;
}

.nav-item__label {
  overflow: hidden;
  flex: 1;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.nav-item__arrow {
  font-size: var(--fs-16);
  transition: transform var(--dur-base) var(--ease-standard);
}

.nav-group.is-expanded > .nav-item--primary .nav-item__arrow {
  transform: rotate(90deg);
}

.nav-children {
  display: none;
}

.nav-group.is-expanded .nav-children {
  display: block;
}

.nav-item__badge {
  min-width: var(--sp-4);
  height: var(--sp-4);
  padding: 0 var(--sp-1);
  border-radius: var(--r-full);
  color: var(--text-on-brand);
  background: var(--danger);
  font-size: var(--fs-12);
  text-align: center;
}

.app-sider__collapse {
  display: flex;
  align-items: center;
  flex: 0 0 var(--ctl-h-lg);
  gap: var(--sp-2);
  padding: 0 var(--sp-4);
  border: 0;
  border-top: 1px solid var(--sidebar-line);
  color: var(--sidebar-text);
  background: transparent;
}

.app-main {
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: 100vh;
}

.app-header {
  display: flex;
  align-items: center;
  flex: 0 0 var(--header-h);
  gap: var(--sp-4);
  padding: 0 var(--content-pad);
  border-bottom: 1px solid var(--line-strong);
  background: var(--surface);
}

.app-header__menu {
  display: none;
  width: var(--ctl-h);
  height: var(--ctl-h);
  padding: 0;
  border: 0;
  background: transparent;
}

.app-breadcrumb {
  display: flex;
  align-items: center;
  flex: 1;
  min-width: 0;
  gap: var(--sp-1);
  overflow: hidden;
  color: var(--text-2);
  font-size: var(--fs-12);
  white-space: nowrap;
}

.app-breadcrumb span,
.app-breadcrumb a {
  overflow: hidden;
  text-overflow: ellipsis;
}

.app-breadcrumb .is-current {
  color: var(--text-1);
}

/* 可点击段：默认与正文同色，靠 hover 变色 + 下划线表达可点，避免整条面包屑发亮抢焦点 */
.app-breadcrumb__link {
  flex: 0 1 auto;
  min-width: 0;
  padding: 1px 2px;
  margin: -1px -2px;
  border-radius: var(--r-xs);
  color: var(--text-2);
  text-decoration: none;
  transition: color var(--dur-fast) var(--ease-standard), background-color var(--dur-fast) var(--ease-standard);
}

.app-breadcrumb__link:hover {
  color: var(--brand-ink);
  background: var(--brand-50);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.app-breadcrumb__link:active {
  color: var(--brand-600);
}

.app-breadcrumb__link:focus-visible {
  outline: none;
  box-shadow: var(--ring-brand);
  color: var(--brand-ink);
}

.app-breadcrumb__separator {
  flex: 0 0 auto;
  color: var(--text-3);
}

/* 账号有效期横幅：SOON 用橙色提示，EXPIRED 用红色并强调「业务已暂停」 */
.app-expiry {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: var(--sp-2) var(--sp-3);
  border-bottom: 1px solid rgba(250, 140, 22, 0.28);
  background: var(--warn-soft);
  color: var(--text-1);
  font-size: var(--fs-12);
}

.app-expiry.is-blocked {
  border-bottom-color: rgba(255, 45, 45, 0.28);
  background: var(--danger-soft);
}

.app-expiry__dot {
  flex: 0 0 auto;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--warn);
}

.app-expiry.is-blocked .app-expiry__dot {
  background: var(--danger);
}

.app-expiry__text {
  flex: 1;
  min-width: 0;
}

.app-expiry__action {
  flex: 0 0 auto;
  padding: 2px var(--sp-2);
  border: 1px solid currentcolor;
  border-radius: var(--radius-sm, 4px);
  background: transparent;
  color: var(--warn);
  font-size: var(--fs-12);
  cursor: pointer;
}

.app-expiry.is-blocked .app-expiry__action {
  color: var(--danger);
}

.app-expiry__action:hover {
  background: rgba(255, 255, 255, 0.6);
}

.app-header__actions {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}

.app-header__offline {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: var(--ctl-h);
  padding: 0 var(--sp-2);
  border: 1px solid #f0c36d;
  border-radius: var(--radius-sm);
  background: #fff8e6;
  color: #8a5a00;
  font-size: var(--fs-12);
  cursor: pointer;
  white-space: nowrap;
}

.app-header__offline:hover {
  background: #ffefc7;
}

.app-header__offline-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #d48806;
}

.app-header__search {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  width: 160px;
  height: var(--ctl-h);
  padding: 0 var(--sp-2);
  border: 0;
  border-radius: var(--r-xs);
  color: var(--text-3);
  background: var(--fill-2);
  font-size: var(--fs-13);
  text-align: left;
}

.app-header__search span {
  flex: 1;
}

.app-header__search kbd {
  padding: 0 var(--sp-1);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-xs);
  font-family: inherit;
  font-size: var(--fs-12);
}

.app-header__icon {
  position: relative;
  display: grid;
  place-items: center;
  width: var(--ctl-h);
  height: var(--ctl-h);
  padding: 0;
  border: 0;
  color: var(--text-2);
  background: transparent;
}

.app-header__icon:hover,
.app-header__user:hover {
  background: var(--fill-2);
}

.app-header__unread {
  position: absolute;
  top: var(--sp-1);
  right: var(--sp-1);
  width: 6px;
  height: 6px;
  border-radius: var(--r-full);
  background: var(--danger);
}

.app-header__user {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  height: var(--header-h);
  padding: 0 var(--sp-2);
  border: 0;
  border-left: 1px solid var(--line);
  background: transparent;
}

.app-header__avatar {
  display: grid;
  place-items: center;
  width: var(--sp-6);
  height: var(--sp-6);
  border-radius: var(--r-full);
  color: var(--brand-ink);
  background: var(--brand-50);
  font-size: var(--fs-12);
  font-weight: 500;
}

.app-header__username {
  overflow: hidden;
  max-width: 96px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.app-header__user-wrap {
  position: relative;
  display: flex;
  align-items: center;
}

/* 透明遮罩：点页面任意位置收起菜单，不必监听 document */
.app-header__user-mask {
  position: fixed;
  inset: 0;
  z-index: 40;
  border: 0;
  padding: 0;
  background: transparent;
  cursor: default;
}

.app-header__user-menu {
  position: absolute;
  top: calc(100% - 4px);
  right: 0;
  z-index: 41;
  width: 216px;
  padding: var(--sp-2);
  border-radius: var(--r-8, 8px);
  border: 1px solid var(--line-strong);
  background: var(--surface);
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.14);
}

.app-header__user-menu__head {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0 0 var(--sp-2);
  padding: var(--sp-2) var(--sp-2) var(--sp-3);
  border-bottom: 1px solid var(--line);
}

.app-header__user-menu__head strong {
  font-size: var(--fs-13, 13px);
  font-weight: 600;
  color: var(--text-1);
}

.app-header__user-menu__head span {
  font-size: var(--fs-12, 12px);
  color: var(--text-3);
}

.app-header__user-menu__item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  height: var(--ctl-h);
  padding: 0 var(--sp-2);
  border: 0;
  border-radius: 6px;
  background: transparent;
  font-size: var(--fs-13, 13px);
  color: var(--text-1);
  text-align: left;
  cursor: pointer;
}

.app-header__user-menu__item:hover:not(:disabled) {
  background: var(--fill-2);
}

.app-header__user-menu__item:disabled {
  color: var(--text-3);
  cursor: not-allowed;
}

.app-header__user-menu__item--danger {
  color: var(--danger);
  border-top: 1px solid var(--line);
  border-radius: 0 0 6px 6px;
  margin-top: var(--sp-1);
}

.app-header__user-menu__item--danger:hover:not(:disabled) {
  background: var(--danger-soft);
}

.app-content-title {
  display: flex;
  align-items: center;
  flex: 0 0 var(--page-title-h);
  padding: 0 var(--content-pad);
  border-bottom: 1px solid var(--line);
  background: var(--surface);
}

.app-content-title strong {
  font-size: var(--fs-16);
  font-weight: 600;
}

.app-content {
  flex: 1;
  min-height: 0;
  padding: var(--sp-4) var(--content-pad) var(--sp-6);
  overflow-y: auto;
  background: var(--canvas);
}

.app-content--flush {
  padding: var(--sp-4) 0 var(--sp-6);
}

.is-collapsed {
  grid-template-columns: var(--sidebar-w-collapsed) minmax(0, 1fr);
}

.is-collapsed .app-sider {
  width: var(--sidebar-w-collapsed);
  overflow: visible;
}

.is-collapsed .nav-item__label,
.is-collapsed .nav-item__arrow,
.is-collapsed .app-sider__factory-name {
  display: none;
}

.is-collapsed .nav-item--primary,
.is-collapsed .app-sider__factory,
.is-collapsed .app-sider__collapse {
  justify-content: center;
  padding-inline: 0;
}

.is-collapsed .nav-group {
  position: relative;
}

.is-collapsed .nav-children {
  position: absolute;
  z-index: var(--z-dropdown);
  top: 0;
  left: var(--sidebar-w-collapsed);
  width: var(--sidebar-w);
  padding: var(--sp-2);
  border-radius: var(--r-xs);
  background: var(--sidebar-bg);
  box-shadow: var(--shadow-2);
}

.is-collapsed .nav-group:hover .nav-children {
  display: block;
}

.is-collapsed .nav-item--child {
  padding-left: var(--sp-3);
}

.app-shell__mobile-mask {
  display: none;
}

@media (max-width: 1439px) {
  .app-header__search {
    width: 120px;
  }

  .app-header__search kbd,
  .app-header__username {
    display: none;
  }
}

@media (max-width: 1279px) {
  .app-shell:not(.is-mobile-open) {
    grid-template-columns: var(--sidebar-w-collapsed) minmax(0, 1fr);
  }

  .app-shell:not(.is-mobile-open) .app-sider {
    width: var(--sidebar-w-collapsed);
  }

  .app-shell:not(.is-mobile-open) .nav-item__label,
  .app-shell:not(.is-mobile-open) .nav-item__arrow,
  .app-shell:not(.is-mobile-open) .app-sider__factory-name,
  .app-shell:not(.is-mobile-open) .nav-children {
    display: none;
  }

  .app-shell:not(.is-mobile-open) .nav-item--primary,
  .app-shell:not(.is-mobile-open) .app-sider__factory,
  .app-shell:not(.is-mobile-open) .app-sider__collapse {
    justify-content: center;
    padding-inline: 0;
  }

  .app-header__search,
  .dev-mock {
    display: none;
  }
}

@media (max-width: 1023px) {
  .app-shell,
  .app-shell:not(.is-mobile-open) {
    grid-template-columns: minmax(0, 1fr);
  }

  .app-sider {
    position: fixed;
    z-index: var(--z-drawer);
    top: 0;
    left: 0;
    transform: translateX(-100%);
  }

  .is-mobile-open .app-sider {
    width: var(--sidebar-w);
    transform: translateX(0);
  }

  .is-mobile-open .nav-item__label,
  .is-mobile-open .nav-item__arrow,
  .is-mobile-open .app-sider__factory-name {
    display: block;
  }

  .app-shell__mobile-mask {
    position: fixed;
    z-index: var(--z-dropdown);
    inset: 0;
    display: block;
    border: 0;
    background: var(--overlay);
  }

  .app-header__menu {
    display: block;
  }
}
</style>
