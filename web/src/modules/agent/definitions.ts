import type { PageDefinition } from '@/pages/_engine/schemaFactory'

/**
 * Agent 市场：1 个市场首页 + 6 个 Agent 工作台。
 *
 * 全部是 `kind: 'C'`（自定义组件页）——schema 列表页只能表达「表格 + 表单」，
 * 而 Agent 页需要流式过程、卡片墙、对话气泡，只能手写。
 */
export const pageDefinitions: PageDefinition[] = [
  {
    id: 'AGENT-01',
    title: 'Agent 市场',
    kind: 'C',
    module: 'agent',
    moduleLabel: 'Agent 市场',
    breadcrumbs: ['Agent 市场'],
    contentHeader: false,
  },
  {
    id: 'AGENT-02',
    title: '风险预警 Agent',
    kind: 'C',
    module: 'agent',
    moduleLabel: 'Agent 市场',
    breadcrumbs: ['Agent 市场', '风险预警 Agent'],
    contentHeader: false,
  },
  {
    id: 'AGENT-03',
    title: '晨会简报 Agent',
    kind: 'C',
    module: 'agent',
    moduleLabel: 'Agent 市场',
    breadcrumbs: ['Agent 市场', '晨会简报 Agent'],
    contentHeader: false,
  },
  {
    id: 'AGENT-04',
    title: '工单对话 Agent',
    kind: 'C',
    module: 'agent',
    moduleLabel: 'Agent 市场',
    breadcrumbs: ['Agent 市场', '工单对话 Agent'],
    contentHeader: false,
  },
  {
    id: 'AGENT-05',
    title: '派工 Agent',
    kind: 'C',
    module: 'agent',
    moduleLabel: 'Agent 市场',
    breadcrumbs: ['Agent 市场', '派工 Agent'],
    contentHeader: false,
  },
  {
    id: 'AGENT-06',
    title: '根因分析 Agent',
    kind: 'C',
    module: 'agent',
    moduleLabel: 'Agent 市场',
    breadcrumbs: ['Agent 市场', '根因分析 Agent'],
    contentHeader: false,
  },
  {
    id: 'AGENT-07',
    title: '异常协同 Agent',
    kind: 'C',
    module: 'agent',
    moduleLabel: 'Agent 市场',
    breadcrumbs: ['Agent 市场', '异常协同 Agent'],
    contentHeader: false,
  },
]
