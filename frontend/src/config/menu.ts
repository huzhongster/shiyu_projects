import type { MenuItem } from '@/types/system'

/**
 * 静态侧边栏菜单 —— **与长城同序同名的五项 + 华翔自建的「生产运营」**。
 *
 * 后端没有 `/api/menus/me/list`（也没有登录态），菜单与路由都由前端静态定义。
 * 「质量中心」这一项已按需求删除：它的四个子页（质量总览 / 规格限 / 过程能力 /
 * 控制图）现在都在「产线实时数据 → 过程控制 / 质量检测」里，用长城同一套组件
 * 渲染，不再另开一个一级入口。
 *
 * 平台总览也不再单列：它被合并进「产线实时数据」的第一张卡片（产线总览），
 * 与长城 realtimedata 的「先选应用再进应用」结构一致。
 *
 * 「生产运营」是本仓新增的一级入口（长城没有）。2026-11-30 按需求把
 * 「AI智能运营驾驶舱」与「生产运营」两个标签的**详情页内容互换**：标签文字不变，
 * 菜单 path 互换。生产卡片墙与计划/停机/质量子页现在归属「AI智能运营驾驶舱」，
 * 智能问答归属「生产运营」。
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
    name: 'AI智能运营驾驶舱',
    name_zh: 'AI智能运营驾驶舱',
    name_en: 'AI Operations Cockpit',
    nameKey: 'menu.item_ask',
    // 2026-11-30：标签保留「AI智能运营驾驶舱」，内容与「生产运营」互换。
    path: '/production/index',
    icon: 'chat',
    menu_group: CORE_GROUP,
    description: '计划达成、停机 Pareto、质量运营（EOL/拧紧/焊接/涂胶）与改善建议',
    desc_zh: '计划达成 / 停机分析 / 质量运营 / 改善建议',
    desc_en: 'Plan attainment, downtime insight, improvement advice',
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
    id: 'production',
    code: 'production',
    name: '生产运营',
    name_zh: '生产运营',
    name_en: 'Production Ops',
    nameKey: 'menu.item_production',
    // 2026-11-30：标签保留「生产运营」，内容与「AI智能运营驾驶舱」互换。
    path: '/ask/index',
    // 不在 iconMap 里，走 `menus.vue` 的 Element Plus 图标名回退（Odometer）。
    icon: 'Odometer',
    menu_group: CORE_GROUP,
    description: 'DeepAgent 多智能体对话：时序取数、质量能力、OEE 与人效分析',
    desc_zh: 'DeepAgent 多智能体对话',
    desc_en: 'DeepAgent multi-agent chat',
    sortOrder: 4,
  },
  {
    id: 'inspect',
    code: 'inspect',
    name: '例行化巡检中心',
    name_zh: '例行化巡检中心',
    name_en: 'Routine Inspection Center',
    nameKey: 'menu.item_inspect',
    path: '/inspect/plan',
    // 不在 iconMap 里，走 `menus.vue` 的 Element Plus 图标名回退（AlarmClock）。
    icon: 'AlarmClock',
    menu_group: CORE_GROUP,
    description: '定时巡检 6 类风险、执行台账与告警闭环（确认 / 静默 / 派单 / 闭环），命中即发邮件或短信',
    desc_zh: '巡检计划与调度、执行台账、告警闭环',
    desc_en: 'Scheduled inspection, run ledger and alarm closed loop',
    sortOrder: 5,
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
    description: '4 台工位 / 50 点位的时序数据、过程能力与 OEE',
    desc_zh: '工位时序数据、过程能力与 OEE',
    desc_en: 'Device timeseries, capability and OEE',
    sortOrder: 6,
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
    description: '4 台工位 / 50 个点位的元信息与原始时序曲线',
    desc_zh: '工位与点位元信息 + 原始时序曲线',
    desc_en: 'Device/point metadata and raw timeseries curves',
    sortOrder: 7,
  },
]

/**
 * 左侧历史会话面板的开关。
 *
 * 长城在这里挂的是 `askHistory.vue`（读 `/conversations`）。华翔的智能问答页
 * 自带会话侧栏（`/chat/sessions`），外面再挂一层就是两套历史列表，因此关闭。
 */
export const SHOW_HISTORY_PANEL = false
