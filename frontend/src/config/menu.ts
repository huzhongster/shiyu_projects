import type { MenuItem } from '@/types/system'

/**
 * 静态侧边栏菜单。
 *
 * 长城后端**没有** `/api/menus/me/list`（64 个 operation 里不存在菜单接口），
 * 也没有登录态，因此菜单与路由都由前端静态定义。
 *
 * 只保留「有真实后端接口支撑」的五个入口，其余历史页面已随本次裁剪删除。
 */

/** 菜单分组（只保留一个分组：核心功能）。 */
export const menuGroupOptions = [
  { label: '核心功能', value: 'core', i18nKey: 'menu.core' },
  { label: '系统管理', value: 'system', i18nKey: 'menu.system' },
]

const CORE_GROUP = 'core'

/**
 * 侧边栏菜单项。
 *
 * `nameKey` 命中词条时优先用翻译，否则回退到 `name`。
 * `path` 必须与 `router/index.ts` 的静态路由一一对应。
 */
export const MENU_ITEMS: MenuItem[] = [
  {
    id: 'ai_chat',
    code: 'ask',
    name: '智能问答',
    name_zh: '智能问答',
    name_en: 'AI Assistant',
    nameKey: 'menu.item_ask',
    path: '/ask/index',
    icon: 'chat',
    menu_group: CORE_GROUP,
    description: 'DeepAgent 多智能体对话：时序取数、质量能力、人效分析',
    desc_zh: 'DeepAgent 多智能体对话',
    desc_en: 'DeepAgent multi-agent chat',
    sortOrder: 1,
  },
  {
    id: 'agent_center',
    code: 'agent_center',
    name: 'Agent 用量',
    name_zh: 'Agent 用量',
    name_en: 'Agent Usage',
    nameKey: 'menu.item_agent_center',
    path: '/agentCenter/index',
    icon: 'chart',
    menu_group: CORE_GROUP,
    description: 'Token 用量、调用明细与计费单价',
    desc_zh: 'Token 用量与调用明细',
    desc_en: 'Token usage and request audit',
    sortOrder: 2,
  },
  {
    id: 'ai_efficiency',
    code: 'ai_efficiency',
    name: 'AI 人效',
    name_zh: 'AI 人效',
    name_en: 'AI Efficiency',
    nameKey: 'menu.item_ai_efficiency',
    path: '/core/efficiencyAnalysis/index',
    icon: 'report',
    menu_group: CORE_GROUP,
    description: 'AI 替代工时、价值转化与人效趋势',
    desc_zh: 'AI 替代工时与价值转化',
    desc_en: 'AI value conversion',
    sortOrder: 3,
  },
  {
    id: 'realtimedata',
    code: 'realtimedata',
    name: '产线实时数据',
    name_zh: '产线实时数据',
    name_en: 'Line Realtime Data',
    nameKey: 'menu.item_realtimedata',
    path: '/realtimedata',
    icon: 'factory',
    menu_group: CORE_GROUP,
    description: '4 台压铸设备 / 78 点位的时序数据与过程能力',
    desc_zh: '设备时序数据与过程能力',
    desc_en: 'Device timeseries and process capability',
    sortOrder: 4,
  },
  {
    id: 'data_foundation',
    code: 'data_foundation',
    name: '数据底座',
    name_zh: '数据底座',
    name_en: 'Data Foundation',
    nameKey: 'menu.item_data_foundation',
    path: '/dataFoundation/index',
    icon: 'Coin',
    menu_group: CORE_GROUP,
    description: '4 台设备 / 78 个点位的元信息与原始时序曲线',
    desc_zh: '设备与点位元信息 + 原始时序曲线',
    desc_en: 'Device/point metadata and raw timeseries curves',
    sortOrder: 5,
  },
]

/** 左侧历史会话面板的开关（历史会话接口真实存在，恒为真）。 */
export const SHOW_HISTORY_PANEL = true
