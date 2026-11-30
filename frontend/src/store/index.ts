import { computed, reactive, ref } from 'vue'
import { MENU_ITEMS } from '@/config/menu'
import type { MenuItem } from '@/types/system'

export type AppLanguage = 'zh' | 'en'

const APP_LANGUAGE_STORAGE_KEY = 'appLanguage'
const LEGACY_APP_LANGUAGE_STORAGE_KEY = 'app-language'

interface AppState {
  /** 当前业务语言，用于 LanguageSwitch 和 vue-i18n locale 映射。 */
  language: AppLanguage
  /** 当前路由路径，用于侧边栏菜单高亮和页面标题回显。 */
  selectedMenuPath: string
}

// 读取本地保存的语言偏好，兼容旧版 chinese_simplified/english/en 等值。
// 注意 `appLanguage` 这一个 key 是**两套 i18n 共用**的：华翔原生存 `zh-CN` /
// `en-US`，长城风格存 `zh` / `en`，所以这里用前缀匹配而不是等值比较。
const getStoredLanguage = (): AppLanguage => {
  const language = (
    localStorage.getItem(APP_LANGUAGE_STORAGE_KEY)
    || localStorage.getItem(LEGACY_APP_LANGUAGE_STORAGE_KEY)
    || ''
  ).trim().toLowerCase()

  if (language.startsWith('en')) return 'en'
  return 'zh'
}

export const appStore = reactive<AppState>({
  language: getStoredLanguage(),
  selectedMenuPath: '',
})

/**
 * 侧边栏实际渲染的菜单列表。
 *
 * 长城后端没有菜单接口，菜单是前端静态常量，因此不存在「当前用户可见菜单」
 * 这一概念 —— 直接返回全部静态菜单。
 */
export const visibleMenus = computed<MenuItem[]>(() => MENU_ITEMS)

/** 当前激活菜单，用于页面标题和菜单高亮。 */
export const activeMenu = computed<MenuItem | undefined>(() => (
  MENU_ITEMS.find((menu) => menu.path === appStore.selectedMenuPath)
))

/** 保存语言偏好并更新全局状态。 */
export const setLanguage = (language: AppLanguage) => {
  appStore.language = language
  localStorage.setItem(APP_LANGUAGE_STORAGE_KEY, language)
  localStorage.removeItem(LEGACY_APP_LANGUAGE_STORAGE_KEY)
}

/** 更新当前选中的路由路径。 */
export const setSelectedMenuPath = (path: string) => {
  appStore.selectedMenuPath = path
}

// ==================== 产线实时数据子应用导航 ====================

/**
 * 当前打开的子应用 id（`''` 表示停在入口卡片页）。
 *
 * 这 4 个子应用共用一条路由（`/realtimedata`），切换靠的是组件内部的
 * 状态而不是 url；但「点位详情 → 去配置规范限」这类跨子应用跳转需要一个
 * 共享的入口，所以把它提到 store 里。
 */
export const realtimeView = ref('')

/** 跨子应用跳转时携带的预填信息（指定设备 + 点位）。 */
export interface SpecPrefill {
  deviceId: string
  param: string
}

export const specPrefill = ref<SpecPrefill | null>(null)

/** 切到某个子应用，可选带上「要配置哪个点位」的意图。 */
export const gotoRealtimeApp = (id: string, prefill: SpecPrefill | null = null) => {
  specPrefill.value = prefill
  realtimeView.value = id
}

/** 消费预填意图（读一次就清掉，避免再次进入页面时又弹窗）。 */
export const takeSpecPrefill = (): SpecPrefill | null => {
  const hit = specPrefill.value
  specPrefill.value = null
  return hit
}
