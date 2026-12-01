import type { PageDefinition } from '@/pages/_engine/schemaFactory'

/**
 * 售后与客诉域（AS-001~023）+ AI 语音报工（AI-011~022）。
 * 五个页面都是「KPI + 列表 + 单据抽屉 + 动作」，schema 无法表达，全部走定制组件。
 */
export const pageDefinitions: PageDefinition[] = [
  {
    id: 'AS-01',
    title: '客诉受理',
    kind: 'C',
    module: 'as',
    moduleLabel: '售后与客诉',
    breadcrumbs: ['售后与客诉', '客诉受理'],
  },
  {
    id: 'AS-02',
    title: '客诉台账与处置',
    kind: 'C',
    module: 'as',
    moduleLabel: '售后与客诉',
    breadcrumbs: ['售后与客诉', '客诉台账与处置'],
  },
  {
    id: 'AS-03',
    title: '售后工单',
    kind: 'C',
    module: 'as',
    moduleLabel: '售后与客诉',
    breadcrumbs: ['售后与客诉', '售后工单'],
  },
  {
    id: 'AS-04',
    title: '客诉分析与知识库',
    kind: 'C',
    module: 'as',
    moduleLabel: '售后与客诉',
    breadcrumbs: ['售后与客诉', '客诉分析与知识库'],
  },
  {
    id: 'AS-05',
    title: 'AI 语音报工',
    kind: 'C',
    module: 'as',
    moduleLabel: '售后与客诉',
    breadcrumbs: ['售后与客诉', 'AI 语音报工'],
  },
]
