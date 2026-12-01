import type { PageDefinition } from '@/pages/_engine/schemaFactory'

export const pageDefinitions: PageDefinition[] = [
  { id: 'RPT-01', title: '报工列表', kind: 'L', module: 'rpt', moduleLabel: '报工与工资', breadcrumbs: ['报工与工资', '报工列表'] },
  { id: 'RPT-02', title: '创建报工', kind: 'F', module: 'rpt', moduleLabel: '报工与工资', breadcrumbs: ['报工与工资', '创建报工'] },
  { id: 'RPT-03', title: '报工审批', kind: 'L', module: 'rpt', moduleLabel: '报工与工资', breadcrumbs: ['报工与工资', '报工审批'] },
  { id: 'RPT-04', title: '报工冲销', kind: 'C', module: 'rpt', moduleLabel: '报工与工资', breadcrumbs: ['报工与工资', '报工冲销'] },
  { id: 'RPT-05', title: '工资调整单', kind: 'L', module: 'rpt', moduleLabel: '报工与工资', breadcrumbs: ['报工与工资', '工资调整单'] },
]
